from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping

from dicomxphits.fix_coordinates import (
    AXIS_MAPPING as COORDINATE_CORRECTION_AXIS_MAPPING,
    SCHEMA_VERSION as COORDINATE_CORRECTION_SCHEMA_VERSION,
)
from dicomxphits.gantry_geometry import (
    GantryGeometryContractError,
    require_reusable_gantry_geometry_contract,
)
from dicomxphits.local_vsm_source import workspace_dose_calibration_status
from dicomxphits.phits_geometry_diagnostics import (
    PhitsGeometryDiagnosticsError,
    require_clean_phits_geometry_diagnostics,
)
from dicomxphits.prepare_3dcrt_workspace import (
    active_segments,
    validate_public_strict_3dcrt_gate,
)
from dicomxphits.rtdose_plan_references import (
    COURSE_DOSE_CONTRACT_VERSION,
    course_dose_evidence_is_current,
    validate_course_dose_evidence,
    validate_full_plan_context,
)
from dicomxphits.run_segments import (
    SEGMENT_EXECUTION_SCHEMA_V2,
    SEGMENT_EXECUTION_SCHEMA_V3,
    SEGMENT_EXECUTION_SCHEMA_V4,
    SEGMENT_EXECUTION_SCHEMA_V5,
    validate_segment_execution_summary,
)
from dicomxphits.safe_output import WorkspaceOutputGuard
from dicomxphits.sumtally_inputs import file_sha256, manifest_sha256


RECOVERY_COMPLETE = "complete"
RECOVERY_READY = "ready"
RECOVERY_INVALID = "invalid"

FULL_DOWNSTREAM_SEQUENCE = (
    "generate_sumtally",
    "run_sumtally",
    "prepare_rtdose",
    "run_rtdose",
)
RTDOSE_SEQUENCE = ("prepare_rtdose", "run_rtdose")
RTDOSE_RUN_SEQUENCE = ("run_rtdose",)

SUMMARY_PATHS = {
    "segments": Path("analysis") / "segment_execution_summary.json",
    "sumtally_generate": Path("analysis") / "sumtally_generation_summary.json",
    "sumtally_run": Path("analysis") / "sumtally_execution_summary.json",
    "rtdose_prepare": Path("analysis") / "rtdose_conversion_prepare_summary.json",
    "rtdose_run": Path("analysis") / "rtdose_conversion_execution_summary.json",
}


class WorkspaceRecoveryError(ValueError):
    """A controlled existing-workspace inspection or recovery failure."""


@dataclass(frozen=True)
class WorkspaceRecoveryInspection:
    workspace_root: Path
    state: str
    highest_verified_stage: str
    next_stage: str | None
    stage_sequence: tuple[str, ...]
    message: str
    phits_reusable: bool
    final_output: Path | None = None

    @property
    def can_create_rtdose(self) -> bool:
        return self.state == RECOVERY_READY and bool(self.stage_sequence)


@dataclass(frozen=True)
class RecoveryHistory:
    root: Path
    manifest_path: Path
    preserved_files: tuple[Path, ...]


def _load_object(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _succeeded(summary: Mapping[str, Any] | None) -> bool:
    if not summary:
        return False
    return any(
        summary.get(field) in {"completed", "success", "prepared"}
        for field in ("stage_status", "status")
    )


def _path_key(path: Path) -> str:
    return os.path.normcase(str(path.resolve()))


def _workspace_path(workspace_root: Path, value: str | Path) -> Path:
    raw = Path(value)
    candidate = raw if raw.is_absolute() else workspace_root / raw
    resolved = candidate.resolve()
    try:
        resolved.relative_to(workspace_root.resolve())
    except ValueError as exc:
        raise WorkspaceRecoveryError(
            f"Workspace artifact escapes the selected workspace: {value}"
        ) from exc
    return resolved


def _portable_parts(value: str) -> tuple[str, tuple[str, ...]]:
    if re.match(r"^[A-Za-z]:[\\/]", value) or "\\" in value:
        path = PureWindowsPath(value)
        semantics = "windows"
    else:
        path = PurePosixPath(value)
        semantics = "posix"
    return semantics, tuple(path.parts)


def rebind_workspace_path(
    value: str | Path,
    *,
    recorded_workspace_root: str | Path | None,
    current_workspace_root: Path,
) -> Path:
    """Map one recorded in-workspace path to the explicitly selected root."""

    text = str(value).strip()
    if not text:
        raise WorkspaceRecoveryError("Recorded workspace artifact path is empty")
    current_root = current_workspace_root.resolve()
    path = Path(text)
    value_semantics, value_parts = _portable_parts(text)
    portable_path = (
        PureWindowsPath(text)
        if value_semantics == "windows"
        else PurePosixPath(text)
    )
    if not portable_path.is_absolute():
        return _workspace_path(current_root, path)

    old_root_text = str(recorded_workspace_root or "").strip()
    if not old_root_text:
        try:
            path.resolve().relative_to(current_root)
        except ValueError as exc:
            raise WorkspaceRecoveryError(
                "Absolute artifact path has no recorded workspace root"
            ) from exc
        return path.resolve()

    root_semantics, root_parts = _portable_parts(old_root_text)
    if value_semantics != root_semantics:
        raise WorkspaceRecoveryError("Recorded artifact is outside its workspace root")
    if len(value_parts) < len(root_parts):
        raise WorkspaceRecoveryError("Recorded artifact is outside its workspace root")
    value_prefix = value_parts[: len(root_parts)]
    if value_semantics == "windows":
        value_prefix = tuple(part.casefold() for part in value_prefix)
        root_parts = tuple(part.casefold() for part in root_parts)
    if value_prefix != root_parts:
        raise WorkspaceRecoveryError("Recorded artifact is outside its workspace root")
    relative = value_parts[len(root_parts) :]
    if not relative or any(part in {"", ".", ".."} for part in relative):
        raise WorkspaceRecoveryError("Recorded artifact path is not a safe workspace file")
    return _workspace_path(current_root, Path(*relative))


def _manifest_and_outputs(workspace_root: Path) -> tuple[dict[str, Any], list[Path]]:
    manifest_path = workspace_root / "segments" / "segment_manifest.json"
    manifest = _load_object(manifest_path)
    if manifest is None:
        raise WorkspaceRecoveryError(
            "This folder is not a readable prepared 3D-CRT workspace."
        )
    try:
        validate_public_strict_3dcrt_gate(manifest)
    except Exception as exc:
        raise WorkspaceRecoveryError(
            "The prepared 3D-CRT manifest no longer passes the public fixed-field gate."
        ) from exc
    try:
        require_reusable_gantry_geometry_contract(manifest)
    except GantryGeometryContractError as exc:
        raise WorkspaceRecoveryError(str(exc)) from exc
    outputs: list[Path] = []
    for segment in active_segments(manifest):
        value = str(segment.get("expected_output_path") or "").strip()
        if not value:
            raise WorkspaceRecoveryError(
                "An active PHITS segment is missing its expected output path."
            )
        output = _workspace_path(workspace_root, value)
        if not output.is_file():
            raise WorkspaceRecoveryError(
                "A required PHITS segment output is missing; PHITS results cannot be reused."
            )
        outputs.append(output)
    if not outputs:
        raise WorkspaceRecoveryError("The workspace has no active PHITS segment outputs.")
    return manifest, outputs


def _digest_evidence_sources(workspace_root: Path) -> list[dict[str, Any]]:
    generation = _load_object(workspace_root / SUMMARY_PATHS["sumtally_generate"])
    execution = _load_object(workspace_root / SUMMARY_PATHS["sumtally_run"])
    preparation = _load_object(workspace_root / SUMMARY_PATHS["rtdose_prepare"])
    candidates = [generation, execution]
    if preparation is not None:
        binding = preparation.get("sumtally_manifest_binding")
        if isinstance(binding, dict):
            candidates.append(
                {
                    **binding,
                    "workspace_root": preparation.get("workspace_root"),
                    "stage_status": "success",
                }
            )
    history_root = workspace_root / "recovery_history"
    if history_root.is_dir():
        for history in sorted(history_root.iterdir(), reverse=True):
            try:
                history.resolve().relative_to(workspace_root.resolve())
            except (OSError, ValueError):
                continue
            if not history.is_dir():
                continue
            for key in ("sumtally_generate", "sumtally_run", "rtdose_prepare"):
                historical = _load_object(history / SUMMARY_PATHS[key])
                if historical is None:
                    continue
                if key == "rtdose_prepare":
                    binding = historical.get("sumtally_manifest_binding")
                    if isinstance(binding, dict):
                        candidates.append(
                            {
                                **binding,
                                "workspace_root": historical.get("workspace_root"),
                                "stage_status": "success",
                            }
                        )
                else:
                    candidates.append(historical)
    return [item for item in candidates if isinstance(item, dict) and _succeeded(item)]


def _validate_phits_digest_evidence(
    workspace_root: Path,
    *,
    manifest: dict[str, Any],
    outputs: list[Path],
) -> dict[str, Any]:
    current_manifest_sha256 = manifest_sha256(manifest)
    expected = {_path_key(path): path for path in outputs}
    for summary in _digest_evidence_sources(workspace_root):
        if summary.get("manifest_sha256") != current_manifest_sha256:
            continue
        recorded = summary.get("segment_output_evidence")
        if not isinstance(recorded, list):
            continue
        current: dict[str, str] = {}
        try:
            for item in recorded:
                if not isinstance(item, dict):
                    raise WorkspaceRecoveryError("Invalid PHITS digest evidence")
                path = rebind_workspace_path(
                    str(item.get("path") or ""),
                    recorded_workspace_root=summary.get("workspace_root"),
                    current_workspace_root=workspace_root,
                )
                digest = str(item.get("sha256") or "")
                if not digest or not path.is_file():
                    raise WorkspaceRecoveryError("Incomplete PHITS digest evidence")
                current[_path_key(path)] = digest
        except WorkspaceRecoveryError:
            continue
        if set(current) != set(expected):
            continue
        if all(file_sha256(expected[key]) == digest for key, digest in current.items()):
            return summary
    raise WorkspaceRecoveryError(
        "Matching SHA-256 evidence for every PHITS segment output is unavailable; "
        "PHITS results cannot be reused safely."
    )


def _validate_phits_geometry_diagnostic_evidence(
    workspace_root: Path,
    manifest: Mapping[str, Any],
    segment_summary: Mapping[str, Any],
    *,
    allow_external_manifest_outputs: bool = False,
) -> None:
    raw_segments = segment_summary.get("segments")
    if not isinstance(raw_segments, list):
        raise WorkspaceRecoveryError(
            "PHITS geometry diagnostic evidence is missing; PHITS results cannot "
            "be reused safely."
        )
    manifest_object = dict(manifest)
    if segment_summary.get("manifest_sha256") != manifest_sha256(manifest_object):
        raise WorkspaceRecoveryError(
            "PHITS geometry diagnostic evidence does not match the current "
            "manifest; PHITS results cannot be reused safely."
        )
    expected_segments = {
        str(segment.get("segment_id") or segment.get("segment_index") or "unknown"): segment
        for segment in active_segments(manifest)
    }
    expected_ids = set(expected_segments)
    observed: dict[str, Mapping[str, Any]] = {}
    for item in raw_segments:
        if not isinstance(item, Mapping):
            continue
        segment_id = str(item.get("segment_id") or "")
        if segment_id not in expected_ids:
            continue
        if segment_id in observed:
            raise WorkspaceRecoveryError(
                "PHITS geometry diagnostic evidence is duplicated; PHITS results "
                "cannot be reused safely."
            )
        if item.get("status") != "success":
            raise WorkspaceRecoveryError(
                "An active PHITS segment is not successful; PHITS results cannot "
                "be reused safely."
            )
        expected_output_value = str(
            expected_segments[segment_id].get("expected_output_path") or ""
        )
        if allow_external_manifest_outputs:
            raw_expected_output = Path(expected_output_value)
            expected_output = (
                raw_expected_output
                if raw_expected_output.is_absolute()
                else workspace_root / raw_expected_output
            ).resolve()
        else:
            expected_output = _workspace_path(
                workspace_root,
                expected_output_value,
            )
        try:
            expected_output.relative_to(workspace_root.resolve())
            output_is_external = False
        except ValueError:
            output_is_external = True
        try:
            if allow_external_manifest_outputs and output_is_external:
                raw_recorded_output = Path(
                    str(item.get("expected_output_path") or "")
                )
                raw_recorded_phits_out = Path(str(item.get("phits_out_path") or ""))
                if (
                    not raw_recorded_output.is_absolute()
                    or not raw_recorded_phits_out.is_absolute()
                ):
                    raise WorkspaceRecoveryError(
                        "External PHITS artifact evidence must use absolute paths"
                    )
                recorded_output = raw_recorded_output.resolve()
                recorded_phits_out = raw_recorded_phits_out.resolve()
            else:
                recorded_output = rebind_workspace_path(
                    str(item.get("expected_output_path") or ""),
                    recorded_workspace_root=segment_summary.get("workspace_root"),
                    current_workspace_root=workspace_root,
                )
                recorded_phits_out = rebind_workspace_path(
                    str(item.get("phits_out_path") or ""),
                    recorded_workspace_root=segment_summary.get("workspace_root"),
                    current_workspace_root=workspace_root,
                )
        except WorkspaceRecoveryError as exc:
            raise WorkspaceRecoveryError(
                "PHITS geometry diagnostic evidence has an invalid artifact "
                "binding; PHITS results cannot be reused safely."
            ) from exc
        if (
            recorded_output != expected_output
            or not expected_output.is_file()
            or item.get("expected_output_sha256") != file_sha256(expected_output)
            or not recorded_phits_out.is_file()
            or item.get("phits_out_sha256") != file_sha256(recorded_phits_out)
        ):
            raise WorkspaceRecoveryError(
                "PHITS geometry diagnostic evidence or recorded SHA-256 does "
                "not match its segment artifacts; PHITS results cannot be reused "
                "safely."
            )
        observed[segment_id] = item
    if set(observed) != expected_ids:
        raise WorkspaceRecoveryError(
            "PHITS geometry diagnostic evidence is incomplete; PHITS results "
            "cannot be reused safely."
        )
    try:
        for item in observed.values():
            require_clean_phits_geometry_diagnostics(
                item.get("geometry_diagnostics")
            )
    except PhitsGeometryDiagnosticsError as exc:
        raise WorkspaceRecoveryError(
            "PHITS geometry diagnostic evidence is not clean; PHITS results "
            "cannot be reused safely."
        ) from exc


def validate_segment_progress_for_workspace(
    workspace_root: Path,
    segment_summary: Mapping[str, Any] | None,
) -> None:
    """Validate a version-3 progress record against one selected workspace."""

    if not isinstance(segment_summary, Mapping):
        raise WorkspaceRecoveryError("PHITS segment progress is missing or invalid")
    try:
        schema = validate_segment_execution_summary(
            segment_summary,
            require_success=False,
        )
    except ValueError as exc:
        raise WorkspaceRecoveryError(
            f"PHITS segment progress is not acceptable: {exc}"
        ) from exc
    if schema not in {SEGMENT_EXECUTION_SCHEMA_V3, SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}:
        raise WorkspaceRecoveryError("PHITS segment progress is not version 3")

    root = workspace_root.expanduser().resolve()
    try:
        recorded_root = Path(str(segment_summary.get("workspace_root") or "")).resolve()
    except (OSError, ValueError) as exc:
        raise WorkspaceRecoveryError(
            "PHITS segment progress has an invalid workspace binding"
        ) from exc
    if recorded_root != root:
        raise WorkspaceRecoveryError(
            "PHITS segment progress belongs to a different workspace"
        )

    manifest = _load_object(root / "segments" / "segment_manifest.json")
    if manifest is None or segment_summary.get("manifest_sha256") != manifest_sha256(
        manifest
    ):
        raise WorkspaceRecoveryError(
            "PHITS segment progress does not match the selected workspace manifest"
        )
    manifest_segments = manifest.get("segments")
    summary_segments = segment_summary.get("segments")
    if not isinstance(manifest_segments, list) or not isinstance(summary_segments, list):
        raise WorkspaceRecoveryError("PHITS segment progress has invalid segment bindings")
    if len(manifest_segments) != len(summary_segments):
        raise WorkspaceRecoveryError(
            "PHITS segment progress does not match the selected workspace segments"
        )

    for manifest_segment, progress_segment in zip(
        manifest_segments,
        summary_segments,
        strict=True,
    ):
        if not isinstance(manifest_segment, Mapping) or not isinstance(
            progress_segment, Mapping
        ):
            raise WorkspaceRecoveryError(
                "PHITS segment progress has invalid segment bindings"
            )
        expected_id = str(
            manifest_segment.get("segment_id")
            or manifest_segment.get("segment_index")
            or "unknown"
        )
        if progress_segment.get("segment_id") != expected_id:
            raise WorkspaceRecoveryError(
                "PHITS segment progress does not match the selected workspace segments"
            )
        bound_manifest_paths: dict[str, Path] = {}
        for field in ("phits_input_path", "expected_output_path"):
            expected_path = _workspace_path(
                root,
                str(manifest_segment.get(field) or ""),
            )
            recorded_path = rebind_workspace_path(
                str(progress_segment.get(field) or ""),
                recorded_workspace_root=segment_summary.get("workspace_root"),
                current_workspace_root=root,
            )
            if recorded_path != expected_path:
                raise WorkspaceRecoveryError(
                    "PHITS segment progress has mismatched artifact paths"
                )
            bound_manifest_paths[field] = expected_path
        bound_result_paths: dict[str, Path] = {}
        for field in ("stdout_log_path", "stderr_log_path", "phits_out_path"):
            value = progress_segment.get(field)
            if value is not None:
                bound_result_paths[field] = rebind_workspace_path(
                    str(value),
                    recorded_workspace_root=segment_summary.get("workspace_root"),
                    current_workspace_root=root,
                )
        if progress_segment.get("status") == "success":
            expected_output = bound_manifest_paths["expected_output_path"]
            phits_out = bound_result_paths.get("phits_out_path")
            if (
                not expected_output.is_file()
                or progress_segment.get("expected_output_sha256")
                != file_sha256(expected_output)
                or phits_out is None
                or not phits_out.is_file()
                or progress_segment.get("phits_out_sha256") != file_sha256(phits_out)
            ):
                raise WorkspaceRecoveryError(
                    "PHITS segment progress does not match its completed artifacts"
                )
            try:
                require_clean_phits_geometry_diagnostics(
                    progress_segment.get("geometry_diagnostics")
                )
            except PhitsGeometryDiagnosticsError as exc:
                raise WorkspaceRecoveryError(
                    "PHITS segment progress lacks clean geometry evidence"
                ) from exc
    if schema in {SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}:
        from dicomxphits.segment_retry import validate_parent, validate_results
        validate_results(root, segment_summary)
        validate_parent(root, segment_summary)
        if schema == SEGMENT_EXECUTION_SCHEMA_V5 and segment_summary.get("stage_status") == "stopped":
            from dicomxphits.segment_retry import validate_binding
            validate_binding(root, manifest, segment_summary["execution_binding"], local_only=True)


def validate_segment_execution_for_downstream(
    workspace_root: Path,
    manifest: Mapping[str, Any],
    segment_summary: Mapping[str, Any] | None,
    *,
    allow_external_manifest_outputs: bool = False,
) -> dict[str, str] | None:
    from dicomxphits.research_geometry_recovery import RECEIPT_PATH, marker, validate
    if os.path.lexists(workspace_root / RECEIPT_PATH):
        try:
            from dicomxphits.workspace_execution import WorkspaceExecutionLease
            with WorkspaceExecutionLease(workspace_root, create=False):
                receipt = validate(workspace_root, segment_summary, manifest)
                return marker(workspace_root, receipt)
        except (OSError, ValueError, TypeError, KeyError, StopIteration) as exc:
            raise WorkspaceRecoveryError(f"Research acceptance is invalid: {exc}") from exc
    from dicomxphits.segment_preflight import require_current_result
    try:
        require_current_result(workspace_root, segment_summary or {})
    except (OSError, TypeError, ValueError) as exc:
        raise WorkspaceRecoveryError(str(exc)) from exc
    if not isinstance(segment_summary, Mapping):
        raise WorkspaceRecoveryError(
            "PHITS execution evidence is missing or invalid; downstream stages remain disabled."
        )
    try:
        schema = validate_segment_execution_summary(segment_summary, require_success=True)
    except ValueError as exc:
        raise WorkspaceRecoveryError(f"PHITS execution evidence is not acceptable: {exc}") from exc
    validated_summary = segment_summary
    recorded_root = str(segment_summary.get("workspace_root") or "").strip()
    if schema == SEGMENT_EXECUTION_SCHEMA_V2 and recorded_root:
        root_semantics, _ = _portable_parts(recorded_root)
        portable_root = (
            PureWindowsPath(recorded_root)
            if root_semantics == "windows"
            else PurePosixPath(recorded_root)
        )
        if not portable_root.is_absolute():
            normalized = deepcopy(dict(segment_summary))
            normalized["workspace_root"] = str(workspace_root.resolve())
            validated_summary = normalized
    _validate_phits_geometry_diagnostic_evidence(
        workspace_root,
        manifest,
        validated_summary,
        allow_external_manifest_outputs=allow_external_manifest_outputs,
    )
    if schema in {SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}:
        from dicomxphits.segment_retry import validate_binding, validate_parent, validate_results
        validate_binding(workspace_root, manifest, segment_summary["execution_binding"], local_only=True)
        validate_results(workspace_root, segment_summary)
        validate_parent(workspace_root, segment_summary)


def validate_research_exception_marker(workspace_root: Path, recorded: Any) -> None:
    """Check audit propagation through the same downstream authority gate."""
    from dicomxphits.research_geometry_recovery import RECEIPT_PATH
    if recorded is None and not os.path.lexists(workspace_root / RECEIPT_PATH):
        return
    with WorkspaceOutputGuard(workspace_root, read_only=True) as guard:
        summary = _load_object(guard.prepare(workspace_root / SUMMARY_PATHS["segments"]))
        manifest = _load_object(guard.prepare(workspace_root / "segments/segment_manifest.json"))
        current = validate_segment_execution_for_downstream(workspace_root, manifest or {}, summary)
    if current is None or recorded != current:
        raise WorkspaceRecoveryError("Research exception audit marker is missing or changed")


def _current_sumtally_binding(workspace_root: Path) -> dict[str, Any] | None:
    generation = _load_object(workspace_root / SUMMARY_PATHS["sumtally_generate"])
    execution = _load_object(workspace_root / SUMMARY_PATHS["sumtally_run"])
    if not _succeeded(generation) or not _succeeded(execution):
        return None
    assert generation is not None and execution is not None
    try:
        from dicomxphits.prepare_rtdose import validate_sumtally_manifest_binding

        generation, execution = normalize_relocated_sumtally_summaries(
            workspace_root,
            generation=generation,
            execution=execution,
        )
        return validate_sumtally_manifest_binding(
            workspace_root=workspace_root,
            generation=generation,
            execution=execution,
        )
    except Exception:
        return None


def _rebind_present_path(
    record: dict[str, Any],
    key: str,
    *,
    recorded_workspace_root: str | Path | None,
    current_workspace_root: Path,
) -> None:
    value = record.get(key)
    if value is None or not str(value).strip():
        return
    record[key] = str(
        rebind_workspace_path(
            str(value),
            recorded_workspace_root=recorded_workspace_root,
            current_workspace_root=current_workspace_root,
        )
    )


def _normalize_path_evidence(
    value: Any,
    *,
    recorded_workspace_root: str | Path | None,
    current_workspace_root: Path,
) -> Any:
    if not isinstance(value, list):
        return value
    normalized = deepcopy(value)
    for item in normalized:
        if isinstance(item, dict):
            _rebind_present_path(
                item,
                "path",
                recorded_workspace_root=recorded_workspace_root,
                current_workspace_root=current_workspace_root,
            )
    return normalized


def _normalize_tally_geometry_binding(
    value: Any,
    *,
    recorded_workspace_root: str | Path | None,
    current_workspace_root: Path,
) -> Any:
    if not isinstance(value, dict):
        return value
    normalized = deepcopy(value)
    normalized["segment_tallies"] = _normalize_path_evidence(
        normalized.get("segment_tallies"),
        recorded_workspace_root=recorded_workspace_root,
        current_workspace_root=current_workspace_root,
    )
    return normalized


def _normalize_sumtally_binding(
    value: Any,
    *,
    recorded_workspace_root: str | Path | None,
    current_workspace_root: Path,
) -> Any:
    if not isinstance(value, dict):
        return value
    normalized = deepcopy(value)
    for key in ("manifest_path", "sumtally_input_path", "sumtally_output_path"):
        _rebind_present_path(
            normalized,
            key,
            recorded_workspace_root=recorded_workspace_root,
            current_workspace_root=current_workspace_root,
        )
    for key in ("segment_output_evidence", "wrapper_include_evidence"):
        if key in normalized:
            normalized[key] = _normalize_path_evidence(
                normalized[key],
                recorded_workspace_root=recorded_workspace_root,
                current_workspace_root=current_workspace_root,
            )
    if "tally_geometry_binding" in normalized:
        normalized["tally_geometry_binding"] = _normalize_tally_geometry_binding(
            normalized["tally_geometry_binding"],
            recorded_workspace_root=recorded_workspace_root,
            current_workspace_root=current_workspace_root,
        )
    output_geometry = normalized.get("sumtally_output_geometry")
    if isinstance(output_geometry, dict):
        _rebind_present_path(
            output_geometry,
            "path",
            recorded_workspace_root=recorded_workspace_root,
            current_workspace_root=current_workspace_root,
        )
    return normalized


def normalize_relocated_sumtally_summaries(
    workspace_root: Path,
    *,
    generation: Mapping[str, Any],
    execution: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Rebind hash-bound Sumtally paths after an explicitly selected relocation."""

    current_root = workspace_root.resolve()
    normalized_summaries: list[dict[str, Any]] = []
    for source in (generation, execution):
        normalized = deepcopy(dict(source))
        recorded_root = source.get("workspace_root")
        for key in ("manifest_path", "expected_sumtally_output"):
            _rebind_present_path(
                normalized,
                key,
                recorded_workspace_root=recorded_root,
                current_workspace_root=current_root,
            )
        outputs = normalized.get("outputs")
        if isinstance(outputs, dict):
            for key in tuple(outputs):
                _rebind_present_path(
                    outputs,
                    key,
                    recorded_workspace_root=recorded_root,
                    current_workspace_root=current_root,
                )
        for key in ("segment_output_evidence", "wrapper_include_evidence"):
            if key in normalized:
                normalized[key] = _normalize_path_evidence(
                    normalized[key],
                    recorded_workspace_root=recorded_root,
                    current_workspace_root=current_root,
                )
        if "tally_geometry_binding" in normalized:
            normalized["tally_geometry_binding"] = _normalize_tally_geometry_binding(
                normalized["tally_geometry_binding"],
                recorded_workspace_root=recorded_root,
                current_workspace_root=current_root,
            )
        output_geometry = normalized.get("sumtally_output_geometry_evidence")
        if isinstance(output_geometry, dict):
            _rebind_present_path(
                output_geometry,
                "path",
                recorded_workspace_root=recorded_root,
                current_workspace_root=current_root,
            )
        combined_relative_error = normalized.get(
            "combined_relative_error_evidence"
        )
        if isinstance(combined_relative_error, dict):
            for key in ("dose_path", "error_path"):
                _rebind_present_path(
                    combined_relative_error,
                    key,
                    recorded_workspace_root=recorded_root,
                    current_workspace_root=current_root,
                )
        normalized["workspace_root"] = str(current_root)
        normalized_summaries.append(normalized)
    return normalized_summaries[0], normalized_summaries[1]


def _normalize_relocated_plan_evidence(
    evidence: Mapping[str, Any],
    *,
    recorded_workspace_root: str | Path | None,
    current_workspace_root: Path,
) -> dict[str, Any]:
    normalized = dict(evidence)

    def rebind_if_workspace_local(value: Any) -> Any:
        if not isinstance(value, str) or not value.strip():
            return value
        try:
            return str(
                rebind_workspace_path(
                    value,
                    recorded_workspace_root=recorded_workspace_root,
                    current_workspace_root=current_workspace_root,
                )
            )
        except WorkspaceRecoveryError:
            return value

    for key in ("rtplan_path", "manifest_path"):
        if key in normalized:
            normalized[key] = rebind_if_workspace_local(normalized[key])
    binding = normalized.get("rtplan_binding")
    if isinstance(binding, dict):
        normalized_binding = dict(binding)
        if "ct2phits_manifest_path" in normalized_binding:
            normalized_binding["ct2phits_manifest_path"] = (
                rebind_if_workspace_local(
                    normalized_binding["ct2phits_manifest_path"]
                )
            )
        normalized["rtplan_binding"] = normalized_binding
    return normalized


def normalize_relocated_rtdose_prepare_summary(
    workspace_root: Path,
    preparation: Mapping[str, Any],
) -> dict[str, Any]:
    """Return validated-input evidence with workspace-local paths rebound in memory."""

    current_root = workspace_root.resolve()
    recorded_root = preparation.get("workspace_root")
    normalized = deepcopy(dict(preparation))
    for key in (
        "template_dicom_workspace_copy_path",
        "ct_reference_workspace_copy_path",
        "phits_dose",
        "phits_out",
        "phits_dose_source_path",
        "phits_out_source_path",
        "dat_dir",
        "phits2dicom_input_path",
    ):
        _rebind_present_path(
            normalized,
            key,
            recorded_workspace_root=recorded_root,
            current_workspace_root=current_root,
        )
    for evidence_key in (
        "phits2dicom_referenced_input_evidence",
        "upstream_source_evidence",
    ):
        evidence = normalized.get(evidence_key)
        if isinstance(evidence, dict):
            for record in evidence.values():
                if isinstance(record, dict):
                    _rebind_present_path(
                        record,
                        "path",
                        recorded_workspace_root=recorded_root,
                        current_workspace_root=current_root,
                    )
    normalized["sumtally_manifest_binding"] = _normalize_sumtally_binding(
        normalized.get("sumtally_manifest_binding"),
        recorded_workspace_root=recorded_root,
        current_workspace_root=current_root,
    )
    plan_evidence = normalized.get("full_plan_evidence")
    if isinstance(plan_evidence, dict):
        normalized["full_plan_evidence"] = _normalize_relocated_plan_evidence(
            plan_evidence,
            recorded_workspace_root=recorded_root,
            current_workspace_root=current_root,
        )
    normalized["workspace_root"] = str(current_root)
    return normalized


def _validated_prepared_plan_evidence(
    workspace_root: Path,
    current_binding: Mapping[str, Any],
) -> dict[str, Any] | None:
    preparation = _load_object(workspace_root / SUMMARY_PATHS["rtdose_prepare"])
    if isinstance(preparation, dict):
        try:
            preparation = normalize_relocated_rtdose_prepare_summary(
                workspace_root,
                preparation,
            )
        except WorkspaceRecoveryError:
            return None
    if (
        not _succeeded(preparation)
        or not isinstance(preparation, dict)
        or not isinstance(preparation.get("rtdose_placement"), dict)
        or preparation.get("sumtally_manifest_binding") != current_binding
        or preparation.get("course_dose_contract_version")
        != COURSE_DOSE_CONTRACT_VERSION
    ):
        return None
    recorded_plan_evidence = preparation.get("full_plan_evidence")
    if not isinstance(recorded_plan_evidence, dict):
        return None
    normalized_plan_evidence = _normalize_relocated_plan_evidence(
        recorded_plan_evidence,
        recorded_workspace_root=preparation.get("workspace_root"),
        current_workspace_root=workspace_root,
    )
    rtplan_value = str(normalized_plan_evidence.get("rtplan_path") or "").strip()
    ct_value = str(
        preparation.get("ct_reference_workspace_copy_path") or ""
    ).strip()
    if not rtplan_value or not ct_value:
        return None
    rtplan_path = Path(rtplan_value)
    if not rtplan_path.is_absolute():
        rtplan_path = workspace_root / rtplan_path
    try:
        ct_reference_path = rebind_workspace_path(
            ct_value,
            recorded_workspace_root=preparation.get("workspace_root"),
            current_workspace_root=workspace_root,
        )
        current_plan_evidence = validate_full_plan_context(
            rtplan_path=rtplan_path,
            workspace_root=workspace_root,
            ct_reference_path=ct_reference_path,
        )
        if current_plan_evidence != normalized_plan_evidence:
            return None
        validate_course_dose_evidence(
            preparation.get("course_dose_evidence"),
            plan_evidence=current_plan_evidence,
        )
    except Exception:
        return None
    return current_plan_evidence


def rtdose_plan_evidence_is_current(
    workspace_root: Path,
    execution: Mapping[str, Any],
) -> bool:
    """Validate prepared and executed course-dose evidence against the current plan."""

    current_binding = _current_sumtally_binding(workspace_root)
    if current_binding is None:
        return False
    plan_evidence = _validated_prepared_plan_evidence(
        workspace_root,
        current_binding,
    )
    if plan_evidence is None:
        return False
    try:
        validate_course_dose_evidence(
            execution.get("course_dose_evidence"),
            plan_evidence=plan_evidence,
        )
    except Exception:
        return False
    return True


def _validated_final_output(
    workspace_root: Path,
    *,
    plan_evidence: dict[str, Any],
) -> Path | None:
    preparation_path = workspace_root / SUMMARY_PATHS["rtdose_prepare"]
    execution = _load_object(workspace_root / SUMMARY_PATHS["rtdose_run"])
    if not _succeeded(execution) or execution is None or not preparation_path.is_file():
        return None
    if not isinstance(execution.get("coordinate_placement_validation"), dict):
        return None
    if execution["coordinate_placement_validation"].get("validated") is not True:
        return None
    semantic_validation = execution.get("final_semantic_validation")
    course_dose = execution.get("course_dose_evidence")
    coordinate_correction = execution.get("coordinate_correction")
    invariants = (
        coordinate_correction.get("invariants")
        if isinstance(coordinate_correction, dict)
        else None
    )
    try:
        validate_course_dose_evidence(
            course_dose,
            plan_evidence=plan_evidence,
        )
    except Exception:
        return None
    if (
        not isinstance(semantic_validation, dict)
        or semantic_validation.get("validated") is not True
        or semantic_validation.get("course_dose_contract_version")
        != COURSE_DOSE_CONTRACT_VERSION
        or execution.get("course_dose_contract_version")
        != COURSE_DOSE_CONTRACT_VERSION
        or not course_dose_evidence_is_current(course_dose)
        or not isinstance(coordinate_correction, dict)
        or coordinate_correction.get("schema_version")
        != COORDINATE_CORRECTION_SCHEMA_VERSION
        or coordinate_correction.get("axis_mapping")
        != COORDINATE_CORRECTION_AXIS_MAPPING
        or not isinstance(invariants, dict)
        or invariants.get("stored_value_multiset_preserved") is not True
        or invariants.get("iec_x_to_dicom_x_reversal_applied") is not True
        or execution.get("coordinate_corrected_rtdose_output_exists") is not True
    ):
        return None
    if execution.get("rtdose_prepare_summary_sha256") != file_sha256(preparation_path):
        return None
    try:
        output = rebind_workspace_path(
            str(execution.get("coordinate_corrected_rtdose_output") or ""),
            recorded_workspace_root=execution.get("workspace_root"),
            current_workspace_root=workspace_root,
        )
    except WorkspaceRecoveryError:
        return None
    relative_value = str(
        execution.get("coordinate_corrected_rtdose_output_relative") or ""
    )
    recorded_sha256 = str(
        execution.get("coordinate_corrected_rtdose_output_sha256") or ""
    )
    try:
        relative_output = _workspace_path(workspace_root, relative_value)
    except WorkspaceRecoveryError:
        return None
    if relative_output != output or not recorded_sha256:
        return None
    if not output.is_file() or output.suffix.lower() != ".dcm":
        return None
    return output if file_sha256(output) == recorded_sha256 else None


def inspect_existing_workspace(workspace_root: Path) -> WorkspaceRecoveryInspection:
    root = workspace_root.expanduser().resolve()
    if not root.is_dir():
        return WorkspaceRecoveryInspection(
            root,
            RECOVERY_INVALID,
            "None",
            None,
            (),
            "The selected existing 3D-CRT workspace folder does not exist.",
            False,
        )
    try:
        manifest, outputs = _manifest_and_outputs(root)
        segment_summary = _load_object(root / SUMMARY_PATHS["segments"])
        research_exception = validate_segment_execution_for_downstream(
            root,
            manifest,
            segment_summary,
        )
        # Retry-capable records already bind and hash every completed artifact
        # above, including retained results and their parent attempt. Requiring
        # a Sumtally summary here makes the first downstream run impossible.
        # Older records still require their historical downstream digest proof.
        if segment_summary.get("schema_version") not in {
            SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5,
        }:
            _validate_phits_digest_evidence(root, manifest=manifest, outputs=outputs)
    except (ValueError, OSError) as exc:
        return WorkspaceRecoveryInspection(
            root,
            RECOVERY_INVALID,
            "Workspace prepared",
            None,
            (),
            str(exc),
            False,
        )

    calibration_status = workspace_dose_calibration_status(root, manifest)
    uncalibrated = calibration_status.get("absolute_dose_calibrated") is not True
    current_sumtally = _current_sumtally_binding(root)
    prepared_plan_evidence = None
    if current_sumtally is not None and not uncalibrated:
        prepared_plan_evidence = _validated_prepared_plan_evidence(
            root,
            current_sumtally,
        )
    if prepared_plan_evidence is not None:
        final_output = _validated_final_output(
            root,
            plan_evidence=prepared_plan_evidence,
        )
        if final_output is not None:
            return WorkspaceRecoveryInspection(
                root,
                RECOVERY_COMPLETE,
                "DICOM RT Dose completed",
                None,
                (),
                "The current coordinate-corrected DICOM RT Dose is available.",
                True,
                final_output,
            )
        return WorkspaceRecoveryInspection(
            root,
            RECOVERY_READY,
            "RTDOSE prepared",
            "run_rtdose",
            RTDOSE_RUN_SEQUENCE,
            "PHITS and Sumtally results are verified. RTDOSE conversion can continue.",
            True,
        )
    if current_sumtally is not None:
        if uncalibrated:
            return WorkspaceRecoveryInspection(
                root,
                RECOVERY_READY,
                "Sumtally completed (RELATIVE / uncalibrated)",
                None,
                (),
                f"PHITS and Sumtally RELATIVE results are verified. {calibration_status['reason']}",
                True,
            )
        return WorkspaceRecoveryInspection(
            root,
            RECOVERY_READY,
            "Sumtally completed",
            "prepare_rtdose",
            RTDOSE_SEQUENCE,
            "PHITS and Sumtally results are verified. RTDOSE inputs will be rebuilt.",
            True,
        )
    return WorkspaceRecoveryInspection(
        root,
        RECOVERY_READY,
        "PHITS failed — research accepted" if research_exception else "PHITS completed",
        "generate_sumtally",
        ("generate_sumtally", "run_sumtally") if uncalibrated else FULL_DOWNSTREAM_SEQUENCE,
        ("PHITS results are verified. Sumtally RELATIVE aggregation can run without external .dmp files; "
         "DoseUnits = GY RTDOSE remains blocked until calibrated."
         if uncalibrated else
         ("Research-only tallies accepted by receipt; PHITS remains failed. Continue downstream without rerunning PHITS."
          if research_exception else
          "PHITS results are verified. Incomplete Sumtally and RTDOSE evidence can be rebuilt without rerunning PHITS.")),
        True,
    )


def standard_ct2phits_handoff(
    workspace_root: Path,
    *,
    rtphits_root: Path,
) -> dict[str, str] | None:
    name = workspace_root.name
    if not name.casefold().endswith("-3dcrt"):
        return None
    candidate_name = name[: -len("-3dcrt")] + "-ct2phits"
    validated_root = rtphits_root.expanduser().resolve()
    candidate = (validated_root / "work" / candidate_name).resolve()
    try:
        candidate.relative_to(validated_root)
    except ValueError:
        return None
    summary = _load_object(candidate / "ct2phits_execution_summary.json")
    if not summary or summary.get("status") != "completed":
        return None
    handoff = {
        "rtplan_path": candidate / "RTPLAN.dcm",
        "ct_reference_dicom": candidate / "CT" / "CT000001.dcm",
        "ct_datfiles_root": candidate / "DATfiles",
    }
    if not handoff["rtplan_path"].is_file():
        return None
    if not handoff["ct_reference_dicom"].is_file():
        return None
    if not handoff["ct_datfiles_root"].is_dir():
        return None
    return {key: str(path.resolve()) for key, path in handoff.items()}


def _recovery_conflicts(
    workspace_root: Path,
    stage_sequence: tuple[str, ...],
) -> list[Path]:
    conflicts: list[Path] = []
    if stage_sequence == FULL_DOWNSTREAM_SEQUENCE:
        conflicts.extend((workspace_root / "sumtally", workspace_root / "rtdose"))
        conflicts.extend(workspace_root / path for key, path in SUMMARY_PATHS.items() if key != "segments")
    elif stage_sequence == RTDOSE_SEQUENCE:
        conflicts.append(workspace_root / "rtdose")
        conflicts.extend(
            workspace_root / SUMMARY_PATHS[key]
            for key in ("rtdose_prepare", "rtdose_run")
        )
        sumtally = workspace_root / "sumtally"
        if sumtally.is_dir():
            conflicts.extend(
                path
                for path in sumtally.iterdir()
                if path.is_file() and (path.suffix.lower() == ".dcm" or ".fixed." in path.name)
            )
    elif stage_sequence == RTDOSE_RUN_SEQUENCE:
        conflicts.append(workspace_root / SUMMARY_PATHS["rtdose_run"])
        conflicts.extend(
            (
                workspace_root / "rtdose" / "phits2dicom_stdout.txt",
                workspace_root / "rtdose" / "phits2dicom_stderr.txt",
            )
        )
        for folder in (
            workspace_root / "sumtally",
            workspace_root / "rtdose" / "DATfiles",
        ):
            if not folder.is_dir():
                continue
            conflicts.extend(
                path
                for path in folder.iterdir()
                if path.is_file()
                and (
                    path.suffix.lower() == ".dcm"
                    or ".fixed." in path.name
                )
            )
    existing = [path for path in conflicts if os.path.lexists(path)]
    existing.sort(key=lambda path: len(path.parts))
    selected: list[Path] = []
    for path in existing:
        if any(parent == path or parent in path.parents for parent in selected):
            continue
        selected.append(path)
    return selected


def _copy_history_item(
    source: Path,
    *,
    workspace_root: Path,
    history_root: Path,
    guard: WorkspaceOutputGuard,
    records: list[dict[str, Any]],
) -> None:
    guard.prepare(source)
    relative = source.resolve().relative_to(workspace_root.resolve())
    if source.is_file():
        destination = history_root / relative
        guard.copy_file(source, destination, overwrite=False)
        source_size = source.stat().st_size
        source_sha256 = file_sha256(source)
        if destination.stat().st_size != source_size or file_sha256(destination) != source_sha256:
            raise WorkspaceRecoveryError(
                f"Recovery history copy did not match its source: {relative}"
            )
        records.append(
            {
                "original_relative_path": relative.as_posix(),
                "preserved_relative_path": destination.relative_to(workspace_root).as_posix(),
                "size": source_size,
                "sha256": source_sha256,
            }
        )
        return
    if not source.is_dir():
        raise WorkspaceRecoveryError(f"Recovery conflict is not a regular file or directory: {source}")
    for directory, directory_names, file_names in os.walk(source, followlinks=False):
        directory_path = Path(directory)
        for name in (*directory_names, *file_names):
            guard.prepare(directory_path / name)
        for name in file_names:
            _copy_history_item(
                directory_path / name,
                workspace_root=workspace_root,
                history_root=history_root,
                guard=guard,
                records=records,
            )


def preserve_downstream_for_recovery(
    workspace_root: Path,
    *,
    stage_sequence: tuple[str, ...],
) -> RecoveryHistory | None:
    root = workspace_root.expanduser().resolve()
    conflicts = _recovery_conflicts(root, stage_sequence)
    if not conflicts:
        return None
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with WorkspaceOutputGuard(root) as guard:
        history_root = guard.make_staging_directory(
            root / "recovery_history",
            prefix=f"{timestamp}-",
        )
        records: list[dict[str, Any]] = []
        deletion_started = False
        try:
            for source in conflicts:
                _copy_history_item(
                    source,
                    workspace_root=root,
                    history_root=history_root,
                    guard=guard,
                    records=records,
                )
            manifest_path = history_root / "recovery_manifest.json"
            guard.write_json(
                manifest_path,
                {
                    "schema_version": "dicomxphits_workspace_recovery_history_v1",
                    "status": "preserved",
                    "workspace_root": ".",
                    "first_recovery_stage": stage_sequence[0] if stage_sequence else None,
                    "phits_segment_outputs_moved": False,
                    "files": records,
                },
                overwrite=False,
            )
            deletion_started = True
            for record in records:
                original = root / Path(record["original_relative_path"])
                guard.unlink(original)
            for source in conflicts:
                if source.is_dir():
                    guard.rmtree(source)
                elif os.path.lexists(source):
                    guard.unlink(source)
        except Exception:
            if not deletion_started:
                guard.rmtree(history_root, missing_ok=True)
            raise
    return RecoveryHistory(
        history_root,
        manifest_path,
        tuple(history_root / Path(record["original_relative_path"]) for record in records),
    )
