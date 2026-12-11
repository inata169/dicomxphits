from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Callable, Mapping, MutableMapping, Sequence
from dicomxphits.ct_pixel_clipping import ClipBounds, ClipError, coarse_coverage
from dicomxphits.ct_material_optimization import (
    CT_MATERIAL_OPTIMIZATION_MODES,
    CT_MATERIAL_OPTIMIZATION_NONE,
    CtMaterialOptimizationError,
    validate_ct_material_optimization_mode,
)
from dicomxphits.run_ct2phits import (
    CT2PHITS_COARSE_GRAINING,
    CT2PHITS_TABLE_RELATIVE,
    Ct2PhitsFrontendError,
    select_ct_series,
    validate_hu_table_relative_path,
)

from dicomxphits import __version__
from dicomxphits.gui_tool_profile import (
    TOOL_PROFILE_CUSTOM,
    TOOL_PROFILE_MODES,
    TOOL_PROFILE_STANDARD,
    ToolProfileResolution,
    list_rtphits_hu_tables,
    resolve_tool_profile,
    standard_profile_matches_values,
)
from dicomxphits.local_vsm_source import (
    LOCAL_VSM_SOURCE_METADATA_FIELD,
    workspace_dose_calibration_status,
)
from dicomxphits.prepare_3dcrt_workspace import (
    DEFAULT_SEGMENT_MAXBCH,
    DEFAULT_SEGMENT_MAXCAS,
    DEFAULT_SEGMENT_OMP_THREADS,
)
from dicomxphits.project_identity import (
    PROJECT_AUTHOR_DISPLAY,
    PROJECT_REPOSITORY_URL,
)
from dicomxphits.public_spectrum import (
    PUBLIC_BEAM_MODEL_ENERGY_GUI_LINE,
    PUBLIC_BEAM_MODEL_GUI_LINE,
)
from dicomxphits.sumtally_inputs import (
    ACTIVE_TREATMENT_SUMTALLY_NORMALIZATION,
    file_sha256,
    manifest_sha256,
)
from dicomxphits.rtdose_plan_references import (
    COURSE_DOSE_CONTRACT_VERSION,
    course_dose_evidence_is_current,
)
from dicomxphits.run_segments import (
    SEGMENT_EXECUTION_SCHEMA_V3,
    SEGMENT_EXECUTION_SCHEMA_V4,
    SEGMENT_EXECUTION_SCHEMA_V5,
    validate_segment_execution_summary,
)
from dicomxphits.workspace_recovery import (
    RECOVERY_COMPLETE,
    RECOVERY_READY,
    WorkspaceRecoveryError,
    WorkspaceRecoveryInspection,
    inspect_existing_workspace,
    preserve_downstream_for_recovery,
    rtdose_plan_evidence_is_current,
    standard_ct2phits_handoff,
    validate_segment_execution_for_downstream,
    validate_segment_progress_for_workspace,
)


PUBLIC_ROOT = Path(__file__).resolve().parents[2]
GEOMETRY_MODE_RECTANGULAR_3DCRT = "rectangular_3dcrt"
GEOMETRY_MODES = (GEOMETRY_MODE_RECTANGULAR_3DCRT,)
GUI_DEFAULTS_ENV_VAR = "DICOMXPHITS_GUI_DEFAULTS_JSON"
GUI_DEFAULTS_FILE_NAME = "dicomxphits.gui.local.json"
GUI_SETTINGS_VERSION = 5
DEFAULT_CT2PHITS_TIMEOUT_SECONDS = 300.0
DEFAULT_CT2PHITS_HU_TABLE = CT2PHITS_TABLE_RELATIVE.as_posix()
RTDOSE_NOT_PREPARED = "not_prepared"
RTDOSE_PREPARED = "prepared"
RTDOSE_COMPLETED = "completed"
RTDOSE_PHITS_INCOMPLETE = "phits_incomplete"
RTDOSE_PREPARE_SUMMARY_SHA256_FIELD = "rtdose_prepare_summary_sha256"
RUNTIME_SETTING_DEFAULTS = {
    "maxcas": str(DEFAULT_SEGMENT_MAXCAS),
    "maxbch": str(DEFAULT_SEGMENT_MAXBCH),
    "omp_threads": str(DEFAULT_SEGMENT_OMP_THREADS),
}
CUSTOM_TOOL_PATH_FIELDS = (
    "rtphits_root",
    "phits_root_folder",
    "phits_executable_path",
    "phits2dicom_executable_path",
)
CUSTOM_TOOL_SETTING_FIELDS = {
    name: f"custom_{name}" for name in CUSTOM_TOOL_PATH_FIELDS
}
CUSTOM_WORKSPACE_SETTING_FIELD = "custom_ct2phits_workspace_root"
TOOL_PROFILE_EDITABLE_FIELDS = (
    "phits_installation_folder",
    *CUSTOM_TOOL_PATH_FIELDS,
)
PERSISTED_GUI_FIELDS = (
    "geometry_mode",
    "tool_profile_mode",
    "phits_installation_folder",
    "rtphits_root",
    "phits_root_folder",
    "phits_executable_path",
    "phits2dicom_executable_path",
    *CUSTOM_TOOL_SETTING_FIELDS.values(),
    "rtdose_template_dicom",
    "machine_config_path",
    "ct2phits_hu_table",
    "ct_material_optimization",
    *RUNTIME_SETTING_DEFAULTS,
)
GUI_HELP_TEXT = f"""\
usage: dicomxphits-gui [-h]

Launch the dicomxphits {__version__} guided GUI for validated 3D-CRT fixed-field
workflows only. The first stage uses the accepted Windows CT2PHITS frontend.
IMRT, dynamic MLC delivery, and VMAT are not supported as validated public
workflows.

options:
  -h, --help  show this help message and exit
"""


def project_about_text() -> str:
    return (
        f"dicomxphits {__version__}\n"
        f"Author: {PROJECT_AUTHOR_DISPLAY}\n"
        f"Web site: {PROJECT_REPOSITORY_URL}"
    )


def request_project_website(
    *,
    opener: Callable[[str], object] = webbrowser.open,
) -> None:
    if opener(PROJECT_REPOSITORY_URL) is False:
        raise RuntimeError("The default browser did not accept the Web site request")


class GuiValidationError(ValueError):
    """Raised before any external command is started."""


@dataclass(frozen=True)
class GuiConfig:
    rtplan_path: str
    workspace_root: str
    phits_root_folder: str
    phits_executable_path: str
    phits2dicom_executable_path: str
    rtdose_template_dicom: str
    ct_reference_dicom: str
    machine_config_path: str
    allow_overwrite: bool = False
    geometry_mode: str = GEOMETRY_MODE_RECTANGULAR_3DCRT
    ct_datfiles_root: str = ""
    confirmed_non_patient_phantom: bool = False
    source_rtplan_path: str = ""
    ct_dicom_root: str = ""
    rtphits_root: str = ""
    ct2phits_workspace_root: str = ""
    ct_series_instance_uid: str = ""
    ct_clipping_bounds: tuple[int, int, int, int, int, int] | None = None
    ct_coarse_graining: tuple[str, str, str] = ("8", "8", "2")
    ct2phits_timeout_seconds: float = DEFAULT_CT2PHITS_TIMEOUT_SECONDS
    ct2phits_hu_table: str = DEFAULT_CT2PHITS_HU_TABLE
    ct_material_optimization: str = CT_MATERIAL_OPTIMIZATION_NONE
    maxcas: int | str = DEFAULT_SEGMENT_MAXCAS
    maxbch: int | str = DEFAULT_SEGMENT_MAXBCH
    omp_threads: int | str = DEFAULT_SEGMENT_OMP_THREADS
    calculation_config_path: str = ""
    retry_source_sha256: str = ""


@dataclass(frozen=True)
class StageSpec:
    key: str
    label: str
    command: tuple[str, ...]
    required_paths: tuple[tuple[str, str, bool], ...]
    summary_relative_path: Path
    workspace_must_exist: bool
    fail_on_existing_summary: bool
    workspace_field: str = "workspace_root"


@dataclass(frozen=True)
class StageResult:
    stage_key: str
    command: list[str]
    return_code: int
    summary_path: Path
    summary: dict[str, object] | None
    stdout: str
    stderr: str


@dataclass
class StageExecutionGuard:
    active_stage: str | None = None

    def begin(self, stage_key: str) -> None:
        if self.active_stage is not None:
            raise GuiValidationError(
                f"{self.active_stage} is already running; wait before starting {stage_key}"
            )
        self.active_stage = stage_key

    def finish(self) -> None:
        self.active_stage = None


@dataclass
class StructureEvaluationRequestGuard:
    """Bind one background result to the unchanged GUI input generation."""

    generation: int = 0

    def begin(self, inputs: Sequence[str]) -> tuple[int, tuple[str, ...]]:
        self.generation += 1
        return self.generation, tuple(inputs)

    def invalidate(self) -> None:
        self.generation += 1

    def is_current(
        self,
        ticket: tuple[int, tuple[str, ...]],
        inputs: Sequence[str],
    ) -> bool:
        return ticket == (self.generation, tuple(inputs))


@dataclass
class StructureEvidenceReadinessGuard:
    """Cache one background evidence check only for unchanged file state."""

    generation: int = 0
    active_ticket: tuple[int, tuple[object, ...]] | None = None
    cached_key: tuple[object, ...] | None = None
    cached_ready: bool = False

    def cached(self, key: tuple[object, ...]) -> bool | None:
        if self.cached_key != key:
            return None
        return self.cached_ready

    def begin(
        self,
        key: tuple[object, ...],
    ) -> tuple[int, tuple[object, ...]] | None:
        if self.cached_key == key:
            return None
        if self.active_ticket is not None and self.active_ticket[1] == key:
            return None
        self.generation += 1
        self.active_ticket = (self.generation, key)
        return self.active_ticket

    def finish(
        self,
        ticket: tuple[int, tuple[object, ...]],
        current_key: tuple[object, ...],
        ready: bool,
    ) -> bool:
        if ticket != self.active_ticket or ticket[1] != current_key:
            return False
        self.active_ticket = None
        self.cached_key = current_key
        self.cached_ready = ready
        return True

    def invalidate(self) -> None:
        self.generation += 1
        self.active_ticket = None
        self.cached_key = None
        self.cached_ready = False


STRUCTURE_EVALUATION_UPSTREAM_STAGES = frozenset(
    {
        "run_ct2phits",
        "prepare_workspace",
        "run_segments",
        "generate_sumtally",
        "run_sumtally",
    }
)
STRUCTURE_RESULT_REVALIDATION_INTERVAL_MS = 5_000


def structure_roi_number(value: str) -> int:
    """Parse one explicit DICOM ROINumber without name-based inference."""

    text = str(value).strip()
    if re.fullmatch(r"[+-]?\d+", text) is None:
        raise GuiValidationError("Structure ROI number must be an integer")
    return int(text)


def structure_evaluation_enabled(
    *,
    workspace_root: str,
    rtstruct_path: str,
    roi_number: str,
    rtplan_path: str,
    ct_reference_path: str,
    busy: bool,
    combined_error_ready: bool | None = None,
) -> bool:
    """Return whether the explicit post-completion action may be offered."""

    if busy or not all(
        str(value).strip()
        for value in (
            workspace_root,
            rtstruct_path,
            roi_number,
            rtplan_path,
            ct_reference_path,
        )
    ):
        return False
    try:
        structure_roi_number(roi_number)
    except GuiValidationError:
        return False
    if combined_error_ready is not None:
        return combined_error_ready
    workspace = Path(workspace_root).expanduser()
    return (
        _current_sumtally_binding(workspace, require_combined_error=True)
        is not None
    )


def public_root() -> Path:
    return PUBLIC_ROOT


def stage_specs() -> tuple[StageSpec, ...]:
    workspace_only = (("workspace_root", "3D-CRT workspace", True),)
    phits_root = (("phits_root_folder", "PHITS root folder", True),)
    phits_executable = (("phits_executable_path", "PHITS executable path", False),)
    phits2dicom_executable = (
        ("phits2dicom_executable_path", "phits2dicom executable path", False),
    )
    return (
        StageSpec(
            key="run_ct2phits",
            label="CT2PHITS",
            command=("dicomxphits-run-ct2phits",),
            required_paths=(
                ("source_rtplan_path", "source RT Plan", False),
                ("ct_dicom_root", "CT DICOM folder", True),
                ("rtphits_root", "RT-PHITS root", True),
            ),
            summary_relative_path=Path("ct2phits_execution_summary.json"),
            workspace_must_exist=False,
            fail_on_existing_summary=True,
            workspace_field="ct2phits_workspace_root",
        ),
        StageSpec(
            key="prepare_workspace",
            label="Workspace Prepare",
            command=("dicomxphits-prepare-3dcrt-workspace",),
            required_paths=(
                ("rtplan_path", "RTPLAN path", False),
                ("workspace_root", "3D-CRT workspace", True),
                ("ct_datfiles_root", "CT2PHITS DATfiles directory", True),
                ("ct_reference_dicom", "CT reference DICOM", False),
                *phits_root,
                *phits_executable,
                *phits2dicom_executable,
            ),
            summary_relative_path=Path("analysis")
            / "public_preparation_workspace_summary.json",
            workspace_must_exist=False,
            fail_on_existing_summary=True,
        ),
        StageSpec(
            key="run_segments",
            label="PHITS Segment Execution",
            command=("dicomxphits-run-segments",),
            required_paths=(*workspace_only, *phits_executable),
            summary_relative_path=Path("analysis") / "segment_execution_summary.json",
            workspace_must_exist=True,
            fail_on_existing_summary=True,
        ),
        StageSpec(
            key="generate_sumtally",
            label="Sumtally Generate",
            command=("dicomxphits-generate-sumtally",),
            required_paths=(*workspace_only, *phits_root),
            summary_relative_path=Path("analysis") / "sumtally_generation_summary.json",
            workspace_must_exist=True,
            fail_on_existing_summary=True,
        ),
        StageSpec(
            key="run_sumtally",
            label="Sumtally Run",
            command=("dicomxphits-run-sumtally",),
            required_paths=(*workspace_only, *phits_executable),
            summary_relative_path=Path("analysis") / "sumtally_execution_summary.json",
            workspace_must_exist=True,
            fail_on_existing_summary=True,
        ),
        StageSpec(
            key="prepare_rtdose",
            label="RTDOSE Prepare",
            command=("dicomxphits-prepare-rtdose",),
            required_paths=(
                *workspace_only,
                ("rtplan_path", "Frozen RT Plan", False),
                ("rtdose_template_dicom", "RTDOSE template DICOM", False),
                ("ct_reference_dicom", "CT reference DICOM", False),
            ),
            summary_relative_path=Path("analysis")
            / "rtdose_conversion_prepare_summary.json",
            workspace_must_exist=True,
            fail_on_existing_summary=True,
        ),
        StageSpec(
            key="run_rtdose",
            label="RTDOSE Run",
            command=("dicomxphits-run-rtdose",),
            required_paths=(*workspace_only, *phits2dicom_executable),
            summary_relative_path=Path("analysis")
            / "rtdose_conversion_execution_summary.json",
            workspace_must_exist=True,
            fail_on_existing_summary=True,
        ),
    )


def stage_by_key(stage_key: str) -> StageSpec:
    for spec in stage_specs():
        if spec.key == stage_key:
            return spec
    raise KeyError(f"unknown stage: {stage_key}")


def _path_value(config: GuiConfig, field_name: str) -> str:
    return str(getattr(config, field_name)).strip()


def _resolved_path(config: GuiConfig, field_name: str) -> Path:
    value = _path_value(config, field_name)
    if not value:
        raise GuiValidationError(f"{field_name} is required")
    return Path(value).expanduser().resolve()


def geometry_mode_value(config: GuiConfig) -> str:
    value = str(
        getattr(config, "geometry_mode", GEOMETRY_MODE_RECTANGULAR_3DCRT) or ""
    ).strip()
    return value or GEOMETRY_MODE_RECTANGULAR_3DCRT


def geometry_mode_guidance(geometry_mode: str) -> str:
    if geometry_mode == GEOMETRY_MODE_RECTANGULAR_3DCRT:
        return (
            "Geometry mode rectangular_3dcrt: rectangular geometry generation only; "
            "no dose validation or clinical validity certification."
        )
    return f"Geometry mode {geometry_mode}: unrecognized."


def _inside_public_tree(path: Path, public_tree: Path) -> bool:
    resolved = path.resolve()
    public_resolved = public_tree.resolve()
    return resolved == public_resolved or public_resolved in resolved.parents


def _ct2phits_timeout_value(config: GuiConfig) -> float:
    try:
        value = float(config.ct2phits_timeout_seconds)
    except (TypeError, ValueError) as exc:
        raise GuiValidationError("CT2PHITS timeout must be a number") from exc
    if not math.isfinite(value) or value <= 0:
        raise GuiValidationError("CT2PHITS timeout must be positive and finite")
    return value


def _ct2phits_coarse_values(config: GuiConfig) -> tuple[int, int, int]:
    raw = config.ct_coarse_graining
    if len(raw) != 3:
        raise GuiValidationError("CT2PHITS coarse graining requires X, Y, and Z values")
    parsed: list[int] = []
    for axis, value in zip("XYZ", raw):
        number = str(value).strip()
        if isinstance(value, bool) or re.fullmatch(r"[0-9]+", number) is None:
            raise GuiValidationError(f"CT2PHITS coarse graining {axis} must be a positive integer")
        try:
            factor = int(number)
        except ValueError as exc:
            raise GuiValidationError(f"CT2PHITS coarse graining {axis} must be a positive integer") from exc
        if factor <= 0:
            raise GuiValidationError(f"CT2PHITS coarse graining {axis} must be a positive integer")
        parsed.append(factor)
    if parsed[0] != parsed[1]:
        raise GuiValidationError("CT coarse graining X and Y factors must be equal")
    if parsed[2] > 4:
        raise GuiValidationError("CT coarse graining Z factor must be between 1 and 4")
    return parsed[0], parsed[1], parsed[2]


def _runtime_setting_value(config: GuiConfig, field_name: str) -> int:
    raw_value = getattr(config, field_name)
    if isinstance(raw_value, bool):
        raise GuiValidationError(f"{field_name} must be a decimal positive integer")
    text = str(raw_value).strip()
    if re.fullmatch(r"[0-9]+", text) is None or int(text) <= 0:
        raise GuiValidationError(f"{field_name} must be a decimal positive integer")
    return int(text)


def _normalized_runtime_setting(value: object, *, field_name: str) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if re.fullmatch(r"[0-9]+", text) is None or int(text) <= 0:
        return None
    return str(int(text))


def _normalized_ct_material_optimization(value: object) -> str:
    if not isinstance(value, str):
        return CT_MATERIAL_OPTIMIZATION_NONE
    try:
        return validate_ct_material_optimization_mode(value)
    except CtMaterialOptimizationError:
        return CT_MATERIAL_OPTIMIZATION_NONE


def _normalized_hu_table_setting(
    value: object,
    *,
    rtphits_root: str,
) -> str:
    if not isinstance(value, str):
        return DEFAULT_CT2PHITS_HU_TABLE
    try:
        relative = validate_hu_table_relative_path(value).as_posix()
    except Ct2PhitsFrontendError:
        return DEFAULT_CT2PHITS_HU_TABLE
    if relative == DEFAULT_CT2PHITS_HU_TABLE:
        return DEFAULT_CT2PHITS_HU_TABLE
    if str(rtphits_root).strip():
        root_path = Path(rtphits_root).expanduser()
        if (root_path / "data").is_dir() and not (root_path / "data").is_symlink():
            available = list_rtphits_hu_tables(root_path)
            if relative not in available:
                return DEFAULT_CT2PHITS_HU_TABLE
    return relative


def validate_prepare_handoff_selection(
    *,
    manual_handoff_selected: bool,
    verified_handoff_available: bool,
) -> None:
    if manual_handoff_selected or verified_handoff_available:
        return
    raise GuiValidationError(
        "Run CT2PHITS successfully or select "
        "'Use an existing validated CT2PHITS handoff (advanced)' before "
        "preparing the workspace"
    )


def validate_stage(
    config: GuiConfig,
    spec: StageSpec,
    *,
    public_tree: Path | None = None,
) -> Path:
    public_tree = public_tree or public_root()
    geometry_mode = geometry_mode_value(config)
    required_paths = spec.required_paths

    if spec.key in {"run_ct2phits", "prepare_workspace"}:
        if not config.confirmed_non_patient_phantom:
            raise GuiValidationError(
                "Confirm that the CT and RT Plan describe non-patient phantom data"
            )

    if spec.key == "run_ct2phits":
        _ct2phits_timeout_value(config)
        _ct2phits_coarse_values(config)
        try:
            validate_hu_table_relative_path(config.ct2phits_hu_table)
        except Ct2PhitsFrontendError as exc:
            raise GuiValidationError(str(exc)) from exc
        try:
            validate_ct_material_optimization_mode(config.ct_material_optimization)
        except CtMaterialOptimizationError as exc:
            raise GuiValidationError(str(exc)) from exc

    if spec.key == "prepare_workspace":
        try:
            validate_ct_material_optimization_mode(config.ct_material_optimization)
        except CtMaterialOptimizationError as exc:
            raise GuiValidationError(str(exc)) from exc
        for field_name in RUNTIME_SETTING_DEFAULTS:
            _runtime_setting_value(config, field_name)
        if geometry_mode not in GEOMETRY_MODES:
            raise GuiValidationError(f"unknown geometry_mode: {geometry_mode}")
        required_paths = tuple(
            requirement
            for requirement in required_paths
            if requirement[0]
            not in {"phits_executable_path", "phits2dicom_executable_path"}
        )
        if (
            geometry_mode == GEOMETRY_MODE_RECTANGULAR_3DCRT
            and _path_value(config, "machine_config_path")
        ):
            machine_config = _resolved_path(config, "machine_config_path")
            if not machine_config.is_file():
                raise GuiValidationError(
                    "machine_config_path must be an existing regular file"
                )
        if (
            geometry_mode == GEOMETRY_MODE_RECTANGULAR_3DCRT
            and _path_value(config, "calculation_config_path")
        ):
            calculation_config = _resolved_path(config, "calculation_config_path")
            if not calculation_config.is_file():
                raise GuiValidationError(
                    "calculation_config_path must be an existing regular file"
                )

    missing: list[str] = []
    for field_name, label, expect_dir in required_paths:
        if field_name == spec.workspace_field:
            if not _path_value(config, field_name):
                missing.append(label)
            continue
        try:
            path = _resolved_path(config, field_name)
        except GuiValidationError:
            missing.append(label)
            continue
        exists = path.is_dir() if expect_dir else path.is_file()
        if not exists:
            missing.append(label)
    if missing:
        raise GuiValidationError("Missing required path(s): " + ", ".join(missing))

    workspace = _resolved_path(config, spec.workspace_field)
    if _inside_public_tree(workspace, public_tree):
        raise GuiValidationError("workspace root must be outside public_release/dicomxphits")

    if spec.key == "run_ct2phits":
        rtphits_root = _resolved_path(config, "rtphits_root")
        if workspace == rtphits_root or rtphits_root not in workspace.parents:
            raise GuiValidationError("CT2PHITS workspace must be below the RT-PHITS root")
        if workspace.exists():
            raise GuiValidationError("CT2PHITS workspace must be new and must not exist")
    else:
        if spec.workspace_must_exist and not workspace.is_dir():
            raise GuiValidationError("workspace root does not exist")
        if (
            not spec.workspace_must_exist
            and not workspace.exists()
            and not workspace.parent.is_dir()
        ):
            raise GuiValidationError("workspace parent directory does not exist")
        if (
            not spec.workspace_must_exist
            and workspace.exists()
            and any(workspace.iterdir())
            and not config.allow_overwrite
        ):
            raise GuiValidationError("workspace root already contains files")

    summary_path = workspace / spec.summary_relative_path
    if (
        spec.fail_on_existing_summary
        and summary_path.exists()
        and (spec.key == "run_segments" or not config.allow_overwrite)
        and not (spec.key == "run_segments" and config.retry_source_sha256)
    ):
        existing_summary = read_summary(summary_path)
        if spec.key == "prepare_rtdose":
            if rtdose_preparation_succeeded(existing_summary):
                state = rtdose_stage_state(workspace)
                if state == RTDOSE_COMPLETED:
                    raise GuiValidationError("RTDOSE is already completed.")
                if state == RTDOSE_PREPARED:
                    raise GuiValidationError(
                        "RTDOSE is already prepared. Click Run RTDOSE to create the output."
                    )
            if summary_succeeded(existing_summary):
                raise GuiValidationError(
                    "RTDOSE Prepare summary is stale; select Allow overwrite of "
                    "downstream stage summaries to prepare current evidence."
                )
        if (
            spec.key == "run_rtdose"
            and summary_succeeded(existing_summary)
            and not rtdose_execution_succeeded(existing_summary)
        ):
            return workspace
        raise GuiValidationError(f"stage output already exists: {summary_path}")
    return workspace


def run_action_ready(config: GuiConfig, stage_key: str) -> bool:
    """Readiness for ordinary Run buttons; execution still revalidates."""
    if stage_key not in {"run_segments", "run_sumtally"}:
        raise ValueError(f"Unsupported Run action: {stage_key}")
    try:
        # An ordinary Run button must not inherit a selective retry exemption.
        workspace = validate_stage(replace(config, retry_source_sha256=""), stage_by_key(stage_key))
        if stage_key == "run_sumtally":
            from dicomxphits.prepare_sumtally import validate_sumtally_run_inputs
            from dicomxphits.run_segments import phits_environment

            if not segment_execution_authorizes_sumtally(workspace):
                return False
            inputs = validate_sumtally_run_inputs(workspace)
            phits_environment(inputs.selected_sum_input)
    except (OSError, ValueError, TypeError, KeyError, WorkspaceRecoveryError):
        return False
    return True


def sumtally_readiness_selection(config: GuiConfig) -> tuple[str, str, bool]:
    """Only Sumtally launch settings bind a background readiness result."""
    return config.workspace_root, config.phits_executable_path, config.allow_overwrite


def terminal_stop_hint(summary: Mapping[str, object] | None) -> str:
    status = summary.get("stage_status") if summary is not None else None
    if status == "success":
        return "PHITS completed; no active segment to stop."
    if status in {"failed", "gate_failed"}:
        return "PHITS ended without success; no active segment to stop."
    return "Stop unavailable: no owned active PHITS invocation."


def build_stage_command(config: GuiConfig, spec: StageSpec) -> list[str]:
    workspace = _resolved_path(config, spec.workspace_field)
    command = [*spec.command, "--workspace-root", str(workspace)]

    if spec.key == "run_ct2phits":
        command.extend(
            [
                "--ct-dicom-root",
                str(_resolved_path(config, "ct_dicom_root")),
                "--rtplan",
                str(_resolved_path(config, "source_rtplan_path")),
                "--rtphits-root",
                str(_resolved_path(config, "rtphits_root")),
                "--timeout-seconds",
                f"{_ct2phits_timeout_value(config):g}",
            ]
        )
        series_uid = str(config.ct_series_instance_uid or "").strip()
        if series_uid:
            command.extend(["--ct-series-instance-uid", series_uid])
        if config.ct_clipping_bounds is not None:
            bounds = config.ct_clipping_bounds
            command.extend(["--pixel-clipping", *(str(x) for x in bounds[:4])])
            command.extend(["--slice-range", *(str(x) for x in bounds[4:])])
        coarse = _ct2phits_coarse_values(config)
        if coarse != CT2PHITS_COARSE_GRAINING:
            command.extend(["--coarse-graining", *(str(x) for x in coarse)])
        hu_table_rel = validate_hu_table_relative_path(config.ct2phits_hu_table).as_posix()
        if hu_table_rel != DEFAULT_CT2PHITS_HU_TABLE:
            command.extend(["--hu-table", hu_table_rel])
        opt_mode = validate_ct_material_optimization_mode(config.ct_material_optimization)
        if opt_mode != CT_MATERIAL_OPTIMIZATION_NONE:
            command.extend(["--ct-material-optimization", opt_mode])
        command.append("--confirm-non-patient-phantom")
    elif spec.key == "prepare_workspace":
        geometry_mode = geometry_mode_value(config)
        command.extend(
            [
                "--rtplan",
                str(_resolved_path(config, "rtplan_path")),
                "--phits-root-folder",
                str(_resolved_path(config, "phits_root_folder")),
                "--geometry-mode",
                geometry_mode,
            ]
        )
        if (
            geometry_mode == GEOMETRY_MODE_RECTANGULAR_3DCRT
            and _path_value(config, "machine_config_path")
        ):
            command.extend(
                [
                    "--machine-config-path",
                    str(_resolved_path(config, "machine_config_path")),
                ]
            )
        if (
            geometry_mode == GEOMETRY_MODE_RECTANGULAR_3DCRT
            and _path_value(config, "calculation_config_path")
        ):
            command.extend(
                [
                    "--calculation-config-path",
                    str(_resolved_path(config, "calculation_config_path")),
                ]
            )
        if geometry_mode == GEOMETRY_MODE_RECTANGULAR_3DCRT:
            opt_mode = validate_ct_material_optimization_mode(config.ct_material_optimization)
            command.extend(
                [
                    "--maxcas",
                    str(_runtime_setting_value(config, "maxcas")),
                    "--maxbch",
                    str(_runtime_setting_value(config, "maxbch")),
                    "--omp-threads",
                    str(_runtime_setting_value(config, "omp_threads")),
                    "--ct-datfiles-root",
                    str(_resolved_path(config, "ct_datfiles_root")),
                    "--ct-reference-dicom",
                    str(_resolved_path(config, "ct_reference_dicom")),
                    *(
                        ["--ct-material-optimization", opt_mode]
                        if opt_mode != CT_MATERIAL_OPTIMIZATION_NONE
                        else []
                    ),
                    "--confirm-non-patient-phantom",
                ]
            )
    elif spec.key == "run_segments":
        command.extend(
            [
                "--phits-executable-path",
                str(_resolved_path(config, "phits_executable_path")),
            ]
        )
        if config.phits_root_folder.strip() and _resolved_path(config, "phits_root_folder").is_dir():
            command.extend(["--phits-root-folder", str(_resolved_path(config, "phits_root_folder"))])
        if config.retry_source_sha256:
            command.extend(["--run-incomplete", "--expected-summary-sha256", config.retry_source_sha256])
    elif spec.key == "generate_sumtally":
        command.extend(
            [
                "--phits-root-folder",
                str(_resolved_path(config, "phits_root_folder")),
            ]
        )
    elif spec.key == "run_sumtally":
        command.extend(
            [
                "--phits-executable-path",
                str(_resolved_path(config, "phits_executable_path")),
            ]
        )
    elif spec.key == "prepare_rtdose":
        command.extend(
            [
                "--rtplan",
                str(_resolved_path(config, "rtplan_path")),
                "--template-dicom",
                str(_resolved_path(config, "rtdose_template_dicom")),
                "--ct-reference-dicom",
                str(_resolved_path(config, "ct_reference_dicom")),
                "--phits-out",
                str((workspace / "sumtally" / "phits.out").resolve()),
            ]
        )
    elif spec.key == "run_rtdose":
        command.extend(
            [
                "--phits2dicom-executable-path",
                str(_resolved_path(config, "phits2dicom_executable_path")),
            ]
        )
    return command


def read_summary(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {"summary_error": f"{type(exc).__name__}: {exc}"}
    if isinstance(data, dict):
        return data
    return {"summary_error": "summary JSON root is not an object"}


def _structure_evidence_cache_key(workspace_root: Path) -> tuple[object, ...]:
    """Return a cheap identity for files bound by recovered pair evidence."""

    root = Path(os.path.abspath(os.fspath(workspace_root)))
    generation_path = root / stage_by_key("generate_sumtally").summary_relative_path
    execution_path = root / stage_by_key("run_sumtally").summary_relative_path
    manifest_path = root / "segments" / "segment_manifest.json"
    from dicomxphits.sumtally_relative_error_recovery import (
        MAX_JSON_BYTES,
        RECEIPT_RELATIVE_PATH,
    )
    from dicomxphits.safe_output import WorkspaceOutputGuard

    receipt_path = root / RECEIPT_RELATIVE_PATH
    paths = {generation_path, execution_path, manifest_path, receipt_path}

    def read_bounded_summary(path: Path) -> dict[str, object] | None:
        path = guard.prepare(path)
        try:
            with path.open("rb") as stream:
                raw = stream.read(MAX_JSON_BYTES + 1)
        except OSError:
            return None
        if len(raw) > MAX_JSON_BYTES:
            return None
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError):
            return None
        return value if isinstance(value, dict) else None

    def add_path(value: object) -> None:
        if not isinstance(value, str) or not value.strip():
            return
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = Path(os.path.abspath(os.fspath(candidate)))
        try:
            common = os.path.commonpath((os.fspath(root), os.fspath(candidate)))
        except ValueError:
            return
        if os.path.normcase(common) == os.path.normcase(os.fspath(root)):
            paths.add(candidate)

    def collect_paths(value: object) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                if key == "path" or key.endswith("_path"):
                    add_path(item)
                else:
                    collect_paths(item)
        elif isinstance(value, list):
            for item in value:
                collect_paths(item)

    try:
        with WorkspaceOutputGuard(root, read_only=True) as guard:
            collect_paths(read_bounded_summary(generation_path))
            collect_paths(read_bounded_summary(execution_path))
            collect_paths(read_bounded_summary(receipt_path))

            states: list[tuple[object, ...]] = []
            for path in sorted(
                paths,
                key=lambda item: os.path.normcase(os.fspath(item)),
            ):
                path = guard.prepare(path)
                normalized = os.path.normcase(os.fspath(path))
                try:
                    stat = path.stat()
                except OSError:
                    states.append((normalized, None))
                    continue
                states.append(
                    (
                        normalized,
                        stat.st_mode,
                        stat.st_size,
                        stat.st_mtime_ns,
                        stat.st_ctime_ns,
                        stat.st_ino,
                    )
                )
            return tuple(states)
    except Exception:
        return ((os.path.normcase(os.fspath(root)), "unsafe_or_unavailable"),)


def segment_progress_run_id(summary: Mapping[str, object] | None) -> str | None:
    if not isinstance(summary, Mapping):
        return None
    try:
        schema = validate_segment_execution_summary(summary, require_success=False)
    except ValueError:
        return None
    if schema not in {SEGMENT_EXECUTION_SCHEMA_V3, SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}:
        return None
    run_id = summary.get("run_id")
    return str(run_id) if isinstance(run_id, str) else None


def segment_execution_authorizes_sumtally(workspace_root: Path) -> bool:
    summary = read_summary(
        workspace_root / stage_by_key("run_segments").summary_relative_path
    )
    return segment_execution_summary_authorizes_sumtally(workspace_root, summary)


def segment_execution_summary_authorizes_sumtally(
    workspace_root: Path,
    summary: Mapping[str, object] | None,
) -> bool:
    manifest = read_summary(
        workspace_root / "segments" / "segment_manifest.json"
    )
    if not isinstance(manifest, Mapping) or not isinstance(summary, Mapping):
        return False
    try:
        validate_segment_execution_for_downstream(
            workspace_root,
            manifest,
            summary,
        )
    except (OSError, TypeError, ValueError, WorkspaceRecoveryError):
        return False
    return True


def select_segment_progress_summary(
    summary: Mapping[str, object] | None,
    *,
    expected_run_id: str | None,
    prior_run_id: str | None,
) -> Mapping[str, object] | None:
    run_id = segment_progress_run_id(summary)
    if run_id is None:
        return None
    if expected_run_id is not None:
        return summary if run_id == expected_run_id else None
    return summary if run_id != prior_run_id else None


def select_workspace_segment_progress_summary(
    summary: Mapping[str, object] | None,
    *,
    workspace_root: Path,
    expected_run_id: str | None,
    prior_run_id: str | None,
) -> Mapping[str, object] | None:
    selected = select_segment_progress_summary(
        summary,
        expected_run_id=expected_run_id,
        prior_run_id=prior_run_id,
    )
    if selected is None:
        return None
    try:
        validate_segment_progress_for_workspace(workspace_root, selected)
    except (OSError, TypeError, ValueError, WorkspaceRecoveryError):
        return None
    return selected


def select_cached_workspace_segment_progress_summary(
    summary: Mapping[str, object] | None,
    *,
    workspace_root: Path,
    expected_run_id: str | None,
    prior_run_id: str | None,
    cached_summary: Mapping[str, object] | None,
    cached_accepted: bool,
) -> tuple[
    Mapping[str, object] | None,
    Mapping[str, object] | None,
    bool,
]:
    if isinstance(summary, Mapping) and summary == cached_summary:
        selected = select_segment_progress_summary(
            summary,
            expected_run_id=expected_run_id,
            prior_run_id=prior_run_id,
        )
        return (
            selected if cached_accepted else None,
            summary,
            cached_accepted,
        )
    selected = select_workspace_segment_progress_summary(
        summary,
        workspace_root=workspace_root,
        expected_run_id=expected_run_id,
        prior_run_id=prior_run_id,
    )
    return selected, summary, selected is not None


def format_terminal_segment_progress(
    summary: Mapping[str, object] | None,
    *,
    workspace_root: Path | None = None,
    expected_run_id: str | None,
    prior_run_id: str | None,
) -> str:
    selected = select_segment_progress_summary(
        summary,
        expected_run_id=expected_run_id,
        prior_run_id=prior_run_id,
    )
    if selected is None:
        return (
            "Failed / incomplete — no PHITS progress record belongs to this "
            "invocation. Sumtally remains disabled."
        )
    if workspace_root is not None:
        try:
            validate_segment_progress_for_workspace(workspace_root, selected)
        except (OSError, TypeError, ValueError, WorkspaceRecoveryError):
            return (
                "Invalid / incomplete — the PHITS progress record does not match "
                "the selected workspace or its artifacts. Sumtally remains disabled."
            )
    display = format_segment_progress(selected, process_active=False)
    if display is None:
        return (
            "Failed / incomplete — the PHITS progress record for this invocation "
            "is invalid. Sumtally remains disabled."
        )
    if (
        workspace_root is not None
        and selected.get("stage_status") == "success"
        and not segment_execution_summary_authorizes_sumtally(
            workspace_root,
            selected,
        )
    ):
        return (
            "Invalid / incomplete — recorded PHITS completion no longer matches "
            "the current manifest or outputs. Sumtally remains disabled."
        )
    return display


def estimate_segment_remaining_seconds(
    summary: Mapping[str, object],
    *,
    live_elapsed_seconds: float,
) -> float | None:
    if summary.get("stage_status") != "running":
        return None
    raw_segments = summary.get("segments")
    if not isinstance(raw_segments, list):
        return None
    durations = [
        float(item["duration_seconds"])
        for item in raw_segments
        if isinstance(item, Mapping)
        and item.get("status") == "success"
        and not item.get("retained", False)
        and isinstance(item.get("duration_seconds"), (int, float))
        and not isinstance(item.get("duration_seconds"), bool)
    ]
    if not durations:
        return None
    mean_duration = sum(durations) / len(durations)
    pending = sum(
        1
        for item in raw_segments
        if isinstance(item, Mapping) and item.get("status") == "pending"
    )
    running = next(
        (
            item
            for item in raw_segments
            if isinstance(item, Mapping) and item.get("status") == "running"
        ),
        None,
    )
    current_allowance = 0.0
    if running is not None:
        started_elapsed = float(running.get("started_elapsed_seconds") or 0.0)
        current_elapsed = max(0.0, live_elapsed_seconds - started_elapsed)
        current_allowance = max(0.0, mean_duration - current_elapsed)
    return max(0.0, current_allowance + mean_duration * pending)


def _format_progress_duration(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    hours, remainder = divmod(total, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def format_segment_progress(
    summary: Mapping[str, object],
    *,
    process_active: bool,
    live_elapsed_seconds: float | None = None,
    now: datetime | None = None,
    verification_pending: bool = False,
) -> str | None:
    try:
        schema = validate_segment_execution_summary(summary, require_success=False)
    except ValueError:
        return None
    if schema not in {SEGMENT_EXECUTION_SCHEMA_V3, SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}:
        return None
    status = str(summary.get("stage_status"))
    completed = int(summary["completed_active_segment_count"])
    total = int(summary["active_segment_count"])
    failed = int(summary["failed"])
    elapsed = (
        float(summary["elapsed_seconds"])
        if live_elapsed_seconds is None
        else max(float(summary["elapsed_seconds"]), live_elapsed_seconds)
    )
    elapsed_text = _format_progress_duration(elapsed)
    if schema in {SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}:
        retained = int(summary["retained_active_segment_count"])
        elapsed_text += f"; retained {retained}, newly completed {completed - retained}"
    if status == "running" and not process_active:
        return (
            f"Interrupted / incomplete — validated {completed}/{total} active segments; "
            f"elapsed at last update {elapsed_text}. Sumtally remains disabled."
        )
    if status == "success":
        return f"Completed — validated {completed}/{total} active segments; elapsed {elapsed_text}."
    if status in {"failed", "gate_failed"}:
        return (
            f"Failed — validated {completed}/{total} active segments; failed {failed}; "
            f"elapsed {elapsed_text}. Sumtally remains disabled."
        )
    if status == "stopped":
        return (f"User stopped; validated {completed}/{total}; remaining {total - completed}; "
            f"elapsed {elapsed_text}. Use Run incomplete segments. Sumtally remains disabled.")
    if summary.get("stop_requested") is not None:
        phase = "verifying results" if verification_pending or summary.get("current_segment") is None else "finishing the committed segment"
        return (f"Stop pending; {phase}; validated {completed}/{total}; "
            f"elapsed {elapsed_text}. No stop-time estimate. Sumtally remains disabled.")

    current = summary.get("current_segment")
    current_text = "verifying execution evidence" if verification_pending else "preparing the first segment"
    if isinstance(current, Mapping) and not verification_pending:
        raw_identifier = str(current.get("segment_id") or "unknown")
        identifier = "".join(
            character if character.isprintable() and character not in "\r\n" else "?"
            for character in raw_identifier
        )[:80]
        current_text = (
            f"current active {int(current['active_ordinal'])}/{total}, "
            f"manifest {int(current['manifest_ordinal'])} ({identifier})"
        )
    remaining = estimate_segment_remaining_seconds(
        summary,
        live_elapsed_seconds=elapsed,
    )
    if remaining is None:
        estimate_text = "estimating after first completed segment"
    else:
        clock = now or datetime.now().astimezone()
        finish = clock + timedelta(seconds=remaining)
        estimate_text = (
            f"Approximate remaining {_format_progress_duration(remaining)}; "
            f"Approximate finish {finish:%Y-%m-%d %H:%M:%S}"
        )
    return (
        f"Running — validated {completed}/{total} active segments; {current_text}; "
        f"elapsed {elapsed_text}; {estimate_text}."
    )


def format_workspace_source_model_status(workspace_root: Path) -> str:
    """Return a read-only source-model and calibration label for an existing workspace."""
    manifest_path = workspace_root / "segments" / "segment_manifest.json"
    manifest: dict = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, UnicodeError, json.JSONDecodeError):
            manifest = {}
    calibration = workspace_dose_calibration_status(workspace_root, manifest)
    local_meta = manifest.get(LOCAL_VSM_SOURCE_METADATA_FIELD)
    if calibration.get("source_model_kind") == "local_vsm_6mv_ff" or isinstance(
        local_meta, Mapping
    ):
        variant = str(
            (local_meta.get("model_variant") if isinstance(local_meta, Mapping) else None)
            or calibration.get("model_variant")
            or "unknown"
        )
        return (
            f"Source model: Local 6 MV FF VSM ({variant}, vsm_source_handoff_v1) "
            "— uncalibrated RELATIVE only; DoseUnits = GY RTDOSE blocked"
        )
    if calibration.get("absolute_dose_calibrated") is not True:
        return (
            "Source model: Built-in public 6 MV "
            "(uncalibrated RELATIVE only; DoseUnits = GY RTDOSE blocked)"
        )
    return "Source model: Built-in public 6 MV (v5, calibrated)"


def format_existing_segment_progress(
    workspace_root: Path,
    summary: Mapping[str, object] | None,
) -> str:
    if not isinstance(summary, Mapping):
        return (
            "Segment progress unavailable for this workspace. "
            "No version-3 completion state is displayed."
        )
    try:
        schema = validate_segment_execution_summary(summary, require_success=False)
    except (TypeError, ValueError):
        schema = None
    if schema not in {SEGMENT_EXECUTION_SCHEMA_V3, SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}:
        return (
            "Segment progress unavailable for this workspace. "
            "No version-3 completion state is displayed."
        )
    if summary.get("stage_status") == "success":
        if not segment_execution_summary_authorizes_sumtally(workspace_root, summary):
            return (
                "Invalid / incomplete — recorded PHITS completion no longer matches "
                "the current manifest or outputs. Sumtally remains disabled."
            )
    else:
        try:
            validate_segment_progress_for_workspace(workspace_root, summary)
        except (OSError, TypeError, ValueError, WorkspaceRecoveryError):
            return (
                "Segment progress unavailable for this workspace. "
                "The version-3 record does not match the selected workspace."
            )
    display = format_segment_progress(summary, process_active=False)
    if display is None:
        return (
            "Segment progress unavailable for this workspace. "
            "No version-3 completion state is displayed."
        )
    return display


def progress_workspace_matches(selected_root: str, summary_path: Path | None) -> bool:
    if not selected_root.strip() or summary_path is None:
        return False
    try:
        return Path(selected_root).expanduser().resolve() == summary_path.parent.parent.resolve()
    except (OSError, ValueError):
        return False


def stop_available(summary: Mapping | None) -> bool:
    if summary is None:
        return False
    try:
        schema = validate_segment_execution_summary(summary, require_success=False)
    except (TypeError, ValueError):
        return False
    binding = summary.get("execution_binding")
    return bool(schema == SEGMENT_EXECUTION_SCHEMA_V5 and summary.get("stage_status") == "running"
        and summary.get("stop_control_enabled") and summary.get("stop_requested") is None
        and isinstance(binding, Mapping) and not binding.get("retry_unavailable", ["missing"]))


def verified_user_stop(result: StageResult, *, expected_run_id, prior_run_id) -> bool:
    if result.return_code != 4 or result.summary is None:
        return False
    root = result.summary_path.parent.parent
    selected = select_workspace_segment_progress_summary(result.summary, workspace_root=root,
        expected_run_id=expected_run_id, prior_run_id=prior_run_id)
    if selected is None or selected.get("schema_version") != SEGMENT_EXECUTION_SCHEMA_V5 or selected.get("stage_status") != "stopped":
        return False
    return True


def incomplete_plan_for_config(config: GuiConfig) -> dict:
    from dicomxphits.prepare_3dcrt_workspace import ExternalToolPaths
    from dicomxphits.segment_retry import plan_incomplete
    return plan_incomplete(Path(config.workspace_root), ExternalToolPaths(
        config.phits_root_folder, config.phits_executable_path, None))


def incomplete_plan_text(plan: Mapping[str, object]) -> str:
    def identifiers(key):
        return ", ".join(str(value) for value in plan[key]) or "none"
    return (f"Workspace: {plan['workspace_root']}\n\n"
        f"Keep verified completed segments: {identifiers('retained')}\n"
        f"Run incomplete segments: {identifiers('scheduled')}\n"
        f"Skipped: {identifiers('skipped')}\n\n"
        "Incomplete segments restart from the beginning. Retained outputs stay unchanged.\n"
        "Execution rechecks this preview before starting. Continue?")


def summary_succeeded(summary: Mapping[str, object] | None) -> bool:
    if not summary:
        return False
    for key in ("stage_status", "status"):
        value = summary.get(key)
        if isinstance(value, str) and value in {"completed", "success", "prepared"}:
            return True
    return False


def rtdose_execution_succeeded(
    summary: Mapping[str, object] | None,
) -> bool:
    coordinate_validation = (
        summary.get("coordinate_placement_validation")
        if isinstance(summary, Mapping)
        else None
    )
    course_dose = (
        summary.get("course_dose_evidence")
        if isinstance(summary, Mapping)
        else None
    )
    semantic_validation = (
        summary.get("final_semantic_validation")
        if isinstance(summary, Mapping)
        else None
    )
    return bool(
        summary_succeeded(summary)
        and isinstance(coordinate_validation, Mapping)
        and coordinate_validation.get("validated") is True
        and summary.get("course_dose_contract_version")
        == COURSE_DOSE_CONTRACT_VERSION
        and course_dose_evidence_is_current(course_dose)
        and isinstance(semantic_validation, Mapping)
        and semantic_validation.get("course_dose_contract_version")
        == COURSE_DOSE_CONTRACT_VERSION
    )


def rtdose_preparation_succeeded(
    summary: Mapping[str, object] | None,
) -> bool:
    course_dose = (
        summary.get("course_dose_evidence")
        if isinstance(summary, Mapping)
        else None
    )
    return bool(
        summary_succeeded(summary)
        and isinstance(summary, Mapping)
        and isinstance(summary.get("rtdose_placement"), Mapping)
        and summary.get("course_dose_contract_version")
        == COURSE_DOSE_CONTRACT_VERSION
        and course_dose_evidence_is_current(course_dose)
    )


def _current_sumtally_binding(
    workspace_root: Path,
    *,
    require_combined_error: bool = False,
) -> dict[str, object] | None:
    generation = read_summary(
        workspace_root / stage_by_key("generate_sumtally").summary_relative_path
    )
    execution = read_summary(
        workspace_root / stage_by_key("run_sumtally").summary_relative_path
    )
    if (
        not isinstance(generation, Mapping)
        or not isinstance(execution, Mapping)
        or generation.get("stage_status") != "success"
        or execution.get("stage_status") != "success"
    ):
        return None
    manifest_path = workspace_root / "segments" / "segment_manifest.json"
    current_manifest = read_summary(manifest_path)
    if (
        not isinstance(current_manifest, dict)
        or "summary_error" in current_manifest
    ):
        return None
    if generation.get("manifest_sha256") != manifest_sha256(current_manifest):
        return None
    try:
        from dicomxphits.workspace_recovery import validate_research_exception_marker
        validate_research_exception_marker(workspace_root, generation.get("research_exception"))
        validate_research_exception_marker(workspace_root, execution.get("research_exception"))
    except (OSError, ValueError, TypeError, KeyError):
        return None
    matching_fields = (
        "manifest_sha256",
        "sum_input_sha256",
        "sumtally_input_sha256",
    )
    if any(
        not generation.get(field)
        or generation.get(field) != execution.get(field)
        for field in matching_fields
    ):
        return None
    if (
        generation.get("sumtally_normalization")
        != ACTIVE_TREATMENT_SUMTALLY_NORMALIZATION
        or execution.get("sumtally_normalization")
        != generation.get("sumtally_normalization")
    ):
        return None
    generation_normalization = generation.get("sumtally_normalization_evidence")
    if (
        not isinstance(generation_normalization, Mapping)
        or execution.get("sumtally_normalization_evidence")
        != generation_normalization
    ):
        return None
    dependency_evidence: dict[str, object] = {}
    for field in ("segment_output_evidence", "wrapper_include_evidence"):
        generation_evidence = generation.get(field)
        if (
            not isinstance(generation_evidence, list)
            or execution.get(field) != generation_evidence
        ):
            return None
        dependency_evidence[field] = generation_evidence
    if execution.get("expected_sumtally_output_updated_by_run") is not True:
        return None
    output_sha256 = execution.get("expected_sumtally_output_sha256")
    if not isinstance(output_sha256, str) or not output_sha256:
        return None
    if require_combined_error:
        from dicomxphits.structure_relative_error import (
            PAIR_SCHEMA_VERSION,
            SUPPORTED_PAIR_SEMANTICS,
            reject_supplemental_receipt_with_direct_evidence,
        )

        pair_evidence = execution.get("combined_relative_error_evidence")
        if isinstance(pair_evidence, Mapping):
            try:
                reject_supplemental_receipt_with_direct_evidence(workspace_root)
            except Exception:
                return None
        else:
            try:
                from dicomxphits.sumtally_relative_error_recovery import (
                    resolved_combined_relative_error_evidence,
                )

                pair_evidence, _receipt_sha256 = (
                    resolved_combined_relative_error_evidence(workspace_root)
                )
            except Exception:
                return None
        if (
            not isinstance(pair_evidence, Mapping)
            or pair_evidence.get("schema_version") != PAIR_SCHEMA_VERSION
            or pair_evidence.get("semantics") not in SUPPORTED_PAIR_SEMANTICS
            or pair_evidence.get("validated") is not True
            or pair_evidence.get("dose_sha256") != output_sha256
            or pair_evidence.get("sum_input_sha256")
            != generation.get("sum_input_sha256")
            or not isinstance(pair_evidence.get("error_sha256"), str)
            or not pair_evidence.get("error_sha256")
            or not isinstance(pair_evidence.get("mesh_geometry_sha256"), str)
            or not pair_evidence.get("mesh_geometry_sha256")
            or not isinstance(pair_evidence.get("pair_metadata_sha256"), str)
            or not pair_evidence.get("pair_metadata_sha256")
            or not isinstance(pair_evidence.get("cell_count"), int)
            or isinstance(pair_evidence.get("cell_count"), bool)
            or pair_evidence.get("cell_count", 0) <= 0
            or not all(
                isinstance(pair_evidence.get(field), str)
                and bool(pair_evidence.get(field))
                for field in ("dose_path", "error_path")
            )
        ):
            return None
    return {
        "manifest_sha256": generation["manifest_sha256"],
        "sum_input_sha256": generation["sum_input_sha256"],
        "sumtally_input_sha256": generation["sumtally_input_sha256"],
        **dependency_evidence,
        "sumtally_normalization": generation["sumtally_normalization"],
        "sumtally_output_sha256": output_sha256,
        "sumtally_normalization_evidence": generation_normalization,
    }


def _prepare_matches_current_sumtally(
    workspace_root: Path,
    preparation: Mapping[str, object],
) -> bool:
    recorded = preparation.get("sumtally_manifest_binding")
    if not isinstance(recorded, Mapping):
        return False
    current = _current_sumtally_binding(workspace_root)
    if current is None:
        return False
    return all(recorded.get(field) == value for field, value in current.items())


def _execution_matches_prepare(
    prepare_path: Path,
    execution: Mapping[str, object],
) -> bool:
    recorded_sha256 = execution.get(RTDOSE_PREPARE_SUMMARY_SHA256_FIELD)
    if not isinstance(recorded_sha256, str) or not recorded_sha256:
        return False
    try:
        return recorded_sha256 == file_sha256(prepare_path)
    except OSError:
        return False


def _execution_output_is_current(
    workspace_root: Path,
    execution: Mapping[str, object],
) -> bool:
    relative_value = execution.get("coordinate_corrected_rtdose_output_relative")
    recorded_sha256 = execution.get("coordinate_corrected_rtdose_output_sha256")
    if (
        execution.get("coordinate_corrected_rtdose_output_exists") is not True
        or not isinstance(relative_value, str)
        or not relative_value.strip()
        or not isinstance(recorded_sha256, str)
        or not recorded_sha256
        or "\\" in relative_value
    ):
        return False
    relative = PurePosixPath(relative_value)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        return False
    root = workspace_root.resolve()
    output = root.joinpath(*relative.parts).resolve()
    try:
        output.relative_to(root)
    except ValueError:
        return False
    if not output.is_file():
        return False
    try:
        return file_sha256(output) == recorded_sha256
    except OSError:
        return False


def rtdose_stage_state(workspace_root: Path) -> str:
    from dicomxphits.segment_preflight import require_finished_preflight
    try:
        from dicomxphits.research_geometry_recovery import RECEIPT_PATH
        if (os.path.lexists(workspace_root / RECEIPT_PATH)
                or os.path.lexists(workspace_root / "analysis/segment_execution_summary.json")):
            validate_segment_execution_for_downstream(
                workspace_root,
                read_summary(workspace_root / "segments/segment_manifest.json") or {},
                read_summary(workspace_root / "analysis/segment_execution_summary.json"),
            )
        else:
            require_finished_preflight(workspace_root)
    except (OSError, TypeError, ValueError):
        return RTDOSE_PHITS_INCOMPLETE
    prepare_path = (
        workspace_root / stage_by_key("prepare_rtdose").summary_relative_path
    )
    preparation = read_summary(prepare_path)
    if not rtdose_preparation_succeeded(preparation):
        return RTDOSE_NOT_PREPARED
    assert isinstance(preparation, Mapping)
    if not _prepare_matches_current_sumtally(workspace_root, preparation):
        return RTDOSE_NOT_PREPARED

    execution = read_summary(
        workspace_root / stage_by_key("run_rtdose").summary_relative_path
    )
    if (
        rtdose_execution_succeeded(execution)
        and isinstance(execution, Mapping)
        and _execution_matches_prepare(prepare_path, execution)
        and rtdose_plan_evidence_is_current(workspace_root, execution)
        and _execution_output_is_current(workspace_root, execution)
    ):
        return RTDOSE_COMPLETED
    return RTDOSE_PREPARED


def rtdose_action_enabled(
    stage_key: str,
    state: str,
    *,
    allow_overwrite: bool = False,
) -> bool:
    if state == RTDOSE_PHITS_INCOMPLETE and stage_key in {
        "generate_sumtally", "run_sumtally", "prepare_rtdose", "run_rtdose", "recover_rtdose"
    }:
        return False
    if stage_key == "prepare_rtdose":
        return state == RTDOSE_NOT_PREPARED or (
            state in {RTDOSE_PREPARED, RTDOSE_COMPLETED}
            and allow_overwrite
        )
    if stage_key == "run_rtdose":
        return state == RTDOSE_PREPARED
    return True


def successful_nav_status(stage_key: str) -> str:
    if stage_key == "prepare_rtdose":
        return "Prepared"
    if stage_key == "generate_sumtally":
        return "Generated"
    return "Completed"


def rtdose_nav_status(state: str) -> str:
    if state == RTDOSE_PHITS_INCOMPLETE:
        return "PHITS incomplete"
    if state == RTDOSE_COMPLETED:
        return "Completed"
    if state == RTDOSE_PREPARED:
        return "Prepared"
    return "Not run"


def validation_nav_status(stage_key: str, *, rtdose_state: str) -> str:
    if stage_key in {"prepare_rtdose", "run_rtdose"}:
        if rtdose_state == RTDOSE_COMPLETED:
            return "Completed"
        if rtdose_state == RTDOSE_PREPARED:
            return "Prepared"
    return "Validation failed"


def run_stage(
    config: GuiConfig,
    stage_key: str,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    public_tree: Path | None = None,
    control_client=None,
) -> StageResult:
    spec = stage_by_key(stage_key)
    workspace = validate_stage(config, spec, public_tree=public_tree)
    command = build_stage_command(config, spec)
    if spec.key == "run_ct2phits":
        cwd = _resolved_path(config, "rtphits_root")
    else:
        cwd = workspace if workspace.exists() else workspace.parent
    adapter = control_client.run if stage_key == "run_segments" and control_client is not None else runner
    result = adapter(command, cwd=cwd, capture_output=True, text=True, shell=False)
    summary_path = workspace / spec.summary_relative_path
    if stage_key == "run_segments" and result.returncode == 5:
        from dicomxphits.segment_preflight import RELATIVE_PATH
        summary_path = workspace / RELATIVE_PATH
    return StageResult(
        stage_key=stage_key,
        command=command,
        return_code=result.returncode,
        summary_path=summary_path,
        summary=read_summary(summary_path),
        stdout=result.stdout or "",
        stderr=result.stderr or "",
    )


def run_workspace_recovery(
    config: GuiConfig,
    inspection: WorkspaceRecoveryInspection,
    *,
    stage_runner: Callable[[GuiConfig, str], StageResult] = run_stage,
    progress: Callable[[str, StageResult | None], None] | None = None,
) -> tuple[StageResult, ...]:
    """Run only the inspected downstream suffix; never prepare or run PHITS."""

    if not inspection.can_create_rtdose:
        raise WorkspaceRecoveryError("The selected workspace is not ready for RT Dose recovery.")
    if any(
        key in {"run_ct2phits", "prepare_workspace", "run_segments"}
        for key in inspection.stage_sequence
    ):
        raise WorkspaceRecoveryError("Recovery attempted to include an expensive upstream stage.")
    configured_workspace = Path(config.workspace_root).expanduser().resolve()
    if configured_workspace != inspection.workspace_root.resolve():
        raise WorkspaceRecoveryError(
            "The workspace selection changed after inspection; inspect the "
            "selected workspace again before creating DICOM RT Dose."
        )
    current_inspection = inspect_existing_workspace(inspection.workspace_root)
    if (
        current_inspection.state != inspection.state
        or current_inspection.next_stage != inspection.next_stage
        or current_inspection.stage_sequence != inspection.stage_sequence
        or current_inspection.phits_reusable != inspection.phits_reusable
    ):
        raise WorkspaceRecoveryError(
            "The workspace changed after inspection; inspect it again before "
            "creating DICOM RT Dose."
        )
    if not current_inspection.can_create_rtdose:
        raise WorkspaceRecoveryError(
            "The workspace is no longer ready for RT Dose recovery; inspect it again."
        )
    preserve_downstream_for_recovery(
        current_inspection.workspace_root,
        stage_sequence=current_inspection.stage_sequence,
    )
    recovery_config = replace(config, allow_overwrite=False)
    results: list[StageResult] = []
    for stage_key in current_inspection.stage_sequence:
        if progress is not None:
            progress(stage_key, None)
        result = stage_runner(recovery_config, stage_key)
        results.append(result)
        if progress is not None:
            progress(stage_key, result)
        status = _stage_status(result)
        if result.return_code != 0 or status not in {"completed", "success", "prepared"}:
            reason = ""
            if result.summary and isinstance(result.summary.get("failure_reason"), str):
                reason = str(result.summary["failure_reason"]).strip()
            raise WorkspaceRecoveryError(
                f"{stage_by_key(stage_key).label} stopped: "
                f"{reason or result.stderr.strip() or status}"
            )
    return tuple(results)


def _base_default_values() -> dict[str, str]:
    values = {
        "tool_profile_mode": TOOL_PROFILE_STANDARD,
        "phits_installation_folder": "",
        "source_rtplan_path": "",
        "ct_dicom_root": "",
        "rtphits_root": "",
        "ct2phits_workspace_root": "",
        "ct_series_instance_uid": "",
        "ct_coarse_x": str(CT2PHITS_COARSE_GRAINING[0]),
        "ct_coarse_y": str(CT2PHITS_COARSE_GRAINING[1]),
        "ct_coarse_z": str(CT2PHITS_COARSE_GRAINING[2]),
        "ct2phits_timeout_seconds": f"{DEFAULT_CT2PHITS_TIMEOUT_SECONDS:g}",
        "ct2phits_hu_table": DEFAULT_CT2PHITS_HU_TABLE,
        "ct_material_optimization": CT_MATERIAL_OPTIMIZATION_NONE,
        "rtplan_path": "",
        "workspace_root": "",
        "existing_ct2phits_workspace_root": "",
        "phits_root_folder": "",
        "phits_executable_path": "",
        "phits2dicom_executable_path": "",
        "rtdose_template_dicom": str(
            public_root() / "templates" / "phits2dicom_rtdose_template.dcm"
        ),
        "ct_reference_dicom": "",
        "machine_config_path": "",
        "calculation_config_path": "",
        "ct_datfiles_root": "",
        "geometry_mode": GEOMETRY_MODE_RECTANGULAR_3DCRT,
        **RUNTIME_SETTING_DEFAULTS,
    }
    values.update({name: "" for name in CUSTOM_TOOL_SETTING_FIELDS.values()})
    values[CUSTOM_WORKSPACE_SETTING_FIELD] = ""
    return values


def gui_defaults_path(
    *,
    platform_name: str | None = None,
    environment: Mapping[str, str] | None = None,
) -> Path:
    environment = os.environ if environment is None else environment
    env_path = environment.get(GUI_DEFAULTS_ENV_VAR)
    if env_path:
        return Path(env_path).expanduser()
    effective_platform = os.name if platform_name is None else platform_name
    if effective_platform == "nt":
        local_app_data = str(environment.get("LOCALAPPDATA", "")).strip()
        if local_app_data:
            return (
                Path(local_app_data).expanduser()
                / "dicomxphits"
                / GUI_DEFAULTS_FILE_NAME
            )
        return (
            Path.home()
            / "AppData"
            / "Local"
            / "dicomxphits"
            / GUI_DEFAULTS_FILE_NAME
        )
    return public_root() / "config" / GUI_DEFAULTS_FILE_NAME


def _read_gui_settings(defaults_path: Path | None = None) -> dict[str, object]:
    path = defaults_path or gui_defaults_path()
    try:
        with path.open("r", encoding="utf-8-sig") as stream:
            data = json.load(stream)
    except (FileNotFoundError, UnicodeDecodeError, json.JSONDecodeError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _default_values(defaults_path: Path | None = None) -> dict[str, str]:
    values = _base_default_values()
    data = _read_gui_settings(defaults_path)
    for key in PERSISTED_GUI_FIELDS:
        value = data.get(key)
        if isinstance(value, str):
            values[key] = value
    for key, default in RUNTIME_SETTING_DEFAULTS.items():
        values[key] = _normalized_runtime_setting(
            values.get(key), field_name=key
        ) or default
    if values["geometry_mode"] not in GEOMETRY_MODES:
        values["geometry_mode"] = GEOMETRY_MODE_RECTANGULAR_3DCRT
    stored_mode = data.get("tool_profile_mode")
    if stored_mode not in TOOL_PROFILE_MODES:
        has_legacy_tool_paths = any(
            str(values[name]).strip()
            for name in (
                "rtphits_root",
                "phits_root_folder",
                "phits_executable_path",
                "phits2dicom_executable_path",
            )
        )
        if has_legacy_tool_paths and standard_profile_matches_values(values):
            values["tool_profile_mode"] = TOOL_PROFILE_STANDARD
            values["phits_installation_folder"] = values["phits_root_folder"]
        elif has_legacy_tool_paths:
            values["tool_profile_mode"] = TOOL_PROFILE_CUSTOM
        else:
            values["tool_profile_mode"] = TOOL_PROFILE_STANDARD
    if (
        values["tool_profile_mode"] == TOOL_PROFILE_STANDARD
        and not values["phits_installation_folder"].strip()
        and values["phits_root_folder"].strip()
    ):
        values["phits_installation_folder"] = values["phits_root_folder"]
    if values["tool_profile_mode"] == TOOL_PROFILE_CUSTOM:
        for name, custom_name in CUSTOM_TOOL_SETTING_FIELDS.items():
            if not values[custom_name].strip():
                values[custom_name] = values[name]
            values[name] = values[custom_name]
    if (
        values["tool_profile_mode"] == TOOL_PROFILE_STANDARD
        and values["phits_installation_folder"].strip()
    ):
        values.update(resolve_tool_profile(values).values())
    values["ct_material_optimization"] = _normalized_ct_material_optimization(
        values.get("ct_material_optimization")
    )
    values["ct2phits_hu_table"] = _normalized_hu_table_setting(
        values.get("ct2phits_hu_table"),
        rtphits_root=values["rtphits_root"],
    )
    return values


def preserve_tool_profile_mode_values(
    current_values: Mapping[str, str],
    *,
    previous_mode: str,
    selected_mode: str,
) -> dict[str, str]:
    updated = dict(current_values)
    if previous_mode == TOOL_PROFILE_CUSTOM:
        for name, custom_name in CUSTOM_TOOL_SETTING_FIELDS.items():
            updated[custom_name] = str(current_values.get(name, ""))
        updated[CUSTOM_WORKSPACE_SETTING_FIELD] = str(
            current_values.get("ct2phits_workspace_root", "")
        )
    if selected_mode == TOOL_PROFILE_CUSTOM:
        for name, custom_name in CUSTOM_TOOL_SETTING_FIELDS.items():
            updated[name] = str(updated.get(custom_name, ""))
        updated["ct2phits_workspace_root"] = str(
            updated.get(CUSTOM_WORKSPACE_SETTING_FIELD, "")
        )
    updated["tool_profile_mode"] = selected_mode
    return updated


def bind_tool_profile_revalidation(
    variables: Mapping[str, object],
    callback: Callable[..., None],
) -> None:
    for name in TOOL_PROFILE_EDITABLE_FIELDS:
        variable = variables[name]
        trace_add = getattr(variable, "trace_add")
        trace_add("write", callback)


def _browse_directories(defaults_path: Path | None = None) -> dict[str, str]:
    data = _read_gui_settings(defaults_path)
    raw = data.get("browse_directories")
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): value
        for key, value in raw.items()
        if isinstance(key, str) and isinstance(value, str)
    }


def _save_gui_settings(
    values: Mapping[str, str],
    browse_directories: Mapping[str, str],
    defaults_path: Path | None = None,
) -> Path:
    path = defaults_path or gui_defaults_path()
    previous = _read_gui_settings(path)
    payload: dict[str, object] = {
        "settings_version": GUI_SETTINGS_VERSION,
        "browse_directories": {
            key: value
            for key, value in sorted(browse_directories.items())
            if isinstance(key, str) and isinstance(value, str)
        },
    }
    for key in PERSISTED_GUI_FIELDS:
        value = values.get(key)
        if key in RUNTIME_SETTING_DEFAULTS:
            normalized = _normalized_runtime_setting(value, field_name=key)
            if normalized is None:
                normalized = _normalized_runtime_setting(
                    previous.get(key), field_name=key
                )
            payload[key] = normalized or RUNTIME_SETTING_DEFAULTS[key]
        elif key == "ct_material_optimization":
            payload[key] = _normalized_ct_material_optimization(value)
        elif key == "ct2phits_hu_table":
            payload[key] = _normalized_hu_table_setting(
                value,
                rtphits_root="",
            )
        elif isinstance(value, str):
            payload[key] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.stem + ".tmp.local.json")
    try:
        temporary.write_text(
            json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )
        temporary.replace(path)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            # The temporary name remains covered by config/*.local.json.
            pass
    return path


def _save_browse_history(
    browse_directories: Mapping[str, str],
    defaults_path: Path | None = None,
) -> Path:
    path = defaults_path or gui_defaults_path()
    return _save_gui_settings(_default_values(path), browse_directories, path)


def browse_initial_directory(
    field_name: str,
    values: Mapping[str, str],
    browse_directories: Mapping[str, str],
) -> Path:
    def nearest_existing_directory(candidate: Path) -> Path | None:
        if candidate.is_dir():
            return candidate
        for parent in candidate.parents:
            if parent.is_dir():
                return parent
        return None

    remembered = str(browse_directories.get(field_name, "")).strip()
    if remembered:
        candidate = Path(remembered).expanduser()
        existing = nearest_existing_directory(candidate)
        if existing is not None:
            return existing
    current = str(values.get(field_name, "")).strip()
    if current:
        candidate = Path(current).expanduser()
        existing = nearest_existing_directory(candidate)
        if existing is not None:
            return existing
    return public_root()


def remember_browse_directory(
    field_name: str,
    selected: str | Path,
    *,
    selected_is_directory: bool,
    browse_directories: MutableMapping[str, str],
    remember_parent: bool = False,
) -> None:
    path = Path(selected).expanduser()
    directory = path if selected_is_directory else path.parent
    if remember_parent:
        directory = directory.parent
    browse_directories[field_name] = str(directory)


def _safe_case_stem(rtplan_path: str | Path) -> str:
    stem = Path(rtplan_path).stem.strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("._-")
    return (cleaned or "phantom-case")[:64]


def workspace_path_from_parent(
    parent: str | Path,
    rtplan_path: str | Path,
    field_name: str,
) -> Path:
    suffixes = {
        "ct2phits_workspace_root": "ct2phits",
        "workspace_root": "3dcrt",
    }
    try:
        suffix = suffixes[field_name]
    except KeyError as exc:
        raise ValueError(f"unsupported workspace field: {field_name}") from exc
    return Path(parent).expanduser() / f"{_safe_case_stem(rtplan_path)}-{suffix}"


def suggest_case_paths(
    rtplan_path: str | Path,
    *,
    rtphits_root: str | Path | None = None,
    workspace_parent: str | Path | None = None,
) -> dict[str, str]:
    plan = Path(rtplan_path).expanduser()
    suggestions = {"ct_dicom_root": str(plan.parent)}
    if rtphits_root and str(rtphits_root).strip():
        suggestions["ct2phits_workspace_root"] = str(
            workspace_path_from_parent(
                Path(rtphits_root).expanduser() / "work",
                plan,
                "ct2phits_workspace_root",
            )
        )
    if workspace_parent and str(workspace_parent).strip():
        suggestions["workspace_root"] = str(
            workspace_path_from_parent(workspace_parent, plan, "workspace_root")
        )
    return suggestions


def apply_case_path_suggestions(
    current_values: Mapping[str, str],
    suggestions: Mapping[str, str],
    *,
    tool_profile_mode: str,
) -> dict[str, str]:
    updated = dict(current_values)
    for name, suggestion in suggestions.items():
        if (
            name == "ct2phits_workspace_root"
            and tool_profile_mode == TOOL_PROFILE_STANDARD
        ):
            updated[name] = suggestion
        elif not str(updated.get(name, "")).strip():
            updated[name] = suggestion
    return updated


def ct2phits_handoff_values(
    workspace_root: Path,
    summary: Mapping[str, object] | None,
    *,
    require_files: bool = True,
) -> dict[str, str]:
    if not summary or summary.get("status") != "completed":
        raise GuiValidationError("CT2PHITS summary does not report completion")
    workspace = workspace_root.expanduser().resolve()
    handoff = {
        "rtplan_path": workspace / "RTPLAN.dcm",
        "ct_reference_dicom": workspace / "CT" / "CT000001.dcm",
        "ct_datfiles_root": workspace / "DATfiles",
    }
    if require_files:
        missing = [
            key
            for key, path in handoff.items()
            if not (path.is_dir() if key == "ct_datfiles_root" else path.is_file())
        ]
        if missing:
            raise GuiValidationError(
                "Completed CT2PHITS handoff is missing: " + ", ".join(missing)
            )
    return {key: str(path) for key, path in handoff.items()}


def apply_existing_handoff_state(
    handoff: Mapping[str, str] | None,
    *,
    set_value: Callable[[str, str], None],
    set_verified: Callable[[bool], None],
    set_manual: Callable[[bool], None],
    set_status: Callable[[str], None],
) -> bool:
    """Apply one complete handoff or clear all state from the prior case."""

    fields = ("rtplan_path", "ct_reference_dicom", "ct_datfiles_root")
    if handoff is None or any(not str(handoff.get(name) or "").strip() for name in fields):
        for name in fields:
            set_value(name, "")
        set_verified(False)
        set_manual(False)
        set_status("Select one CT2PHITS workspace")
        return False
    for name in fields:
        set_value(name, str(handoff[name]))
    set_verified(True)
    set_manual(False)
    set_status("Verified existing handoff")
    return True


def clear_new_case_handoff_state(
    *,
    set_value: Callable[[str, str], None],
    set_verified: Callable[[bool], None],
    set_manual: Callable[[bool], None],
    set_status: Callable[[str], None],
) -> None:
    """Remove every frozen existing-case handoff before starting a new case."""

    apply_existing_handoff_state(
        None,
        set_value=set_value,
        set_verified=set_verified,
        set_manual=set_manual,
        set_status=set_status,
    )
    set_value("existing_ct2phits_workspace_root", "")


def clear_handoff_for_workspace_change(
    previous_workspace: Path | None,
    current_workspace: Path,
    *,
    set_value: Callable[[str, str], None],
    set_verified: Callable[[bool], None],
    set_manual: Callable[[bool], None],
    set_status: Callable[[str], None],
) -> bool:
    """Clear case-bound handoff state before inspecting a different workspace."""

    if (
        previous_workspace is not None
        and previous_workspace.resolve() == current_workspace.resolve()
    ):
        return False
    clear_new_case_handoff_state(
        set_value=set_value,
        set_verified=set_verified,
        set_manual=set_manual,
        set_status=set_status,
    )
    return True


def _ct2phits_handoff_from_result(result: StageResult) -> dict[str, str]:
    return ct2phits_handoff_values(result.summary_path.parent, result.summary)


def _stage_status(result: StageResult) -> str:
    if result.summary:
        if result.summary.get("summary_error"):
            return "invalid_summary"
        for key in ("stage_status", "status"):
            value = result.summary.get(key)
            if isinstance(value, str) and value:
                return value
    return "completed" if result.return_code == 0 else f"return_code={result.return_code}"


def _friendly_exception(spec: StageSpec, exc: Exception) -> str:
    if isinstance(exc, FileNotFoundError):
        return (
            f"{spec.label} could not start because a required command or file was not "
            "found. Review the saved tool settings and the selected paths."
        )
    return str(exc)


def _friendly_stage_failure(spec: StageSpec, message: str) -> str:
    if (
        spec.key == "prepare_rtdose"
        and "sumtally_generation_summary.json" in message
        and ("No such file" in message or "not found" in message.casefold())
    ):
        return (
            "The Sumtally generation record is missing. Open the existing 3D-CRT "
            "case so the GUI can verify whether the PHITS results are reusable, "
            "then use Create DICOM RT Dose to rebuild only the required downstream stages."
        )
    return message


def _build_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, scrolledtext, simpledialog, ttk
    from dicomxphits.gui_dialogs import GuiMessages

    colors = {
        "navy": "#071A2B",
        "deep": "#061521",
        "surface": "#0B2740",
        "surface_alt": "#0D3151",
        "blue": "#0C4A8A",
        "cyan": "#2EA8FF",
        "text": "#F4F8FC",
        "muted": "#A9BED1",
        "line": "#264A67",
        "success": "#45D483",
        "warning": "#F7C85A",
        "error": "#FF6B72",
    }

    root = tk.Tk()
    root.title("dicomxphits 3D-CRT Workflow")
    root.geometry("1360x820")
    root.minsize(1120, 720)
    root.configure(background=colors["navy"])
    messagebox = GuiMessages(root, colors)
    try:
        root.state("zoomed")
    except tk.TclError:
        pass

    def open_project_website_from_help() -> None:
        try:
            request_project_website()
        except Exception as exc:
            messagebox.showerror(
                "Web site",
                f"The project Web site could not be opened.\n\n{exc}",
            )

    menu_bar = tk.Menu(root)
    help_menu = tk.Menu(menu_bar, tearoff=False)
    help_menu.add_command(
        label="Web site",
        command=open_project_website_from_help,
    )
    help_menu.add_command(
        label="About",
        command=lambda: messagebox.showinfo("About dicomxphits", project_about_text()),
    )
    menu_bar.add_cascade(label="Help", menu=help_menu)
    root.configure(menu=menu_bar)

    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("App.TFrame", background=colors["navy"])
    style.configure("Header.TFrame", background=colors["deep"])
    style.configure("Sidebar.TFrame", background=colors["deep"])
    style.configure("Content.TFrame", background=colors["navy"])
    style.configure("Surface.TFrame", background=colors["surface"])
    style.configure("AltSurface.TFrame", background=colors["surface_alt"])
    style.configure(
        "TLabel",
        background=colors["navy"],
        foreground=colors["text"],
        font=("Segoe UI", 10),
    )
    style.configure(
        "Title.TLabel",
        background=colors["deep"],
        foreground=colors["text"],
        font=("Segoe UI Semibold", 17),
    )
    style.configure(
        "PageTitle.TLabel",
        background=colors["navy"],
        foreground=colors["text"],
        font=("Segoe UI Semibold", 22),
    )
    style.configure(
        "Heading.TLabel",
        background=colors["surface"],
        foreground=colors["cyan"],
        font=("Segoe UI Semibold", 12),
    )
    style.configure(
        "Surface.TLabel",
        background=colors["surface"],
        foreground=colors["text"],
        font=("Segoe UI", 10),
    )
    style.configure(
        "Muted.TLabel",
        background=colors["navy"],
        foreground=colors["muted"],
        font=("Segoe UI", 9),
    )
    style.configure(
        "SurfaceMuted.TLabel",
        background=colors["surface"],
        foreground=colors["muted"],
        font=("Segoe UI", 9),
    )
    style.configure(
        "AltSurface.TLabel",
        background=colors["surface_alt"],
        foreground=colors["text"],
        font=("Segoe UI", 10),
    )
    style.configure(
        "AltSurfaceMuted.TLabel",
        background=colors["surface_alt"],
        foreground=colors["muted"],
        font=("Segoe UI", 9),
    )
    style.configure(
        "NavTitle.TLabel",
        background=colors["deep"],
        foreground=colors["text"],
        font=("Segoe UI Semibold", 15),
    )
    style.configure(
        "NavStatus.TLabel",
        background=colors["deep"],
        foreground=colors["muted"],
        font=("Segoe UI", 9),
    )
    style.configure(
        "TEntry",
        fieldbackground=colors["deep"],
        foreground=colors["text"],
        insertcolor=colors["text"],
        bordercolor=colors["line"],
        lightcolor=colors["cyan"],
        darkcolor=colors["line"],
        padding=(8, 7),
    )
    style.map(
        "TEntry",
        fieldbackground=[("readonly", colors["surface_alt"])],
        foreground=[("readonly", colors["muted"])],
        bordercolor=[("focus", colors["cyan"])],
    )
    style.configure(
        "TCombobox",
        fieldbackground=colors["deep"],
        background=colors["surface_alt"],
        foreground=colors["text"],
        arrowcolor=colors["cyan"],
        bordercolor=colors["line"],
        padding=(8, 7),
    )
    style.configure(
        "TButton",
        background=colors["surface_alt"],
        foreground=colors["text"],
        bordercolor=colors["line"],
        padding=(12, 8),
        font=("Segoe UI Semibold", 10),
    )
    style.map(
        "TButton",
        background=[("active", colors["blue"]), ("disabled", colors["surface"])],
        foreground=[("disabled", colors["muted"])],
        bordercolor=[("focus", colors["cyan"])],
    )
    style.configure(
        "Primary.TButton",
        background="#168FF2",
        foreground=colors["text"],
        bordercolor="#168FF2",
        padding=(20, 10),
        font=("Segoe UI Semibold", 11),
    )
    style.map(
        "Primary.TButton",
        background=[("active", colors["cyan"]), ("disabled", colors["surface_alt"])],
        foreground=[("disabled", colors["muted"])],
    )
    style.configure(
        "Nav.TButton",
        background=colors["deep"],
        foreground=colors["muted"],
        borderwidth=0,
        anchor="w",
        padding=(18, 12),
        font=("Segoe UI Semibold", 11),
    )
    style.configure(
        "NavActive.TButton",
        background=colors["blue"],
        foreground=colors["text"],
        bordercolor=colors["cyan"],
        anchor="w",
        padding=(18, 12),
        font=("Segoe UI Semibold", 11),
    )
    style.map("Nav.TButton", background=[("active", colors["surface_alt"])])
    style.map("NavActive.TButton", background=[("active", colors["blue"])])
    style.configure(
        "TCheckbutton",
        background=colors["surface"],
        foreground=colors["text"],
        font=("Segoe UI", 10),
        focuscolor=colors["cyan"],
    )
    style.map("TCheckbutton", background=[("active", colors["surface"])])
    style.configure(
        "CTPreview.TLabel", background=colors["navy"],
        foreground=colors["text"], font=("Segoe UI", 10),
    )
    style.configure(
        "CTPreview.TCheckbutton", background=colors["navy"],
        foreground=colors["text"], font=("Segoe UI", 10),
    )
    style.map("CTPreview.TCheckbutton", background=[("active", colors["navy"])])
    style.configure(
        "CTPreview.TLabelframe", background=colors["surface"],
        bordercolor=colors["line"],
    )
    style.configure(
        "CTPreview.TLabelframe.Label", background=colors["surface"],
        foreground=colors["cyan"], font=("Segoe UI Semibold", 11),
    )

    defaults = _default_values()
    values = {name: tk.StringVar(value=value) for name, value in defaults.items()}
    browse_directories = _browse_directories()
    overwrite = tk.BooleanVar(value=False)
    confirmed_non_patient_phantom = tk.BooleanVar(value=False)
    applied_ct_volume = None
    applied_ct_bounds: ClipBounds | None = None
    ct_clipping_status = tk.StringVar(value="Clipping: complete source volume")
    manual_handoff = tk.BooleanVar(value=False)
    verified_handoff_available = tk.BooleanVar(value=False)
    existing_case_mode = tk.BooleanVar(value=False)
    handoff_status = tk.StringVar(value="Not generated")
    recovery_status = tk.StringVar(
        value="Open an existing 3D-CRT workspace to inspect reusable results."
    )
    final_rtdose_output = tk.StringVar(value="")
    tool_profile_status = tk.StringVar(value="Not validated")
    phits_progress_status = tk.StringVar(value="Not running")
    from dicomxphits.research_geometry_gui import RESEARCH_NOTICE, ResearchGeometryReview
    from dicomxphits.research_geometry_recovery import RECEIPT_PATH as GEOMETRY_RECEIPT_PATH
    from dicomxphits import research_partial_rtdose as partial_export
    from dicomxphits.research_partial_tally import has_partial_tally_candidate
    research_status = tk.StringVar(value="Research geometry acceptance has not been requested.")
    partial_export_status = tk.StringVar(value="")
    research_generation = 0
    research_verified_workspace = None
    research_rtdose_state = RTDOSE_PHITS_INCOMPLETE
    from dicomxphits.phits_observation import Presentation
    observation_presentation = Presentation()
    phits_observation_status = tk.StringVar(value="Observation unavailable: no owned active segment.")
    structure_rtstruct_path = tk.StringVar(value="")
    structure_roi_number_value = tk.StringVar(value="")
    structure_result_status = tk.StringVar(
        value=(
            "Unavailable until verified Sumtally success and an explicit "
            "evaluation request."
        )
    )
    structure_frame = None
    structure_evaluation_guard = StructureEvaluationRequestGuard()
    structure_evidence_guard = StructureEvidenceReadinessGuard()
    execution_guard = StageExecutionGuard()
    action_buttons: dict[str, ttk.Button] = {}
    sumtally_readiness_generation = 0
    sumtally_readiness_active = False
    sumtally_readiness_pending: tuple[int, GuiConfig] | None = None
    sumtally_readiness_closed = False
    recovery_inspection: WorkspaceRecoveryInspection | None = None
    tool_profile_resolution = resolve_tool_profile(defaults)
    active_tool_profile_mode = values["tool_profile_mode"].get()
    tool_profile_update_in_progress = False
    phits_progress_run_id: str | None = None
    phits_progress_prior_run_id: str | None = None
    phits_progress_summary_path: Path | None = None
    phits_progress_anchor_key: tuple[str, str] | None = None
    phits_progress_anchor_elapsed = 0.0
    phits_progress_anchor_monotonic = 0.0
    phits_progress_validation_summary: Mapping[str, object] | None = None
    phits_progress_validation_accepted = False
    workspace_selection_controls = []
    phits_control = None
    phits_stop_sent = False
    phits_cancel_sent = False
    phits_preflight = None
    from dicomxphits.segment_preflight import ReceiptTracker
    phits_preflight_tracker = ReceiptTracker()
    phits_stop_status = tk.StringVar(value="Stop unavailable until an owned retry-capable run starts.")

    def values_snapshot() -> dict[str, str]:
        return {name: variable.get() for name, variable in values.items()}

    def current_rtdose_state() -> str:
        workspace = values["workspace_root"].get().strip()
        if not workspace:
            return RTDOSE_NOT_PREPARED
        selected = Path(workspace).expanduser().resolve()
        if os.path.lexists(selected / GEOMETRY_RECEIPT_PATH):
            return research_rtdose_state if research_verified_workspace == selected else RTDOSE_PHITS_INCOMPLETE
        return rtdose_stage_state(Path(workspace).expanduser())

    def current_structure_evaluation_inputs() -> tuple[str, ...]:
        return (
            values["workspace_root"].get().strip(),
            structure_rtstruct_path.get().strip(),
            structure_roi_number_value.get().strip(),
            values["rtplan_path"].get().strip(),
            values["ct_reference_dicom"].get().strip(),
        )

    def invalidate_structure_evaluation_result(message: str) -> None:
        structure_evaluation_guard.invalidate()
        structure_result_status.set(message)

    def current_structure_binding_ready() -> bool:
        workspace_text = values["workspace_root"].get().strip()
        if not workspace_text:
            structure_evidence_guard.invalidate()
            return False
        if execution_guard.active_stage is not None:
            structure_evidence_guard.invalidate()
            return False
        workspace = Path(workspace_text).expanduser()
        from dicomxphits.sumtally_relative_error_recovery import (
            RECEIPT_RELATIVE_PATH,
        )

        if not os.path.lexists(workspace / RECEIPT_RELATIVE_PATH):
            return (
                _current_sumtally_binding(
                    workspace,
                    require_combined_error=True,
                )
                is not None
            )
        key = _structure_evidence_cache_key(workspace)
        cached = structure_evidence_guard.cached(key)
        if cached is not None:
            return cached
        ticket = structure_evidence_guard.begin(key)
        if ticket is None:
            return False

        def finish(ready: bool) -> None:
            current_workspace_text = values["workspace_root"].get().strip()
            if not current_workspace_text:
                structure_evidence_guard.invalidate()
                return
            current_workspace = Path(current_workspace_text).expanduser()
            current_key = _structure_evidence_cache_key(current_workspace)
            structure_evidence_guard.finish(ticket, current_key, ready)
            refresh_action_button_states()

        def worker() -> None:
            try:
                ready = (
                    _current_sumtally_binding(
                        workspace,
                        require_combined_error=True,
                    )
                    is not None
                )
            except Exception:
                ready = False
            root.after(0, lambda: finish(ready))

        threading.Thread(target=worker, daemon=True).start()
        return False

    def stop_button_ready() -> bool:
        return bool(execution_guard.active_stage == "run_segments"
            and phits_control is not None and phits_control.process is not None
            and not phits_stop_sent and phits_progress_validation_accepted
            and progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path)
            and stop_available(phits_progress_validation_summary))

    def cancel_button_ready() -> bool:
        return bool(execution_guard.active_stage == "run_segments"
            and phits_control is not None and phits_control.process is not None
            and not phits_cancel_sent and phits_preflight is not None
            and not phits_preflight["child_committed"]
            and phits_preflight["phase"] in {"preparing", "verifying"}
            and progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path))

    def start_sumtally_readiness() -> None:
        nonlocal sumtally_readiness_active, sumtally_readiness_pending
        if sumtally_readiness_closed or sumtally_readiness_active or sumtally_readiness_pending is None:
            return
        ticket, config = sumtally_readiness_pending
        sumtally_readiness_pending = None
        sumtally_readiness_active = True

        def finish(ready: bool) -> None:
            nonlocal sumtally_readiness_active
            sumtally_readiness_active = False
            if sumtally_readiness_closed:
                return
            if (ticket == sumtally_readiness_generation
                and execution_guard.active_stage is None
                and not existing_case_mode.get()
                and sumtally_readiness_selection(config) == sumtally_readiness_selection(config_from_entries())
                and tool_profile_resolution.ready_for_stage("run_sumtally")):
                button = action_buttons.get("run_sumtally")
                if button is not None:
                    button.state(["!disabled"] if ready else ["disabled"])
            start_sumtally_readiness()

        def worker() -> None:
            try:
                ready = run_action_ready(config, "run_sumtally")
            except Exception:
                ready = False
            if not sumtally_readiness_closed:
                try:
                    root.after(0, lambda: finish(ready))
                except (RuntimeError, tk.TclError):
                    pass  # The owned GUI may have closed while reading evidence.

        threading.Thread(target=worker, daemon=True).start()

    def refresh_action_button_states() -> None:
        nonlocal sumtally_readiness_generation, sumtally_readiness_pending
        sumtally_readiness_generation += 1
        sumtally_readiness_pending = None
        busy = execution_guard.active_stage is not None
        rtdose_state = current_rtdose_state()
        sumtally_ready = current_structure_binding_ready()
        if structure_frame is not None:
            if sumtally_ready:
                structure_frame.grid()
            else:
                structure_frame.grid_remove()
        if rtdose_state == RTDOSE_PHITS_INCOMPLETE or nav_status["rtdose"].get() == "PHITS incomplete":
            nav_status["rtdose"].set(rtdose_nav_status(rtdose_state))
        for stage_key, button in action_buttons.items():
            receipt_present = os.path.lexists(Path(values["workspace_root"].get()).expanduser() / GEOMETRY_RECEIPT_PATH)
            if stage_key in {"accept_geometry", "reread_geometry"}:
                enabled = not busy and bool(values["workspace_root"].get().strip())
                if stage_key == "accept_geometry":
                    enabled = enabled and not receipt_present
            elif stage_key == "research_partial_export":
                workspace_text = values["workspace_root"].get().strip()
                workspace = Path(workspace_text).expanduser()
                candidate = read_summary(workspace / "analysis/segment_execution_summary.json") if workspace_text else None
                existing_export = bool(workspace_text and os.path.lexists(workspace / partial_export.RECEIPT))
                button.configure(text="Verify saved research RT Dose…" if existing_export
                                 else "Export partial tally as research RT Dose…")
                enabled = bool(
                    not busy and workspace_text and values["rtplan_path"].get().strip()
                    and values["ct_reference_dicom"].get().strip()
                    and (existing_export or (
                        has_partial_tally_candidate(candidate)
                        and all(tool_profile_resolution.ready_for_stage(key)
                                for key in ("run_sumtally", "run_rtdose"))
                    ))
                )
            elif stage_key == "stop_segments":
                enabled = stop_button_ready()
            elif stage_key == "cancel_preparation":
                enabled = cancel_button_ready()
            elif stage_key == "retry_segments":
                candidate = read_summary(Path(values["workspace_root"].get()) / "analysis/segment_execution_summary.json")
                enabled = bool(not busy and tool_profile_resolution.ready_for_stage("run_segments")
                    and isinstance(candidate, Mapping)
                    and candidate.get("schema_version") in {SEGMENT_EXECUTION_SCHEMA_V4, SEGMENT_EXECUTION_SCHEMA_V5}
                    and isinstance(candidate.get("execution_binding"), Mapping)
                    and not candidate["execution_binding"].get("retry_unavailable", ["missing"])
                    and candidate.get("stage_status") != "success" and not receipt_present)
            elif stage_key == "recover_rtdose":
                sequence = (
                    recovery_inspection.stage_sequence
                    if recovery_inspection is not None
                    else ()
                )
                handoff_ready = bool(
                    values["rtplan_path"].get().strip()
                    and values["ct_reference_dicom"].get().strip()
                )
                enabled = bool(
                    not busy
                    and recovery_inspection is not None
                    and recovery_inspection.can_create_rtdose
                    and rtdose_action_enabled("recover_rtdose", rtdose_state)
                    and all(
                        tool_profile_resolution.ready_for_stage(key)
                        for key in sequence
                    )
                    and (
                        "prepare_rtdose" not in sequence
                        or handoff_ready
                    )
                )
            elif stage_key == "evaluate_structure_rerr":
                enabled = structure_evaluation_enabled(
                    workspace_root=values["workspace_root"].get(),
                    rtstruct_path=structure_rtstruct_path.get(),
                    roi_number=structure_roi_number_value.get(),
                    rtplan_path=values["rtplan_path"].get(),
                    ct_reference_path=values["ct_reference_dicom"].get(),
                    busy=busy,
                    combined_error_ready=sumtally_ready,
                )
            else:
                enabled = (
                    not busy
                    and tool_profile_resolution.ready_for_stage(stage_key)
                    and rtdose_action_enabled(
                        stage_key,
                        rtdose_state,
                        allow_overwrite=overwrite.get(),
                    )
                )
                if stage_key == "run_segments":
                    enabled = enabled and not receipt_present and run_action_ready(config_from_entries(), stage_key)
                elif stage_key == "run_sumtally":
                    if enabled and not existing_case_mode.get():
                        sumtally_readiness_pending = (sumtally_readiness_generation, config_from_entries())
                    enabled = False
                if stage_key == "generate_sumtally":
                    workspace_text = values["workspace_root"].get().strip()
                    invocation_is_current = True
                    if workspace_text and phits_progress_summary_path is not None:
                        workspace_path = Path(workspace_text).expanduser()
                        expected_summary_path = (
                            workspace_path
                            / stage_by_key("run_segments").summary_relative_path
                        )
                        if (
                            expected_summary_path.resolve()
                            == phits_progress_summary_path.resolve()
                        ):
                            invocation_is_current = (
                                select_workspace_segment_progress_summary(
                                    read_summary(expected_summary_path),
                                    workspace_root=workspace_path,
                                    expected_run_id=phits_progress_run_id,
                                    prior_run_id=phits_progress_prior_run_id,
                                )
                                is not None
                            )
                    enabled = enabled and bool(
                        workspace_text
                        and (research_verified_workspace == Path(workspace_text).expanduser().resolve()
                             if receipt_present else segment_execution_authorizes_sumtally(
                                 Path(workspace_text).expanduser()))
                        and invocation_is_current
                    )
                if existing_case_mode.get() and stage_key in {
                    "run_ct2phits",
                    "prepare_workspace",
                    "run_segments",
                    "generate_sumtally",
                    "run_sumtally",
                    "prepare_rtdose",
                    "run_rtdose",
                }:
                    enabled = False
            button.state(["!disabled"] if enabled else ["disabled"])
        start_sumtally_readiness()

    overwrite.trace_add(
        "write",
        lambda *_args: refresh_action_button_states(),
    )

    def refresh_derived_ct2phits_workspace() -> None:
        if values["tool_profile_mode"].get() != TOOL_PROFILE_STANDARD:
            return
        plan = values["source_rtplan_path"].get().strip()
        rtphits_root = values["rtphits_root"].get().strip()
        if not plan or not rtphits_root:
            values["ct2phits_workspace_root"].set("")
            return
        values["ct2phits_workspace_root"].set(
            str(
                workspace_path_from_parent(
                    Path(rtphits_root).expanduser() / "work",
                    plan,
                    "ct2phits_workspace_root",
                )
            )
        )

    def refresh_tool_profile() -> ToolProfileResolution:
        nonlocal tool_profile_resolution, tool_profile_update_in_progress
        if tool_profile_update_in_progress:
            return tool_profile_resolution
        tool_profile_update_in_progress = True
        try:
            if values["tool_profile_mode"].get() == TOOL_PROFILE_CUSTOM:
                for name, custom_name in CUSTOM_TOOL_SETTING_FIELDS.items():
                    values[custom_name].set(values[name].get())
            tool_profile_resolution = resolve_tool_profile(values_snapshot())
            if tool_profile_resolution.mode == TOOL_PROFILE_STANDARD:
                for name, value in tool_profile_resolution.values().items():
                    if name != "phits_installation_folder":
                        values[name].set(value)
            available_tables = getattr(tool_profile_resolution, "available_hu_tables", ()) or (
                DEFAULT_CT2PHITS_HU_TABLE,
            )
            hu_table_combo.configure(values=available_tables)
            current_table = _normalized_hu_table_setting(
                values["ct2phits_hu_table"].get(),
                rtphits_root=str(getattr(tool_profile_resolution, "rtphits_root", "")),
            )
            if current_table not in available_tables:
                current_table = available_tables[0]
            if values["ct2phits_hu_table"].get() != current_table:
                values["ct2phits_hu_table"].set(current_table)
            current_opt = _normalized_ct_material_optimization(
                values["ct_material_optimization"].get()
            )
            if values["ct_material_optimization"].get() != current_opt:
                values["ct_material_optimization"].set(current_opt)
            if tool_profile_resolution.ready:
                profile_name = tool_profile_resolution.layout_id or "custom layout"
                tool_profile_status.set(f"Ready — {profile_name}")
            else:
                first = tool_profile_resolution.issues[0].message
                remainder = len(tool_profile_resolution.issues) - 1
                suffix = f" (+{remainder} more)" if remainder else ""
                tool_profile_status.set(f"Needs attention — {first}{suffix}")
            refresh_derived_ct2phits_workspace()
            refresh_action_button_states()
        finally:
            tool_profile_update_in_progress = False
        return tool_profile_resolution

    def config_from_entries() -> GuiConfig:
        try:
            timeout = float(values["ct2phits_timeout_seconds"].get())
        except ValueError:
            timeout = math.nan
        return GuiConfig(
            rtplan_path=values["rtplan_path"].get(),
            workspace_root=values["workspace_root"].get(),
            phits_root_folder=values["phits_root_folder"].get(),
            phits_executable_path=values["phits_executable_path"].get(),
            phits2dicom_executable_path=values[
                "phits2dicom_executable_path"
            ].get(),
            rtdose_template_dicom=values["rtdose_template_dicom"].get(),
            ct_reference_dicom=values["ct_reference_dicom"].get(),
            machine_config_path=values["machine_config_path"].get(),
            calculation_config_path=values["calculation_config_path"].get(),
            geometry_mode=values["geometry_mode"].get(),
            allow_overwrite=overwrite.get(),
            ct_datfiles_root=values["ct_datfiles_root"].get(),
            confirmed_non_patient_phantom=confirmed_non_patient_phantom.get(),
            source_rtplan_path=values["source_rtplan_path"].get(),
            ct_dicom_root=values["ct_dicom_root"].get(),
            rtphits_root=values["rtphits_root"].get(),
            ct2phits_workspace_root=values["ct2phits_workspace_root"].get(),
            ct_series_instance_uid=values["ct_series_instance_uid"].get(),
            ct_clipping_bounds=(
                (applied_ct_bounds.nx_min, applied_ct_bounds.nx_max,
                 applied_ct_bounds.ny_min, applied_ct_bounds.ny_max,
                 applied_ct_bounds.first, applied_ct_bounds.last)
                if applied_ct_bounds is not None and applied_ct_volume is not None
                and not applied_ct_bounds.is_full(applied_ct_volume.shape)
                else None
            ),
            ct_coarse_graining=(
                values["ct_coarse_x"].get(), values["ct_coarse_y"].get(),
                values["ct_coarse_z"].get(),
            ),
            ct2phits_timeout_seconds=timeout,
            ct2phits_hu_table=values["ct2phits_hu_table"].get(),
            ct_material_optimization=values["ct_material_optimization"].get(),
            maxcas=values["maxcas"].get(),
            maxbch=values["maxbch"].get(),
            omp_threads=values["omp_threads"].get(),
        )

    app = ttk.Frame(root, style="App.TFrame")
    app.grid(row=0, column=0, sticky="nsew")
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)
    app.columnconfigure(0, weight=1)
    app.rowconfigure(1, weight=1)

    header = ttk.Frame(app, style="Header.TFrame", padding=(22, 14))
    header.grid(row=0, column=0, sticky="ew")
    header.columnconfigure(1, weight=1)
    ttk.Label(header, text="dicomxphits 3D-CRT", style="Title.TLabel").grid(
        row=0, column=0, sticky="w"
    )
    ttk.Label(
        header,
        text="Research • Fixed-field 3D-CRT • Non-patient phantom only",
        style="NavStatus.TLabel",
    ).grid(row=0, column=1, padx=(20, 0), sticky="w")
    global_status = tk.StringVar(value="Ready")
    ttk.Label(header, textvariable=global_status, style="NavStatus.TLabel").grid(
        row=0, column=2, sticky="e"
    )
    ttk.Label(
        header,
        text=PUBLIC_BEAM_MODEL_GUI_LINE,
        style="NavStatus.TLabel",
    ).grid(row=1, column=0, columnspan=3, pady=(5, 0), sticky="w")
    ttk.Label(
        header,
        text=PUBLIC_BEAM_MODEL_ENERGY_GUI_LINE,
        style="NavStatus.TLabel",
    ).grid(row=2, column=0, columnspan=3, sticky="w")

    body = ttk.Frame(app, style="App.TFrame")
    body.grid(row=1, column=0, sticky="nsew")
    body.columnconfigure(1, weight=1)
    body.rowconfigure(0, weight=1)

    sidebar = ttk.Frame(body, style="Sidebar.TFrame", width=245, padding=(0, 20))
    sidebar.grid(row=0, column=0, sticky="nsw")
    sidebar.grid_propagate(False)
    sidebar.columnconfigure(0, weight=1)
    ttk.Label(sidebar, text="3D-CRT Workflow", style="NavTitle.TLabel").grid(
        row=0, column=0, padx=18, sticky="w"
    )
    ttk.Label(sidebar, text="Separate, auditable stages", style="NavStatus.TLabel").grid(
        row=1, column=0, padx=18, pady=(2, 16), sticky="w"
    )

    content = ttk.Frame(body, style="Content.TFrame", padding=(28, 20))
    content.grid(row=0, column=1, sticky="nsew")
    content.columnconfigure(0, weight=1)
    content.rowconfigure(1, weight=1)

    page_heading = ttk.Frame(content, style="Content.TFrame")
    page_heading.grid(row=0, column=0, sticky="ew", pady=(0, 14))
    page_heading.columnconfigure(0, weight=1)
    page_title = tk.StringVar(value="CT2PHITS — Case setup")
    page_subtitle = tk.StringVar(
        value="Configure inputs and generate the verified CT2PHITS handoff."
    )
    ttk.Label(page_heading, textvariable=page_title, style="PageTitle.TLabel").grid(
        row=0, column=0, sticky="w"
    )
    ttk.Label(page_heading, textvariable=page_subtitle, style="Muted.TLabel").grid(
        row=1, column=0, sticky="w", pady=(4, 0)
    )

    page_viewport = ttk.Frame(content, style="Content.TFrame")
    page_viewport.grid(row=1, column=0, sticky="nsew")
    page_viewport.columnconfigure(0, weight=1)
    page_viewport.rowconfigure(0, weight=1)
    page_canvas = tk.Canvas(
        page_viewport,
        background=colors["navy"],
        borderwidth=0,
        highlightthickness=0,
        yscrollincrement=20,
    )
    page_canvas.grid(row=0, column=0, sticky="nsew")
    page_scrollbar = ttk.Scrollbar(
        page_viewport,
        orient="vertical",
        command=page_canvas.yview,
    )
    page_scrollbar.grid(row=0, column=1, sticky="ns", padx=(8, 0))
    page_canvas.configure(yscrollcommand=page_scrollbar.set)

    page_container = ttk.Frame(page_canvas, style="Content.TFrame")
    page_container.columnconfigure(0, weight=1)
    page_window = page_canvas.create_window(
        (0, 0),
        window=page_container,
        anchor="nw",
    )

    def refresh_page_scroll_region(*_args: object) -> None:
        page_canvas.configure(scrollregion=page_canvas.bbox("all"))

    def resize_page_to_viewport(event: tk.Event) -> None:
        page_canvas.itemconfigure(page_window, width=event.width)
        refresh_page_scroll_region()

    page_canvas.bind("<Configure>", resize_page_to_viewport)
    page_container.bind("<Configure>", refresh_page_scroll_region)

    activity_frame = ttk.Frame(content, style="Surface.TFrame", padding=(14, 10))
    activity_frame.grid(row=2, column=0, sticky="nsew", pady=(14, 0))
    activity_frame.columnconfigure(0, weight=1)
    ttk.Label(activity_frame, text="Activity log", style="Heading.TLabel").grid(
        row=0, column=0, sticky="w", pady=(0, 6)
    )
    output = scrolledtext.ScrolledText(
        activity_frame,
        height=3,
        background=colors["deep"],
        foreground=colors["text"],
        insertbackground=colors["text"],
        selectbackground=colors["blue"],
        relief="flat",
        borderwidth=0,
        font=("Cascadia Mono", 9),
        padx=10,
        pady=8,
        wrap="word",
    )
    output.grid(row=1, column=0, sticky="nsew")
    output.tag_configure("success", foreground=colors["success"])
    output.tag_configure("warning", foreground=colors["warning"])
    output.tag_configure("error", foreground=colors["error"])
    output.tag_configure("info", foreground=colors["text"])

    def append(text: str, tag: str = "info") -> None:
        output.insert(tk.END, f"{datetime.now():%H:%M:%S}  {text}\n", tag)
        output.see(tk.END)

    def save_local_settings(*, announce: bool = False) -> None:
        try:
            path = _save_gui_settings(values_snapshot(), browse_directories)
        except OSError as exc:
            append(f"Local settings could not be saved: {exc}", "warning")
            if announce:
                messagebox.showwarning("Local settings", str(exc))
            return
        if announce:
            append(f"Local tool settings saved: {path}", "success")

    def save_browse_history() -> None:
        try:
            _save_browse_history(browse_directories)
        except OSError as exc:
            append(f"Browse history could not be saved: {exc}", "warning")

    def validate_and_save_tool_profile() -> None:
        resolution = refresh_tool_profile()
        if not resolution.ready:
            message = "\n".join(
                f"- {issue.role}: {issue.message}" for issue in resolution.issues
            )
            append(f"Tool setup validation failed: {message}", "error")
            messagebox.showerror("Local tool setup", message)
            return
        save_local_settings(announce=True)
        append("Local tool setup validated without running external tools.", "success")

    def apply_safe_suggestions() -> None:
        plan = values["source_rtplan_path"].get().strip()
        if not plan:
            return
        workspace_parent = browse_directories.get("workspace_root", "")
        suggestions = suggest_case_paths(
            plan,
            rtphits_root=values["rtphits_root"].get(),
            workspace_parent=workspace_parent,
        )
        updated = apply_case_path_suggestions(
            values_snapshot(),
            suggestions,
            tool_profile_mode=values["tool_profile_mode"].get(),
        )
        for name in suggestions:
            values[name].set(updated[name])
        append("Suggested case paths were filled without scanning the filesystem.")

    def browse_file(name: str, *, after_select: Callable[[], None] | None = None) -> None:
        selected = filedialog.askopenfilename(
            initialdir=str(
                browse_initial_directory(name, values_snapshot(), browse_directories)
            )
        )
        if selected:
            values[name].set(selected)
            remember_browse_directory(
                name,
                selected,
                selected_is_directory=False,
                browse_directories=browse_directories,
            )
            if after_select:
                after_select()
            save_browse_history()

    def browse_dir(
        name: str,
        *,
        new_workspace: bool = False,
        after_select: Callable[[], None] | None = None,
    ) -> None:
        selected_parent = filedialog.askdirectory(
            initialdir=str(
                browse_initial_directory(name, values_snapshot(), browse_directories)
            ),
            mustexist=True,
        )
        if selected_parent:
            selected_value = selected_parent
            if new_workspace:
                source_plan = values["source_rtplan_path"].get().strip()
                selected_value = str(
                    workspace_path_from_parent(
                        selected_parent,
                        source_plan or "phantom-case.dcm",
                        name,
                    )
                )
            values[name].set(selected_value)
            remember_browse_directory(
                name,
                selected_parent,
                selected_is_directory=True,
                browse_directories=browse_directories,
            )
            if after_select:
                after_select()
            save_browse_history()

    def path_row(
        parent: ttk.Frame,
        row: int,
        label: str,
        name: str,
        *,
        directory: bool,
        helper: str = "",
        readonly: bool = False,
        new_workspace: bool = False,
        after_select: Callable[[], None] | None = None,
    ) -> tuple[ttk.Entry, ttk.Button]:
        ttk.Label(parent, text=label, style="Surface.TLabel").grid(
            row=row, column=0, padx=(0, 14), pady=(6, 2), sticky="w"
        )
        entry = ttk.Entry(parent, textvariable=values[name])
        entry.grid(row=row, column=1, padx=(0, 10), pady=(6, 2), sticky="ew")
        if readonly:
            entry.state(["readonly"])
        if directory:
            command = lambda: browse_dir(
                name, new_workspace=new_workspace, after_select=after_select
            )
        else:
            command = lambda: browse_file(name, after_select=after_select)
        button = ttk.Button(parent, text="Browse…", command=command)
        button.grid(row=row, column=2, pady=(6, 2), sticky="ew")
        if name == "workspace_root":
            workspace_selection_controls.extend([entry, button])
        if readonly:
            button.state(["disabled"])
        if helper:
            ttk.Label(parent, text=helper, style="SurfaceMuted.TLabel").grid(
                row=row + 1,
                column=1,
                columnspan=2,
                padx=(0, 10),
                pady=(0, 3),
                sticky="w",
            )
        return entry, button

    def apply_existing_handoff(workspace: Path) -> bool:
        rtphits_value = values["rtphits_root"].get().strip()
        handoff = None
        if rtphits_value:
            handoff = standard_ct2phits_handoff(
                workspace,
                rtphits_root=Path(rtphits_value),
            )
        if handoff is None:
            ct2_workspace = values[
                "existing_ct2phits_workspace_root"
            ].get().strip()
            if ct2_workspace:
                summary_path = Path(ct2_workspace) / "ct2phits_execution_summary.json"
                handoff = ct2phits_handoff_values(
                    Path(ct2_workspace),
                    read_summary(summary_path),
                )
        return apply_existing_handoff_state(
            handoff,
            set_value=lambda name, value: values[name].set(value),
            set_verified=verified_handoff_available.set,
            set_manual=manual_handoff.set,
            set_status=handoff_status.set,
        )

    def inspect_selected_existing_workspace() -> None:
        nonlocal recovery_inspection
        raw_workspace = values["workspace_root"].get().strip()
        if not raw_workspace:
            return
        inspection = inspect_existing_workspace(Path(raw_workspace))
        clear_handoff_for_workspace_change(
            recovery_inspection.workspace_root if recovery_inspection else None,
            inspection.workspace_root,
            set_value=lambda name, value: values[name].set(value),
            set_verified=verified_handoff_available.set,
            set_manual=manual_handoff.set,
            set_status=handoff_status.set,
        )
        recovery_inspection = inspection
        existing_case_mode.set(True)
        existing_progress = read_summary(
            inspection.workspace_root
            / stage_by_key("run_segments").summary_relative_path
        )
        existing_progress_text = format_existing_segment_progress(
            inspection.workspace_root,
            existing_progress,
        )
        phits_progress_status.set(existing_progress_text)
        final_rtdose_output.set(
            str(inspection.final_output) if inspection.final_output else ""
        )
        handoff_ready = apply_existing_handoff(inspection.workspace_root)
        source_model_label = format_workspace_source_model_status(
            inspection.workspace_root
        )
        calibration_status = workspace_dose_calibration_status(
            inspection.workspace_root
        )
        if inspection.state == RECOVERY_COMPLETE:
            recovery_status.set(
                "Verified through: DICOM RT Dose completed. The standard DICOM "
                f"patient-coordinate output is available below. {source_model_label}"
            )
            nav_status["workspace"].set("Existing case")
            nav_status["phits"].set("Verified — locked")
            nav_status["sumtally"].set("Completed")
            nav_status["rtdose"].set("Completed")
        elif inspection.state == RECOVERY_READY:
            handoff_note = (
                ""
                if handoff_ready or "prepare_rtdose" not in inspection.stage_sequence
                else " Select one CT2PHITS workspace to restore the frozen plan and CT reference."
            )
            next_label = (
                stage_by_key(inspection.next_stage).label
                if inspection.next_stage is not None
                else "None"
            )
            recovery_status.set(
                f"Verified through: {inspection.highest_verified_stage}. "
                f"Next: {next_label}. {inspection.message}{handoff_note} "
                f"{source_model_label}"
            )
            nav_status["workspace"].set("Existing case")
            nav_status["phits"].set("Verified — locked")
            nav_status["sumtally"].set(
                "Recovery needed"
                if inspection.next_stage in {"generate_sumtally", "run_sumtally"}
                else "Completed"
            )
            nav_status["rtdose"].set(
                "Recovery ready"
                if calibration_status.get("absolute_dose_calibrated") is True
                else "Blocked (RELATIVE)"
            )
        else:
            recovery_status.set(
                f"Verified through: {inspection.highest_verified_stage}. "
                f"Recovery is blocked. {inspection.message} {source_model_label}"
            )
            nav_status["workspace"].set("Invalid existing case")
            nav_status["phits"].set("Not reusable")
            nav_status["sumtally"].set("Blocked")
            nav_status["rtdose"].set("Blocked")
        append(
            f"Existing workspace inspection: {inspection.message} ({source_model_label})",
            "success" if inspection.state != "invalid" else "error",
        )
        if os.path.lexists(inspection.workspace_root / GEOMETRY_RECEIPT_PATH):
            nav_status["phits"].set("Failed — research exception")
            research_status.set(RESEARCH_NOTICE + " Re-read acceptance to verify this workspace.")
        refresh_action_button_states()

    def browse_existing_workspace() -> None:
        if execution_guard.active_stage is not None:
            return
        selected = filedialog.askdirectory(
            initialdir=str(
                browse_initial_directory(
                    "workspace_root", values_snapshot(), browse_directories
                )
            ),
            mustexist=True,
        )
        if not selected:
            return
        invalidate_ct_clipping()
        values["workspace_root"].set(selected)
        remember_browse_directory(
            "workspace_root",
            selected,
            selected_is_directory=True,
            browse_directories=browse_directories,
        )
        save_browse_history()
        inspect_selected_existing_workspace()

    def browse_existing_ct2phits_workspace() -> None:
        selected = filedialog.askdirectory(
            initialdir=str(
                browse_initial_directory(
                    "existing_ct2phits_workspace_root",
                    values_snapshot(),
                    browse_directories,
                )
            ),
            mustexist=True,
        )
        if not selected:
            return
        values["existing_ct2phits_workspace_root"].set(selected)
        remember_browse_directory(
            "existing_ct2phits_workspace_root",
            selected,
            selected_is_directory=True,
            browse_directories=browse_directories,
        )
        save_browse_history()
        if recovery_inspection is not None:
            try:
                apply_existing_handoff(recovery_inspection.workspace_root)
            except GuiValidationError as exc:
                recovery_status.set(
                    "The selected CT2PHITS workspace is incomplete. Choose its completed case workspace."
                )
                append(f"Existing handoff validation failed: {exc}", "error")
        refresh_action_button_states()

    def start_new_case_mode() -> None:
        nonlocal recovery_inspection
        invalidate_ct_clipping()
        recovery_inspection = None
        existing_case_mode.set(False)
        clear_new_case_handoff_state(
            set_value=lambda name, value: values[name].set(value),
            set_verified=verified_handoff_available.set,
            set_manual=manual_handoff.set,
            set_status=handoff_status.set,
        )
        final_rtdose_output.set("")
        phits_progress_status.set("Not running")
        recovery_status.set(
            "Open an existing 3D-CRT workspace to inspect reusable results."
        )
        for key, status in (
            ("ct2phits", "Not started"),
            ("workspace", "Not prepared"),
            ("phits", "Not run"),
            ("sumtally", "Not run"),
            ("rtdose", "Not run"),
        ):
            nav_status[key].set(status)
        refresh_action_button_states()
        append("New-case mode selected. Existing workspace files were not changed.")

    pages: dict[str, ttk.Frame] = {}
    page_meta = {
        "ct2phits": (
            "CT2PHITS — Case setup",
            "Configure inputs and generate the verified CT2PHITS handoff.",
        ),
        "workspace": (
            "Workspace — Prepare 3D-CRT",
            "Review the frozen handoff and prepare the public fixed-field workspace.",
        ),
        "phits": (
            "PHITS — Segment execution",
            "Run the prepared fixed-field segments through the explicit adapter.",
        ),
        "sumtally": (
            "Sumtally — Dose aggregation",
            "Generate and run Sumtally as separately gated stages.",
        ),
        "rtdose": (
            "RTDOSE — Conversion",
            "Prepare and run RTDOSE conversion using the reviewed template.",
        ),
    }
    nav_status = {
        "ct2phits": tk.StringVar(value="Not started"),
        "workspace": tk.StringVar(value="Not prepared"),
        "phits": tk.StringVar(value="Not run"),
        "sumtally": tk.StringVar(value="Not run"),
        "rtdose": tk.StringVar(value="Not run"),
    }
    nav_buttons: dict[str, ttk.Button] = {}

    def show_page(page_key: str) -> None:
        for key, page in pages.items():
            page.grid() if key == page_key else page.grid_remove()
            nav_buttons[key].configure(
                style="NavActive.TButton" if key == page_key else "Nav.TButton"
            )
        title, subtitle = page_meta[page_key]
        page_title.set(title)
        page_subtitle.set(subtitle)
        page_canvas.yview_moveto(0.0)
        root.after_idle(refresh_page_scroll_region)

    for index, (key, label) in enumerate(
        (
            ("ct2phits", "1   CT2PHITS"),
            ("workspace", "2   Workspace"),
            ("phits", "3   PHITS"),
            ("sumtally", "4   Sumtally"),
            ("rtdose", "5   RTDOSE"),
        ),
        start=2,
    ):
        button = ttk.Button(
            sidebar,
            text=label,
            style="Nav.TButton",
            command=lambda selected=key: show_page(selected),
        )
        button.grid(row=index * 2, column=0, sticky="ew", pady=(2, 0))
        ttk.Label(
            sidebar, textvariable=nav_status[key], style="NavStatus.TLabel"
        ).grid(row=index * 2 + 1, column=0, padx=(53, 8), pady=(0, 10), sticky="w")
        nav_buttons[key] = button

    def new_page(key: str) -> ttk.Frame:
        page = ttk.Frame(page_container, style="Content.TFrame")
        page.grid(row=0, column=0, sticky="nsew")
        page.columnconfigure(0, weight=1)
        pages[key] = page
        return page

    ct2_page = new_page("ct2phits")
    recovery_frame = ttk.Frame(ct2_page, style="Surface.TFrame", padding=(18, 14))
    recovery_frame.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    recovery_frame.columnconfigure(0, weight=1)
    ttk.Label(
        recovery_frame,
        text="Continue an existing calculation",
        style="Heading.TLabel",
    ).grid(row=0, column=0, sticky="w")
    ttk.Label(
        recovery_frame,
        text=(
            "Open one existing 3D-CRT workspace. The GUI verifies reusable PHITS "
            "results and selects the next safe step."
        ),
        style="SurfaceMuted.TLabel",
        wraplength=780,
    ).grid(row=1, column=0, padx=(0, 12), pady=(4, 0), sticky="w")
    ttk.Button(
        recovery_frame,
        text="Open existing case…",
        style="Primary.TButton",
        command=browse_existing_workspace,
    ).grid(row=0, column=1, rowspan=2, padx=(0, 8), sticky="e")
    ttk.Button(
        recovery_frame,
        text="Start new case",
        command=start_new_case_mode,
    ).grid(row=0, column=2, rowspan=2, sticky="e")

    case_frame = ttk.Frame(ct2_page, style="Surface.TFrame", padding=(18, 14))
    case_frame.grid(row=1, column=0, sticky="ew")
    case_frame.columnconfigure(1, weight=1)
    ttk.Label(case_frame, text="Case setup", style="Heading.TLabel").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 6)
    )
    path_row(
        case_frame,
        1,
        "RT Plan (source)",
        "source_rtplan_path",
        directory=False,
        helper="Selecting a plan can suggest empty related fields; no DICOM scan is performed.",
        after_select=apply_safe_suggestions,
    )
    path_row(
        case_frame,
        3,
        "CT DICOM folder",
        "ct_dicom_root",
        directory=True,
        helper="Choose the folder containing the non-patient phantom CT series.",
    )
    ct_workspace_controls = path_row(
        case_frame,
        5,
        "CT2PHITS case output",
        "ct2phits_workspace_root",
        directory=True,
        helper=(
            "Automatically derived below RT-PHITS in standard mode; "
            "the directory must be new."
        ),
        readonly=values["tool_profile_mode"].get() == TOOL_PROFILE_STANDARD,
        new_workspace=True,
    )

    tool_toggle = ttk.Button(ct2_page, text="Tool settings   •   Show saved paths")
    tool_toggle.grid(row=2, column=0, sticky="ew", pady=(10, 0))
    tool_frame = ttk.Frame(ct2_page, style="Surface.TFrame", padding=(18, 12))
    tool_frame.grid(row=3, column=0, sticky="ew", pady=(2, 0))
    tool_frame.columnconfigure(1, weight=1)
    ttk.Label(tool_frame, text="Local tool setup", style="Heading.TLabel").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 6)
    )
    mode_frame = ttk.Frame(tool_frame, style="Surface.TFrame")
    mode_frame.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(2, 6))
    ttk.Radiobutton(
        mode_frame,
        text="Standard PHITS 3.37-style layout",
        variable=values["tool_profile_mode"],
        value=TOOL_PROFILE_STANDARD,
    ).grid(row=0, column=0, padx=(0, 18), sticky="w")
    ttk.Radiobutton(
        mode_frame,
        text="Custom layout (advanced)",
        variable=values["tool_profile_mode"],
        value=TOOL_PROFILE_CUSTOM,
    ).grid(row=0, column=1, sticky="w")
    installation_controls = path_row(
        tool_frame,
        2,
        "PHITS installation folder",
        "phits_installation_folder",
        directory=True,
        helper=(
            "Select the licensed PHITS folder once; only approved relative "
            "candidates below it are checked."
        ),
        after_select=refresh_tool_profile,
    )
    ttk.Label(
        tool_frame,
        textvariable=tool_profile_status,
        style="SurfaceMuted.TLabel",
        wraplength=780,
    ).grid(row=4, column=1, columnspan=2, padx=(0, 10), sticky="w")

    custom_frame = ttk.Frame(tool_frame, style="Surface.TFrame")
    custom_frame.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))
    custom_frame.columnconfigure(1, weight=1)
    ttk.Label(
        custom_frame,
        text="Effective tool paths",
        style="SurfaceMuted.TLabel",
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))
    custom_tool_controls = [
        path_row(
            custom_frame,
            1,
            "RT-PHITS root",
            "rtphits_root",
            directory=True,
            readonly=values["tool_profile_mode"].get() == TOOL_PROFILE_STANDARD,
            after_select=refresh_tool_profile,
        ),
        path_row(
            custom_frame,
            3,
            "PHITS root",
            "phits_root_folder",
            directory=True,
            readonly=values["tool_profile_mode"].get() == TOOL_PROFILE_STANDARD,
            after_select=refresh_tool_profile,
        ),
        path_row(
            custom_frame,
            5,
            "PHITS executable",
            "phits_executable_path",
            directory=False,
            readonly=values["tool_profile_mode"].get() == TOOL_PROFILE_STANDARD,
            after_select=refresh_tool_profile,
        ),
        path_row(
            custom_frame,
            7,
            "phits2dicom executable",
            "phits2dicom_executable_path",
            directory=False,
            readonly=values["tool_profile_mode"].get() == TOOL_PROFILE_STANDARD,
            after_select=refresh_tool_profile,
        ),
    ]
    path_row(
        tool_frame,
        6,
        "RTDOSE template",
        "rtdose_template_dicom",
        directory=False,
    )
    ct2_advanced = ttk.Frame(tool_frame, style="Surface.TFrame")
    ct2_advanced.grid(row=8, column=0, columnspan=3, sticky="ew", pady=(8, 0))
    ct2_advanced.columnconfigure(1, weight=1)
    ttk.Label(ct2_advanced, text="Series UID (optional)", style="Surface.TLabel").grid(
        row=0, column=0, padx=(0, 14), sticky="w"
    )
    ttk.Entry(ct2_advanced, textvariable=values["ct_series_instance_uid"]).grid(
        row=0, column=1, padx=(0, 10), sticky="ew"
    )
    ttk.Label(ct2_advanced, text="Timeout (seconds)", style="Surface.TLabel").grid(
        row=0, column=2, padx=(10, 8), sticky="w"
    )
    ttk.Entry(
        ct2_advanced, textvariable=values["ct2phits_timeout_seconds"], width=10
    ).grid(row=0, column=3, sticky="e")
    ttk.Label(ct2_advanced, text="HU table", style="Surface.TLabel").grid(
        row=1, column=0, padx=(0, 14), pady=(6, 0), sticky="w"
    )
    hu_table_combo = ttk.Combobox(
        ct2_advanced,
        textvariable=values["ct2phits_hu_table"],
        values=(DEFAULT_CT2PHITS_HU_TABLE,),
        state="readonly",
    )
    hu_table_combo.grid(row=1, column=1, padx=(0, 10), pady=(6, 0), sticky="ew")
    ttk.Label(ct2_advanced, text="Material optimization", style="Surface.TLabel").grid(
        row=1, column=2, padx=(10, 8), pady=(6, 0), sticky="w"
    )
    ttk.Combobox(
        ct2_advanced,
        textvariable=values["ct_material_optimization"],
        values=CT_MATERIAL_OPTIMIZATION_MODES,
        state="readonly",
        width=18,
    ).grid(row=1, column=3, pady=(6, 0), sticky="e")
    ttk.Button(
        tool_frame,
        text="Validate and save setup",
        command=validate_and_save_tool_profile,
    ).grid(row=9, column=2, pady=(10, 0), sticky="e")

    def update_tool_profile_mode(*_args: object) -> None:
        nonlocal active_tool_profile_mode, tool_profile_update_in_progress
        selected_mode = values["tool_profile_mode"].get()
        transitioned = preserve_tool_profile_mode_values(
            values_snapshot(),
            previous_mode=active_tool_profile_mode,
            selected_mode=selected_mode,
        )
        tool_profile_update_in_progress = True
        try:
            for name in (
                *CUSTOM_TOOL_PATH_FIELDS,
                *CUSTOM_TOOL_SETTING_FIELDS.values(),
                "ct2phits_workspace_root",
                CUSTOM_WORKSPACE_SETTING_FIELD,
            ):
                values[name].set(transitioned[name])
        finally:
            tool_profile_update_in_progress = False
        active_tool_profile_mode = selected_mode
        custom = values["tool_profile_mode"].get() == TOOL_PROFILE_CUSTOM
        install_entry, install_button = installation_controls
        install_entry.state(["readonly"] if custom else ["!readonly"])
        install_button.state(["disabled"] if custom else ["!disabled"])
        for entry, button in custom_tool_controls:
            entry.state(["!readonly"] if custom else ["readonly"])
            button.state(["!disabled"] if custom else ["disabled"])
        workspace_entry, workspace_button = ct_workspace_controls
        workspace_entry.state(["!readonly"] if custom else ["readonly"])
        workspace_button.state(["!disabled"] if custom else ["disabled"])
        refresh_tool_profile()

    values["tool_profile_mode"].trace_add("write", update_tool_profile_mode)
    bind_tool_profile_revalidation(
        values,
        lambda *_args: refresh_tool_profile(),
    )
    values["source_rtplan_path"].trace_add(
        "write", lambda *_args: refresh_derived_ct2phits_workspace()
    )
    update_tool_profile_mode()
    tool_frame.grid_remove()

    def toggle_tool_settings() -> None:
        if tool_frame.winfo_ismapped():
            tool_frame.grid_remove()
            case_frame.grid()
            handoff_frame.grid()
            ct2_actions.grid()
            tool_toggle.configure(text="Tool settings   •   Show saved paths")
        else:
            case_frame.grid_remove()
            handoff_frame.grid_remove()
            ct2_actions.grid_remove()
            tool_frame.grid()
            tool_toggle.configure(text="Tool settings   •   Back to case setup")

    tool_toggle.configure(command=toggle_tool_settings)

    handoff_frame = ttk.Frame(ct2_page, style="Surface.TFrame", padding=(18, 12))
    handoff_frame.grid(row=4, column=0, sticky="ew", pady=(10, 0))
    ttk.Label(
        handoff_frame,
        text="Derived handoff after CT2PHITS",
        style="Heading.TLabel",
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
    for column, (label, name) in enumerate(
        (
            ("Frozen RT Plan", "rtplan_path"),
            ("CT reference", "ct_reference_dicom"),
            ("CT2PHITS DATfiles", "ct_datfiles_root"),
        ),
    ):
        handoff_frame.columnconfigure(column, weight=1)
        cell = ttk.Frame(handoff_frame, style="AltSurface.TFrame", padding=(10, 8))
        cell.grid(
            row=1,
            column=column,
            padx=(0 if column == 0 else 5, 0 if column == 2 else 5),
            sticky="ew",
        )
        cell.columnconfigure(0, weight=1)
        ttk.Label(cell, text=label, style="AltSurface.TLabel").grid(
            row=0, column=0, pady=(0, 4), sticky="w"
        )
        entry = ttk.Entry(cell, textvariable=values[name])
        entry.state(["readonly"])
        entry.grid(row=1, column=0, sticky="ew")
        ttk.Label(
            cell,
            textvariable=handoff_status,
            style="AltSurfaceMuted.TLabel",
        ).grid(row=2, column=0, pady=(4, 0), sticky="w")

    ct2_actions = ttk.Frame(ct2_page, style="Surface.TFrame", padding=(18, 12))
    ct2_actions.grid(row=5, column=0, sticky="ew", pady=(2, 0))
    ct2_actions.columnconfigure(0, weight=1)
    ttk.Checkbutton(
        ct2_actions,
        text="I confirm non-patient phantom data",
        variable=confirmed_non_patient_phantom,
    ).grid(row=0, column=0, sticky="w")
    coarse_row = ttk.Frame(ct2_actions, style="Surface.TFrame")
    coarse_row.grid(row=1, column=0, sticky="w", pady=(8, 0))
    ttk.Label(coarse_row, text="Coarse graining", style="Surface.TLabel").grid(
        row=0, column=0, padx=(0, 12), sticky="w"
    )
    for column, (axis, key) in enumerate(
        (("X", "ct_coarse_x"), ("Y", "ct_coarse_y"), ("Z", "ct_coarse_z")), start=1
    ):
        ttk.Label(coarse_row, text=axis, style="Surface.TLabel").grid(
            row=0, column=column * 2 - 1, padx=(0, 3)
        )
        ttk.Entry(coarse_row, textvariable=values[key], width=5).grid(
            row=0, column=column * 2, padx=(0, 12)
        )
    ttk.Label(
        coarse_row,
        text="X = Y; Z = 1–4. CT grid pitch also depends on source pixel and slice spacing.",
        style="SurfaceMuted.TLabel",
    ).grid(row=1, column=0, columnspan=7, sticky="w", pady=(4, 0))

    def invalidate_ct_clipping(*_args: object) -> None:
        nonlocal applied_ct_volume, applied_ct_bounds
        applied_ct_volume = None
        applied_ct_bounds = None
        ct_clipping_status.set("Clipping: complete source volume; inspect this CT again for selection")

    values["ct_dicom_root"].trace_add("write", invalidate_ct_clipping)
    values["ct_series_instance_uid"].trace_add("write", invalidate_ct_clipping)

    def open_ct_preview() -> None:
        nonlocal applied_ct_volume, applied_ct_bounds
        if execution_guard.active_stage is not None:
            messagebox.showerror("CT preview", "Wait until the active stage finishes")
            return
        if not confirmed_non_patient_phantom.get():
            messagebox.showerror("CT preview", "Confirm non-patient phantom data before reading pixels")
            return
        source = values["ct_dicom_root"].get().strip()
        if not source:
            messagebox.showerror("CT preview", "Select a CT DICOM folder")
            return
        if applied_ct_volume is not None and not applied_ct_volume.still_current():
            invalidate_ct_clipping()
        from dicomxphits.ct_preview import CtPreviewDialog

        def apply(volume: object, bounds: ClipBounds) -> None:
            nonlocal applied_ct_volume, applied_ct_bounds
            if (values["ct_dicom_root"].get().strip() != source
                or values["ct_series_instance_uid"].get().strip() != selected_uid):
                raise ClipError("CT selection changed; reopen the preview")
            applied_ct_volume = volume
            applied_ct_bounds = bounds
            ct_clipping_status.set(
                f"Clipping: Nx {bounds.nx_min}–{bounds.nx_max}, "
                f"Ny {bounds.ny_min}–{bounds.ny_max}, "
                f"slices {bounds.first}–{bounds.last}"
            )

        selected_uid = values["ct_series_instance_uid"].get().strip()
        CtPreviewDialog(
            root, Path(source), selected_uid or None, applied_ct_bounds, apply,
            is_current=lambda: (
                values["ct_dicom_root"].get().strip() == source
                and values["ct_series_instance_uid"].get().strip() == selected_uid
            ),
        )

    def show_ct_clipping_warning(message: str) -> bool:
        return messagebox.askyesno(
            "CT clipping / coarse graining", message,
            accept="Continue conversion", cancel="Cancel",
        )

    ttk.Button(ct2_actions, text="CT images / Clipping range…", command=open_ct_preview).grid(
        row=2, column=0, sticky="w", pady=(5, 0)
    )
    ttk.Label(ct2_actions, textvariable=ct_clipping_status).grid(
        row=3, column=0, columnspan=2, sticky="w", pady=(4, 0)
    )

    workspace_page = new_page("workspace")
    existing_case_frame = ttk.Frame(
        workspace_page, style="Surface.TFrame", padding=(18, 14)
    )
    existing_case_frame.grid(row=0, column=0, sticky="ew", pady=(0, 10))
    existing_case_frame.columnconfigure(0, weight=1)
    ttk.Label(
        existing_case_frame,
        text="Existing-case recovery",
        style="Heading.TLabel",
    ).grid(row=0, column=0, sticky="w")
    ttk.Label(
        existing_case_frame,
        textvariable=recovery_status,
        style="Surface.TLabel",
        wraplength=760,
    ).grid(row=1, column=0, padx=(0, 12), pady=(5, 0), sticky="w")
    existing_case_open_button = ttk.Button(
        existing_case_frame,
        text="Open existing case…",
        command=browse_existing_workspace,
    )
    existing_case_open_button.grid(row=0, column=1, rowspan=2, sticky="e")
    workspace_selection_controls.append(existing_case_open_button)
    ttk.Label(
        existing_case_frame,
        text=(
            "If the standard frozen handoff cannot be restored automatically, "
            "select its CT2PHITS case workspace once."
        ),
        style="SurfaceMuted.TLabel",
        wraplength=760,
    ).grid(row=2, column=0, pady=(8, 0), sticky="w")
    ttk.Button(
        existing_case_frame,
        text="Select CT2PHITS workspace…",
        command=browse_existing_ct2phits_workspace,
    ).grid(row=2, column=1, pady=(8, 0), sticky="e")

    workspace_frame = ttk.Frame(
        workspace_page, style="Surface.TFrame", padding=(18, 14)
    )
    workspace_frame.grid(row=1, column=0, sticky="ew")
    workspace_frame.columnconfigure(1, weight=1)
    ttk.Label(
        workspace_frame, text="3D-CRT workspace", style="Heading.TLabel"
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
    path_row(
        workspace_frame,
        1,
        "3D-CRT workspace",
        "workspace_root",
        directory=True,
        helper="Browse selects a parent for a proposed new workspace outside this repository.",
        new_workspace=True,
    )
    ttk.Label(workspace_frame, text="Geometry mode", style="Surface.TLabel").grid(
        row=3, column=0, padx=(0, 14), pady=6, sticky="w"
    )
    ttk.Combobox(
        workspace_frame,
        textvariable=values["geometry_mode"],
        values=GEOMETRY_MODES,
        state="readonly",
    ).grid(row=3, column=1, padx=(0, 10), pady=6, sticky="ew")
    path_row(
        workspace_frame,
        4,
        "Machine config (optional)",
        "machine_config_path",
        directory=False,
        helper="Leave empty to use the built-in public rectangular research model.",
    )
    path_row(
        workspace_frame,
        5,
        "Calculation config (optional)",
        "calculation_config_path",
        directory=False,
        helper="Leave empty to use the legacy 101x101x101 3 mm dose tally mesh.",
    )
    runtime_frame = ttk.Frame(workspace_frame, style="Surface.TFrame")
    runtime_frame.grid(
        row=6, column=0, columnspan=3, pady=(10, 2), sticky="ew"
    )
    for column in (1, 3, 5):
        runtime_frame.columnconfigure(column, weight=1)
    for index, (label, name) in enumerate(
        (
            ("maxcas (histories/batch)", "maxcas"),
            ("maxbch (batches)", "maxbch"),
            ("OpenMP threads", "omp_threads"),
        )
    ):
        column = index * 2
        ttk.Label(runtime_frame, text=label, style="Surface.TLabel").grid(
            row=0, column=column, padx=(0 if index == 0 else 14, 8), sticky="w"
        )
        ttk.Entry(
            runtime_frame,
            textvariable=values[name],
            width=12,
        ).grid(row=0, column=column + 1, sticky="ew")
    ttk.Label(
        runtime_frame,
        text=(
            "Positive integers for newly prepared PHITS segment inputs. "
            "$OMP is official PHITS syntax; these controls do not change Sumtally."
        ),
        style="SurfaceMuted.TLabel",
        wraplength=780,
    ).grid(row=1, column=0, columnspan=6, pady=(5, 0), sticky="w")
    ttk.Checkbutton(
        workspace_frame,
        text="Allow overwrite of downstream stage summaries",
        variable=overwrite,
    ).grid(row=8, column=1, sticky="w", pady=(6, 2))

    manual_frame = ttk.Frame(
        workspace_page, style="Surface.TFrame", padding=(18, 12)
    )
    manual_frame.grid(row=2, column=0, sticky="ew", pady=(10, 0))
    manual_frame.columnconfigure(1, weight=1)
    ttk.Checkbutton(
        manual_frame,
        text="Use an existing validated CT2PHITS handoff (advanced)",
        variable=manual_handoff,
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
    manual_controls: list[tuple[ttk.Entry, ttk.Button]] = []
    manual_controls.append(
        path_row(
            manual_frame,
            1,
            "Frozen RT Plan",
            "rtplan_path",
            directory=False,
        )
    )
    manual_controls.append(
        path_row(
            manual_frame,
            2,
            "CT reference",
            "ct_reference_dicom",
            directory=False,
        )
    )
    manual_controls.append(
        path_row(
            manual_frame,
            3,
            "DATfiles",
            "ct_datfiles_root",
            directory=True,
        )
    )

    def update_manual_controls(*_args: object) -> None:
        enabled = manual_handoff.get()
        for entry, button in manual_controls:
            if enabled:
                entry.state(["!readonly"])
                button.state(["!disabled"])
            else:
                entry.state(["readonly"])
                button.state(["disabled"])
        if enabled:
            verified_handoff_available.set(False)
            handoff_status.set("Manual handoff")
        elif handoff_status.get() == "Manual handoff":
            handoff_status.set("Not generated")

    manual_handoff.trace_add("write", update_manual_controls)
    update_manual_controls()

    workspace_action_frame = ttk.Frame(
        workspace_page, style="Surface.TFrame", padding=(18, 12)
    )
    workspace_action_frame.grid(row=3, column=0, sticky="ew", pady=(2, 0))
    workspace_action_frame.columnconfigure(0, weight=1)
    ttk.Label(
        workspace_action_frame,
        text=geometry_mode_guidance(GEOMETRY_MODE_RECTANGULAR_3DCRT),
        style="SurfaceMuted.TLabel",
        wraplength=780,
    ).grid(row=0, column=0, sticky="w")

    phits_page = new_page("phits")
    phits_frame = ttk.Frame(phits_page, style="Surface.TFrame", padding=(18, 14))
    phits_frame.grid(row=0, column=0, sticky="ew")
    phits_frame.columnconfigure(1, weight=1)
    ttk.Label(phits_frame, text="PHITS execution", style="Heading.TLabel").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 6)
    )
    path_row(
        phits_frame,
        1,
        "PHITS executable",
        "phits_executable_path",
        directory=False,
    )
    ttk.Label(
        phits_frame,
        text="PHITS runs only through the explicit segment adapter and prepared workspace.",
        style="SurfaceMuted.TLabel",
    ).grid(row=3, column=1, columnspan=2, sticky="w", pady=(6, 10))
    ttk.Label(
        phits_frame,
        textvariable=phits_progress_status,
        style="Surface.TLabel",
        wraplength=780,
    ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(4, 8))

    ttk.Label(phits_frame, textvariable=phits_observation_status,
        style="SurfaceMuted.TLabel", wraplength=780).grid(
        row=5, column=0, columnspan=3, sticky="w", pady=(0, 8))

    sumtally_page = new_page("sumtally")
    sumtally_frame = ttk.Frame(
        sumtally_page, style="Surface.TFrame", padding=(18, 14)
    )
    sumtally_frame.grid(row=0, column=0, sticky="ew")
    sumtally_frame.columnconfigure(1, weight=1)
    ttk.Label(
        sumtally_frame, text="Sumtally stages", style="Heading.TLabel"
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
    path_row(
        sumtally_frame,
        1,
        "PHITS root",
        "phits_root_folder",
        directory=True,
    )
    path_row(
        sumtally_frame,
        2,
        "PHITS executable",
        "phits_executable_path",
        directory=False,
    )

    rtdose_page = new_page("rtdose")
    rtdose_frame = ttk.Frame(
        rtdose_page, style="Surface.TFrame", padding=(18, 14)
    )
    rtdose_frame.grid(row=0, column=0, sticky="ew")
    rtdose_frame.columnconfigure(1, weight=1)
    ttk.Label(rtdose_frame, text="RTDOSE conversion", style="Heading.TLabel").grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, 6)
    )
    path_row(
        rtdose_frame,
        1,
        "RTDOSE template",
        "rtdose_template_dicom",
        directory=False,
    )
    ttk.Label(
        rtdose_frame,
        textvariable=recovery_status,
        style="SurfaceMuted.TLabel",
        wraplength=780,
    ).grid(row=5, column=0, columnspan=3, pady=(8, 0), sticky="w")
    ttk.Label(
        rtdose_frame,
        text="Final DICOM patient-coordinate output",
        style="Surface.TLabel",
    ).grid(row=6, column=0, pady=(8, 0), sticky="w")
    final_output_entry = ttk.Entry(
        rtdose_frame,
        textvariable=final_rtdose_output,
    )
    final_output_entry.state(["readonly"])
    final_output_entry.grid(
        row=6, column=1, padx=(0, 10), pady=(8, 0), sticky="ew"
    )

    def open_final_rtdose_folder() -> None:
        value = final_rtdose_output.get().strip()
        if not value:
            messagebox.showinfo(
                "Final DICOM RT Dose",
                "Create or reopen a completed DICOM RT Dose first.",
            )
            return
        output_path = Path(value).expanduser()
        if not output_path.is_file():
            messagebox.showerror(
                "Final DICOM RT Dose",
                "The recorded final DICOM RT Dose is no longer available.",
            )
            return
        try:
            os.startfile(str(output_path.parent))  # type: ignore[attr-defined]
        except (AttributeError, OSError) as exc:
            append(f"Could not open final output folder: {exc}", "error")
            messagebox.showerror(
                "Final DICOM RT Dose",
                "The output folder could not be opened. Copy the displayed path instead.",
            )

    ttk.Button(
        rtdose_frame,
        text="Open folder",
        command=open_final_rtdose_folder,
    ).grid(row=6, column=2, pady=(8, 0), sticky="e")
    path_row(
        rtdose_frame,
        2,
        "CT reference",
        "ct_reference_dicom",
        directory=False,
        readonly=True,
    )
    path_row(
        rtdose_frame,
        3,
        "phits2dicom executable",
        "phits2dicom_executable_path",
        directory=False,
    )

    stage_to_nav = {
        "run_ct2phits": "ct2phits",
        "prepare_workspace": "workspace",
        "run_segments": "phits",
        "generate_sumtally": "sumtally",
        "run_sumtally": "sumtally",
        "prepare_rtdose": "rtdose",
        "run_rtdose": "rtdose",
    }

    def set_busy(stage_key: str | None) -> None:
        if stage_key is None:
            execution_guard.finish()
        else:
            execution_guard.begin(stage_key)
            if stage_key in STRUCTURE_EVALUATION_UPSTREAM_STAGES:
                invalidate_structure_evaluation_result(
                    "Unavailable: upstream calculation evidence is being "
                    "regenerated; request evaluation again after verified "
                    "Sumtally success."
                )
        for control in workspace_selection_controls:
            control.state(["disabled"] if stage_key else ["!disabled"])
        refresh_action_button_states()
        busy_label = (
            "Research geometry evidence verification"
            if stage_key == "research_geometry"
            else "Research partial tally RT Dose"
            if stage_key == "research_partial_export"
            else "Structure relative-error evaluation"
            if stage_key == "evaluate_structure_rerr"
            else stage_by_key(stage_key).label
            if stage_key
            else ""
        )
        global_status.set(
            f"Running {busy_label}…" if stage_key else "Ready"
        )

    def refresh_phits_progress() -> None:
        nonlocal phits_preflight
        nonlocal phits_progress_run_id
        nonlocal phits_progress_anchor_key
        nonlocal phits_progress_anchor_elapsed
        nonlocal phits_progress_anchor_monotonic
        nonlocal phits_progress_validation_summary
        nonlocal phits_progress_validation_accepted
        if (
            execution_guard.active_stage != "run_segments"
            or phits_progress_summary_path is None
        ):
            observation_presentation.reset()
            phits_observation_status.set("Observation unavailable: no owned active segment.")
            return
        if not progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path):
            observation_presentation.reset()
            phits_observation_status.set("Observation unavailable: workspace selection changed.")
            phits_progress_status.set("Workspace selection changed; previous invocation progress is not displayed.")
            return
        summary = read_summary(phits_progress_summary_path)
        workspace_root = phits_progress_summary_path.parent.parent
        from dicomxphits.segment_preflight import read_receipt
        try:
            receipt = read_receipt(workspace_root, nonce=phits_control.nonce)
            phits_preflight = phits_preflight_tracker.accept(
                receipt, root=workspace_root, nonce=phits_control.nonce)
        except (OSError, ValueError, TypeError):
            phits_preflight = None
        cancel_button = action_buttons.get("cancel_preparation")
        if cancel_button is not None:
            cancel_button.state(["!disabled"] if cancel_button_ready() else ["disabled"])
        if phits_preflight is not None:
            phits_progress_run_id = phits_preflight["run_id"]
            if not phits_preflight["child_committed"]:
                phits_progress_status.set(
                    f"PHITS not started; {phits_preflight['phase']}; "
                    f"scanned {phits_preflight['scanned_files']} files / "
                    f"{phits_preflight['scanned_bytes']} bytes; "
                    f"elapsed {_format_progress_duration(phits_preflight['elapsed_seconds'])}. "
                    "No completion-time estimate. Sumtally remains disabled.")
                phits_observation_status.set("Observation unavailable: no PHITS child committed.")
                if phits_preflight["phase"] == "cancelled_before_launch":
                    phits_stop_status.set("Preparation cancellation recorded; waiting for controller exit.")
                elif not phits_cancel_sent:
                    phits_stop_status.set("Cancel preparation is available before the first PHITS launch.")
                root.after(250, refresh_phits_progress)
                return
        (
            selected,
            phits_progress_validation_summary,
            phits_progress_validation_accepted,
        ) = select_cached_workspace_segment_progress_summary(
            summary,
            workspace_root=workspace_root,
            expected_run_id=phits_progress_run_id,
            prior_run_id=phits_progress_prior_run_id,
            cached_summary=phits_progress_validation_summary,
            cached_accepted=phits_progress_validation_accepted,
        )
        phits_observation_status.set(observation_presentation.refresh(
            workspace_root, selected, active=selected is not None))
        if selected is not None:
            selected_run_id = segment_progress_run_id(selected)
            assert selected_run_id is not None
            phits_progress_run_id = selected_run_id
            anchor_key = (selected_run_id, str(selected.get("updated_at") or ""))
            if anchor_key != phits_progress_anchor_key:
                phits_progress_anchor_key = anchor_key
                phits_progress_anchor_elapsed = float(
                    selected.get("elapsed_seconds") or 0.0
                )
                phits_progress_anchor_monotonic = time.monotonic()
            live_elapsed = phits_progress_anchor_elapsed + max(
                0.0,
                time.monotonic() - phits_progress_anchor_monotonic,
            )
            display = format_segment_progress(
                selected,
                process_active=True,
                live_elapsed_seconds=live_elapsed,
                verification_pending=phits_preflight is not None and phits_preflight["phase"] == "verifying",
            )
            if display is not None:
                phits_progress_status.set(display)
            if selected.get("stop_requested") is not None:
                phits_stop_status.set("Stop pending: the committed segment will finish and be validated.")
            elif not phits_stop_sent:
                phits_stop_status.set("Stop after current segment is available." if stop_available(selected)
                    else "Stop unavailable: this invocation lacks supported retry/control evidence.")
            if phits_preflight is not None and phits_preflight["phase"] == "verifying":
                phits_progress_status.set(
                    f"{display or ''} Scanned {phits_preflight['scanned_files']} files / "
                    f"{phits_preflight['scanned_bytes']} bytes. Sumtally remains disabled.")
                if selected.get("stop_requested") is not None:
                    phits_stop_status.set("Stop acknowledged; required result verification remains pending.")
            if (phits_preflight is not None and phits_preflight["cancel_rejected_request_id"] is not None
                and not phits_stop_sent and selected.get("stop_requested") is None):
                phits_stop_status.set("Preparation cancellation rejected: a segment was committed. Use Stop after current segment.")
        button = action_buttons.get("stop_segments")
        if button is not None:
            button.state(["!disabled"] if stop_button_ready() else ["disabled"])
        root.after(250, refresh_phits_progress)

    def finish_phits_progress(summary: Mapping[str, object] | None = None) -> None:
        nonlocal phits_progress_run_id
        observation_presentation.reset()
        phits_observation_status.set("Observation unavailable: no owned active segment.")
        phits_stop_status.set(terminal_stop_hint(None))
        if not progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path):
            return
        if summary is None and phits_progress_summary_path is not None:
            summary = read_summary(phits_progress_summary_path)
        workspace_root = (
            phits_progress_summary_path.parent.parent
            if phits_progress_summary_path is not None
            else None
        )
        selected = (
            select_workspace_segment_progress_summary(
                summary,
                workspace_root=workspace_root,
                expected_run_id=phits_progress_run_id,
                prior_run_id=phits_progress_prior_run_id,
            )
            if workspace_root is not None
            else None
        )
        if selected is not None:
            phits_progress_run_id = segment_progress_run_id(selected)
        phits_stop_status.set(terminal_stop_hint(selected))
        phits_progress_status.set(
            format_terminal_segment_progress(
                summary,
                workspace_root=workspace_root,
                expected_run_id=phits_progress_run_id,
                prior_run_id=phits_progress_prior_run_id,
            )
        )

    def finish_stage_error(spec: StageSpec, message: str, *, validation: bool) -> None:
        if spec.key == "run_segments" and execution_guard.active_stage == "run_segments":
            if not progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path):
                phits_stop_status.set(terminal_stop_hint(None))
                append("Previous workspace invocation failed; inspect that workspace for details.", "error")
                set_busy(None)
                return
            finish_phits_progress()
        rtdose_state = current_rtdose_state()
        nav_status[stage_to_nav[spec.key]].set(
            validation_nav_status(spec.key, rtdose_state=rtdose_state)
            if validation
            else "Failed"
        )
        append(
            f"{spec.label}: {'validation failed' if validation else 'failed'}: {message}",
            "info"
            if validation
            and spec.key == "prepare_rtdose"
            and rtdose_state in {RTDOSE_PREPARED, RTDOSE_COMPLETED}
            else "error",
        )
        if (
            validation
            and spec.key == "prepare_rtdose"
            and rtdose_state in {RTDOSE_PREPARED, RTDOSE_COMPLETED}
        ):
            messagebox.showinfo(spec.label, message)
        else:
            messagebox.showerror(spec.label, message)
        set_busy(None)

    def finish_stage_success(spec: StageSpec, result: StageResult) -> None:
        status = _stage_status(result)
        if spec.key == "run_segments" and not progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path):
            phits_stop_status.set(terminal_stop_hint(None))
            append("Previous workspace invocation ended; inspect the selected workspace for its status.")
            set_busy(None)
            return
        if spec.key == "run_segments":
            if result.return_code == 5:
                from dicomxphits.segment_preflight import validate_gui_cancellation
                try:
                    receipt = validate_gui_cancellation(result.summary,
                        root=phits_progress_summary_path.parent.parent,
                        nonce=phits_control.nonce, run_id=phits_progress_run_id,
                        request_id=phits_control.cancel_request_id)
                except (ValueError, TypeError, OSError) as exc:
                    finish_stage_error(spec, str(exc), validation=False)
                    return
                nav_status[stage_to_nav[spec.key]].set("Preparation cancelled")
                phits_progress_status.set("Preparation cancelled; no PHITS launched. Sumtally remains disabled.")
                phits_stop_status.set("A new explicit preparation check is required before execution.")
                append("PHITS preparation cancelled before first launch; no calculation result was produced.")
                set_busy(None)
                return
            if verified_user_stop(result, expected_run_id=phits_progress_run_id,
                prior_run_id=phits_progress_prior_run_id):
                finish_phits_progress(result.summary)
                nav_status[stage_to_nav[spec.key]].set("User stopped")
                phits_stop_status.set("User stopped. Use Run incomplete segments to continue.")
                append("PHITS: user stopped at a verified segment boundary; Sumtally remains disabled.", "info")
                set_busy(None)
                return
            if result.return_code == 4 or (result.summary and result.summary.get("stage_status") == "stopped"):
                phits_progress_status.set("Invalid / incomplete stop evidence. Sumtally remains disabled.")
                finish_stage_error(spec, "Stop exit and validated invocation evidence do not agree.", validation=False)
                phits_progress_status.set("Invalid / incomplete stop evidence. Sumtally remains disabled.")
                return
            finish_phits_progress(result.summary)
        success = result.return_code == 0 and status in {
            "completed",
            "success",
            "prepared",
        }
        if not success:
            failure_reason = None
            if result.summary:
                candidate = result.summary.get("failure_reason")
                if isinstance(candidate, str) and candidate.strip():
                    failure_reason = candidate.strip()
            raw_message = (
                failure_reason
                or result.stderr.strip()
                or f"{spec.label} returned {status}. Review {result.summary_path}."
            )
            message = _friendly_stage_failure(spec, raw_message)
            nav_status[stage_to_nav[spec.key]].set("Failed")
            append(
                f"{spec.label}: failed: {message}; summary: {result.summary_path}",
                "error",
            )
            if message != raw_message:
                append(f"Technical detail: {raw_message}", "warning")
            messagebox.showerror(spec.label, message)
            set_busy(None)
            return
        if spec.key == "run_ct2phits" and success:
            try:
                handoff = _ct2phits_handoff_from_result(result)
            except GuiValidationError as exc:
                finish_stage_error(spec, str(exc), validation=False)
                return
            for name, value in handoff.items():
                values[name].set(value)
            manual_handoff.set(False)
            verified_handoff_available.set(True)
            handoff_status.set("Verified frozen handoff")
            append("Frozen CT2PHITS handoff applied to downstream preparation.", "success")
        nav_status[stage_to_nav[spec.key]].set(successful_nav_status(spec.key))
        append(
            f"{spec.label}: {status}; summary: {result.summary_path}",
            "success" if success else "warning",
        )
        if spec.key == "prepare_workspace":
            append(geometry_mode_guidance(geometry_mode_value(config_from_entries())))
        if result.stderr:
            append(result.stderr.strip(), "warning")
        if spec.key in {
            "generate_sumtally",
            "run_sumtally",
            "prepare_rtdose",
            "run_rtdose",
        }:
            refresh_rtdose_workflow_state()
        if spec.key == "run_segments" and existing_case_mode.get():
            inspect_selected_existing_workspace()
        set_busy(None)
        if spec.key == "prepare_rtdose":
            append("RTDOSE is prepared. Next: click Run RTDOSE.", "info")
            rtdose_run_button.focus_set()
        if os.path.lexists(Path(values["workspace_root"].get()).expanduser() / GEOMETRY_RECEIPT_PATH):
            root.after(0, reread_research_acceptance)

    def start_stage(stage_key: str, *, retry_plan: dict | None = None) -> None:
        nonlocal phits_control, phits_stop_sent
        nonlocal phits_cancel_sent, phits_preflight, phits_preflight_tracker
        nonlocal phits_progress_run_id
        nonlocal phits_progress_prior_run_id
        nonlocal phits_progress_summary_path
        nonlocal phits_progress_anchor_key
        nonlocal phits_progress_validation_summary
        nonlocal phits_progress_validation_accepted
        if execution_guard.active_stage is not None:
            append("Another stage is already running.", "warning")
            return
        spec = stage_by_key(stage_key)
        resolution = refresh_tool_profile()
        profile_issues = resolution.issues_for_stage(stage_key)
        if profile_issues:
            message = "\n".join(
                f"- {issue.role}: {issue.message}" for issue in profile_issues
            )
            finish_stage_error(spec, message, validation=True)
            return
        config = config_from_entries()
        if stage_key == "run_ct2phits":
            try:
                coarse = _ct2phits_coarse_values(config)
            except GuiValidationError as exc:
                finish_stage_error(spec, str(exc), validation=True)
                return
        if stage_key == "run_ct2phits":
            if applied_ct_volume is not None and not applied_ct_volume.still_current():
                invalidate_ct_clipping()
                finish_stage_error(spec, "CT source changed; reopen the preview", validation=True)
                return
            bounds_for_warning = applied_ct_bounds if config.ct_clipping_bounds is not None else None
            if bounds_for_warning is None and coarse != CT2PHITS_COARSE_GRAINING:
                if not config.confirmed_non_patient_phantom:
                    finish_stage_error(
                        spec, "Confirm non-patient phantom data before inspecting CT geometry",
                        validation=True,
                    )
                    return
                try:
                    source = select_ct_series(
                        Path(config.ct_dicom_root),
                        series_instance_uid=config.ct_series_instance_uid.strip() or None,
                    )
                    bounds_for_warning = ClipBounds(
                        1, source.columns, 1, source.rows, 1, len(source.files),
                    )
                except ValueError as exc:
                    finish_stage_error(spec, str(exc), validation=True)
                    return
            if bounds_for_warning is not None:
                try:
                    coverage = coarse_coverage(bounds_for_warning, coarse)
                except ClipError as exc:
                    finish_stage_error(spec, str(exc), validation=True)
                    return
                if coverage.has_discarded_source:
                    warning = coverage.warning()
                    append(warning, "warning")
                    if not show_ct_clipping_warning(warning):
                        append("CT2PHITS conversion cancelled after clipping warning.", "info")
                        return
        if retry_plan is not None:
            if Path(config.workspace_root).expanduser().resolve() != Path(retry_plan["workspace_root"]):
                messagebox.showerror("Run incomplete segments", "Workspace selection changed; create a new preview.")
                return
            config = replace(config, retry_source_sha256=retry_plan["source_sha256"])
        try:
            if spec.key == "prepare_workspace":
                validate_prepare_handoff_selection(
                    manual_handoff_selected=manual_handoff.get(),
                    verified_handoff_available=verified_handoff_available.get(),
                )
            workspace = validate_stage(config, spec)
        except GuiValidationError as exc:
            finish_stage_error(spec, str(exc), validation=True)
            return
        if spec.key == "run_ct2phits":
            verified_handoff_available.set(False)
            handoff_status.set("Not generated")
        set_busy(stage_key)
        nav_status[stage_to_nav[stage_key]].set("Running")
        append(f"{spec.label}: started")
        if stage_key == "run_segments":
            from dicomxphits.segment_stop import ControllerPipe
            phits_control = ControllerPipe()
            phits_stop_sent = False
            phits_cancel_sent = False
            phits_preflight = None
            phits_preflight_tracker = ReceiptTracker()
            phits_stop_status.set("Waiting for owned stop-capable evidence.")
            phits_progress_summary_path = workspace / spec.summary_relative_path
            prior_summary = read_summary(phits_progress_summary_path)
            phits_progress_prior_run_id = segment_progress_run_id(prior_summary)
            phits_progress_run_id = None
            observation_presentation.reset()
            phits_observation_status.set("Observation waiting for the current owned segment.")
            phits_progress_anchor_key = None
            phits_progress_validation_summary = None
            phits_progress_validation_accepted = False
            phits_progress_status.set(
                "Starting PHITS segment execution; waiting for the first progress record."
            )
            root.after(100, refresh_phits_progress)

        def worker() -> None:
            try:
                result = run_stage(config, stage_key,
                    control_client=phits_control if stage_key == "run_segments" else None)
            except Exception as exc:
                message = _friendly_exception(spec, exc)
                root.after(
                    0,
                    lambda: finish_stage_error(spec, message, validation=False),
                )
                return
            root.after(0, lambda: finish_stage_success(spec, result))

        threading.Thread(target=worker, daemon=True).start()

    def request_preparation_cancel() -> None:
        nonlocal phits_cancel_sent
        if not cancel_button_ready():
            return
        client = phits_control
        run_id = phits_preflight["run_id"]
        workspace = str(phits_progress_summary_path.parent.parent.resolve())
        phits_cancel_sent = True
        phits_stop_status.set("Preparation cancellation sending; not yet acknowledged.")
        refresh_action_button_states()

        def send():
            try:
                client.send(workspace, run_id, cancel_preparation=True)
                message = "Preparation cancellation sent; waiting for durable acknowledgement."
            except (OSError, ValueError) as exc:
                message = f"Preparation cancellation delivery failed: {exc}"
            def delivered():
                if (phits_control is client and execution_guard.active_stage == "run_segments"
                    and progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path)
                    and phits_preflight is not None and phits_preflight["run_id"] == run_id
                    and phits_preflight["phase"] != "cancelled_before_launch"):
                    phits_stop_status.set(message)
            root.after(0, delivered)
        threading.Thread(target=send, daemon=True).start()

    def request_segment_stop() -> None:
        nonlocal phits_stop_sent
        if (execution_guard.active_stage != "run_segments" or phits_stop_sent
            or phits_control is None or not phits_progress_validation_accepted
            or not progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path)
            or not stop_available(phits_progress_validation_summary)):
            return
        client = phits_control
        run_id = phits_progress_run_id
        workspace = str(phits_progress_summary_path.parent.parent.resolve())
        phits_stop_sent = True
        phits_stop_status.set("Stop request sending; not yet acknowledged.")
        refresh_action_button_states()

        def delivery(message):
            if (phits_control is client and execution_guard.active_stage == "run_segments"
                and phits_progress_run_id == run_id
                and progress_workspace_matches(values["workspace_root"].get(), phits_progress_summary_path)
                and not (phits_progress_validation_summary or {}).get("stop_requested")):
                phits_stop_status.set(message)

        def send():
            try:
                client.send(workspace, run_id)
                message = "Stop request sent; waiting for durable acknowledgement."
            except (OSError, ValueError) as exc:
                message = f"Stop request delivery failed; no safe stop confirmed: {exc}"
            root.after(0, lambda: delivery(message))
        threading.Thread(target=send, daemon=True).start()

    def invalidate_research_selection(*_args):
        nonlocal research_generation, research_verified_workspace, research_rtdose_state
        research_generation += 1
        research_verified_workspace = None
        research_rtdose_state = RTDOSE_PHITS_INCOMPLETE
        workspace = Path(values["workspace_root"].get()).expanduser()
        partial_export_status.set("")
        research_status.set(
            RESEARCH_NOTICE + " Re-read acceptance to verify this workspace."
            if os.path.lexists(workspace / GEOMETRY_RECEIPT_PATH)
            else "Research geometry acceptance has not been requested."
        )
        refresh_action_button_states()

    def research_job(work, finish, *, stage="research_geometry"):
        if execution_guard.active_stage is not None:
            return
        selected = Path(values["workspace_root"].get()).expanduser().resolve()
        generation = research_generation
        set_busy(stage)

        def deliver(value=None, error=None):
            nonlocal research_verified_workspace
            set_busy(None)
            if generation != research_generation or selected != Path(values["workspace_root"].get()).expanduser().resolve():
                return
            if error is not None:
                if stage == "research_geometry":
                    research_verified_workspace = None
                    research_status.set(f"Research acceptance unavailable: {error}")
                    title = "Research geometry acceptance"
                else:
                    partial_export_status.set("Research partial tally RT Dose unavailable.")
                    title = "Research partial tally RT Dose"
                append(f"{title}: {error}", "warning")
                messagebox.showerror(title, error)
                refresh_action_button_states()
                return
            finish(value)

        def worker():
            try:
                value = work(selected, generation)
            except Exception as exc:
                detail = str(exc)
                root.after(0, lambda: deliver(error=detail))
                return
            root.after(0, lambda: deliver(value=value))
        threading.Thread(target=worker, daemon=True).start()

    def reread_research_acceptance():
        def read(selected, _generation):
            # All potentially large hash/parse work stays off the Tk thread.
            if not segment_execution_authorizes_sumtally(selected):
                raise ValueError("Saved PHITS evidence or research receipt is not valid")
            return rtdose_stage_state(selected), inspect_existing_workspace(selected)

        def finished(result):
            nonlocal research_verified_workspace, research_rtdose_state, recovery_inspection
            selected = Path(values["workspace_root"].get()).expanduser().resolve()
            research_rtdose_state, recovery_inspection = result
            if os.path.lexists(selected / GEOMETRY_RECEIPT_PATH):
                research_verified_workspace = selected
                research_status.set(RESEARCH_NOTICE + " Receipt revalidated.")
                nav_status["phits"].set("Failed — research accepted")
                phits_progress_status.set("PHITS failed with geometry recovery. Existing tallies accepted for research only.")
                append(RESEARCH_NOTICE + " Receipt revalidated; downstream actions remain separate.", "warning")
            else:
                research_status.set("No research receipt. Ordinary PHITS success checks apply.")
            refresh_rtdose_workflow_state()
        research_job(read, finished)

    def start_research_geometry_preview():
        if execution_guard.active_stage is not None:
            return
        workspace = Path(values["workspace_root"].get()).expanduser().resolve()
        selected = filedialog.askdirectory(title="Select the exact retained PHITS staging directory",
                                           initialdir=str(workspace / "analysis"))
        if not selected:
            return
        try:
            staging = Path(selected).resolve().relative_to(workspace).as_posix()
        except ValueError:
            messagebox.showerror("Research geometry acceptance", "Select staging within the current workspace.")
            return

        def review_ready(review):
            if not review.current(Path(values["workspace_root"].get()), research_generation):
                return
            messagebox.showinfo("Research geometry evidence", review.text())
            reason = simpledialog.askstring("Research acceptance reason",
                "Record a research-only reason. Do not include names, identifiers, or absolute paths.", parent=root)
            if reason is None or not reason.strip():
                return
            if not messagebox.askyesno("Research geometry acceptance",
                    review.text() + f"\n\nReason: {reason}\n\n既存タリを研究用途で受け入れて続けますか？ yes/no"):
                return
            research_job(lambda current, generation: review.confirm(workspace_root=current,
                generation=generation, reason=reason, confirmed=True),
                lambda _receipt: reread_research_acceptance())

        research_job(lambda current, generation: ResearchGeometryReview.prepare(current, staging, generation),
                     review_ready)

    def start_partial_tally_export():
        if execution_guard.active_stage is not None:
            return
        config = config_from_entries()
        workspace = Path(config.workspace_root).expanduser().resolve()
        rtplan = _resolved_path(config, "rtplan_path")
        ct_reference = _resolved_path(config, "ct_reference_dicom")
        title = "Research partial tally RT Dose"

        def show_result(receipt):
            saved = receipt["plan"]["snapshot"]
            path = workspace / receipt["rtdose"]["path"]
            detail = (f"Research only. {saved['saved_batches']}/{saved['planned_batches']} batches saved. "
                      f"Final PHITS geometry diagnostics unavailable.\n{path}")
            partial_export_status.set(detail)
            append(detail, "warning")

        stage = "research_partial_export"
        if os.path.lexists(workspace / partial_export.RECEIPT):
            research_job(lambda current, _: partial_export.verify(
                current, rtplan=rtplan, ct_reference=ct_reference), show_result, stage=stage)
            return
        choice = filedialog.askdirectory(title="Select the exact retained PHITS staging directory",
                                         initialdir=str(workspace / "analysis"), parent=root)
        if not choice:
            return
        try:
            staging = Path(os.path.abspath(choice)).relative_to(workspace).as_posix()
        except ValueError:
            messagebox.showerror(title, "Select staging within the current workspace.")
            return
        from dicomxphits.prepare_3dcrt_workspace import ExternalToolPaths

        inputs = partial_export.ExportInputs(
            ExternalToolPaths(config.phits_root_folder, config.phits_executable_path,
                              config.phits2dicom_executable_path),
            rtplan, ct_reference, _resolved_path(config, "rtdose_template_dicom"),
        )
        generation = research_generation

        def review_ready(preview):
            saved = preview["plan"]["snapshot"]
            if saved["failure_evidence"]["route"] == "bound_post_batch":
                failure = "OpenMP finalization was observed after the last planned batch.\n"
            else:
                failure = "Recorded stack overflow. The finalization phase is unavailable.\n"
            accepted = messagebox.askyesno(
                title,
                f"PHITS failed in segment {saved['segment_id']} (exit {saved['exit_code']}).\n"
                f"{failure}"
                f"Saved tally: {saved['saved_batches']}/{saved['planned_batches']} batches.\n"
                "Final geometry diagnostics are unavailable.\n"
                "The DICOM will be labelled for research use only.\n\n"
                "Export the saved tally as research RT Dose without particle transport?",
            )
            if accepted and generation == research_generation and config == config_from_entries():
                research_job(lambda current, _: partial_export.export(
                    current, staging, inputs, expected_digest=preview["plan_digest"],
                    acknowledge_research_only=True), show_result, stage=stage)

        research_job(lambda current, _: partial_export.preview(current, staging, inputs),
                     review_ready, stage=stage)

    def start_incomplete_preview() -> None:
        if execution_guard.active_stage is not None:
            return
        config = config_from_entries()
        set_busy("run_segments")
        global_status.set("Checking incomplete segment evidence…")

        def show_plan(plan):
            set_busy(None)
            if Path(values["workspace_root"].get()).expanduser().resolve() != Path(plan["workspace_root"]):
                messagebox.showerror("Run incomplete segments", "Workspace selection changed; create a new preview.")
                return
            if not plan["scheduled"]:
                messagebox.showinfo("Run incomplete segments", "All active segments are verified. Use the downstream workflow.")
                return
            if messagebox.askyesno("Run incomplete segments", incomplete_plan_text(plan)):
                start_stage("run_segments", retry_plan=plan)

        def failed(message):
            set_busy(None)
            messagebox.showerror("Run incomplete segments", message)

        def worker():
            try:
                plan = incomplete_plan_for_config(config)
            except Exception as exc:
                root.after(0, lambda message=str(exc): failed(message))
                return
            root.after(0, lambda: show_plan(plan))
        threading.Thread(target=worker, daemon=True).start()

    def start_workspace_rtdose_recovery() -> None:
        inspection = recovery_inspection
        if inspection is None or not inspection.can_create_rtdose:
            messagebox.showerror(
                "Create DICOM RT Dose",
                "Open an existing case and resolve the displayed evidence issue first.",
            )
            return
        if execution_guard.active_stage is not None:
            append("Another stage is already running.", "warning")
            return
        stages = ", ".join(stage_by_key(key).label for key in inspection.stage_sequence)
        confirmed = messagebox.askyesno(
            "Create DICOM RT Dose",
            "Verified PHITS results will remain unchanged.\n\n"
            f"The GUI will preserve conflicting downstream files in recovery_history "
            f"and run: {stages}.\n\nContinue?",
        )
        if not confirmed:
            return
        config = config_from_entries()
        missing_roles: list[str] = []
        for stage_key in inspection.stage_sequence:
            missing_roles.extend(
                f"{issue.role}: {issue.message}"
                for issue in refresh_tool_profile().issues_for_stage(stage_key)
            )
        if missing_roles:
            messagebox.showerror("Create DICOM RT Dose", "\n".join(dict.fromkeys(missing_roles)))
            return
        set_busy("generate_sumtally" if "generate_sumtally" in inspection.stage_sequence else inspection.stage_sequence[0])
        global_status.set("Creating DICOM RT Dose…")
        append(
            "Existing-case RT Dose recovery started. PHITS segment execution will not run."
        )

        def progress(stage_key: str, result: StageResult | None) -> None:
            if result is None:
                root.after(
                    0,
                    lambda key=stage_key: append(
                        f"Recovery: {stage_by_key(key).label} started"
                    ),
                )
                return
            root.after(
                0,
                lambda key=stage_key, value=result: append(
                    f"Recovery: {stage_by_key(key).label} {_stage_status(value)}; "
                    f"summary: {value.summary_path}",
                    "success" if value.return_code == 0 else "error",
                ),
            )

        def worker() -> None:
            try:
                run_workspace_recovery(config, inspection, progress=progress)
                completed = inspect_existing_workspace(inspection.workspace_root)
                if completed.state != RECOVERY_COMPLETE or completed.final_output is None:
                    raise WorkspaceRecoveryError(
                        "RT Dose stages finished but the current corrected DICOM output did not validate."
                    )
            except Exception as exc:
                detail = str(exc)
                root.after(0, lambda: finish_recovery_error(detail))
                return
            root.after(0, lambda: finish_recovery_success(completed))

        threading.Thread(target=worker, daemon=True).start()

    def start_structure_relative_error_evaluation() -> None:
        if execution_guard.active_stage is not None:
            append("Another stage is already running.", "warning")
            return
        workspace_text = values["workspace_root"].get().strip()
        rtstruct_text = structure_rtstruct_path.get().strip()
        try:
            roi_number = structure_roi_number(structure_roi_number_value.get())
        except GuiValidationError as exc:
            messagebox.showerror("Structure r.err unavailable", str(exc))
            return
        if not structure_evaluation_enabled(
            workspace_root=workspace_text,
            rtstruct_path=rtstruct_text,
            roi_number=str(roi_number),
            rtplan_path=values["rtplan_path"].get(),
            ct_reference_path=values["ct_reference_dicom"].get(),
            busy=False,
            combined_error_ready=current_structure_binding_ready(),
        ):
            messagebox.showerror(
                "Structure r.err unavailable",
                "Verified Sumtally success and all explicit inputs are required.",
            )
            return
        request = {
            "workspace_root": Path(workspace_text).expanduser(),
            "rtstruct_path": Path(rtstruct_text).expanduser(),
            "roi_number": roi_number,
            "rtplan_path": Path(values["rtplan_path"].get()).expanduser(),
            "ct_reference_path": Path(
                values["ct_reference_dicom"].get()
            ).expanduser(),
        }
        request_ticket = structure_evaluation_guard.begin(
            current_structure_evaluation_inputs()
        )
        set_busy("evaluate_structure_rerr")
        structure_result_status.set(
            "Evaluating the explicitly selected ROI against verified combined evidence…"
        )
        append(f"Post-completion Structure r.err: ROI {roi_number} requested")

        def request_is_current() -> bool:
            return structure_evaluation_guard.is_current(
                request_ticket,
                current_structure_evaluation_inputs(),
            )

        def discard_stale_completion() -> None:
            append(
                "Post-completion Structure r.err result discarded because "
                "its GUI inputs changed after the request.",
                "warning",
            )
            set_busy(None)

        def finish_success(result: dict[str, object]) -> None:
            if not request_is_current():
                discard_stale_completion()
                return
            from dicomxphits.structure_relative_error import (
                format_structure_relative_error,
            )

            structure_result_status.set(format_structure_relative_error(result))
            append(
                "Post-completion Structure r.err: validated scalar summary "
                f"published at {result['result_path']}",
                "success",
            )
            set_busy(None)

            root.after(
                STRUCTURE_RESULT_REVALIDATION_INTERVAL_MS,
                lambda: revalidate_retained_result(result),
            )

        def revalidate_retained_result(expected_result: dict[str, object]) -> None:
            if not request_is_current():
                return
            if execution_guard.active_stage is not None:
                root.after(
                    STRUCTURE_RESULT_REVALIDATION_INTERVAL_MS,
                    lambda: revalidate_retained_result(expected_result),
                )
                return

            def finish_revalidation() -> None:
                if not request_is_current():
                    return
                root.after(
                    STRUCTURE_RESULT_REVALIDATION_INTERVAL_MS,
                    lambda: revalidate_retained_result(expected_result),
                )

            def invalidate_stale_result(message: str) -> None:
                if not request_is_current():
                    return
                invalidate_structure_evaluation_result(
                    "Unavailable: displayed Structure result evidence changed; "
                    "request evaluation again."
                )
                append(
                    "Post-completion Structure r.err result invalidated after "
                    f"evidence revalidation failed: {message}",
                    "warning",
                )

            def verifier() -> None:
                try:
                    from dicomxphits.structure_relative_error import (
                        revalidate_structure_relative_error_result,
                    )

                    revalidate_structure_relative_error_result(
                        **request,
                        expected_result=expected_result,
                    )
                except Exception as exc:
                    root.after(
                        0,
                        lambda detail=str(exc): invalidate_stale_result(detail),
                    )
                    return
                root.after(0, finish_revalidation)

            threading.Thread(target=verifier, daemon=True).start()

        def finish_error(message: str) -> None:
            if not request_is_current():
                discard_stale_completion()
                return
            structure_result_status.set(f"Unavailable: {message}")
            append(
                f"Post-completion Structure r.err unavailable: {message}",
                "warning",
            )
            set_busy(None)
            messagebox.showerror("Structure r.err unavailable", message)

        def worker() -> None:
            try:
                from dicomxphits.structure_relative_error import (
                    evaluate_structure_relative_error,
                    revalidate_structure_relative_error_result,
                )

                result = evaluate_structure_relative_error(**request)
                result = revalidate_structure_relative_error_result(
                    **request,
                    expected_result=result,
                )
            except Exception as exc:
                root.after(0, lambda detail=str(exc): finish_error(detail))
                return
            root.after(0, lambda: finish_success(result))

        threading.Thread(target=worker, daemon=True).start()

    def finish_recovery_error(message: str) -> None:
        nonlocal recovery_inspection
        recovery_inspection = inspect_existing_workspace(
            Path(values["workspace_root"].get())
        )
        recovery_status.set(
            "RT Dose creation stopped safely. Existing PHITS results were not rerun. "
            "Review the activity log, then retry the suggested downstream action."
        )
        append(f"Create DICOM RT Dose stopped: {message}", "error")
        messagebox.showerror(
            "Create DICOM RT Dose",
            "RT Dose creation stopped safely.\n\n"
            "Existing PHITS results were not rerun or changed.\n"
            "Review the activity log for details, then retry the recovery action.",
        )
        set_busy(None)

    def finish_recovery_success(inspection: WorkspaceRecoveryInspection) -> None:
        nonlocal recovery_inspection
        recovery_inspection = inspection
        assert inspection.final_output is not None
        final_rtdose_output.set(str(inspection.final_output))
        recovery_status.set(
            "DICOM RT Dose completed in standard DICOM patient coordinates."
        )
        nav_status["sumtally"].set("Completed")
        nav_status["rtdose"].set("Completed")
        append(
            f"DICOM RT Dose completed: {inspection.final_output}",
            "success",
        )
        set_busy(None)
        show_page("rtdose")
        messagebox.showinfo(
            "DICOM RT Dose completed",
            "The standard DICOM patient-coordinate RT Dose was created.\n\n"
            f"{inspection.final_output}",
        )

    ct2_button = ttk.Button(
        ct2_actions,
        text="Run CT2PHITS",
        style="Primary.TButton",
        command=lambda: start_stage("run_ct2phits"),
    )
    ct2_button.grid(row=0, column=1, sticky="e")
    action_buttons["run_ct2phits"] = ct2_button

    workspace_button = ttk.Button(
        workspace_action_frame,
        text="Prepare workspace",
        style="Primary.TButton",
        command=lambda: start_stage("prepare_workspace"),
    )
    workspace_button.grid(row=0, column=1, padx=(18, 0), sticky="e")
    action_buttons["prepare_workspace"] = workspace_button

    phits_button = ttk.Button(
        phits_frame,
        text="Run PHITS segments",
        style="Primary.TButton",
        command=lambda: start_stage("run_segments"),
    )
    phits_button.grid(row=5, column=2, pady=(10, 0), sticky="e")
    action_buttons["run_segments"] = phits_button
    retry_button = ttk.Button(phits_frame, text="Run incomplete segments…", command=start_incomplete_preview)
    retry_button.grid(row=6, column=2, pady=(8, 0), sticky="e")
    action_buttons["retry_segments"] = retry_button
    stop_button = ttk.Button(phits_frame, text="Stop after current segment", command=request_segment_stop)
    stop_button.grid(row=7, column=2, pady=(8, 0), sticky="e")
    action_buttons["stop_segments"] = stop_button
    cancel_button = ttk.Button(phits_frame, text="Cancel preparation", command=request_preparation_cancel)
    cancel_button.grid(row=7, column=1, pady=(8, 0), sticky="e")
    action_buttons["cancel_preparation"] = cancel_button
    ttk.Label(phits_frame, textvariable=phits_stop_status, wraplength=760,
        style="Surface.TLabel").grid(row=8, column=0, columnspan=3, sticky="w", pady=(8, 0))
    research_button = ttk.Button(phits_frame, text="Review saved geometry recovery…",
                                command=start_research_geometry_preview)
    research_button.grid(row=9, column=1, pady=(8, 0), sticky="e")
    action_buttons["accept_geometry"] = research_button
    research_read_button = ttk.Button(phits_frame, text="Re-read research acceptance",
                                     command=reread_research_acceptance)
    research_read_button.grid(row=9, column=2, pady=(8, 0), sticky="e")
    action_buttons["reread_geometry"] = research_read_button
    for page, row in ((phits_frame, 10), (sumtally_page, 99), (rtdose_page, 99)):
        ttk.Label(page, textvariable=research_status, wraplength=760,
                  style="Surface.TLabel").grid(row=row, column=0, columnspan=3, sticky="ew", pady=(8, 0))
    partial_button = ttk.Button(phits_frame, text="Export partial tally as research RT Dose…",
                                command=start_partial_tally_export)
    partial_button.grid(row=11, column=2, sticky="e", pady=(8, 0))
    action_buttons["research_partial_export"] = partial_button
    ttk.Label(phits_frame, textvariable=partial_export_status, wraplength=760,
              style="Surface.TLabel").grid(row=12, column=0, columnspan=3, sticky="ew", pady=(8, 0))

    sumtally_actions = ttk.Frame(
        sumtally_page, style="Surface.TFrame", padding=(18, 12)
    )
    sumtally_actions.grid(row=1, column=0, sticky="ew", pady=(2, 0))
    sumtally_actions.columnconfigure(0, weight=1)
    sumtally_generate_button = ttk.Button(
        sumtally_actions,
        text="Generate Sumtally",
        command=lambda: start_stage("generate_sumtally"),
    )
    sumtally_generate_button.grid(row=0, column=1, padx=(8, 4), sticky="e")
    action_buttons["generate_sumtally"] = sumtally_generate_button
    sumtally_run_button = ttk.Button(
        sumtally_actions,
        text="Run Sumtally",
        style="Primary.TButton",
        command=lambda: start_stage("run_sumtally"),
    )
    sumtally_run_button.grid(row=0, column=2, padx=(4, 0), sticky="e")
    action_buttons["run_sumtally"] = sumtally_run_button

    from dicomxphits.structure_relative_error import NON_CLINICAL_LABEL

    structure_frame = ttk.Frame(
        sumtally_page, style="Surface.TFrame", padding=(18, 14)
    )
    structure_frame.grid(row=2, column=0, sticky="ew", pady=(10, 0))
    structure_frame.grid_remove()
    structure_frame.columnconfigure(1, weight=1)
    ttk.Label(
        structure_frame,
        text="Post-completion Structure r.err",
        style="Heading.TLabel",
    ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 6))
    ttk.Label(
        structure_frame,
        text=NON_CLINICAL_LABEL,
        style="SurfaceMuted.TLabel",
        wraplength=780,
    ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
    ttk.Label(
        structure_frame,
        text="RT Structure Set",
        style="Surface.TLabel",
    ).grid(row=2, column=0, padx=(0, 14), sticky="w")
    ttk.Entry(structure_frame, textvariable=structure_rtstruct_path).grid(
        row=2, column=1, padx=(0, 10), sticky="ew"
    )

    def browse_structure_set() -> None:
        selected = filedialog.askopenfilename(
            title="Select RT Structure Set",
            filetypes=(("DICOM files", "*.dcm"), ("All files", "*.*")),
        )
        if selected:
            structure_rtstruct_path.set(selected)

    ttk.Button(
        structure_frame,
        text="Browse",
        command=browse_structure_set,
    ).grid(row=2, column=2, sticky="e")
    ttk.Label(
        structure_frame,
        text="ROINumber",
        style="Surface.TLabel",
    ).grid(row=3, column=0, padx=(0, 14), pady=(8, 0), sticky="w")
    ttk.Entry(
        structure_frame,
        textvariable=structure_roi_number_value,
        width=16,
    ).grid(row=3, column=1, pady=(8, 0), sticky="w")
    evaluate_structure_button = ttk.Button(
        structure_frame,
        text="Evaluate selected Structure",
        command=start_structure_relative_error_evaluation,
    )
    evaluate_structure_button.grid(row=3, column=2, pady=(8, 0), sticky="e")
    action_buttons["evaluate_structure_rerr"] = evaluate_structure_button
    ttk.Label(
        structure_frame,
        textvariable=structure_result_status,
        style="Surface.TLabel",
        wraplength=900,
        justify="left",
    ).grid(row=4, column=0, columnspan=3, pady=(10, 0), sticky="w")

    rtdose_actions = ttk.Frame(
        rtdose_page, style="Surface.TFrame", padding=(18, 12)
    )
    rtdose_actions.grid(row=1, column=0, sticky="ew", pady=(2, 0))
    rtdose_actions.columnconfigure(0, weight=1)
    recovery_rtdose_button = ttk.Button(
        rtdose_actions,
        text="Create DICOM RT Dose",
        style="Primary.TButton",
        command=start_workspace_rtdose_recovery,
    )
    recovery_rtdose_button.grid(row=0, column=0, sticky="w")
    action_buttons["recover_rtdose"] = recovery_rtdose_button
    rtdose_prepare_button = ttk.Button(
        rtdose_actions,
        text="Prepare RTDOSE",
        command=lambda: start_stage("prepare_rtdose"),
    )
    rtdose_prepare_button.grid(row=0, column=1, padx=(8, 4), sticky="e")
    action_buttons["prepare_rtdose"] = rtdose_prepare_button
    rtdose_run_button = ttk.Button(
        rtdose_actions,
        text="Run RTDOSE",
        style="Primary.TButton",
        command=lambda: start_stage("run_rtdose"),
    )
    rtdose_run_button.grid(row=0, column=2, padx=(4, 0), sticky="e")
    action_buttons["run_rtdose"] = rtdose_run_button

    def refresh_rtdose_workflow_state(*_args: object) -> None:
        state = current_rtdose_state()
        nav_status["rtdose"].set(rtdose_nav_status(state))
        refresh_action_button_states()

    def invalidate_structure_evaluation(*_args: object) -> None:
        invalidate_structure_evaluation_result(
            "Unavailable: evaluation inputs changed; request evaluation again."
        )
        refresh_action_button_states()

    values["workspace_root"].trace_add("write", invalidate_research_selection)
    values["workspace_root"].trace_add("write", refresh_rtdose_workflow_state)
    for variable in (
        values["workspace_root"],
        structure_rtstruct_path,
        structure_roi_number_value,
        values["rtplan_path"],
        values["ct_reference_dicom"],
    ):
        variable.trace_add("write", invalidate_structure_evaluation)
    refresh_rtdose_workflow_state()
    refresh_action_button_states()

    def close_gui() -> None:
        nonlocal sumtally_readiness_closed, sumtally_readiness_pending
        if execution_guard.active_stage is not None:
            messagebox.showwarning(
                "Stage running",
                "Wait for the active stage to finish before closing the GUI.",
            )
            return
        if refresh_tool_profile().ready:
            save_local_settings()
        sumtally_readiness_closed = True
        sumtally_readiness_pending = None
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close_gui)
    show_page("ct2phits")
    append(
        "Ready. Select a source RT Plan and CT folder, review saved tool settings, "
        "then run CT2PHITS."
    )
    root.mainloop()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if list(argv) in (["-h"], ["--help"]):
        print(GUI_HELP_TEXT, end="")
        return 0
    if argv:
        print("dicomxphits-gui does not accept command-line arguments.", file=sys.stderr)
        return 2
    return _build_gui()


if __name__ == "__main__":
    raise SystemExit(main())
