from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from dicomxphits.gantry_geometry import (
    GANTRY_GEOMETRY_CONTRACT_FIELD,
    LOCAL_VSM_GANTRY_GEOMETRY_CONTRACTS,
)


VSM_HANDOFF_SCHEMA_VERSION = "vsm_source_handoff_v1"
DEFAULT_VSM_MANIFEST_NAME = "vsm_source_handoff_manifest.json"
VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH = (
    Path("analysis") / "vsm_source_handoff_manifest_snapshot.json"
)
LOCAL_VSM_SOURCE_METADATA_FIELD = "local_vsm_source"
DOSE_CALIBRATION_PROVENANCE_FIELD = "dose_calibration"

VSM_REQUIRED_TOP_LEVEL_KEYS = frozenset(
    {
        "schema_version",
        "producer",
        "beam",
        "inputs",
        "sampling",
        "physics_and_geometry",
        "normalization",
        "dump",
        "validation_scope",
        "integrity",
    }
)
VSM_EXPECTED_COLUMNS = ["kf", "x", "y", "z", "u", "v", "w", "e", "wt"]
VSM_EXPECTED_CUTOFFS_MEV = {
    "emin(2)": 0.01,
    "emin(12)": 0.189,
    "emin(13)": 0.189,
    "emin(14)": 0.01,
}
VSM_EXPECTED_GANTRY_ROTATION_OWNER = "dicomxphits_source_trcl3"
VSM_EXPECTED_NORMALIZATION_SCOPE = "relative_source_yield_only_not_gy_per_mu"
VSM_EXPECTED_COORDINATE_SYSTEM = "phits_beam_right_handed_target_origin"
VSM_EXPECTED_CANONICALIZATION = (
    "json_utf8_sort_keys_compact_excluding_manifest_sha256"
)
VSM_ALLOWED_VARIANTS = frozenset({"baseline", "optimized"})
VSM_ALLOWED_DIRECTION_MODES = frozenset({"focal_residual", "raw_uniform"})
VSM_RECORD_BYTES = 80
VSM_PAYLOAD_BYTES = 72
VSM_SCAN_CHUNK_BYTES = 1024 * 1024
VSM_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_BASENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")


class LocalVsmSourceError(ValueError):
    """Raised when a local VSM handoff or binding fails validation."""


@dataclass(frozen=True)
class ValidatedLocalVsmHandoff:
    source_dir: Path
    manifest_path: Path
    dump_path: Path
    manifest: dict[str, Any]
    manifest_sha256: str
    dump_sha256: str
    dump_size_bytes: int
    model_variant: str
    direction_mode: str
    histories: int
    dump_seed: int
    sad_cm: float
    emission_plane_z_cm: float
    phits_totfact: float
    cutoffs_mev: dict[str, float]
    dump_filename: str
    manifest_filename: str

    @property
    def input_generation_supported_max_field_cm(self) -> float | None:
        scope = self.manifest.get("validation_scope")
        if not isinstance(scope, Mapping):
            return None
        value = scope.get("input_generation_supported_max_field_cm")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        number = float(value)
        return number if math.isfinite(number) else None

    @property
    def unverified_boundaries(self) -> tuple[str, ...]:
        scope = self.manifest.get("validation_scope")
        if not isinstance(scope, Mapping):
            return ()
        raw = scope.get("unverified_boundaries")
        if not isinstance(raw, list):
            return ()
        return tuple(str(item) for item in raw if str(item))

    @property
    def supports_40cm_aperture(self) -> bool:
        max_field = self.input_generation_supported_max_field_cm
        if max_field is None or max_field < 40.0:
            return False
        beam = self.manifest.get("beam")
        sampling = self.manifest.get("sampling")
        phys = self.manifest.get("physics_and_geometry")
        if not (isinstance(beam, Mapping) and isinstance(sampling, Mapping) and isinstance(phys, Mapping)):
            return False
        return (
            beam.get("beam_mode") == "6MV_FF"
            and sampling.get("weighting_mode") == "unit_weight"
            and sampling.get("recycling_policy") == "no_recycling"
            and phys.get("pre_rotated") is False
            and all(
                math.isclose(
                    self.cutoffs_mev.get(key, -1.0),
                    expected,
                    rel_tol=0.0,
                    abs_tol=1.0e-9,
                )
                for key, expected in VSM_EXPECTED_CUTOFFS_MEV.items()
            )
        )

    def external_source_binding(self) -> dict[str, Any]:
        return {
            "schema_version": VSM_HANDOFF_SCHEMA_VERSION,
            "manifest_path": str(self.manifest_path),
            "manifest_sha256": self.manifest_sha256,
            "dump_path": str(self.dump_path),
            "dump_sha256": self.dump_sha256,
            "dump_size_bytes": self.dump_size_bytes,
        }

    def dose_calibration_provenance(self) -> dict[str, Any]:
        return {
            "absolute_dose_calibrated": False,
            "normalization_scope": VSM_EXPECTED_NORMALIZATION_SCOPE,
            "totfact_per_mu_applied": False,
            "phits_source_totfact": self.phits_totfact,
            "source_model_kind": "local_vsm_6mv_ff",
            "model_variant": self.model_variant,
        }

    def workspace_metadata(self) -> dict[str, Any]:
        return {
            "schema_version": VSM_HANDOFF_SCHEMA_VERSION,
            "source_dir": str(self.source_dir),
            "manifest_filename": self.manifest_filename,
            "manifest_path": str(self.manifest_path),
            "manifest_sha256": self.manifest_sha256,
            "manifest_snapshot_path": VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH.as_posix(),
            "dump_filename": self.dump_filename,
            "dump_path": str(self.dump_path),
            "dump_sha256": self.dump_sha256,
            "dump_size_bytes": self.dump_size_bytes,
            "model_variant": self.model_variant,
            "direction_mode": self.direction_mode,
            "histories": self.histories,
            "dump_seed": self.dump_seed,
            "sad_cm": self.sad_cm,
            "emission_plane_z_cm": self.emission_plane_z_cm,
            "phits_totfact": self.phits_totfact,
            "validation_scope": deepcopy(self.manifest["validation_scope"]),
            "inputs": deepcopy(self.manifest["inputs"]),
        }


def validate_safe_basename(value: Any, *, label: str) -> str:
    """Require a single portable safe basename with no traversal or separators."""
    if not isinstance(value, str) or not value:
        raise LocalVsmSourceError(f"{label} must be a non-empty safe filename")
    if (
        "/" in value
        or "\\" in value
        or ":" in value
        or "\x00" in value
        or value in {".", ".."}
        or _SAFE_BASENAME_RE.fullmatch(value) is None
    ):
        raise LocalVsmSourceError(
            f"{label} must be a single safe basename without path separators: {value!r}"
        )
    return value


def require_no_link_or_reparse(path: Path, *, label: str) -> None:
    """Reject symlinks and Windows reparse points along the path hierarchy."""
    candidate = Path(os.path.abspath(os.fspath(path)))
    for part in (candidate, *candidate.parents):
        if not os.path.lexists(part):
            continue
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0) & 0x400
        ):
            raise LocalVsmSourceError(
                f"{label} must not traverse a symlink or reparse point: {part}"
            )


def _reject_non_finite_constant(token: str) -> Any:
    raise LocalVsmSourceError(f"Non-finite JSON constant rejected in VSM manifest: {token}")


def _no_duplicate_keys_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LocalVsmSourceError(f"Duplicate JSON key in VSM manifest: {key}")
        result[key] = value
    return result


def load_strict_json_object(raw_bytes: bytes, *, label: str) -> dict[str, Any]:
    """Decode strict UTF-8 JSON rejecting NaN/Infinity and duplicate keys."""
    try:
        text = raw_bytes.decode("utf-8")
        value = json.loads(
            text,
            parse_constant=_reject_non_finite_constant,
            object_pairs_hook=_no_duplicate_keys_object_pairs,
        )
    except LocalVsmSourceError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise LocalVsmSourceError(f"Invalid strict JSON for {label}: {exc}") from exc
    if not isinstance(value, dict):
        raise LocalVsmSourceError(f"{label} JSON root must be an object")
    return value


def canonical_vsm_manifest_sha256(manifest: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 excluding ``integrity.manifest_sha256``."""
    payload = deepcopy(dict(manifest))
    integrity = payload.get("integrity")
    if isinstance(integrity, dict):
        integrity.pop("manifest_sha256", None)
    try:
        encoded = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise LocalVsmSourceError(
            f"VSM manifest cannot be canonically serialized: {exc}"
        ) from exc
    return hashlib.sha256(encoded).hexdigest()


def streaming_file_sha256_and_size(path: Path, *, label: str) -> tuple[str, int]:
    """Hash a regular file in bounded chunks with preflight cancellation checks."""
    from dicomxphits.segment_preflight import checkpoint

    require_no_link_or_reparse(path, label=label)
    if not path.is_file():
        raise LocalVsmSourceError(f"{label} does not exist as a regular file: {path}")
    checkpoint()
    before = path.stat()
    digest = hashlib.sha256()
    total_size = 0
    with path.open("rb") as stream:
        while True:
            chunk = stream.read(VSM_SCAN_CHUNK_BYTES)
            if not chunk:
                break
            digest.update(chunk)
            total_size += len(chunk)
            checkpoint(size=len(chunk))
    after = path.stat()
    if (
        total_size != before.st_size
        or after.st_size != before.st_size
        or after.st_mtime_ns != before.st_mtime_ns
        or after.st_dev != before.st_dev
        or after.st_ino != before.st_ino
    ):
        raise LocalVsmSourceError(f"{label} changed while being verified: {path}")
    checkpoint(files=1)
    return digest.hexdigest(), total_size


def _require_mapping(value: Any, *, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise LocalVsmSourceError(f"{label} must be a JSON object")
    return value


def _require_finite_float(
    value: Any, *, label: str, positive: bool = False
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LocalVsmSourceError(f"{label} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise LocalVsmSourceError(f"{label} must be finite")
    if positive and result <= 0.0:
        raise LocalVsmSourceError(f"{label} must be strictly positive")
    return result


def _require_positive_int(value: Any, *, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise LocalVsmSourceError(f"{label} must be a positive integer")
    return value


def _require_sha256(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise LocalVsmSourceError(f"{label} must be a 64-hex lowercase SHA-256")
    return value


def _validate_dump_audit(audit: Any) -> None:
    audit_obj = _require_mapping(audit, label="dump.audit")
    for wt_key in ("min_wt", "max_wt", "mean_wt"):
        if wt_key in audit_obj:
            val = _require_finite_float(
                audit_obj[wt_key], label=f"dump.audit.{wt_key}", positive=True
            )
            if not math.isclose(val, 1.0, rel_tol=0.0, abs_tol=1.0e-12):
                raise LocalVsmSourceError(
                    f"dump.audit.{wt_key} must equal 1.0 for unit_weight, got {val}"
                )
    for key, val in audit_obj.items():
        lowered = str(key).lower()
        if "error" in lowered or lowered in {"invalid_records", "non_unit_weight_count", "non_finite_count"}:
            if isinstance(val, bool):
                if val is not False:
                    raise LocalVsmSourceError(f"dump.audit.{key} must be false")
            elif isinstance(val, int):
                if val != 0:
                    raise LocalVsmSourceError(f"dump.audit.{key} must be zero, got {val}")
            elif isinstance(val, (list, dict)):
                if len(val) != 0:
                    raise LocalVsmSourceError(f"dump.audit.{key} must be empty")
            else:
                raise LocalVsmSourceError(f"dump.audit.{key} has unsupported error audit type")
        elif lowered in {"min_energy_mev", "max_energy_mev", "max_radius_cm"}:
            num = _require_finite_float(val, label=f"dump.audit.{key}")
            if num < 0.0:
                raise LocalVsmSourceError(f"dump.audit.{key} must be non-negative")


def validate_vsm_manifest_dict(
    manifest: Mapping[str, Any],
    *,
    expected_manifest_sha256: str | None = None,
) -> dict[str, Any]:
    """Validate all ``vsm_source_handoff_v1`` manifest fields fail-closed."""
    if set(manifest.keys()) != VSM_REQUIRED_TOP_LEVEL_KEYS:
        raise LocalVsmSourceError(
            "VSM manifest must contain the exact 10 top-level vsm_source_handoff_v1 sections"
        )
    if manifest.get("schema_version") != VSM_HANDOFF_SCHEMA_VERSION:
        raise LocalVsmSourceError(
            f"Unsupported VSM schema_version: {manifest.get('schema_version')!r}"
        )

    integrity = _require_mapping(manifest.get("integrity"), label="integrity")
    if integrity.get("algorithm") != "sha256":
        raise LocalVsmSourceError("integrity.algorithm must be 'sha256'")
    if integrity.get("canonicalization") != VSM_EXPECTED_CANONICALIZATION:
        raise LocalVsmSourceError(
            f"integrity.canonicalization must be {VSM_EXPECTED_CANONICALIZATION!r}"
        )
    recorded_self_hash = _require_sha256(
        integrity.get("manifest_sha256"), label="integrity.manifest_sha256"
    )
    computed_self_hash = canonical_vsm_manifest_sha256(manifest)
    if recorded_self_hash != computed_self_hash:
        raise LocalVsmSourceError(
            "VSM manifest canonical self-hash mismatch (integrity.manifest_sha256)"
        )
    if expected_manifest_sha256 is not None and recorded_self_hash != expected_manifest_sha256:
        raise LocalVsmSourceError(
            "VSM manifest digest changed relative to recorded workspace binding"
        )

    producer = _require_mapping(manifest.get("producer"), label="producer")
    if producer.get("target_phits_version") != "3.37":
        raise LocalVsmSourceError(
            f"producer.target_phits_version must be '3.37', got {producer.get('target_phits_version')!r}"
        )

    beam = _require_mapping(manifest.get("beam"), label="beam")
    if beam.get("beam_mode") != "6MV_FF":
        raise LocalVsmSourceError(
            f"beam.beam_mode must be '6MV_FF', got {beam.get('beam_mode')!r}"
        )
    if beam.get("model_variant") not in VSM_ALLOWED_VARIANTS:
        raise LocalVsmSourceError(
            f"beam.model_variant must be baseline or optimized, got {beam.get('model_variant')!r}"
        )
    if beam.get("direction_mode") not in VSM_ALLOWED_DIRECTION_MODES:
        raise LocalVsmSourceError(
            f"beam.direction_mode unsupported: {beam.get('direction_mode')!r}"
        )

    inputs = _require_mapping(manifest.get("inputs"), label="inputs")
    validate_safe_basename(
        inputs.get("vsm_model_filename"), label="inputs.vsm_model_filename"
    )
    _require_sha256(inputs.get("vsm_model_sha256"), label="inputs.vsm_model_sha256")
    weights_filename = inputs.get("weights_filename")
    weights_sha256 = inputs.get("weights_sha256")
    if weights_filename is not None:
        validate_safe_basename(weights_filename, label="inputs.weights_filename")
    if weights_sha256 is not None:
        _require_sha256(weights_sha256, label="inputs.weights_sha256")
    if (weights_filename is None) != (weights_sha256 is None):
        raise LocalVsmSourceError(
            "inputs.weights_filename and inputs.weights_sha256 must both be null or both set"
        )
    if inputs.get("selected_lambda") is not None:
        _require_finite_float(
            inputs.get("selected_lambda"), label="inputs.selected_lambda"
        )

    sampling = _require_mapping(manifest.get("sampling"), label="sampling")
    histories = _require_positive_int(
        sampling.get("histories"), label="sampling.histories"
    )
    _require_positive_int(sampling.get("dump_seed"), label="sampling.dump_seed")
    if sampling.get("weighting_mode") != "unit_weight":
        raise LocalVsmSourceError("sampling.weighting_mode must be 'unit_weight'")
    if sampling.get("importance_sampling") is not False:
        raise LocalVsmSourceError("sampling.importance_sampling must be false")
    if sampling.get("include_charged") is not True:
        raise LocalVsmSourceError("sampling.include_charged must be true")
    if sampling.get("subtract_charged_rest_mass") is not True:
        raise LocalVsmSourceError("sampling.subtract_charged_rest_mass must be true")
    rest_mass = _require_finite_float(
        sampling.get("charged_rest_mass_mev"),
        label="sampling.charged_rest_mass_mev",
        positive=True,
    )
    if not math.isclose(rest_mass, 0.511, rel_tol=0.0, abs_tol=1.0e-9):
        raise LocalVsmSourceError(
            f"sampling.charged_rest_mass_mev must be 0.511, got {rest_mass}"
        )
    if sampling.get("recycling_policy") != "no_recycling":
        raise LocalVsmSourceError("sampling.recycling_policy must be 'no_recycling'")

    phys = _require_mapping(
        manifest.get("physics_and_geometry"), label="physics_and_geometry"
    )
    if phys.get("units") != {"length": "cm", "energy": "MeV", "angle": "deg"}:
        raise LocalVsmSourceError(
            "physics_and_geometry.units must be {length: 'cm', energy: 'MeV', angle: 'deg'}"
        )
    if phys.get("coordinate_system") != VSM_EXPECTED_COORDINATE_SYSTEM:
        raise LocalVsmSourceError(
            f"physics_and_geometry.coordinate_system must be {VSM_EXPECTED_COORDINATE_SYSTEM!r}"
        )
    sad_cm = _require_finite_float(
        phys.get("sad_cm"), label="physics_and_geometry.sad_cm", positive=True
    )
    if not math.isclose(sad_cm, 100.0, rel_tol=0.0, abs_tol=1.0e-9):
        raise LocalVsmSourceError(f"physics_and_geometry.sad_cm must be 100.0, got {sad_cm}")
    emission_z = _require_finite_float(
        phys.get("emission_plane_z_cm"),
        label="physics_and_geometry.emission_plane_z_cm",
        positive=True,
    )
    if emission_z >= sad_cm:
        raise LocalVsmSourceError(
            "physics_and_geometry.emission_plane_z_cm must be strictly upstream of isocenter (< sad_cm)"
        )
    gantry_angle_deg = _require_finite_float(
        phys.get("gantry_angle_deg"), label="physics_and_geometry.gantry_angle_deg"
    )
    if not math.isclose(gantry_angle_deg, 0.0, rel_tol=0.0, abs_tol=1.0e-9):
        raise LocalVsmSourceError(
            f"physics_and_geometry.gantry_angle_deg must be 0.0, got {gantry_angle_deg}"
        )
    if phys.get("pre_rotated") is not False:
        raise LocalVsmSourceError("physics_and_geometry.pre_rotated must be false")
    if phys.get("gantry_rotation_owner") != VSM_EXPECTED_GANTRY_ROTATION_OWNER:
        raise LocalVsmSourceError(
            f"physics_and_geometry.gantry_rotation_owner must be {VSM_EXPECTED_GANTRY_ROTATION_OWNER!r}"
        )
    cutoffs = _require_mapping(
        phys.get("recommended_transport_cutoffs_mev"),
        label="physics_and_geometry.recommended_transport_cutoffs_mev",
    )
    if set(cutoffs.keys()) != set(VSM_EXPECTED_CUTOFFS_MEV.keys()):
        raise LocalVsmSourceError(
            "physics_and_geometry.recommended_transport_cutoffs_mev must specify emin(2), emin(12), emin(13), emin(14)"
        )
    for key, expected_val in VSM_EXPECTED_CUTOFFS_MEV.items():
        actual_val = _require_finite_float(
            cutoffs.get(key),
            label=f"physics_and_geometry.recommended_transport_cutoffs_mev.{key}",
            positive=True,
        )
        if not math.isclose(actual_val, expected_val, rel_tol=0.0, abs_tol=1.0e-9):
            raise LocalVsmSourceError(
                f"recommended_transport_cutoffs_mev[{key!r}] must be {expected_val}, got {actual_val}"
            )

    norm = _require_mapping(manifest.get("normalization"), label="normalization")
    pw = _require_finite_float(
        norm.get("particle_weight_value"),
        label="normalization.particle_weight_value",
        positive=True,
    )
    if not math.isclose(pw, 1.0, rel_tol=0.0, abs_tol=1.0e-12):
        raise LocalVsmSourceError(
            f"normalization.particle_weight_value must be 1.0, got {pw}"
        )
    _require_finite_float(
        norm.get("phits_totfact"), label="normalization.phits_totfact", positive=True
    )
    if norm.get("normalization_scope") != VSM_EXPECTED_NORMALIZATION_SCOPE:
        raise LocalVsmSourceError(
            f"normalization.normalization_scope must be {VSM_EXPECTED_NORMALIZATION_SCOPE!r}"
        )

    scope = _require_mapping(manifest.get("validation_scope"), label="validation_scope")
    if scope.get("absolute_dose_calibrated") is not False:
        raise LocalVsmSourceError(
            "validation_scope.absolute_dose_calibrated must be false for vsm_source_handoff_v1"
        )
    if scope.get("clinical_use_authorized") is not False:
        raise LocalVsmSourceError("validation_scope.clinical_use_authorized must be false")

    dump = _require_mapping(manifest.get("dump"), label="dump")
    validate_safe_basename(dump.get("filename"), label="dump.filename")
    if dump.get("phits_s_type") != 17 or isinstance(dump.get("phits_s_type"), bool):
        raise LocalVsmSourceError("dump.phits_s_type must be 17")
    if dump.get("phits_dump_code") != 9 or isinstance(dump.get("phits_dump_code"), bool):
        raise LocalVsmSourceError("dump.phits_dump_code must be 9")
    if dump.get("columns") != VSM_EXPECTED_COLUMNS:
        raise LocalVsmSourceError(
            f"dump.columns must equal {VSM_EXPECTED_COLUMNS!r}"
        )
    if dump.get("fortran_unformatted_endianness") != "little":
        raise LocalVsmSourceError("dump.fortran_unformatted_endianness must be 'little'")
    if dump.get("record_bytes") != VSM_RECORD_BYTES or isinstance(dump.get("record_bytes"), bool):
        raise LocalVsmSourceError(f"dump.record_bytes must be {VSM_RECORD_BYTES}")
    if dump.get("payload_bytes") != VSM_PAYLOAD_BYTES or isinstance(dump.get("payload_bytes"), bool):
        raise LocalVsmSourceError(f"dump.payload_bytes must be {VSM_PAYLOAD_BYTES}")
    n_records = _require_positive_int(dump.get("n_records"), label="dump.n_records")
    if n_records != histories:
        raise LocalVsmSourceError(
            f"dump.n_records ({n_records}) must equal sampling.histories ({histories})"
        )
    size_bytes = _require_positive_int(dump.get("size_bytes"), label="dump.size_bytes")
    if size_bytes != n_records * VSM_RECORD_BYTES:
        raise LocalVsmSourceError(
            f"dump.size_bytes ({size_bytes}) must equal dump.n_records * {VSM_RECORD_BYTES}"
        )
    _require_sha256(dump.get("sha256"), label="dump.sha256")
    _validate_dump_audit(dump.get("audit"))

    return deepcopy(dict(manifest))


def validate_local_vsm_handoff(
    source_dir: Path | str,
    *,
    manifest_name: str = DEFAULT_VSM_MANIFEST_NAME,
    expected_manifest_sha256: str | None = None,
    expected_dump_sha256: str | None = None,
    expected_dump_size_bytes: int | None = None,
    verify_dump: bool = True,
) -> ValidatedLocalVsmHandoff:
    """Validate a ``vsm_source_handoff_v1`` directory fail-closed before use."""
    safe_manifest_name = validate_safe_basename(
        manifest_name, label="vsm_manifest_name"
    )
    dir_path = Path(os.path.abspath(os.fspath(Path(source_dir))))
    require_no_link_or_reparse(dir_path, label="vsm_source_dir")
    if not dir_path.is_dir():
        raise LocalVsmSourceError(f"VSM source directory does not exist: {source_dir}")
    resolved_dir = dir_path.resolve()

    manifest_path = resolved_dir / safe_manifest_name
    require_no_link_or_reparse(manifest_path, label="VSM manifest")
    if not manifest_path.is_file():
        raise LocalVsmSourceError(f"VSM manifest file not found: {manifest_path}")
    if manifest_path.resolve().parent != resolved_dir:
        raise LocalVsmSourceError("VSM manifest must resolve directly inside vsm_source_dir")
    manifest_stat = manifest_path.stat()
    if manifest_stat.st_size <= 0 or manifest_stat.st_size > VSM_MAX_MANIFEST_BYTES:
        raise LocalVsmSourceError("VSM manifest size is out of supported bounds")

    manifest = validate_vsm_manifest_dict(
        load_strict_json_object(manifest_path.read_bytes(), label="VSM manifest"),
        expected_manifest_sha256=expected_manifest_sha256,
    )

    dump_section = manifest["dump"]
    dump_filename = str(dump_section["filename"])
    dump_path = resolved_dir / dump_filename
    require_no_link_or_reparse(dump_path, label="VSM binary dump")
    if not dump_path.is_file():
        raise LocalVsmSourceError(f"VSM binary dump file not found: {dump_path}")
    if dump_path.resolve().parent != resolved_dir:
        raise LocalVsmSourceError("VSM binary dump must resolve directly inside vsm_source_dir")

    expected_size = int(dump_section["size_bytes"])
    expected_sha = str(dump_section["sha256"])
    if expected_dump_size_bytes is not None and expected_size != expected_dump_size_bytes:
        raise LocalVsmSourceError(
            "VSM dump size_bytes disagrees with recorded workspace binding"
        )
    if expected_dump_sha256 is not None and expected_sha != expected_dump_sha256:
        raise LocalVsmSourceError(
            "VSM dump sha256 disagrees with recorded workspace binding"
        )

    actual_size = dump_path.stat().st_size
    if actual_size != expected_size:
        raise LocalVsmSourceError(
            f"VSM dump byte size mismatch: expected {expected_size}, got {actual_size}"
        )
    if verify_dump:
        actual_sha, verified_size = streaming_file_sha256_and_size(
            dump_path, label="VSM binary dump"
        )
        if verified_size != expected_size or actual_sha != expected_sha:
            raise LocalVsmSourceError(
                "VSM dump SHA-256 or size does not match manifest (possible tampering or corruption)"
            )

    phys = manifest["physics_and_geometry"]
    cutoffs = {
        key: float(phys["recommended_transport_cutoffs_mev"][key])
        for key in VSM_EXPECTED_CUTOFFS_MEV
    }
    return ValidatedLocalVsmHandoff(
        source_dir=resolved_dir,
        manifest_path=manifest_path.resolve(),
        dump_path=dump_path.resolve(),
        manifest=manifest,
        manifest_sha256=str(manifest["integrity"]["manifest_sha256"]),
        dump_sha256=expected_sha,
        dump_size_bytes=expected_size,
        model_variant=str(manifest["beam"]["model_variant"]),
        direction_mode=str(manifest["beam"]["direction_mode"]),
        histories=int(manifest["sampling"]["histories"]),
        dump_seed=int(manifest["sampling"]["dump_seed"]),
        sad_cm=float(phys["sad_cm"]),
        emission_plane_z_cm=float(phys["emission_plane_z_cm"]),
        phits_totfact=float(manifest["normalization"]["phits_totfact"]),
        cutoffs_mev=cutoffs,
        dump_filename=dump_filename,
        manifest_filename=safe_manifest_name,
    )


def validate_vsm_upstream_clearance(
    *,
    emission_plane_z_cm: float,
    sad_cm: float,
    accelerator_upstream_z_cm: float,
) -> float:
    """Require target-origin VSM emission plane to lie strictly upstream of accelerator."""
    z_iso_cm = float(emission_plane_z_cm) - float(sad_cm)
    if not (math.isfinite(z_iso_cm) and z_iso_cm < float(accelerator_upstream_z_cm)):
        raise LocalVsmSourceError(
            f"VSM emission plane z_iso={z_iso_cm:.4f} cm overlaps or lies downstream of "
            f"accelerator upstream plane {accelerator_upstream_z_cm:.4f} cm"
        )
    return z_iso_cm


def validate_vsm_history_budget(
    *,
    maxcas: int,
    maxbch: int,
    dump_histories: int,
) -> int:
    """Enforce ``no_recycling``: ``maxcas * maxbch <= sampling.histories``."""
    requested = int(maxcas) * int(maxbch)
    if requested <= 0 or requested > int(dump_histories):
        raise LocalVsmSourceError(
            f"Requested histories ({maxcas} * {maxbch} = {requested}) exceed "
            f"non-recycling VSM dump histories ({dump_histories})"
        )
    return requested


def derive_vsm_rseed(
    *,
    segment_id: str,
    manifest_sha256: str,
    dump_seed: int,
) -> int:
    """Derive a positive 31-bit PHITS ``rseed`` distinct from ``sampling.dump_seed``."""
    digest = hashlib.sha256(
        f"{manifest_sha256}:{segment_id}".encode("utf-8")
    ).digest()
    max_seed = 2**31 - 1
    candidate = (int.from_bytes(digest[:4], "big") % max_seed) + 1
    if candidate == int(dump_seed):
        candidate = 1 if candidate >= max_seed else candidate + 1
    return candidate


def _read_optional_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def workspace_dose_calibration_status(
    workspace_root: Path,
    manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return authoritative dose calibration status for a prepared workspace."""
    manifest_obj = (
        dict(manifest)
        if manifest is not None
        else (_read_optional_json(workspace_root / "segments" / "segment_manifest.json") or {})
    )
    gen_summary = _read_optional_json(
        workspace_root / "analysis" / "phits_generation_summary.json"
    ) or {}

    local_meta = manifest_obj.get(LOCAL_VSM_SOURCE_METADATA_FIELD) or gen_summary.get(
        LOCAL_VSM_SOURCE_METADATA_FIELD
    )
    is_local_vsm = (
        manifest_obj.get(GANTRY_GEOMETRY_CONTRACT_FIELD) in LOCAL_VSM_GANTRY_GEOMETRY_CONTRACTS
        or gen_summary.get(GANTRY_GEOMETRY_CONTRACT_FIELD) in LOCAL_VSM_GANTRY_GEOMETRY_CONTRACTS
        or isinstance(local_meta, Mapping)
    )
    if is_local_vsm:
        variant = (
            str(local_meta.get("model_variant") or "unknown")
            if isinstance(local_meta, Mapping)
            else "unknown"
        )
        return {
            "absolute_dose_calibrated": False,
            "source_model_kind": "local_vsm_6mv_ff",
            "model_variant": variant,
            "normalization_scope": VSM_EXPECTED_NORMALIZATION_SCOPE,
            "totfact_per_mu_applied": False,
            "reason": (
                f"Local 6 MV FF VSM ({variant}) uses relative source-yield normalization only "
                "and is not calibrated for DoseUnits = GY."
            ),
        }

    for source in (manifest_obj, gen_summary):
        dose_cal = source.get(DOSE_CALIBRATION_PROVENANCE_FIELD)
        if isinstance(dose_cal, Mapping) and dose_cal.get("absolute_dose_calibrated") is not True:
            return {
                "absolute_dose_calibrated": False,
                "source_model_kind": str(dose_cal.get("source_model_kind") or "uncalibrated"),
                "normalization_scope": str(
                    dose_cal.get("normalization_scope") or "uncalibrated"
                ),
                "totfact_per_mu_applied": bool(dose_cal.get("totfact_per_mu_applied")),
                "reason": "Workspace dose_calibration provenance does not certify DoseUnits = GY.",
            }

    abs_cal = gen_summary.get("absolute_dose_calibration")
    if isinstance(abs_cal, Mapping) and abs_cal.get("status") == "not_applied":
        return {
            "absolute_dose_calibrated": False,
            "source_model_kind": "built_in_public_6mv_uncalibrated",
            "normalization_scope": "relative_source_yield_only_not_gy_per_mu",
            "totfact_per_mu_applied": False,
            "reason": "Workspace was prepared without applying an approved totfact_per_MU.",
        }

    return {
        "absolute_dose_calibrated": True,
        "source_model_kind": "built_in_public_6mv",
        "calibration_model": "built_in_public_6mv_v5",
        "totfact_per_mu_applied": True,
    }
