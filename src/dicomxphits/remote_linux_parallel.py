"""Opt-in portable Linux parallel PHITS 3.37x bundle preparation and fail-closed ingestion."""

from __future__ import annotations

import argparse
import copy
import datetime as _dt
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import sys
from pathlib import Path, PurePosixPath
from typing import Any, Collection, Mapping, Sequence

from dicomxphits.ct_material_optimization import parse_ct_universe_entries
from dicomxphits.gantry_geometry import (
    CURRENT_GANTRY_GEOMETRY_CONTRACT,
    GANTRY_GEOMETRY_CONTRACT_FIELD,
    GantryGeometryContractError,
    LOCAL_VSM_GANTRY_GEOMETRY_CONTRACTS,
    REUSABLE_GANTRY_GEOMETRY_CONTRACTS,
    require_reusable_gantry_geometry_contract,
)
from dicomxphits.local_vsm_source import (
    LOCAL_VSM_SOURCE_METADATA_FIELD,
    VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH,
    VSM_RECORD_BYTES,
    workspace_dose_calibration_status,
)
from dicomxphits.phits_geometry_diagnostics import (
    parse_phits_geometry_diagnostics_file,
    require_clean_phits_geometry_diagnostics,
)
from dicomxphits.public_spectrum import PUBLIC_SPECTRUM_NAME
from dicomxphits.sumtally_inputs import (
    file_sha256,
    manifest_sha256 as segment_manifest_sha256,
    write_text,
)


CHUNK_PLAN_SCHEMA_VERSION = "dicomxphits_remote_linux_chunk_plan_v1"
CHUNK_RECEIPT_SCHEMA_VERSION = "dicomxphits_remote_linux_chunk_receipt_v1"
CANONICALIZATION_RULE = "json_utf8_sort_keys_compact_excluding_manifest_sha256"
CHUNK_PLAN_FILENAME = "remote_linux_chunk_plan_manifest.json"
CHUNK_RECEIPT_FILENAME = "chunk_execution_receipt.json"
RUNNER_SCRIPT_FILENAME = "run_phits_linux_chunk.py"
EXPECTED_PHITS_VERSION_SERIES = "3.37"
SCAN_CHUNK_BYTES = 1024 * 1024

CT_ASSET_NAMES: tuple[str, ...] = (
    "CTusrparam.dat",
    "CTtrans.inp",
    "CTsurf.dat",
    "CTmaterial.dat",
    "CTuniverse.inp",
    "CTvoxel.inp",
)

NETWORK_FILESYSTEM_TYPES = frozenset(
    {
        "9p",
        "afs",
        "ceph",
        "cifs",
        "fuse",
        "fuseblk",
        "fuse.gcsfuse",
        "fuse.rclone",
        "fuse.s3fs",
        "fuse.sshfs",
        "glusterfs",
        "lustre",
        "nfs",
        "nfs4",
        "smb",
        "smb2",
        "smb3",
    }
)

_FORBIDDEN_RELPATH_SUFFIXES = frozenset(
    {
        ".dcm",
        ".dll",
        ".env",
        ".exe",
        ".jks",
        ".key",
        ".p12",
        ".pem",
        ".pfx",
        ".so",
        ".xs",
        ".xsdir",
    }
)
_FORBIDDEN_RELPATH_NAMES = frozenset(
    {
        "credentials.json",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "id_rsa",
        "libpath.inp",
        "secret.json",
        "secrets.json",
    }
)
_FORBIDDEN_RUNTIME_BIN_NAMES = frozenset(
    {
        "phits_lin",
        "phits_openmp",
        "phits_openmp_win.exe",
    }
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_BASENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
_WINDOWS_DRIVE_RE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[\\/]")
_UNC_PATH_RE = re.compile(r"\\\\[A-Za-z0-9._-]+\\")
_PERSONAL_HOME_RE = re.compile(
    r"(?:^|[\s\"'=({])(?:/Users/|/home/)[A-Za-z0-9._-]+",
)
_REMOTE_URL_RE = re.compile(
    r"(?:https?://|s3://|gs://|drive\.google\.com)",
    re.IGNORECASE,
)
_CREDENTIAL_ASSIGN_RE = re.compile(
    r"(?im)^\s*(?:zip_?password|password|passphrase|api_?key|secret|token)\s*[:=]"
)
_PEM_KEY_RE = re.compile(
    "".join(
        [
            r"-----BEGIN\s+(?:[A-Z0-9 ]+\s+)?",
            r"PRIVATE\s+KEY-----",
        ]
    )
)
_INFL_RE = re.compile(r"infl:\s*\{\s*([^}]+?)\s*\}", re.IGNORECASE)
_TALLY_FILE_OUT_RE = re.compile(
    r"(?im)^(\s*file\s*=\s*)(?:[^\r\n]*[/\\])?(deposit-(?:target-3D|pdd)\.out)\s*$"
)
_DMP_FILE_RE = re.compile(r"(?im)^(\s*file\s*=\s*)[^\r\n]*\.dmp\s*$")


class RemoteLinuxParallelError(ValueError):
    """Raised when portable Linux bundle export, execution, or ingestion fails closed."""


def _require_non_bool_int(value: Any, *, label: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise RemoteLinuxParallelError(f"{label} must be an integer >= {minimum}")
    return value


def _require_sha256(value: Any, *, label: str) -> str:
    if not isinstance(value, str) or _SHA256_RE.fullmatch(value) is None:
        raise RemoteLinuxParallelError(f"{label} must be a 64-character lowercase hex SHA-256")
    return value


def canonical_json_bytes(payload: Mapping[str, Any]) -> bytes:
    """Serialize a mapping into canonical UTF-8 compact JSON without NaN/Infinity."""

    try:
        return json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise RemoteLinuxParallelError(
            "Manifest or receipt contains non-JSON or non-finite values"
        ) from exc


def compute_manifest_sha256(payload: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 excluding ``integrity.manifest_sha256``."""

    clone = copy.deepcopy(dict(payload))
    integrity = clone.get("integrity")
    if isinstance(integrity, dict):
        integrity.pop("manifest_sha256", None)
    return hashlib.sha256(canonical_json_bytes(clone)).hexdigest()


def validate_no_forbidden_content(text: str, *, label: str) -> None:
    """Reject Windows/UNC/personal paths, URLs, credentials, PEM keys, and CRLF."""

    if "\r" in text:
        raise RemoteLinuxParallelError(f"{label} must use POSIX LF line endings")
    if _WINDOWS_DRIVE_RE.search(text):
        raise RemoteLinuxParallelError(f"{label} contains a Windows drive absolute path")
    if _UNC_PATH_RE.search(text):
        raise RemoteLinuxParallelError(f"{label} contains a UNC/network path")
    if _PERSONAL_HOME_RE.search(text):
        raise RemoteLinuxParallelError(f"{label} contains a personal home directory path")
    if _REMOTE_URL_RE.search(text):
        raise RemoteLinuxParallelError(f"{label} contains a remote/cloud URL")
    if _CREDENTIAL_ASSIGN_RE.search(text):
        raise RemoteLinuxParallelError(f"{label} contains an embedded credential or password")
    if _PEM_KEY_RE.search(text):
        raise RemoteLinuxParallelError(f"{label} contains private key material")


def validate_safe_relative_posix_path(
    value: Any,
    *,
    label: str,
    allow_runtime_executable: bool = False,
) -> str:
    """Validate a clean relative POSIX path with no traversal or forbidden file types."""

    if not isinstance(value, str) or not value or value.strip() != value:
        raise RemoteLinuxParallelError(f"{label} must be a non-empty string")
    if "\\" in value or any(ord(ch) < 32 for ch in value):
        raise RemoteLinuxParallelError(f"{label} contains invalid path characters")
    if value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise RemoteLinuxParallelError(f"{label} must be a relative path")
    pure = PurePosixPath(value)
    if pure.is_absolute() or not pure.parts or any(part in {"", ".", ".."} for part in pure.parts):
        raise RemoteLinuxParallelError(f"{label} must not contain traversal or empty segments")
    name_lower = pure.name.lower()
    suffix_lower = pure.suffix.lower()
    if suffix_lower in _FORBIDDEN_RELPATH_SUFFIXES or name_lower in _FORBIDDEN_RELPATH_NAMES:
        raise RemoteLinuxParallelError(f"{label} references a forbidden file type: {pure.name}")
    if not allow_runtime_executable and name_lower in _FORBIDDEN_RUNTIME_BIN_NAMES:
        raise RemoteLinuxParallelError(f"{label} references a PHITS executable: {pure.name}")
    return pure.as_posix()


def _unescape_proc_mount_field(token: str) -> str:
    return (
        token.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def validate_local_disk_mount(
    path: Path,
    *,
    proc_mounts_text: str | None = None,
) -> str:
    """Fail closed when ``path`` sits on a network or FUSE filesystem mount."""

    if proc_mounts_text is None:
        mounts_file = Path("/proc/mounts")
        if not mounts_file.is_file():
            return "unknown"
        proc_mounts_text = mounts_file.read_text(encoding="utf-8", errors="replace")

    raw_posix = os.fspath(path).replace("\\", "/")
    if proc_mounts_text is not None and raw_posix.startswith("/"):
        target_posix = posixpath.normpath(raw_posix)
    elif path.exists():
        target_posix = path.resolve().as_posix()
    else:
        target_posix = os.path.abspath(os.fspath(path)).replace("\\", "/")
    best_mount = ""
    best_fstype = ""
    for line in proc_mounts_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        if len(fields) < 3:
            continue
        mount_point = _unescape_proc_mount_field(fields[1])
        fstype = fields[2].lower()
        normalized_mp = mount_point.rstrip("/") or "/"
        matches = (
            normalized_mp == "/"
            or target_posix == normalized_mp
            or target_posix.startswith(normalized_mp + "/")
        )
        if matches and len(normalized_mp) >= len(best_mount):
            best_mount = normalized_mp
            best_fstype = fstype

    if best_fstype and (best_fstype in NETWORK_FILESYSTEM_TYPES or best_fstype.startswith("fuse.")):
        raise RemoteLinuxParallelError(
            f"Worker execution path {target_posix!r} uses unsupported network/FUSE mount {best_fstype!r}"
        )
    return best_fstype or "unknown"


def render_uniform_ct_importance_block(
    ct_universe_text: str,
    imp: int,
) -> tuple[str, list[int]]:
    """Build PHITS ``[ Importance ]`` block assigning uniform ``imp`` to all CT material cells."""

    imp_value = _require_non_bool_int(imp, label="imp", minimum=1)
    entries = parse_ct_universe_entries(ct_universe_text)
    cell_ids = sorted({entry.cell_id for entry in entries.values()})
    if not cell_ids:
        raise RemoteLinuxParallelError("CTuniverse.inp defines no material cells")
    if imp_value == 1:
        return "", cell_ids
    lines = [
        "[ Importance ]",
        " part = all",
        "  reg imp",
        *[f" {cell_id} {float(imp_value):.1f}" for cell_id in cell_ids],
        "",
    ]
    return "\n".join(lines), cell_ids


def sanitize_and_render_chunk_phits_input(
    template_text: str,
    *,
    ct_universe_text: str,
    rseed: int,
    maxcas: int,
    maxbch: int,
    omp_threads: int,
    imp: int,
    allowed_assets: Collection[str],
    dump_filename: str | None = None,
) -> str:
    """Sanitize a prepared PHITS input template for portable Linux chunk execution."""

    _require_non_bool_int(rseed, label="rseed", minimum=1)
    if rseed > 2**31 - 1:
        raise RemoteLinuxParallelError("rseed must fit within 31-bit positive integer range")
    _require_non_bool_int(maxcas, label="maxcas", minimum=1)
    _require_non_bool_int(maxbch, label="maxbch", minimum=1)
    _require_non_bool_int(omp_threads, label="omp_threads", minimum=1)
    imp_value = _require_non_bool_int(imp, label="imp", minimum=1)

    text = template_text.replace("\r\n", "\n").replace("\r", "\n")
    if "[ E N D ]" not in text:
        raise RemoteLinuxParallelError("PHITS template is missing [ E N D ] marker")
    if imp_value > 1 and re.search(r"(?im)^\s*\[\s*Importance\s*\]", text):
        raise RemoteLinuxParallelError("PHITS template already defines [ Importance ]")

    text, n_omp = re.subn(r"(?im)^\s*\$OMP\s*=\s*\d+.*$", f"$OMP = {omp_threads}", text, count=1)
    if n_omp == 0:
        text = f"$OMP = {omp_threads}\n" + text

    text, n_mc = re.subn(r"(?im)^\s*maxcas\s*=\s*\d+", f" maxcas = {maxcas}", text, count=1)
    text, n_mb = re.subn(r"(?im)^\s*maxbch\s*=\s*\d+", f" maxbch = {maxbch}", text, count=1)
    if n_mc != 1 or n_mb != 1:
        raise RemoteLinuxParallelError("PHITS template must define maxcas and maxbch")

    text, n_rs = re.subn(r"(?im)^\s*rseed\s*=\s*[-+]?\d+", f" rseed = {rseed}", text, count=1)
    if n_rs == 0:
        text, n_ins = re.subn(
            r"(?im)^(\s*maxbch\s*=\s*\d+[^\n]*\n)",
            rf"\g<1> rseed = {rseed}\n",
            text,
            count=1,
        )
        if n_ins != 1:
            raise RemoteLinuxParallelError("Failed to inject rseed into PHITS template")

    text = _TALLY_FILE_OUT_RE.sub(r"\g<1>\g<2>", text)
    if "phits_outputs/" in text or "phits_outputs\\" in text:
        raise RemoteLinuxParallelError("Unnormalized phits_outputs reference remains in PHITS template")

    if dump_filename is not None:
        if _SAFE_BASENAME_RE.fullmatch(dump_filename) is None or not dump_filename.lower().endswith(".dmp"):
            raise RemoteLinuxParallelError(f"Invalid VSM dump filename: {dump_filename!r}")
        text, n_dmp = _DMP_FILE_RE.subn(rf"\g<1>{dump_filename}", text, count=1)
        if n_dmp != 1:
            raise RemoteLinuxParallelError("VSM PHITS template must reference exactly one .dmp source file")

    allowed_set = set(allowed_assets) | {"libpath.inp"}
    for match in _INFL_RE.finditer(text):
        include_ref = match.group(1).strip()
        rel_ref = validate_safe_relative_posix_path(
            include_ref,
            label="infl include path",
            allow_runtime_executable=False,
        ) if include_ref != "libpath.inp" else "libpath.inp"
        if rel_ref not in allowed_set:
            raise RemoteLinuxParallelError(
                f"PHITS template includes unexported dependency: {include_ref!r}"
            )

    imp_block, _cells = render_uniform_ct_importance_block(ct_universe_text, imp_value)
    if imp_block:
        text = text.replace("[ E N D ]", imp_block + "\n[ E N D ]", 1)

    if not text.endswith("\n"):
        text += "\n"
    validate_no_forbidden_content(text, label="chunk phits.inp")
    return text


def verify_vsm_dump_file(
    dump_path: Path,
    *,
    expected_size_bytes: int,
    expected_record_count: int,
    expected_sha256: str,
) -> dict[str, Any]:
    """Fail-closed verification of a local-disk binary ``vsm_source.dmp`` file."""

    _require_non_bool_int(expected_size_bytes, label="expected_size_bytes", minimum=VSM_RECORD_BYTES)
    _require_non_bool_int(expected_record_count, label="expected_record_count", minimum=1)
    expected_digest = _require_sha256(expected_sha256, label="expected_sha256")
    if expected_size_bytes != expected_record_count * VSM_RECORD_BYTES:
        raise RemoteLinuxParallelError("VSM dump byte size does not match 80-byte record count")
    if dump_path.is_symlink() or not dump_path.is_file():
        raise RemoteLinuxParallelError(f"VSM dump file is missing or unsafe: {dump_path.name}")
    actual_size = dump_path.stat().st_size
    if actual_size != expected_size_bytes or actual_size % VSM_RECORD_BYTES != 0:
        raise RemoteLinuxParallelError(
            f"VSM dump size mismatch: expected {expected_size_bytes} bytes, got {actual_size}"
        )
    actual_sha256 = file_sha256(dump_path)
    if actual_sha256 != expected_digest:
        raise RemoteLinuxParallelError(
            f"VSM dump SHA-256 mismatch: expected {expected_digest}, got {actual_sha256}"
        )
    return {
        "size_bytes": actual_size,
        "record_count": actual_size // VSM_RECORD_BYTES,
        "sha256": actual_sha256,
    }


def _require_consistent_gantry_geometry_contract(
    contract: Any,
    *,
    source_mode: str,
) -> str:
    if contract not in REUSABLE_GANTRY_GEOMETRY_CONTRACTS:
        raise RemoteLinuxParallelError(
            "Unsupported or obsolete gantry_geometry_contract; prepare a new v5/local-VSM workspace"
        )
    if source_mode == "local_vsm_handoff_v1" and contract not in LOCAL_VSM_GANTRY_GEOMETRY_CONTRACTS:
        raise RemoteLinuxParallelError(
            "local_vsm_handoff_v1 requires a local VSM gantry_geometry_contract"
        )
    if source_mode == "public_6mv" and contract != CURRENT_GANTRY_GEOMETRY_CONTRACT:
        raise RemoteLinuxParallelError(
            "public_6mv requires current v5 gantry_geometry_contract"
        )
    return str(contract)


def _validate_runtime_archive_spec(spec: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(spec, Mapping):
        raise RemoteLinuxParallelError("runtime_archive must be a JSON object")
    archive_name = spec.get("archive_filename")
    if not isinstance(archive_name, str) or _SAFE_BASENAME_RE.fullmatch(archive_name) is None:
        raise RemoteLinuxParallelError("runtime_archive.archive_filename must be a safe basename")
    if not archive_name.endswith((".tar.gz", ".tgz")):
        raise RemoteLinuxParallelError("runtime_archive.archive_filename must end with .tar.gz or .tgz")
    expected_sha = _require_sha256(
        spec.get("expected_sha256"),
        label="runtime_archive.expected_sha256",
    )
    target_os = spec.get("target_os")
    if not isinstance(target_os, str) or not target_os.strip():
        raise RemoteLinuxParallelError("runtime_archive.target_os must be a non-empty string")
    if spec.get("phits_version_series") != EXPECTED_PHITS_VERSION_SERIES:
        raise RemoteLinuxParallelError(
            f"runtime_archive.phits_version_series must be {EXPECTED_PHITS_VERSION_SERIES!r}"
        )
    exec_rel = validate_safe_relative_posix_path(
        spec.get("executable_relpath"),
        label="runtime_archive.executable_relpath",
        allow_runtime_executable=True,
    )
    return {
        "archive_filename": archive_name,
        "expected_sha256": expected_sha,
        "target_os": target_os.strip(),
        "phits_version_series": EXPECTED_PHITS_VERSION_SERIES,
        "executable_relpath": exec_rel,
    }


def validate_chunk_plan_manifest(
    manifest: Mapping[str, Any],
    *,
    bundle_root: Path | None = None,
) -> dict[str, Any]:
    """Validate ``remote_linux_chunk_plan_manifest.json`` fail-closed."""

    if not isinstance(manifest, Mapping):
        raise RemoteLinuxParallelError("Chunk plan manifest must be a JSON object")
    required_keys = {
        "schema_version",
        "bundle_id",
        "created_at_utc",
        "source_provenance",
        "variance_reduction",
        "chunks",
        "integrity",
    }
    missing = sorted(required_keys - set(manifest))
    if missing:
        raise RemoteLinuxParallelError(
            "Chunk plan manifest is missing required keys: " + ", ".join(missing)
        )
    if manifest.get("schema_version") != CHUNK_PLAN_SCHEMA_VERSION:
        raise RemoteLinuxParallelError("Unsupported chunk plan manifest schema_version")
    bundle_id = manifest.get("bundle_id")
    if not isinstance(bundle_id, str) or _SAFE_ID_RE.fullmatch(bundle_id) is None:
        raise RemoteLinuxParallelError("Invalid chunk plan bundle_id")
    created_at = manifest.get("created_at_utc")
    if not isinstance(created_at, str) or not created_at.strip():
        raise RemoteLinuxParallelError("Chunk plan created_at_utc must be non-empty")

    validate_no_forbidden_content(
        canonical_json_bytes(manifest).decode("utf-8"),
        label="chunk plan manifest",
    )

    integrity = manifest.get("integrity")
    if not isinstance(integrity, Mapping):
        raise RemoteLinuxParallelError("Chunk plan integrity must be an object")
    if integrity.get("canonicalization") != CANONICALIZATION_RULE:
        raise RemoteLinuxParallelError("Unsupported chunk plan canonicalization rule")
    expected_manifest_sha = _require_sha256(
        integrity.get("manifest_sha256"),
        label="integrity.manifest_sha256",
    )
    computed_sha = compute_manifest_sha256(manifest)
    if expected_manifest_sha != computed_sha:
        raise RemoteLinuxParallelError("Chunk plan manifest_sha256 mismatch")

    prov = manifest.get("source_provenance")
    if not isinstance(prov, Mapping):
        raise RemoteLinuxParallelError("source_provenance must be an object")
    _require_sha256(
        prov.get("segment_manifest_sha256"),
        label="source_provenance.segment_manifest_sha256",
    )
    cal_mode = prov.get("dose_calibration_mode")
    if cal_mode not in {"RELATIVE", "GY"}:
        raise RemoteLinuxParallelError("dose_calibration_mode must be RELATIVE or GY")
    source_mode = prov.get("source_mode")
    if source_mode not in {"public_6mv", "local_vsm_handoff_v1"}:
        raise RemoteLinuxParallelError("Unsupported source_provenance.source_mode")
    _require_consistent_gantry_geometry_contract(
        prov.get(GANTRY_GEOMETRY_CONTRACT_FIELD),
        source_mode=source_mode,
    )

    vsm_dump_seed: int | None = None
    vsm_histories: int | None = None
    if source_mode == "local_vsm_handoff_v1":
        if cal_mode != "RELATIVE":
            raise RemoteLinuxParallelError("local_vsm_handoff_v1 requires dose_calibration_mode = RELATIVE")
        _require_sha256(prov.get("vsm_manifest_sha256"), label="source_provenance.vsm_manifest_sha256")
        vsm_dump_seed = _require_non_bool_int(prov.get("vsm_dump_seed"), label="vsm_dump_seed", minimum=1)
        vsm_histories = _require_non_bool_int(prov.get("vsm_histories"), label="vsm_histories", minimum=1)
        vsm_dump = prov.get("vsm_dump")
        if not isinstance(vsm_dump, Mapping):
            raise RemoteLinuxParallelError("local_vsm_handoff_v1 requires source_provenance.vsm_dump")
        dmp_name = vsm_dump.get("dump_filename")
        if not isinstance(dmp_name, str) or _SAFE_BASENAME_RE.fullmatch(dmp_name) is None:
            raise RemoteLinuxParallelError("Invalid vsm_dump.dump_filename")
        d_size = _require_non_bool_int(vsm_dump.get("size_bytes"), label="vsm_dump.size_bytes", minimum=VSM_RECORD_BYTES)
        d_recs = _require_non_bool_int(vsm_dump.get("record_count"), label="vsm_dump.record_count", minimum=1)
        if d_size != d_recs * VSM_RECORD_BYTES:
            raise RemoteLinuxParallelError("vsm_dump.size_bytes disagrees with record_count")
        if d_recs < vsm_histories:
            raise RemoteLinuxParallelError("vsm_dump.record_count is smaller than vsm_histories")
        _require_sha256(vsm_dump.get("sha256"), label="vsm_dump.sha256")

    vr = manifest.get("variance_reduction")
    if not isinstance(vr, Mapping):
        raise RemoteLinuxParallelError("variance_reduction must be an object")
    vr_mode = vr.get("mode")
    vr_imp = _require_non_bool_int(vr.get("imp"), label="variance_reduction.imp", minimum=1)
    if vr_mode == "none" and vr_imp != 1:
        raise RemoteLinuxParallelError("variance_reduction.mode = none requires imp = 1")
    if vr_mode == "uniform_ct_importance" and vr_imp <= 1:
        raise RemoteLinuxParallelError("variance_reduction.mode = uniform_ct_importance requires imp > 1")
    if vr_mode not in {"none", "uniform_ct_importance"}:
        raise RemoteLinuxParallelError("Unsupported variance_reduction.mode")
    if vr_imp > 1:
        ct_cells = vr.get("ct_material_cells")
        if not isinstance(ct_cells, list) or not ct_cells or any(
            isinstance(item, bool) or not isinstance(item, int) or item <= 0 for item in ct_cells
        ):
            raise RemoteLinuxParallelError("uniform_ct_importance requires positive integer ct_material_cells")

    runtime_archive = manifest.get("runtime_archive")
    if runtime_archive is not None:
        _validate_runtime_archive_spec(runtime_archive)

    chunks = manifest.get("chunks")
    if not isinstance(chunks, list) or not chunks:
        raise RemoteLinuxParallelError("Chunk plan must define a non-empty chunks list")

    seen_ids: set[str] = set()
    seen_rseeds: set[int] = set()
    seen_out_dirs: set[str] = set()
    for index, chunk in enumerate(chunks, start=1):
        if not isinstance(chunk, Mapping):
            raise RemoteLinuxParallelError(f"Chunk {index} must be an object")
        cid = chunk.get("chunk_id")
        if not isinstance(cid, str) or _SAFE_ID_RE.fullmatch(cid) is None or cid in seen_ids:
            raise RemoteLinuxParallelError(f"Duplicate or invalid chunk_id: {cid!r}")
        seen_ids.add(cid)

        seg_id = chunk.get("segment_id")
        if not isinstance(seg_id, str) or _SAFE_ID_RE.fullmatch(seg_id) is None:
            raise RemoteLinuxParallelError(f"[{cid}] Invalid segment_id: {seg_id!r}")

        rseed = _require_non_bool_int(chunk.get("rseed"), label=f"[{cid}] rseed", minimum=1)
        if rseed > 2**31 - 1:
            raise RemoteLinuxParallelError(f"[{cid}] rseed exceeds 31-bit integer range")
        if rseed in seen_rseeds:
            raise RemoteLinuxParallelError(f"[{cid}] Duplicate rseed across chunks: {rseed}")
        if vsm_dump_seed is not None and rseed == vsm_dump_seed:
            raise RemoteLinuxParallelError(f"[{cid}] rseed collides with VSM dump_seed {vsm_dump_seed}")
        seen_rseeds.add(rseed)

        c_maxcas = _require_non_bool_int(chunk.get("maxcas"), label=f"[{cid}] maxcas", minimum=1)
        c_maxbch = _require_non_bool_int(chunk.get("maxbch"), label=f"[{cid}] maxbch", minimum=1)
        _require_non_bool_int(chunk.get("omp_threads"), label=f"[{cid}] omp_threads", minimum=1)
        _require_non_bool_int(chunk.get("imp"), label=f"[{cid}] imp", minimum=1)
        if vsm_histories is not None and c_maxcas * c_maxbch > vsm_histories:
            raise RemoteLinuxParallelError(
                f"[{cid}] Requested histories ({c_maxcas * c_maxbch}) exceed non-recycling VSM histories ({vsm_histories})"
            )

        out_dir = validate_safe_relative_posix_path(
            chunk.get("output_dir"),
            label=f"[{cid}] output_dir",
        )
        if out_dir in seen_out_dirs:
            raise RemoteLinuxParallelError(f"[{cid}] Colliding output_dir: {out_dir!r}")
        seen_out_dirs.add(out_dir)

        validate_safe_relative_posix_path(
            chunk.get("input_relpath"),
            label=f"[{cid}] input_relpath",
        )
        expected_tallies = chunk.get("expected_tallies")
        if not isinstance(expected_tallies, list) or not expected_tallies:
            raise RemoteLinuxParallelError(f"[{cid}] expected_tallies must be non-empty")
        for t_item in expected_tallies:
            validate_safe_relative_posix_path(t_item, label=f"[{cid}] expected_tallies item")

    input_hashes = integrity.get("input_files_sha256")
    if not isinstance(input_hashes, Mapping) or not input_hashes:
        raise RemoteLinuxParallelError("integrity.input_files_sha256 must be non-empty")
    for rel_key, digest in input_hashes.items():
        safe_rel = validate_safe_relative_posix_path(rel_key, label="input_files_sha256 key")
        expected_digest = _require_sha256(digest, label=f"input_files_sha256[{safe_rel}]")
        if bundle_root is not None:
            resolved_root = bundle_root.resolve()
            candidate = (resolved_root / safe_rel).resolve()
            try:
                candidate.relative_to(resolved_root)
            except ValueError as exc:
                raise RemoteLinuxParallelError(
                    f"Bundle path escapes root: {safe_rel}"
                ) from exc
            if candidate.is_symlink() or not candidate.is_file():
                raise RemoteLinuxParallelError(f"Bundle file missing or symlink: {safe_rel}")
            actual_digest = file_sha256(candidate)
            if actual_digest != expected_digest:
                raise RemoteLinuxParallelError(f"Bundle file SHA-256 mismatch: {safe_rel}")

    return copy.deepcopy(dict(manifest))


def validate_chunk_execution_receipt(
    receipt: Mapping[str, Any],
    *,
    expected_plan_sha256: str | None = None,
    expected_chunk: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate ``chunk_execution_receipt.json`` fail-closed."""

    if not isinstance(receipt, Mapping):
        raise RemoteLinuxParallelError("Chunk execution receipt must be a JSON object")
    required = {
        "schema_version",
        "chunk_id",
        "segment_id",
        "plan_manifest_sha256",
        "rseed",
        "maxcas",
        "maxbch",
        "omp_threads",
        "imp",
        "phits_out_sha256",
        "geometry_diagnostics",
        "tally_files_sha256",
        "completed_at_utc",
        "integrity",
    }
    missing = sorted(required - set(receipt))
    if missing:
        raise RemoteLinuxParallelError(
            "Chunk receipt missing required keys: " + ", ".join(missing)
        )
    if receipt.get("schema_version") != CHUNK_RECEIPT_SCHEMA_VERSION:
        raise RemoteLinuxParallelError("Unsupported chunk receipt schema_version")
    validate_no_forbidden_content(
        canonical_json_bytes(receipt).decode("utf-8"),
        label="chunk execution receipt",
    )

    integrity = receipt.get("integrity")
    if not isinstance(integrity, Mapping) or integrity.get("canonicalization") != CANONICALIZATION_RULE:
        raise RemoteLinuxParallelError("Unsupported chunk receipt integrity block")
    rec_sha = _require_sha256(integrity.get("manifest_sha256"), label="receipt integrity.manifest_sha256")
    if rec_sha != compute_manifest_sha256(receipt):
        raise RemoteLinuxParallelError("Chunk execution receipt integrity.manifest_sha256 mismatch")

    plan_sha = _require_sha256(receipt.get("plan_manifest_sha256"), label="receipt plan_manifest_sha256")
    if expected_plan_sha256 is not None and plan_sha != expected_plan_sha256:
        raise RemoteLinuxParallelError("Chunk receipt plan_manifest_sha256 does not match chunk plan")

    _require_sha256(receipt.get("phits_out_sha256"), label="receipt phits_out_sha256")
    require_clean_phits_geometry_diagnostics(receipt.get("geometry_diagnostics"))

    tally_hashes = receipt.get("tally_files_sha256")
    if not isinstance(tally_hashes, Mapping) or not tally_hashes:
        raise RemoteLinuxParallelError("Chunk receipt tally_files_sha256 must be non-empty")
    for rel_key, digest in tally_hashes.items():
        validate_safe_relative_posix_path(rel_key, label="receipt tally_files_sha256 key")
        _require_sha256(digest, label=f"receipt tally_files_sha256[{rel_key}]")

    if receipt.get("runtime_archive_sha256") is not None:
        _require_sha256(receipt.get("runtime_archive_sha256"), label="receipt runtime_archive_sha256")

    if expected_chunk is not None:
        for field in ("chunk_id", "segment_id", "rseed", "maxcas", "maxbch", "imp"):
            if receipt.get(field) != expected_chunk.get(field):
                raise RemoteLinuxParallelError(
                    f"Chunk receipt {field} mismatch: expected {expected_chunk.get(field)!r}, "
                    f"got {receipt.get(field)!r}"
                )

    return copy.deepcopy(dict(receipt))


def _derive_distinct_rseeds(
    *,
    seed_basis: str,
    count: int,
    forbidden_seeds: set[int],
) -> list[int]:
    max_seed = 2**31 - 1
    results: list[int] = []
    counter = 0
    while len(results) < count:
        digest = hashlib.sha256(f"{seed_basis}:{counter}".encode("utf-8")).digest()
        counter += 1
        candidate = (int.from_bytes(digest[:4], "big") % max_seed) + 1
        while candidate in forbidden_seeds:
            candidate = 1 if candidate >= max_seed else candidate + 1
        forbidden_seeds.add(candidate)
        results.append(candidate)
    return results


def _resolve_segment_record(
    manifest: Mapping[str, Any],
    *,
    segment_id: str | None,
) -> Mapping[str, Any]:
    raw_segments = manifest.get("segments")
    if not isinstance(raw_segments, list):
        raise RemoteLinuxParallelError("segment_manifest.json must contain a segments list")
    active = [s for s in raw_segments if isinstance(s, Mapping) and not s.get("skip_reason")]
    if not active:
        raise RemoteLinuxParallelError("segment_manifest.json contains no active segments")
    if segment_id is None:
        if len(active) != 1:
            raise RemoteLinuxParallelError(
                "segment_id is required when workspace has multiple active segments"
            )
        return active[0]
    for seg in active:
        if seg.get("segment_id") == segment_id:
            return seg
    raise RemoteLinuxParallelError(f"Active segment {segment_id!r} not found in segment_manifest.json")


def _extract_vsm_provenance(
    workspace_root: Path,
    manifest: Mapping[str, Any],
    gen_summary: Mapping[str, Any],
) -> dict[str, Any] | None:
    snap_path = workspace_root / VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH
    local_meta = manifest.get(LOCAL_VSM_SOURCE_METADATA_FIELD) or gen_summary.get(
        LOCAL_VSM_SOURCE_METADATA_FIELD
    )
    if not snap_path.is_file() and not isinstance(local_meta, Mapping):
        return None
    if not snap_path.is_file():
        raise RemoteLinuxParallelError(
            f"Missing VSM manifest snapshot: {VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH.as_posix()}"
        )
    snap = json.loads(snap_path.read_text(encoding="utf-8"))
    if not isinstance(snap, Mapping):
        raise RemoteLinuxParallelError("VSM manifest snapshot must be a JSON object")
    vsm_sha = _require_sha256(
        snap.get("integrity", {}).get("manifest_sha256"),
        label="VSM snapshot integrity.manifest_sha256",
    )
    sampling = snap.get("sampling", {})
    dump = snap.get("dump", {})
    dump_seed = _require_non_bool_int(sampling.get("dump_seed"), label="VSM dump_seed", minimum=1)
    histories = _require_non_bool_int(sampling.get("histories"), label="VSM histories", minimum=1)
    dump_filename = str(dump.get("filename") or "vsm_source.dmp")
    size_bytes = _require_non_bool_int(dump.get("size_bytes"), label="VSM dump.size_bytes", minimum=VSM_RECORD_BYTES)
    if size_bytes % VSM_RECORD_BYTES != 0:
        raise RemoteLinuxParallelError("VSM dump.size_bytes is not a multiple of 80 bytes")
    dump_sha = _require_sha256(dump.get("sha256"), label="VSM dump.sha256")
    return {
        "vsm_manifest_sha256": vsm_sha,
        "vsm_dump_seed": dump_seed,
        "vsm_histories": histories,
        "vsm_dump": {
            "dump_filename": dump_filename,
            "size_bytes": size_bytes,
            "record_count": size_bytes // VSM_RECORD_BYTES,
            "sha256": dump_sha,
        },
    }


def render_linux_chunk_runner_script() -> str:
    """Return the standalone stdlib-only ``run_phits_linux_chunk.py`` worker script."""

    script = f'''#!/usr/bin/env python3
"""Standalone fail-closed worker runner for one dicomxphits remote Linux PHITS chunk."""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any, Mapping


CHUNK_PLAN_FILENAME = {CHUNK_PLAN_FILENAME!r}
CHUNK_RECEIPT_FILENAME = {CHUNK_RECEIPT_FILENAME!r}
CHUNK_PLAN_SCHEMA_VERSION = {CHUNK_PLAN_SCHEMA_VERSION!r}
CHUNK_RECEIPT_SCHEMA_VERSION = {CHUNK_RECEIPT_SCHEMA_VERSION!r}
CANONICALIZATION_RULE = {CANONICALIZATION_RULE!r}
VSM_RECORD_BYTES = {VSM_RECORD_BYTES}
NETWORK_FILESYSTEM_TYPES = {sorted(NETWORK_FILESYSTEM_TYPES)!r}

_DIAG_PATTERNS = {{
    "lost_particles": re.compile(
        r"^\\s*Number of lost particles\\s*(?:=|:)?\\s*([0-9]{{1,20}})(?:\\s+/\\s+nlost\\s+=\\s+[0-9]{{1,20}})?\\s*$",
        re.IGNORECASE,
    ),
    "geometry_recovering": re.compile(
        r"^\\s*Number of geometry recovering\\s*(?:=|:)?\\s*([0-9]{{1,20}})\\s*$",
        re.IGNORECASE,
    ),
    "unrecovered_errors": re.compile(
        r"^\\s*Number of unrecovered errors?\\s*(?:=|:)?\\s*([0-9]{{1,20}})\\s*$",
        re.IGNORECASE,
    ),
}}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_sha256(payload: Mapping[str, Any]) -> str:
    clone = json.loads(json.dumps(payload))
    integ = clone.get("integrity")
    if isinstance(integ, dict):
        integ.pop("manifest_sha256", None)
    encoded = json.dumps(clone, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _verify_local_disk_mount(work_dir: Path, proc_mounts_path: Path | None = None) -> None:
    mounts_file = proc_mounts_path or Path("/proc/mounts")
    if not mounts_file.is_file():
        return
    target = work_dir.resolve().as_posix() if work_dir.exists() else os.path.abspath(os.fspath(work_dir)).replace("\\\\", "/")
    best_mp = ""
    best_fs = ""
    for line in mounts_file.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split()
        if len(parts) < 3:
            continue
        mp = parts[1].replace("\\\\040", " ")
        norm_mp = mp.rstrip("/") or "/"
        if (norm_mp == "/" or target == norm_mp or target.startswith(norm_mp + "/")) and len(norm_mp) >= len(best_mp):
            best_mp = norm_mp
            best_fs = parts[2].lower()
    if best_fs and (best_fs in NETWORK_FILESYSTEM_TYPES or best_fs.startswith("fuse.")):
        raise RuntimeError(f"Execution directory {{target!r}} must reside on local disk, got {{best_fs!r}}")


def _safe_extract_tar_gz(archive_path: Path, dest_dir: Path, expected_sha256: Any) -> str:
    if not isinstance(expected_sha256, str) or re.fullmatch(r"[0-9a-f]{{64}}", expected_sha256) is None:
        raise RuntimeError("Runtime archive requires a 64-hex expected_sha256 digest")
    actual_sha = _sha256(archive_path)
    if actual_sha != expected_sha256:
        raise RuntimeError(f"Runtime archive SHA-256 mismatch: expected {{expected_sha256}}, got {{actual_sha}}")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:gz") as tf:
        for member in tf.getmembers():
            pure = PurePosixPath(member.name)
            if member.name.startswith("/") or ".." in pure.parts or member.issym() or member.islnk():
                raise RuntimeError(f"Unsafe member in runtime archive: {{member.name!r}}")
            target = (dest_resolved / pure.as_posix()).resolve()
            target.relative_to(dest_resolved)
        tf.extractall(dest_resolved)
    return actual_sha


def _parse_geometry_diagnostics(phits_out: Path) -> dict[str, Any]:
    counts: dict[str, int] = {{}}
    with phits_out.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.rstrip("\\r\\n")
            for key, pattern in _DIAG_PATTERNS.items():
                m = pattern.fullmatch(line)
                if m is not None:
                    if key in counts:
                        raise RuntimeError(f"Duplicate geometry diagnostic {{key}} in phits.out")
                    counts[key] = int(m.group(1))
                    break
    if set(counts) != set(_DIAG_PATTERNS):
        raise RuntimeError("Missing required geometry diagnostics in phits.out")
    if any(counts[k] != 0 for k in _DIAG_PATTERNS):
        raise RuntimeError(f"Nonzero PHITS geometry errors reported: {{counts}}")
    return {{
        "schema_version": "dicomxphits_phits_geometry_diagnostics_v1",
        "status": "clean",
        "counts": counts,
    }}


def _check_ldd(executable: Path) -> None:
    if not sys.platform.startswith("linux"):
        return
    ldd_bin = shutil.which("ldd")
    if not ldd_bin:
        return
    res = subprocess.run([ldd_bin, str(executable)], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        raise RuntimeError(f"ldd failed for {{executable}}: {{res.stderr.strip()}}")
    missing = [ln.strip() for ln in res.stdout.splitlines() if "not found" in ln]
    if missing:
        raise RuntimeError("Missing shared libraries for PHITS executable: " + "; ".join(missing))


def _verify_dump(dump_path: Path, vsm_dump: Mapping[str, Any]) -> None:
    expected_size = int(vsm_dump["size_bytes"])
    expected_records = int(vsm_dump["record_count"])
    expected_sha = str(vsm_dump["sha256"])
    if dump_path.is_symlink() or not dump_path.is_file():
        raise RuntimeError(f"Missing VSM dump file: {{dump_path}}")
    actual_size = dump_path.stat().st_size
    if actual_size != expected_size or actual_size != expected_records * VSM_RECORD_BYTES:
        raise RuntimeError(f"VSM dump size mismatch: expected {{expected_size}}, got {{actual_size}}")
    actual_sha = _sha256(dump_path)
    if actual_sha != expected_sha:
        raise RuntimeError(f"VSM dump SHA-256 mismatch: expected {{expected_sha}}, got {{actual_sha}}")


def _companion_err_name(tally_name: str) -> str | None:
    p = PurePosixPath(tally_name)
    if p.suffix.lower() != ".out" or p.stem.endswith("_err"):
        return None
    if "3d" not in p.stem.lower() and "deposit-target" not in p.stem.lower():
        return None
    return f"{{p.stem}}_err.out"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Execute one remote Linux PHITS chunk on local disk.")
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument("--chunk-id", required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--phits-root", type=Path, default=None)
    parser.add_argument("--phits-executable", type=Path, default=None)
    parser.add_argument("--runtime-archive", type=Path, default=None)
    parser.add_argument("--dump-file", type=Path, default=None)
    parser.add_argument("--dump-pre-hook", default=None)
    parser.add_argument("--fix-permissions", action="store_true")
    parser.add_argument("--skip-ldd-check", action="store_true")
    parser.add_argument("--proc-mounts", type=Path, default=None)
    args = parser.parse_args(argv)

    bundle_dir = args.bundle_dir.resolve()
    plan_path = bundle_dir / CHUNK_PLAN_FILENAME
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    if plan.get("schema_version") != CHUNK_PLAN_SCHEMA_VERSION:
        raise RuntimeError("Unsupported chunk plan manifest schema_version")
    plan_sha = str(plan["integrity"]["manifest_sha256"])
    if plan_sha != _canonical_sha256(plan):
        raise RuntimeError("Chunk plan manifest_sha256 verification failed")

    for rel_path, expected_digest in plan["integrity"]["input_files_sha256"].items():
        candidate = (bundle_dir / rel_path).resolve()
        candidate.relative_to(bundle_dir)
        if candidate.is_symlink() or not candidate.is_file() or _sha256(candidate) != expected_digest:
            raise RuntimeError(f"Bundle integrity verification failed for {{rel_path}}")

    chunk = next((c for c in plan["chunks"] if c["chunk_id"] == args.chunk_id), None)
    if chunk is None:
        raise RuntimeError(f"Chunk ID {{args.chunk_id!r}} not found in plan")

    work_root = args.work_dir.resolve()
    _verify_local_disk_mount(work_root, args.proc_mounts)
    chunk_id_str = str(chunk["chunk_id"])
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{{0,127}}", chunk_id_str) is None:
        raise RuntimeError(f"Invalid chunk_id in plan: {{chunk_id_str!r}}")
    chunk_work = (work_root / chunk_id_str).resolve()
    chunk_work.relative_to(work_root)
    if chunk_work.exists():
        if chunk_work.is_symlink() or not chunk_work.is_dir() or any(chunk_work.iterdir()):
            raise RuntimeError(
                f"Chunk working directory must be empty or nonexistent to prevent stale output reuse: {{chunk_work}}"
            )
    out_root = args.output_root.resolve()
    out_dir = (out_root / chunk["output_dir"]).resolve()
    out_dir.relative_to(out_root)
    if out_dir.exists():
        if out_dir.is_symlink() or not out_dir.is_dir() or any(out_dir.iterdir()):
            raise RuntimeError(
                f"Chunk output directory must be empty or nonexistent to prevent stale output reuse: {{out_dir}}"
            )
    chunk_work.mkdir(parents=True, exist_ok=True)

    runtime_archive_sha: str | None = None
    phits_root = args.phits_root
    phits_exe = args.phits_executable
    if args.runtime_archive is not None:
        runtime_spec = plan.get("runtime_archive")
        if not isinstance(runtime_spec, dict):
            raise RuntimeError("Plan manifest lacks runtime_archive metadata")
        expected_arch_sha = runtime_spec.get("expected_sha256")
        runtime_dir = chunk_work / "_phits_runtime"
        runtime_archive_sha = _safe_extract_tar_gz(args.runtime_archive.resolve(), runtime_dir, expected_arch_sha)
        phits_root = phits_root or runtime_dir
        if phits_exe is None:
            phits_exe = runtime_dir / runtime_spec["executable_relpath"]

    if phits_root is None or phits_exe is None:
        raise RuntimeError("Specify --runtime-archive or both --phits-root and --phits-executable")
    phits_root = phits_root.resolve()
    phits_exe = phits_exe.resolve()
    if not phits_exe.is_file():
        raise RuntimeError(f"PHITS executable not found: {{phits_exe}}")
    if args.fix_permissions and os.name != "nt":
        phits_exe.chmod(phits_exe.stat().st_mode | 0o111)
        sh_path = phits_root / "bin" / "phits.sh"
        if sh_path.is_file():
            sh_path.chmod(sh_path.stat().st_mode | 0o111)
    if os.name != "nt" and not os.access(phits_exe, os.X_OK):
        raise RuntimeError(f"PHITS executable is not executable: {{phits_exe}}")
    if not args.skip_ldd_check:
        _check_ldd(phits_exe)

    assets_dir = bundle_dir / "assets"
    for item in assets_dir.iterdir():
        if item.is_file() and not item.is_symlink():
            shutil.copy2(item, chunk_work / item.name)
    shutil.copy2(bundle_dir / chunk["input_relpath"], chunk_work / "phits.inp")
    (chunk_work / "libpath.inp").write_text(f"file(1)  = {{phits_root.as_posix()}}\\n", encoding="utf-8", newline="\\n")

    prov = plan["source_provenance"]
    if prov["source_mode"] == "local_vsm_handoff_v1":
        vsm_dump = prov["vsm_dump"]
        target_dump = chunk_work / vsm_dump["dump_filename"]
        if args.dump_file is not None:
            shutil.copy2(args.dump_file.resolve(), target_dump)
        elif args.dump_pre_hook:
            hook_env = os.environ.copy()
            hook_env["DICOMXPHITS_DUMP_TARGET"] = str(target_dump)
            hook_env["DICOMXPHITS_CHUNK_ID"] = chunk["chunk_id"]
            hook_env["DICOMXPHITS_WORK_DIR"] = str(chunk_work)
            hook_res = subprocess.run(shlex.split(args.dump_pre_hook), cwd=str(chunk_work), env=hook_env, check=False)
            if hook_res.returncode != 0:
                raise RuntimeError(f"Dump pre-hook exited with code {{hook_res.returncode}}")
        _verify_dump(target_dump, vsm_dump)

    env = os.environ.copy()
    env["PHITSPATH"] = phits_root.as_posix()
    env["PATH"] = str(phits_exe.parent) + os.pathsep + env.get("PATH", "")
    env["OMP_NUM_THREADS"] = str(chunk["omp_threads"])

    cmd = [sys.executable, str(phits_exe)] if phits_exe.suffix == ".py" else [str(phits_exe)]
    proc = subprocess.run(cmd, input="file = phits.inp\\n", cwd=str(chunk_work), capture_output=True, text=True, env=env, check=False)
    (chunk_work / "phits_stdout.log").write_text(proc.stdout or "", encoding="utf-8", newline="\\n")
    (chunk_work / "phits_stderr.log").write_text(proc.stderr or "", encoding="utf-8", newline="\\n")
    if proc.returncode != 0:
        raise RuntimeError(f"PHITS exited with code {{proc.returncode}}")

    phits_out = chunk_work / "phits.out"
    if not phits_out.is_file():
        raise RuntimeError("PHITS completed without writing phits.out")
    diag = _parse_geometry_diagnostics(phits_out)

    out_dir.mkdir(parents=True, exist_ok=True)

    tally_hashes: dict[str, str] = {{}}
    files_to_copy = ["phits.out", "phits_stdout.log", "phits_stderr.log"]
    if (chunk_work / "batch.out").is_file():
        files_to_copy.append("batch.out")
    for tally_rel in chunk["expected_tallies"]:
        files_to_copy.append(tally_rel)
        err_rel = _companion_err_name(tally_rel)
        if err_rel is not None and err_rel not in files_to_copy:
            files_to_copy.append(err_rel)

    for rel_name in files_to_copy:
        src_file = chunk_work / rel_name
        if not src_file.is_file() or src_file.stat().st_size == 0 and rel_name not in {{"phits_stdout.log", "phits_stderr.log"}}:
            raise RuntimeError(f"Missing or empty required PHITS output: {{rel_name}}")
        dst_file = out_dir / rel_name
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)
        if rel_name not in {{"phits.out", "batch.out", "phits_stdout.log", "phits_stderr.log"}}:
            tally_hashes[rel_name] = _sha256(dst_file)

    receipt: dict[str, Any] = {{
        "schema_version": CHUNK_RECEIPT_SCHEMA_VERSION,
        "chunk_id": chunk["chunk_id"],
        "segment_id": chunk["segment_id"],
        "plan_manifest_sha256": plan_sha,
        "rseed": chunk["rseed"],
        "maxcas": chunk["maxcas"],
        "maxbch": chunk["maxbch"],
        "omp_threads": chunk["omp_threads"],
        "imp": chunk["imp"],
        "phits_out_sha256": _sha256(out_dir / "phits.out"),
        "geometry_diagnostics": diag,
        "tally_files_sha256": tally_hashes,
        "completed_at_utc": _dt.datetime.now(tz=_dt.timezone.utc).isoformat(timespec="seconds"),
        "integrity": {{"canonicalization": CANONICALIZATION_RULE}},
    }}
    if runtime_archive_sha is not None:
        receipt["runtime_archive_sha256"] = runtime_archive_sha
    receipt["integrity"]["manifest_sha256"] = _canonical_sha256(receipt)
    (out_dir / CHUNK_RECEIPT_FILENAME).write_text(
        json.dumps(receipt, indent=2, sort_keys=True) + "\\n",
        encoding="utf-8",
        newline="\\n",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    return script.replace("\r\n", "\n")


def _load_json_dict(path: Path, *, label: str) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink():
        raise RemoteLinuxParallelError(f"Required file missing or symlink: {label}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RemoteLinuxParallelError(f"Failed to parse {label}: {exc}") from exc
    if not isinstance(data, dict):
        raise RemoteLinuxParallelError(f"{label} must be a JSON object")
    return data


def _read_sanitized_text_asset(src: Path, *, label: str) -> str:
    if src.is_symlink() or not src.is_file():
        raise RemoteLinuxParallelError(f"Required CT asset missing or symlink: {label}")
    normalized = src.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
    validate_no_forbidden_content(normalized, label=label)
    return normalized


def prepare_remote_linux_bundle(
    *,
    workspace_root: Path,
    output_dir: Path,
    chunk_count: int = 2,
    segment_id: str | None = None,
    rseeds: Sequence[int] | None = None,
    maxcas: int | None = None,
    maxbch: int | None = None,
    omp_threads: int = 8,
    imp: int = 1,
    runtime_archive: Mapping[str, Any] | None = None,
    bundle_id: str | None = None,
    chunks_spec: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Export a portable LF Linux execution bundle and self-hashed chunk plan manifest."""

    ws_root = workspace_root.resolve()
    out_root = output_dir.resolve()
    if out_root == ws_root:
        raise RemoteLinuxParallelError("Bundle output_dir must be separate from workspace_root")
    if out_root.exists() and any(out_root.iterdir()):
        raise RemoteLinuxParallelError(f"Bundle output_dir must be empty: {out_root}")

    seg_manifest_path = ws_root / "segments" / "segment_manifest.json"
    gen_summary_path = ws_root / "analysis" / "phits_generation_summary.json"
    seg_manifest = _load_json_dict(seg_manifest_path, label="segments/segment_manifest.json")
    gen_summary = _load_json_dict(gen_summary_path, label="analysis/phits_generation_summary.json")
    seg_manifest_digest = segment_manifest_sha256(seg_manifest)

    cal_status = workspace_dose_calibration_status(ws_root, seg_manifest)
    dose_cal_mode = "GY" if cal_status.get("absolute_dose_calibrated") is True else "RELATIVE"
    vsm_prov = _extract_vsm_provenance(ws_root, seg_manifest, gen_summary)
    source_mode = "local_vsm_handoff_v1" if vsm_prov is not None else "public_6mv"
    if source_mode == "local_vsm_handoff_v1" and dose_cal_mode != "RELATIVE":
        raise RemoteLinuxParallelError("local_vsm_handoff_v1 workspaces must remain RELATIVE")
    try:
        geometry_contract = require_reusable_gantry_geometry_contract(seg_manifest)
    except GantryGeometryContractError as exc:
        raise RemoteLinuxParallelError(str(exc)) from exc
    if (
        GANTRY_GEOMETRY_CONTRACT_FIELD in gen_summary
        and gen_summary.get(GANTRY_GEOMETRY_CONTRACT_FIELD) != geometry_contract
    ):
        raise RemoteLinuxParallelError(
            "phits_generation_summary.json gantry_geometry_contract disagrees with segment_manifest.json"
        )
    _require_consistent_gantry_geometry_contract(geometry_contract, source_mode=source_mode)

    runtime_spec = _validate_runtime_archive_spec(runtime_archive) if runtime_archive is not None else None
    if bundle_id is not None and (not isinstance(bundle_id, str) or _SAFE_ID_RE.fullmatch(bundle_id) is None):
        raise RemoteLinuxParallelError(f"Invalid bundle_id: {bundle_id!r}")

    sanitized_assets: dict[str, str] = {
        asset_name: _read_sanitized_text_asset(ws_root / asset_name, label=asset_name)
        for asset_name in CT_ASSET_NAMES
    }
    spectrum_src = ws_root / PUBLIC_SPECTRUM_NAME
    if source_mode == "public_6mv" and spectrum_src.is_file():
        sanitized_assets[PUBLIC_SPECTRUM_NAME] = _read_sanitized_text_asset(
            spectrum_src, label=PUBLIC_SPECTRUM_NAME
        )
    exported_assets = list(sanitized_assets)
    ct_universe_text = sanitized_assets["CTuniverse.inp"]

    runtime_defaults = gen_summary.get("segment_runtime", {})
    default_maxcas = maxcas if maxcas is not None else int(runtime_defaults.get("maxcas") or 1_000_000)
    default_maxbch = maxbch if maxbch is not None else int(runtime_defaults.get("maxbch") or 10)
    _require_non_bool_int(default_maxcas, label="maxcas", minimum=1)
    _require_non_bool_int(default_maxbch, label="maxbch", minimum=1)
    _require_non_bool_int(omp_threads, label="omp_threads", minimum=1)

    specs_to_build: list[dict[str, Any]] = []
    if chunks_spec is not None:
        if not chunks_spec:
            raise RemoteLinuxParallelError("chunks_spec must not be empty")
        for idx, raw_spec in enumerate(chunks_spec, start=1):
            if not isinstance(raw_spec, Mapping):
                raise RemoteLinuxParallelError(f"chunks_spec[{idx}] must be an object")
            seg_rec = _resolve_segment_record(seg_manifest, segment_id=raw_spec.get("segment_id"))
            specs_to_build.append(
                {
                    "chunk_id": f"chunk_{idx:02d}" if raw_spec.get("chunk_id") is None else str(raw_spec.get("chunk_id")),
                    "segment_id": str(seg_rec["segment_id"]),
                    "segment_rec": seg_rec,
                    "rseed": raw_spec.get("rseed"),
                    "maxcas": raw_spec.get("maxcas", default_maxcas),
                    "maxbch": raw_spec.get("maxbch", default_maxbch),
                    "omp_threads": raw_spec.get("omp_threads", omp_threads),
                    "imp": raw_spec.get("imp", imp),
                    "output_dir": f"run_{idx:02d}" if raw_spec.get("output_dir") is None else str(raw_spec.get("output_dir")),
                }
            )
    else:
        _require_non_bool_int(chunk_count, label="chunk_count", minimum=1)
        seg_rec = _resolve_segment_record(seg_manifest, segment_id=segment_id)
        if rseeds is not None and len(rseeds) != chunk_count:
            raise RemoteLinuxParallelError(f"Expected {chunk_count} rseeds, got {len(rseeds)}")
        for idx in range(1, chunk_count + 1):
            specs_to_build.append(
                {
                    "chunk_id": f"chunk_{idx:02d}",
                    "segment_id": str(seg_rec["segment_id"]),
                    "segment_rec": seg_rec,
                    "rseed": rseeds[idx - 1] if rseeds is not None else None,
                    "maxcas": default_maxcas,
                    "maxbch": default_maxbch,
                    "omp_threads": omp_threads,
                    "imp": imp,
                    "output_dir": f"run_{idx:02d}",
                }
            )

    seen_chunk_ids: set[str] = set()
    seen_output_dirs: set[str] = set()
    forbidden_seeds: set[int] = {vsm_prov["vsm_dump_seed"]} if vsm_prov is not None else set()
    for item in specs_to_build:
        cid = item["chunk_id"]
        if not isinstance(cid, str) or _SAFE_ID_RE.fullmatch(cid) is None or cid in seen_chunk_ids:
            raise RemoteLinuxParallelError(f"Duplicate or invalid chunk_id: {cid!r}")
        seen_chunk_ids.add(cid)
        out_rel = validate_safe_relative_posix_path(item["output_dir"], label=f"[{cid}] output_dir")
        if out_rel in seen_output_dirs:
            raise RemoteLinuxParallelError(f"[{cid}] Colliding output_dir: {out_rel!r}")
        seen_output_dirs.add(out_rel)
        item["output_dir"] = out_rel

        c_maxcas = _require_non_bool_int(item["maxcas"], label=f"[{cid}] maxcas", minimum=1)
        c_maxbch = _require_non_bool_int(item["maxbch"], label=f"[{cid}] maxbch", minimum=1)
        _require_non_bool_int(item["omp_threads"], label=f"[{cid}] omp_threads", minimum=1)
        _require_non_bool_int(item["imp"], label=f"[{cid}] imp", minimum=1)
        if vsm_prov is not None and c_maxcas * c_maxbch > vsm_prov["vsm_histories"]:
            raise RemoteLinuxParallelError(
                f"[{cid}] Requested histories ({c_maxcas * c_maxbch}) exceed non-recycling VSM histories ({vsm_prov['vsm_histories']})"
            )
        if item["rseed"] is not None:
            rs = _require_non_bool_int(item["rseed"], label=f"[{cid}] rseed", minimum=1)
            if rs > 2**31 - 1:
                raise RemoteLinuxParallelError(f"[{cid}] rseed exceeds 31-bit integer range")
            if rs in forbidden_seeds:
                raise RemoteLinuxParallelError(f"Duplicate or dump-colliding rseed: {rs}")
            forbidden_seeds.add(rs)
    missing_count = sum(1 for item in specs_to_build if item["rseed"] is None)
    if missing_count:
        auto_seeds = _derive_distinct_rseeds(
            seed_basis=seg_manifest_digest,
            count=missing_count,
            forbidden_seeds=forbidden_seeds,
        )
        auto_iter = iter(auto_seeds)
        for item in specs_to_build:
            if item["rseed"] is None:
                item["rseed"] = next(auto_iter)

    template_cache: dict[str, str] = {}
    rendered_chunks: list[tuple[str, str, dict[str, Any]]] = []
    all_imps: set[int] = set()
    ct_cells: list[int] = []
    for item in specs_to_build:
        seg_id = item["segment_id"]
        if seg_id not in template_cache:
            seg_inp_rel = str(item["segment_rec"].get("phits_input_path") or f"segments/{seg_id}/phits.inp")
            seg_inp_path = (ws_root / seg_inp_rel).resolve()
            seg_inp_path.relative_to(ws_root)
            if not seg_inp_path.is_file():
                raise RemoteLinuxParallelError(f"Segment PHITS input missing: {seg_inp_rel}")
            template_cache[seg_id] = seg_inp_path.read_text(encoding="utf-8")

        c_imp = int(item["imp"])
        all_imps.add(c_imp)
        _, ct_cells = render_uniform_ct_importance_block(ct_universe_text, c_imp)
        rendered_inp = sanitize_and_render_chunk_phits_input(
            template_cache[seg_id],
            ct_universe_text=ct_universe_text,
            rseed=int(item["rseed"]),
            maxcas=int(item["maxcas"]),
            maxbch=int(item["maxbch"]),
            omp_threads=int(item["omp_threads"]),
            imp=c_imp,
            allowed_assets=exported_assets,
            dump_filename=vsm_prov["vsm_dump"]["dump_filename"] if vsm_prov is not None else None,
        )
        input_relpath = validate_safe_relative_posix_path(
            f"chunks/{item['chunk_id']}/phits.inp",
            label="input_relpath",
        )
        rendered_chunks.append(
            (
                input_relpath,
                rendered_inp,
                {
                    "chunk_id": item["chunk_id"],
                    "segment_id": seg_id,
                    "rseed": int(item["rseed"]),
                    "maxcas": int(item["maxcas"]),
                    "maxbch": int(item["maxbch"]),
                    "omp_threads": int(item["omp_threads"]),
                    "imp": c_imp,
                    "output_dir": item["output_dir"],
                    "input_relpath": input_relpath,
                    "expected_tallies": [
                        "deposit-target-3D.out",
                        "deposit-target-3D_err.out",
                        "deposit-pdd.out",
                    ],
                },
            )
        )

    out_root.mkdir(parents=True, exist_ok=True)
    assets_out = out_root / "assets"
    assets_out.mkdir(parents=True, exist_ok=True)
    for asset_name, normalized_text in sanitized_assets.items():
        write_text(assets_out / asset_name, normalized_text)

    chunk_entries: list[dict[str, Any]] = []
    for input_relpath, rendered_inp, entry in rendered_chunks:
        dest_path = (out_root / input_relpath).resolve()
        dest_path.relative_to(out_root)
        write_text(dest_path, rendered_inp)
        chunk_entries.append(entry)

    runner_path = out_root / RUNNER_SCRIPT_FILENAME
    write_text(runner_path, render_linux_chunk_runner_script())

    input_hashes: dict[str, str] = {}
    for file_path in sorted(out_root.rglob("*")):
        if file_path.is_file():
            rel_posix = file_path.relative_to(out_root).as_posix()
            if rel_posix != CHUNK_PLAN_FILENAME:
                input_hashes[rel_posix] = file_sha256(file_path)

    max_imp = max(all_imps)
    vr_section: dict[str, Any] = {
        "mode": "uniform_ct_importance" if max_imp > 1 else "none",
        "imp": max_imp,
    }
    if max_imp > 1:
        vr_section["ct_material_cells"] = ct_cells

    source_provenance: dict[str, Any] = {
        "segment_manifest_sha256": seg_manifest_digest,
        "dose_calibration_mode": dose_cal_mode,
        "source_mode": source_mode,
        GANTRY_GEOMETRY_CONTRACT_FIELD: geometry_contract,
    }
    if vsm_prov is not None:
        source_provenance.update(vsm_prov)

    resolved_bundle_id = bundle_id or f"bundle_{seg_manifest_digest[:12]}"
    manifest: dict[str, Any] = {
        "schema_version": CHUNK_PLAN_SCHEMA_VERSION,
        "bundle_id": resolved_bundle_id,
        "created_at_utc": _dt.datetime.now(tz=_dt.timezone.utc).isoformat(timespec="seconds"),
        "source_provenance": source_provenance,
        "variance_reduction": vr_section,
        "chunks": chunk_entries,
        "integrity": {
            "canonicalization": CANONICALIZATION_RULE,
            "input_files_sha256": input_hashes,
        },
    }
    if runtime_spec is not None:
        manifest["runtime_archive"] = runtime_spec
    manifest["integrity"]["manifest_sha256"] = compute_manifest_sha256(manifest)

    validated = validate_chunk_plan_manifest(manifest, bundle_root=out_root)
    write_text(
        out_root / CHUNK_PLAN_FILENAME,
        json.dumps(validated, indent=2, sort_keys=True) + "\n",
    )
    return validated


def _companion_err_rel(tally_rel: str) -> str | None:
    pure = PurePosixPath(tally_rel)
    if pure.suffix.lower() != ".out" or pure.stem.endswith("_err"):
        return None
    if "3d" not in pure.stem.lower() and "deposit-target" not in pure.stem.lower():
        return None
    return (pure.parent / f"{pure.stem}_err.out").as_posix()


def ingest_remote_linux_chunks(
    *,
    plan_manifest_path: Path,
    returned_root: Path,
    output_dir: Path,
    workspace_root: Path | None = None,
    allow_partial: bool = False,
) -> dict[str, Any]:
    """Verify returned Linux worker chunks fail-closed and emit Sumtally inputs."""

    plan_path = plan_manifest_path.resolve()
    ret_root = returned_root.resolve()
    out_root = output_dir.resolve()
    plan = validate_chunk_plan_manifest(_load_json_dict(plan_path, label=plan_path.name))
    plan_sha = str(plan["integrity"]["manifest_sha256"])
    prov = plan["source_provenance"]

    if workspace_root is not None:
        ws_root = workspace_root.resolve()
        seg_manifest = _load_json_dict(
            ws_root / "segments" / "segment_manifest.json",
            label="segments/segment_manifest.json",
        )
        if segment_manifest_sha256(seg_manifest) != prov["segment_manifest_sha256"]:
            raise RemoteLinuxParallelError(
                "Workspace segment_manifest.json does not match chunk plan segment_manifest_sha256"
            )
        try:
            ws_contract = require_reusable_gantry_geometry_contract(seg_manifest)
        except GantryGeometryContractError as exc:
            raise RemoteLinuxParallelError(str(exc)) from exc
        if ws_contract != prov[GANTRY_GEOMETRY_CONTRACT_FIELD]:
            raise RemoteLinuxParallelError(
                "Workspace gantry_geometry_contract does not match chunk plan provenance"
            )
        cal_status = workspace_dose_calibration_status(ws_root, seg_manifest)
        ws_mode = "GY" if cal_status.get("absolute_dose_calibrated") is True else "RELATIVE"
        if prov["dose_calibration_mode"] == "GY" and ws_mode != "GY":
            raise RemoteLinuxParallelError(
                "Chunk plan claims GY calibration on an uncalibrated or local-VSM workspace"
            )

    verified_by_segment: dict[str, list[dict[str, Any]]] = {}
    missing_chunks: list[str] = []

    for chunk in plan["chunks"]:
        chunk_dir = (ret_root / chunk["output_dir"]).resolve()
        try:
            chunk_dir.relative_to(ret_root)
        except ValueError as exc:
            raise RemoteLinuxParallelError(f"Chunk output_dir escapes returned_root: {chunk['output_dir']}") from exc

        receipt_path = chunk_dir / CHUNK_RECEIPT_FILENAME
        if not receipt_path.is_file():
            if allow_partial:
                missing_chunks.append(chunk["chunk_id"])
                continue
            raise RemoteLinuxParallelError(f"Missing chunk execution receipt for {chunk['chunk_id']}")

        receipt = validate_chunk_execution_receipt(
            _load_json_dict(receipt_path, label=f"{chunk['chunk_id']}/{CHUNK_RECEIPT_FILENAME}"),
            expected_plan_sha256=plan_sha,
            expected_chunk=chunk,
        )

        phits_out_path = chunk_dir / "phits.out"
        if phits_out_path.is_symlink() or not phits_out_path.is_file() or phits_out_path.stat().st_size == 0:
            raise RemoteLinuxParallelError(f"[{chunk['chunk_id']}] Missing or empty phits.out")
        if file_sha256(phits_out_path) != receipt["phits_out_sha256"]:
            raise RemoteLinuxParallelError(f"[{chunk['chunk_id']}] phits.out SHA-256 mismatch vs receipt")
        diag = parse_phits_geometry_diagnostics_file(phits_out_path)
        require_clean_phits_geometry_diagnostics(diag)

        required_tallies: list[str] = []
        for tally_rel in chunk["expected_tallies"]:
            required_tallies.append(tally_rel)
            err_rel = _companion_err_rel(tally_rel)
            if err_rel is not None and err_rel not in required_tallies:
                required_tallies.append(err_rel)

        tally_paths: dict[str, str] = {}
        for rel_tally in required_tallies:
            t_path = (chunk_dir / rel_tally).resolve()
            t_path.relative_to(chunk_dir)
            if t_path.is_symlink() or not t_path.is_file() or t_path.stat().st_size == 0:
                raise RemoteLinuxParallelError(f"[{chunk['chunk_id']}] Missing or empty tally: {rel_tally}")
            expected_tally_sha = receipt["tally_files_sha256"].get(rel_tally)
            if expected_tally_sha is None:
                raise RemoteLinuxParallelError(f"[{chunk['chunk_id']}] Receipt omits tally digest: {rel_tally}")
            if file_sha256(t_path) != expected_tally_sha:
                raise RemoteLinuxParallelError(f"[{chunk['chunk_id']}] Tally SHA-256 mismatch: {rel_tally}")
            tally_paths[rel_tally] = str(t_path)

        histories = int(chunk["maxcas"]) * int(chunk["maxbch"])
        verified_by_segment.setdefault(chunk["segment_id"], []).append(
            {
                "chunk_id": chunk["chunk_id"],
                "segment_id": chunk["segment_id"],
                "rseed": chunk["rseed"],
                "imp": chunk["imp"],
                "histories": histories,
                "chunk_dir": chunk_dir,
                "tally_paths": tally_paths,
                "receipt_sha256": receipt["integrity"]["manifest_sha256"],
            }
        )

    if not verified_by_segment:
        raise RemoteLinuxParallelError("No verified chunks available for ingestion")

    out_root.mkdir(parents=True, exist_ok=True)
    segment_summaries: dict[str, Any] = {}
    for seg_id, items in sorted(verified_by_segment.items()):
        imps = sorted({int(item["imp"]) for item in items})
        if len(imps) > 1:
            raise RemoteLinuxParallelError(
                f"Cannot merge mismatched uniform-CT [Importance] values for segment {seg_id!r} "
                f"under history-count Sumtally (got imp={imps}; v1 requires identical imp per beam)"
            )
        seg_imp = imps[0]
        total_histories = sum(int(item["histories"]) for item in items)
        sum_inp_path = out_root / f"sumtally_{seg_id}.inp"
        sfile_name = f"deposit-target-3D_sum_{seg_id}.out"
        lines = [
            "sumtally start",
            "  isumtally = 2",
            f"  sfile = {sfile_name}",
            "  sumfactor = 1.0",
            f"  nfile = {len(items)}",
        ]
        for item in items:
            dose_path = Path(item["tally_paths"]["deposit-target-3D.out"])
            rel_to_out = Path(os.path.relpath(dose_path, start=out_root)).as_posix()
            lines.append(f"  {rel_to_out}  {item['histories']}")
        lines.append("sumtally end")
        write_text(sum_inp_path, "\n".join(lines) + "\n")

        segment_summaries[seg_id] = {
            "imp": seg_imp,
            "chunk_count": len(items),
            "chunk_ids": [item["chunk_id"] for item in items],
            "total_histories": total_histories,
            "sumtally_inp": str(sum_inp_path),
            "sumtally_sfile": sfile_name,
        }

    summary: dict[str, Any] = {
        "schema_version": "dicomxphits_remote_linux_ingestion_summary_v1",
        "plan_manifest_sha256": plan_sha,
        "dose_calibration_mode": prov["dose_calibration_mode"],
        "absolute_dose_calibrated": prov["dose_calibration_mode"] == "GY",
        "source_mode": prov["source_mode"],
        GANTRY_GEOMETRY_CONTRACT_FIELD: prov[GANTRY_GEOMETRY_CONTRACT_FIELD],
        "allow_partial": allow_partial,
        "missing_chunk_ids": missing_chunks,
        "segments": segment_summaries,
        "verified_chunks": [
            {
                "chunk_id": item["chunk_id"],
                "segment_id": item["segment_id"],
                "rseed": item["rseed"],
                "imp": item["imp"],
                "histories": item["histories"],
                "receipt_sha256": item["receipt_sha256"],
            }
            for items in verified_by_segment.values()
            for item in items
        ],
    }
    write_text(
        out_root / "remote_linux_ingestion_summary.json",
        json.dumps(summary, indent=2, sort_keys=True) + "\n",
    )
    return summary


def prepare_main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export a portable Linux PHITS 3.37x parallel chunk bundle from a prepared 3D-CRT workspace."
    )
    parser.add_argument("--workspace-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--chunk-count", type=int, default=2)
    parser.add_argument("--segment-id", default=None)
    parser.add_argument("--maxcas", type=int, default=None)
    parser.add_argument("--maxbch", type=int, default=None)
    parser.add_argument("--omp-threads", type=int, default=8)
    parser.add_argument("--imp", type=int, default=1)
    parser.add_argument("--bundle-id", default=None)
    args = parser.parse_args(argv)
    manifest = prepare_remote_linux_bundle(
        workspace_root=args.workspace_root,
        output_dir=args.output_dir,
        chunk_count=args.chunk_count,
        segment_id=args.segment_id,
        maxcas=args.maxcas,
        maxbch=args.maxbch,
        omp_threads=args.omp_threads,
        imp=args.imp,
        bundle_id=args.bundle_id,
    )
    print(json.dumps({"bundle_id": manifest["bundle_id"], "chunks": len(manifest["chunks"])}))
    return 0


def ingest_main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify returned remote Linux PHITS chunks fail-closed and generate Sumtally inputs."
    )
    parser.add_argument("--plan-manifest", type=Path, required=True)
    parser.add_argument("--returned-root", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--workspace-root", type=Path, default=None)
    parser.add_argument("--allow-partial", action="store_true")
    args = parser.parse_args(argv)
    summary = ingest_remote_linux_chunks(
        plan_manifest_path=args.plan_manifest,
        returned_root=args.returned_root,
        output_dir=args.output_dir,
        workspace_root=args.workspace_root,
        allow_partial=args.allow_partial,
    )
    print(json.dumps({"verified_chunks": len(summary["verified_chunks"]), "segments": sorted(summary["segments"])}))
    return 0
