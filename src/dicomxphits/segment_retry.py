"""Evidence and planning for explicitly requested incomplete-segment execution."""
from __future__ import annotations

import hashlib
import json
import os
import re
from copy import deepcopy
from pathlib import Path, PurePosixPath

from dicomxphits.safe_output import WorkspaceOutputGuard
from dicomxphits.sumtally_inputs import (
    checked_file_bytes,
    checked_text_lines,
    file_sha256,
    manifest_sha256,
)
from dicomxphits.workspace_execution import LOCK_NAME, WorkspaceExecutionLease

BINDING_SCHEMA = "dicomxphits_segment_execution_binding_v1"
FAILED_STAGING_SCHEMA = "dicomxphits_failed_segment_staging_v1"
RESEARCH_RECEIPT_PATH = Path("analysis/research_geometry_recovery_acceptance.json")
PREPARATION_FILES = (
    "analysis/phits_generation_summary.json",
    "analysis/public_preparation_workspace_summary.json",
)


def digest_object(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode("utf-8")).hexdigest()


def refuse_research_receipt(root):
    """Refuse even malformed receipts before an execution can mutate evidence."""
    root = Path(root).resolve()
    with WorkspaceOutputGuard(root, read_only=True) as guard:
        analysis = guard.prepare(root / "analysis")
        if not os.path.lexists(analysis):
            return  # A fresh workspace has neither an analysis tree nor a receipt.
        receipt = guard.prepare(root / RESEARCH_RECEIPT_PATH)
        if os.path.lexists(receipt):
            raise ValueError(
                "A research geometry-recovery receipt exists. Move the receipt "
                "aside explicitly before PHITS segment execution or retry."
            )


def capture_failed_staging(root, staging, *, segment_id, run_id,
                           input_binding, declared_outputs, expected_output, guard,
                           external_source_binding=None):
    """Bind the known failed invocation's retained tree without discovering one."""
    root, staging = Path(root).resolve(), Path(staging)
    if staging.parent != root / "analysis" or not staging.name.startswith(".phits-segment-run-"):
        raise ValueError("Failed staging is not directly below workspace analysis")
    if not isinstance(run_id, str) or not run_id.strip():
        raise ValueError("Failed staging has no producing execution identity")
    if not isinstance(input_binding, list) or not input_binding:
        raise ValueError("Failed staging lacks pre-execution input evidence")
    guard.prepare(staging / ".evidence-boundary")

    def record(path):
        path = guard.prepare(path)
        if not path.is_file():
            raise ValueError("Retained staging evidence is not an ordinary file")
        before = path.stat()
        digest = file_sha256(path)
        after = path.stat()
        fields = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_ctime_ns")
        if any(getattr(before, key) != getattr(after, key) for key in fields):
            raise ValueError("Retained staging changed while evidence was captured")
        return {"path": path.relative_to(root).as_posix(),
                "size": after.st_size, "sha256": digest}

    inputs = []
    for item in input_binding:
        original = _local_path(root, item["path"])
        staged = staging / original.relative_to(root)
        evidence = record(staged)
        if evidence["sha256"] != item["sha256"]:
            raise ValueError("Retained staged input differs from pre-execution binding")
        inputs.append({"input_path": original.relative_to(root).as_posix(), **evidence})

    files = []
    def traversal_failed(error):
        raise error

    for directory, directories, names in os.walk(staging, followlinks=False, onerror=traversal_failed):
        for name in sorted(directories):
            guard.prepare(Path(directory) / name / ".evidence-boundary")
        files.extend(record(Path(directory) / name) for name in sorted(names))
    files.sort(key=lambda item: item["path"])
    observed = {item["path"]: item for item in files}
    expected = _local_path(root, str(expected_output))
    outputs = []
    required = set(Path(path).relative_to(root).as_posix() for path in declared_outputs)
    required.add(_api().phits_error_output_path(expected).relative_to(root).as_posix())
    required.add("phits.out")
    missing = []
    for relative in sorted(required):
        staged = staging / relative
        evidence = observed.get(staged.relative_to(root).as_posix())
        if evidence is None:
            missing.append(relative)
        else:
            outputs.append({"output_path": relative, **evidence})
    return {"schema_version": FAILED_STAGING_SCHEMA, "run_id": run_id,
            "segment_id": segment_id,
            "staging_directory": staging.relative_to(root).as_posix(),
            "inputs": inputs, "outputs": outputs, "files": files,
            "missing_required_outputs": missing,
            **({"external_source_binding": deepcopy(dict(external_source_binding))}
               if external_source_binding is not None else {})}


def _api():
    from dicomxphits import run_segments as api
    return api


def _local_path(root, value):
    api = _api()
    path = api.resolve_workspace_file(root, value, label="execution evidence")
    if ".." in Path(value).parts:
        raise ValueError("Unsafe execution evidence path")
    return path


def _evidence(root, paths):
    return [{"path": path.resolve().relative_to(root).as_posix(),
             "sha256": file_sha256(path)} for path in sorted(set(paths))]


def _is_link_or_reparse(path):
    return (path.is_symlink()
        or bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400))


def _has_link_or_reparse_component(path):
    candidate = Path(os.path.abspath(path))
    try:
        return any(
            _is_link_or_reparse(component)
            for component in (candidate, *candidate.parents)
        )
    except OSError:
        return True


def _selected_executable_evidence(root, paths):
    executable = Path(paths.phits_executable_path or "")
    installation = Path(paths.phits_root_folder or "")
    if (not executable.is_absolute() or not installation.is_absolute()
        or not executable.is_file() or not installation.is_dir()
        or _has_link_or_reparse_component(executable)
        or _has_link_or_reparse_component(installation)
        or installation.resolve() == Path(installation.anchor)
        or installation.resolve() == root or root in installation.resolve().parents):
        return None
    return {"root": str(installation.resolve()),
        "executable": str(executable.resolve()),
        "executable_sha256": file_sha256(executable),
        "scope": "selected_executable"}


def _validated_external_vsm_binding(root, manifest, *, include_runtime: bool):
    from dicomxphits.gantry_geometry import (
        GANTRY_GEOMETRY_CONTRACT_FIELD,
        LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT,
    )
    from dicomxphits.local_vsm_source import (
        LOCAL_VSM_SOURCE_METADATA_FIELD,
        VSM_HANDOFF_SCHEMA_VERSION,
        VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH,
        load_strict_json_object,
        validate_local_vsm_handoff,
        validate_vsm_manifest_dict,
    )

    local_meta = manifest.get(LOCAL_VSM_SOURCE_METADATA_FIELD)
    is_local_vsm = (
        manifest.get(GANTRY_GEOMETRY_CONTRACT_FIELD) == LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT
        or local_meta is not None
    )
    if not is_local_vsm:
        return None
    if (
        manifest.get(GANTRY_GEOMETRY_CONTRACT_FIELD) != LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT
        or not isinstance(local_meta, dict)
        or local_meta.get("schema_version") != VSM_HANDOFF_SCHEMA_VERSION
    ):
        raise ValueError("Invalid local VSM workspace metadata in segment manifest")
    snapshot_path = _local_path(root, VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH.as_posix())
    if not snapshot_path.is_file():
        raise ValueError("Local VSM manifest snapshot is missing from workspace analysis")
    expected_manifest_sha = str(local_meta.get("manifest_sha256") or "")
    snapshot_manifest = validate_vsm_manifest_dict(
        load_strict_json_object(snapshot_path.read_bytes(), label="VSM manifest snapshot"),
        expected_manifest_sha256=expected_manifest_sha,
    )
    if not include_runtime:
        return {
            "schema_version": VSM_HANDOFF_SCHEMA_VERSION,
            "manifest_path": str(local_meta.get("manifest_path") or ""),
            "manifest_sha256": expected_manifest_sha,
            "dump_path": str(local_meta.get("dump_path") or ""),
            "dump_sha256": str(snapshot_manifest["dump"]["sha256"]),
            "dump_size_bytes": int(snapshot_manifest["dump"]["size_bytes"]),
        }
    handoff = validate_local_vsm_handoff(
        Path(str(local_meta.get("source_dir") or "")),
        manifest_name=str(local_meta.get("manifest_filename") or ""),
        expected_manifest_sha256=expected_manifest_sha,
        expected_dump_sha256=str(local_meta.get("dump_sha256") or ""),
        expected_dump_size_bytes=local_meta.get("dump_size_bytes"),
        verify_dump=True,
    )
    return handoff.external_source_binding()


def _input_has_allowed_local_vsm_source(text: str, external_source_binding: dict | None) -> bool:
    if external_source_binding is None:
        return False
    source_match = re.search(
        r"(?ims)^\s*\[\s*s\s*o\s*u\s*r\s*c\s*e\s*\]\s*\n(.*?)(?=^\s*\[|\Z)",
        text,
    )
    if source_match is None:
        return False
    body = source_match.group(1)
    expected_dump = str(external_source_binding["dump_path"]).replace("\\", "/")
    s_type_matches = re.findall(r"(?im)^\s*s-type\s*=\s*(\S+)", body)
    dump_matches = re.findall(r"(?im)^\s*dump\s*=\s*(\S+)", body)
    file_matches = re.findall(r"(?im)^\s*file\s*=\s*([^\s#$]+)", body)
    return (
        s_type_matches == ["17"]
        and dump_matches == ["9"]
        and len(file_matches) == 1
        and file_matches[0].replace("\\", "/") == expected_dump
    )


def capture_binding(root, manifest, paths, *, include_runtime=True):
    """Capture actual staged dependencies; unavailable tool evidence forbids retry.

Only the explicitly selected executable is bound as runtime identity.  No
system lookup, executable-name search, or installation-tree enumeration is
performed. Workspace contents are bound separately.
"""
    api = _api()
    root = root.resolve()
    current_manifest, _ = api.load_manifest(root)
    if manifest_sha256(current_manifest) != manifest_sha256(manifest):
        raise ValueError("Execution manifest changed during execution")
    external_source_binding = _validated_external_vsm_binding(
        root, manifest, include_runtime=include_runtime
    )
    unavailable = []
    segments = []
    input_files = set()
    ids = []
    with WorkspaceOutputGuard(root, read_only=True) as guard:
        for segment in manifest["segments"]:
            identifier = str(segment.get("segment_id") or segment.get("segment_index") or "unknown")
            ids.append(identifier)
            if not api.segment_active_state(segment)[0]:
                continue
            source = _local_path(root, segment.get("phits_input_path", ""))
            guard.prepare(source)
            environment_digest = digest_object(api.phits_environment(source))
            expected = _local_path(root, segment.get("expected_output_path", ""))
            inputs, outputs = api.phits_staging_contract(
                workspace_root=root, phits_input=source, guard=guard)
            input_files.update(inputs)
            writes = api.persistent_segment_outputs(expected_output=expected, declared_outputs=outputs)
            # PHITS may embed a secondary tally's relative error in its primary
            # output (for example the PDD ``r.err`` column).  The established
            # segment-success gate requires a separate error file only for the
            # manifest-selected 3D output.
            required = set(outputs + [api.phits_error_output_path(expected)])
            required.update([expected.parent / "phits_stdout.txt",
                expected.parent / "phits_stderr.txt", expected.parent / api.ROOT_PHITS_OUT])
            for path in inputs:
                with checked_text_lines(path) as lines:
                    text = lines.read()
                canonical_libpath = re.fullmatch(
                    r"\s*file\s*\(1\)\s*=\s*(.*?)\s+# PHITS install folder name\s*",
                    text,
                ) if path == root / "libpath.inp" else None
                if canonical_libpath is not None:
                    configured = Path(paths.phits_root_folder or "")
                    declared = Path(canonical_libpath.group(1))
                    # Only the exact generated installation directive is covered
                    # by the configured runtime tree binding. Read-only downstream
                    # inspection must not resolve a former computer's tool path.
                    if (not include_runtime or (configured.is_absolute()
                        and declared.is_absolute() and configured.resolve() == declared.resolve())):
                        continue
                # Prepared inputs use recursive infl includes and built-in source
                # spectra. External file sources are allowed only for validated
                # vsm_source_handoff_v1 s-type = 17 bindings.
                if re.search(r"(?im)^\s*(?:file\s*\((?!6\s*\))\d+\)|s-type\s*=\s*18\b)", text):
                    unavailable.append("Unsupported external input dependency form")
                elif re.search(r"(?im)^\s*s-type\s*=\s*17\b", text):
                    if not _input_has_allowed_local_vsm_source(text, external_source_binding):
                        unavailable.append("Unsupported external input dependency form")
            segments.append({"segment_id": identifier,
                "inputs": _evidence(root, inputs),
                # Preserve lexical targets here; guarded publication preflight
                # rejects linked outputs without following their destinations.
                "writes": sorted(p.relative_to(root).as_posix() for p in set(writes)),
                "required_outputs": sorted(p.relative_to(root).as_posix() for p in required),
                # Hash environment, never persist its potentially sensitive values.
                "environment_sha256": environment_digest})
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate segment identities")
        prep = []
        for relative in PREPARATION_FILES:
            path = root / relative
            if path.parent.exists():
                guard.prepare(path)
            if path.is_file():
                prep.extend(_evidence(root, [path]))
            else:
                unavailable.append("Preparation evidence is missing")
        all_inputs = {p.resolve().relative_to(root).as_posix() for p in input_files}
        all_inputs.update(PREPARATION_FILES)
        all_inputs.update({"segments/segment_manifest.json", api.SUMMARY_RELATIVE_PATH.as_posix()})
        from dicomxphits.segment_preflight import RELATIVE_PATH as PREFLIGHT_PATH
        all_inputs.add(PREFLIGHT_PATH.as_posix())
        write_owner = {}
        for segment in segments:
            for relative in segment["writes"]:
                if relative in all_inputs or relative in write_owner or relative == LOCK_NAME:
                    raise ValueError("Segment output collision with another segment or bound input")
                if relative.startswith("analysis/segment_attempt_history/"):
                    raise ValueError("Segment output collides with retained history")
                write_owner[relative] = segment["segment_id"]
        if len(segments) > 1 and set(write_owner).intersection({api.ROOT_PHITS_OUT, api.ROOT_BATCH_OUT}):
            raise ValueError("Shared root cleanup collides with segment output")
        if all_inputs.intersection({api.ROOT_BATCH_OUT, api.ROOT_PHITS_OUT, LOCK_NAME}):
            raise ValueError("Segment cleanup collides with a bound input")
    tool = None
    if not include_runtime:
        pass
    elif (tool := _selected_executable_evidence(root, paths)) is None:
        unavailable.append("Configured PHITS installation identity is unavailable")
    return {"schema_version": BINDING_SCHEMA, "workspace_root": str(root),
        "manifest_sha256": manifest_sha256(manifest), "segment_ids": ids,
        "segments": segments, "preparation": prep, "tool": tool,
        "retry_unavailable": sorted(set(unavailable)),
        **({"external_source_binding": external_source_binding}
           if external_source_binding is not None else {})}


def check_binding_shape(binding):
    if not isinstance(binding, dict) or binding.get("schema_version") != BINDING_SCHEMA:
        raise ValueError("Missing execution binding")
    for name in ("segment_ids", "segments", "preparation", "retry_unavailable"):
        if not isinstance(binding.get(name), list):
            raise ValueError("Malformed execution binding")
    if any(not isinstance(value, str) or not value for value in binding["segment_ids"]):
        raise ValueError("Malformed execution binding identities")
    if len(binding["segment_ids"]) != len(set(binding["segment_ids"])):
        raise ValueError("Duplicate execution binding identities")
    if not isinstance(binding.get("workspace_root"), str):
        raise ValueError("Missing binding workspace")
    if not isinstance(binding.get("manifest_sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", binding["manifest_sha256"]):
        raise ValueError("Invalid binding digest")
    def files(value):
        if not isinstance(value, list):
            raise ValueError("Missing file evidence")
        paths = []
        for item in value:
            if (not isinstance(item, dict) or not isinstance(item.get("path"), str)
                or not item["path"] or not isinstance(item.get("sha256"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"])):
                raise ValueError("Malformed file evidence")
            paths.append(item["path"])
        if len(paths) != len(set(paths)):
            raise ValueError("Duplicate file evidence")
    files(binding["preparation"])
    seen = set()
    for item in binding["segments"]:
        if not isinstance(item, dict) or not isinstance(item.get("segment_id"), str):
            raise ValueError("Malformed segment binding")
        if item["segment_id"] in seen:
            raise ValueError("Duplicate segment binding")
        seen.add(item["segment_id"])
        files(item.get("inputs"))
        for key in ("writes", "required_outputs"):
            value = item.get(key)
            if not isinstance(value, list) or any(not isinstance(p, str) or not p for p in value):
                raise ValueError("Malformed segment output set")
            if len(value) != len(set(value)):
                raise ValueError("Duplicate segment output paths")
    if any(not isinstance(reason, str) for reason in binding["retry_unavailable"]):
        raise ValueError("Invalid retry availability")
    tool = binding.get("tool")
    if tool is not None:
        if not isinstance(tool, dict):
            raise ValueError("Malformed execution tool binding")
        common = {"root", "executable", "executable_sha256"}
        keys = set(tool)
        historical = keys == common | {"files"}
        bounded = keys == common | {"scope"}
        if not historical and not bounded:
            raise ValueError("Malformed execution tool binding")
        if (not isinstance(tool.get("root"), str) or not tool["root"]
            or not isinstance(tool.get("executable"), str) or not tool["executable"]
            or re.fullmatch(r"[0-9a-f]{64}", str(tool.get("executable_sha256"))) is None):
            raise ValueError("Malformed execution tool binding")
        if historical:
            files(tool["files"])
        elif tool["scope"] != "selected_executable":
            raise ValueError("Unsupported execution tool binding scope")
    ext = binding.get("external_source_binding")
    if ext is not None:
        if (
            not isinstance(ext, dict)
            or set(ext) != {
                "schema_version",
                "manifest_path",
                "manifest_sha256",
                "dump_path",
                "dump_sha256",
                "dump_size_bytes",
            }
            or ext.get("schema_version") != "vsm_source_handoff_v1"
            or not isinstance(ext.get("manifest_path"), str)
            or not ext["manifest_path"]
            or not isinstance(ext.get("dump_path"), str)
            or not ext["dump_path"]
            or re.fullmatch(r"[0-9a-f]{64}", str(ext.get("manifest_sha256"))) is None
            or re.fullmatch(r"[0-9a-f]{64}", str(ext.get("dump_sha256"))) is None
            or isinstance(ext.get("dump_size_bytes"), bool)
            or not isinstance(ext.get("dump_size_bytes"), int)
            or ext["dump_size_bytes"] <= 0
        ):
            raise ValueError("Malformed external_source_binding in execution binding")


def comparable_binding(binding):
    """Return the bounded semantic view used for old/new evidence comparison."""
    check_binding_shape(binding)
    value = deepcopy(binding)
    tool = value.get("tool")
    if tool is not None:
        # Historical v1 evidence included a full installation membership list.
        # Keep that evidence immutable on disk, but do not enumerate or compare
        # installation siblings when reading it under the bounded contract.
        tool.pop("files", None)
        tool["scope"] = "selected_executable"
    return value


def _required_error_companions(segment):
    required = set(segment["required_outputs"])
    writes = set(segment["writes"])
    companions = set()
    for value in required.intersection(writes):
        path = PurePosixPath(value)
        if not path.stem.endswith("_err"):
            continue
        primary = path.with_name(path.stem.removesuffix("_err") + path.suffix).as_posix()
        if primary in required:
            companions.add(value)
    return companions


def _normalize_historical_secondary_requirements(first, second):
    first_by_id = {item["segment_id"]: item for item in first["segments"]}
    second_by_id = {item["segment_id"]: item for item in second["segments"]}
    for identifier in first_by_id.keys() & second_by_id.keys():
        first_segment = first_by_id[identifier]
        second_segment = second_by_id[identifier]
        first_errors = _required_error_companions(first_segment)
        second_errors = _required_error_companions(second_segment)
        if len(first_errors) == 1 and first_errors < second_errors:
            extras = second_errors - first_errors
            second_segment["required_outputs"] = [
                value for value in second_segment["required_outputs"] if value not in extras
            ]
        elif len(second_errors) == 1 and second_errors < first_errors:
            extras = first_errors - second_errors
            first_segment["required_outputs"] = [
                value for value in first_segment["required_outputs"] if value not in extras
            ]


def bindings_match(first, second):
    first = comparable_binding(first)
    second = comparable_binding(second)
    # Older v4/v5 bindings required an error companion for every declared
    # tally. Comparison accepts only the extra secondary companions while
    # preserving the single manifest-primary companion required today.
    _normalize_historical_secondary_requirements(first, second)
    return first == second


def validate_selected_executable(root, binding, paths):
    """Recheck only the selected executable at the child-commit boundary."""
    check_binding_shape(binding)
    expected = comparable_binding(binding).get("tool")
    observed = _selected_executable_evidence(Path(root).resolve(), paths)
    if expected is None or observed != expected:
        raise ValueError("Selected PHITS executable changed before child commitment")


def validate_binding(root, manifest, binding, paths=None, *, local_only=False):
    from dicomxphits.prepare_3dcrt_workspace import ExternalToolPaths
    check_binding_shape(binding)
    root = root.resolve()
    if not local_only and binding.get("workspace_root") != str(root):
        raise ValueError("Retry requires the original workspace root")
    if binding.get("manifest_sha256") != manifest_sha256(manifest):
        raise ValueError("Execution manifest changed; prepare a new workspace")
    if paths is None:
        tool = binding.get("tool") or {}
        paths = ExternalToolPaths(phits_root_folder=tool.get("root"),
            phits_executable_path=tool.get("executable"), phits2dicom_executable_path=None)
    observed = capture_binding(root, manifest, paths, include_runtime=not local_only)
    expected = deepcopy(binding)
    if local_only:
        # Downstream inspection does not launch PHITS. Its recorded installation
        # is not authority to read tools on another computer after relocation.
        expected["workspace_root"] = str(root)
        for value in (expected, observed):
            value["tool"] = None
            value["retry_unavailable"] = []
            for segment in value["segments"]:
                segment.pop("environment_sha256", None)
    if not bindings_match(observed, expected):
        raise ValueError("Execution inputs, dependencies, or runtime changed; prepare a new workspace")


def result_evidence(root, segment_binding):
    paths = [_local_path(root, item) for item in segment_binding["required_outputs"]]
    # Bind optional outputs if present as well, so retained logs are protected.
    # batch.out is PHITS' mutable control/progress channel, not immutable result
    # evidence; it remains guarded and retained by the execution path.
    for item in segment_binding["writes"]:
        path = _local_path(root, item)
        if path.name != _api().ROOT_BATCH_OUT and path.is_file():
            paths.append(path)
    with WorkspaceOutputGuard(root, read_only=True) as guard:
        for path in paths:
            guard.prepare(path)
            if not path.is_file():
                raise ValueError("Required completed segment artifact is missing")
        return _evidence(root, paths)


def result_evidence_matches(root, segment_binding, recorded):
    current = result_evidence(root, segment_binding)
    if recorded == current:
        return True
    if not isinstance(recorded, list):
        return False
    seen_paths = set()
    for item in recorded:
        path = item.get("path") if isinstance(item, dict) else None
        if isinstance(path, str):
            if path in seen_paths:
                return False
            seen_paths.add(path)
    mutable = {
        item for item in segment_binding["writes"]
        if Path(item).name == _api().ROOT_BATCH_OUT
    }
    # Historical summaries and retained entries may contain batch.out digests.
    # Preserve the stored evidence, but ignore only those exact mutable paths
    # when comparing it to the current bounded result contract.
    def valid_mutable_evidence(item):
        return (isinstance(item, dict)
            and set(item) == {"path", "sha256"}
            and item.get("path") in mutable
            and isinstance(item.get("sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", item["sha256"]) is not None)
    normalized = [item for item in recorded if not valid_mutable_evidence(item)]
    return normalized == current


def validate_results(root, summary):
    from dicomxphits.phits_geometry_diagnostics import require_clean_phits_geometry_diagnostics
    binding = summary["execution_binding"]
    by_id = {item["segment_id"]: item for item in binding["segments"]}
    for result in summary["segments"]:
        if result["status"] != "success":
            continue
        contract = by_id.get(result["segment_id"])
        if (contract is None or not result_evidence_matches(
            root, contract, result.get("output_evidence"))):
            raise ValueError("Completed segment artifacts changed; prepare a new workspace")
        require_clean_phits_geometry_diagnostics(result["geometry_diagnostics"])


def validate_v4(summary):
    binding = summary.get("execution_binding")
    if binding is None and summary.get("stage_status") == "gate_failed":
        return
    check_binding_shape(binding)
    if binding["segment_ids"] != [item.get("segment_id") for item in summary["segments"]]:
        raise ValueError("Execution binding segment identities do not match")
    if binding.get("manifest_sha256") != summary.get("manifest_sha256"):
        raise ValueError("Execution binding manifest does not match")
    if [i["segment_id"] for i in binding["segments"]] != [i["segment_id"] for i in summary["segments"] if i["status"] != "skipped"]:
        raise ValueError("Active segment binding does not match")
    for item in summary["segments"]:
        if not isinstance(item.get("retained"), bool):
            raise ValueError("Missing retained segment flag")
        if item.get("retained") and item.get("status") != "success":
            raise ValueError("Only success may be retained")
        if item.get("status") == "success":
            if type(item.get("return_code")) is not int or item["return_code"] != 0:
                raise ValueError("Invalid successful return code")
            if not isinstance(item.get("output_evidence"), list) or not item["output_evidence"]:
                raise ValueError("Missing complete output evidence")
            if not isinstance(item.get("producer_run_id"), str) or not item["producer_run_id"]:
                raise ValueError("Missing result producer identity")
            if not item["retained"] and item["producer_run_id"] != summary["run_id"]:
                raise ValueError("New result belongs to another invocation")
    retained = sum(item.get("retained", False) for item in summary["segments"])
    if summary.get("retained_active_segment_count") != retained:
        raise ValueError("Incorrect retained segment count")
    if retained and not isinstance(summary.get("parent_attempt"), dict):
        raise ValueError("Missing retained attempt provenance")


def plan_incomplete(root, paths, *, expected_summary_sha256=None):
    api = _api()
    root = root.expanduser().resolve()
    refuse_research_receipt(root)
    # Existing lock only: planning must never create an ownership artifact.
    with WorkspaceExecutionLease(root, create=False) as lease:
        if lease.executing:
            raise ValueError("An invocation is still running in this workspace")
        manifest, _ = api.load_manifest(root)
        source_path = api.summary_path(root)
        with WorkspaceOutputGuard(root, read_only=True) as guard:
            guard.prepare(source_path)
            source_bytes = checked_file_bytes(source_path)
        source_digest = hashlib.sha256(source_bytes).hexdigest()
        if expected_summary_sha256 is not None and source_digest != expected_summary_sha256:
            raise ValueError("Retry preview changed; create a new preview")
        summary = json.loads(source_bytes)
        if api.validate_segment_execution_summary(summary, require_success=False) not in {api.SEGMENT_EXECUTION_SCHEMA_V4, api.SEGMENT_EXECUTION_SCHEMA_V5}:
            raise ValueError("Legacy evidence cannot authorize retry; prepare a new workspace")
        binding = summary.get("execution_binding")
        check_binding_shape(binding)
        if binding["retry_unavailable"]:
            raise ValueError("Retry evidence unavailable; prepare a new workspace: " + "; ".join(binding["retry_unavailable"]))
        from dicomxphits.prepare_3dcrt_workspace import validate_public_strict_3dcrt_gate
        validate_public_strict_3dcrt_gate(manifest)
        api.require_reusable_gantry_geometry_contract(manifest)
        validate_binding(root, manifest, binding, paths)
        validate_results(root, summary)
        validate_parent(root, summary)
        from dicomxphits.workspace_recovery import validate_segment_progress_for_workspace
        validate_segment_progress_for_workspace(root, summary)
        return {"workspace_root": str(root), "source_sha256": source_digest,
            "retained": [i["segment_id"] for i in summary["segments"] if i["status"] == "success"],
            "scheduled": [i["segment_id"] for i in summary["segments"] if i["status"] not in {"success", "skipped"}],
            "skipped": [i["segment_id"] for i in summary["segments"] if i["status"] == "skipped"],
            "summary": summary}


def validate_parent(root, summary, *, seen=None):
    parent = summary.get("parent_attempt")
    if parent is None:
        return
    if not isinstance(parent, dict):
        raise ValueError("Malformed attempt provenance")
    path = _local_path(root, str(parent.get("path") or ""))
    seen = set() if seen is None else seen
    if path in seen or len(seen) >= 256:
        raise ValueError("Cyclic or excessive attempt history")
    seen.add(path)
    if path.parent.parent != root / "analysis" / "segment_attempt_history":
        raise ValueError("Unsafe attempt history path")
    with WorkspaceOutputGuard(root, read_only=True) as guard:
        guard.prepare(path)
        data = checked_file_bytes(path)
    if hashlib.sha256(data).hexdigest() != parent.get("sha256"):
        raise ValueError("Attempt history digest mismatch")
    old = json.loads(data)
    _api().validate_segment_execution_summary(old, require_success=False)
    if (not bindings_match(old["execution_binding"], summary["execution_binding"])
        or old["run_id"] == summary["run_id"]):
        raise ValueError("Attempt history binding mismatch")
    by_id = {i["segment_id"]: i for i in old["segments"]}
    for item in summary["segments"]:
        if item.get("retained"):
            original = deepcopy(by_id.get(item["segment_id"]))
            if original is None:
                raise ValueError("Missing retained source")
            original["retained"] = True
            if original != item:
                raise ValueError("Retained result differs from preserved source")
    validate_parent(root, old, seen=seen)
