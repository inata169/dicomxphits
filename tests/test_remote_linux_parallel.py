"""Offline synthetic tests for opt-in remote Linux parallel PHITS 3.37x workflow."""

from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest

from dicomxphits.gantry_geometry import (
    CURRENT_GANTRY_GEOMETRY_CONTRACT,
    GANTRY_GEOMETRY_CONTRACT_FIELD,
    LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT,
    PREVIOUS_GANTRY_GEOMETRY_CONTRACT,
)
from dicomxphits.local_vsm_source import (
    LOCAL_VSM_SOURCE_METADATA_FIELD,
    VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH,
    VSM_RECORD_BYTES,
)
from dicomxphits.public_spectrum import PUBLIC_SPECTRUM_NAME, PUBLIC_SPECTRUM_TEXT
from dicomxphits.remote_linux_parallel import (
    CHUNK_PLAN_FILENAME,
    CHUNK_PLAN_SCHEMA_VERSION,
    CHUNK_RECEIPT_FILENAME,
    CHUNK_RECEIPT_SCHEMA_VERSION,
    RUNNER_SCRIPT_FILENAME,
    RemoteLinuxParallelError,
    compute_manifest_sha256,
    ingest_main,
    ingest_remote_linux_chunks,
    prepare_main,
    prepare_remote_linux_bundle,
    render_uniform_ct_importance_block,
    sanitize_and_render_chunk_phits_input,
    validate_chunk_plan_manifest,
    validate_local_disk_mount,
    verify_vsm_dump_file,
)
from dicomxphits.sumtally_inputs import manifest_sha256 as segment_manifest_sha256


_FAKE_CT_UNIVERSE = (
    "$ synthetic CT universe cells\n"
    " 5001 1 -0.001205 -5001 u=1\n"
    " 5334 2 -1.000000 -5334 u=2\n"
)

_PUBLIC_PHITS_TEMPLATE = (
    "$OMP = 8\n"
    "[ Parameters ]\n"
    " icntl = 0\n"
    " maxcas = 1000000\n"
    " maxbch = 10\n"
    " rseed = 12345\n"
    " infl:{libpath.inp}\n"
    " infl:{CTusrparam.dat}\n"
    "[ Source ]\n"
    " s-type = 5\n"
    f" infl:{{{PUBLIC_SPECTRUM_NAME}}}\n"
    "[ Cell ]\n"
    " infl:{CTuniverse.inp}\n"
    " infl:{CTvoxel.inp}\n"
    "[ Material ]\n"
    " infl:{CTmaterial.dat}\n"
    "[ Transform ]\n"
    " infl:{CTtrans.inp}\n"
    "[ Surface ]\n"
    " infl:{CTsurf.dat}\n"
    "[ T - Deposit ]\n"
    " file = phits_outputs/beam_0001_segment_0000/deposit-target-3D.out\n"
    "[ T - Deposit ]\n"
    " file = phits_outputs/beam_0001_segment_0000/deposit-pdd.out\n"
    "[ E N D ]\n"
)

_VSM_PHITS_TEMPLATE = (
    "$OMP = 12\n"
    "[ Parameters ]\n"
    " icntl = 0\n"
    " maxcas = 5000000\n"
    " maxbch = 32\n"
    " rseed = 98765\n"
    " infl:{libpath.inp}\n"
    " infl:{CTusrparam.dat}\n"
    "[ Source ]\n"
    " s-type = 17\n"
    " file = C:\\synthetic\\handoff\\vsm_source.dmp\n"
    "[ Cell ]\n"
    " infl:{CTuniverse.inp}\n"
    " infl:{CTvoxel.inp}\n"
    "[ Material ]\n"
    " infl:{CTmaterial.dat}\n"
    "[ Transform ]\n"
    " infl:{CTtrans.inp}\n"
    "[ Surface ]\n"
    " infl:{CTsurf.dat}\n"
    "[ T - Deposit ]\n"
    " file = phits_outputs/beam_0001_segment_0000/deposit-target-3D.out\n"
    "[ T - Deposit ]\n"
    " file = phits_outputs/beam_0001_segment_0000/deposit-pdd.out\n"
    "[ E N D ]\n"
)


def _write_lf(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _build_synthetic_workspace(
    root: Path,
    *,
    vsm: bool = False,
    uncalibrated: bool = False,
    segment_ids: tuple[str, ...] = ("seg_b0001_s0000",),
    extra_template_line: str = "",
    gantry_geometry_contract: str | None = "DEFAULT",
) -> dict[str, Any]:
    root.mkdir(parents=True, exist_ok=True)
    _write_lf(root / "CTusrparam.dat", " $ synthetic usrparam\n")
    _write_lf(root / "CTtrans.inp", " *tr500 0 0 0\n")
    _write_lf(root / "CTsurf.dat", " 5001 rpp -1 1 -1 1 -1 1\n")
    _write_lf(root / "CTmaterial.dat", " MAT[1] 7N -0.78 8O -0.22\n")
    _write_lf(root / "CTuniverse.inp", _FAKE_CT_UNIVERSE)
    _write_lf(root / "CTvoxel.inp", " 1 2 1 2\n")
    _write_lf(root / "libpath.inp", "file(1) = C:/phits\n")
    if not vsm:
        _write_lf(root / PUBLIC_SPECTRUM_NAME, PUBLIC_SPECTRUM_TEXT)

    segments_list = []
    for idx, seg_id in enumerate(segment_ids, start=1):
        tpl = _VSM_PHITS_TEMPLATE if vsm else _PUBLIC_PHITS_TEMPLATE
        if extra_template_line:
            tpl = extra_template_line + "\n" + tpl
        inp_rel = f"segments/{seg_id}/phits.inp"
        _write_lf(root / inp_rel, tpl)
        segments_list.append(
            {
                "segment_id": seg_id,
                "beam_number": idx,
                "delivery_type": "3dcrt",
                "segment_mu": 100.0,
                "mu_weight": 1.0,
                "phits_input_path": inp_rel,
            }
        )

    seg_manifest: dict[str, Any] = {
        "workflow_mode": "full_plan",
        "segments": segments_list,
    }
    gen_summary: dict[str, Any] = {
        "segment_runtime": {"maxcas": 1_000_000, "maxbch": 10, "omp_threads": 8},
    }
    if gantry_geometry_contract == "DEFAULT":
        resolved_contract: str | None = (
            LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT if vsm else CURRENT_GANTRY_GEOMETRY_CONTRACT
        )
    else:
        resolved_contract = gantry_geometry_contract
    if resolved_contract is not None:
        seg_manifest[GANTRY_GEOMETRY_CONTRACT_FIELD] = resolved_contract
        gen_summary[GANTRY_GEOMETRY_CONTRACT_FIELD] = resolved_contract

    dump_bytes = b"A" * (VSM_RECORD_BYTES * 200_000_000 // 1_000_000)  # 200 records = 16,000 bytes
    if vsm:
        dump_records = 200_000_000
        # Use a compact synthetic dump byte stream matching manifest metadata for tests
        dump_payload = b"0" * (VSM_RECORD_BYTES * 100)
        dump_sha = hashlib.sha256(dump_payload).hexdigest()
        vsm_snap = {
            "schema_version": "vsm_source_handoff_v1",
            "sampling": {"dump_seed": 2026121021, "histories": 100},
            "dump": {
                "filename": "vsm_source.dmp",
                "size_bytes": len(dump_payload),
                "sha256": dump_sha,
            },
            "integrity": {"manifest_sha256": "a" * 64},
        }
        _write_lf(
            root / VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH,
            json.dumps(vsm_snap, indent=2) + "\n",
        )
        local_meta = {"model_variant": "optimized", "dump_seed": 2026121021}
        seg_manifest[LOCAL_VSM_SOURCE_METADATA_FIELD] = local_meta
        gen_summary[LOCAL_VSM_SOURCE_METADATA_FIELD] = local_meta
        gen_summary["segment_runtime"] = {
            "maxcas": 5,
            "maxbch": 10,
            "omp_threads": 12,
        }
        del dump_bytes, dump_records
        vsm_info = {"dump_payload": dump_payload, "dump_sha": dump_sha}
    else:
        vsm_info = None
        if uncalibrated:
            cal = {
                "absolute_dose_calibrated": False,
                "source_model_kind": "built_in_public_6mv_uncalibrated",
                "normalization_scope": "relative_source_yield_only_not_gy_per_mu",
                "totfact_per_mu_applied": False,
            }
        else:
            cal = {
                "absolute_dose_calibrated": True,
                "source_model_kind": "built_in_public_6mv",
                "calibration_model": "built_in_public_6mv_v5",
                "totfact_per_mu_applied": True,
            }
        seg_manifest["dose_calibration"] = cal
        gen_summary["dose_calibration"] = cal

    _write_lf(
        root / "segments" / "segment_manifest.json",
        json.dumps(seg_manifest, indent=2) + "\n",
    )
    _write_lf(
        root / "analysis" / "phits_generation_summary.json",
        json.dumps(gen_summary, indent=2) + "\n",
    )
    return {
        "segment_manifest": seg_manifest,
        "segment_manifest_sha256": segment_manifest_sha256(seg_manifest),
        "vsm_info": vsm_info,
    }


def _create_fake_phits_executable(path: Path) -> None:
    code = (
        "import pathlib, sys\n"
        "_ = sys.stdin.read()\n"
        "cwd = pathlib.Path.cwd()\n"
        "inp = (cwd / 'phits.inp').read_text(encoding='utf-8')\n"
        "lost = 5 if 'FORCE_LOST' in inp else 0\n"
        "(cwd / 'deposit-target-3D.out').write_text('tally 3d\\n1.0\\n', encoding='utf-8')\n"
        "(cwd / 'deposit-target-3D_err.out').write_text('tally 3d err\\n0.01\\n', encoding='utf-8')\n"
        "(cwd / 'deposit-pdd.out').write_text('tally pdd\\n1.0\\n', encoding='utf-8')\n"
        "(cwd / 'batch.out').write_text('bat[ 1] ncas = 10.\\n', encoding='utf-8')\n"
        "phits_out = (\n"
        "    f' Number of lost particles     =     {lost} / nlost =    10000\\n'\n"
        "    ' Number of geometry recovering =     0\\n'\n"
        "    ' Number of unrecovered errors =     0\\n'\n"
        "    ' PHITS simulation with icntl =   0 is properly finished.\\n'\n"
        ")\n"
        "(cwd / 'phits.out').write_text(phits_out, encoding='utf-8')\n"
    )
    _write_lf(path, code)
    if os.name != "nt":
        path.chmod(path.stat().st_mode | 0o755)


def _create_tar_gz(archive_path: Path, files: dict[str, bytes]) -> str:
    archive_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive_path, "w:gz") as tf:
        for rel, data in files.items():
            info = tarfile.TarInfo(name=rel)
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
    return hashlib.sha256(archive_path.read_bytes()).hexdigest()


def test_prepare_portable_bundle_clean_public_6mv(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    bundle = tmp_path / "bundle"
    ws_info = _build_synthetic_workspace(ws)

    manifest = prepare_remote_linux_bundle(
        workspace_root=ws,
        output_dir=bundle,
        chunk_count=4,
        omp_threads=12,
        imp=16,
    )
    assert manifest["schema_version"] == CHUNK_PLAN_SCHEMA_VERSION
    assert manifest["source_provenance"]["source_mode"] == "public_6mv"
    assert manifest["source_provenance"]["dose_calibration_mode"] == "GY"
    assert manifest["source_provenance"]["segment_manifest_sha256"] == ws_info["segment_manifest_sha256"]
    assert manifest["variance_reduction"]["mode"] == "uniform_ct_importance"
    assert manifest["variance_reduction"]["imp"] == 16
    assert manifest["variance_reduction"]["ct_material_cells"] == [5001, 5334]

    chunks = manifest["chunks"]
    assert len(chunks) == 4
    assert len({c["chunk_id"] for c in chunks}) == 4
    assert len({c["rseed"] for c in chunks}) == 4
    assert len({c["output_dir"] for c in chunks}) == 4
    assert all(c["output_dir"] == f"run_0{i}" for i, c in enumerate(chunks, start=1))

    assert not (bundle / "assets" / "libpath.inp").exists()
    assert (bundle / RUNNER_SCRIPT_FILENAME).is_file()
    for c in chunks:
        raw_bytes = (bundle / c["input_relpath"]).read_bytes()
        assert b"\r\n" not in raw_bytes
        text = raw_bytes.decode("utf-8")
        assert "$OMP = 12" in text
        assert "[ Importance ]" in text
        assert " 5001 16.0" in text
        assert " 5334 16.0" in text
        assert "file = deposit-target-3D.out" in text
        assert "phits_outputs/" not in text

    validate_chunk_plan_manifest(manifest, bundle_root=bundle)


@pytest.mark.parametrize(
    "bad_line",
    [
        "$ host path C:\\secret\\file.dat",
        "$ unc \\\\server\\share\\file.dat",
        "$ personal /Users/researcher/work",
        "$ url https://example.invalid/archive.zip",
        "password = supersecret",
        "$ " + "-----BEGIN " + "RSA " + "PRIVATE KEY-----",
    ],
)
def test_bundle_export_rejects_forbidden_paths_urls_and_credentials(
    tmp_path: Path,
    bad_line: str,
) -> None:
    ws = tmp_path / "ws"
    bundle = tmp_path / "bundle"
    _build_synthetic_workspace(ws, extra_template_line=bad_line)

    with pytest.raises(RemoteLinuxParallelError):
        prepare_remote_linux_bundle(workspace_root=ws, output_dir=bundle, chunk_count=2)


def test_bundle_export_rejects_duplicate_rseed_and_colliding_output(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    _build_synthetic_workspace(ws)

    with pytest.raises(RemoteLinuxParallelError, match="Duplicate"):
        prepare_remote_linux_bundle(
            workspace_root=ws,
            output_dir=tmp_path / "b1",
            chunk_count=2,
            rseeds=[1001, 1001],
        )

    with pytest.raises(RemoteLinuxParallelError, match="Colliding"):
        prepare_remote_linux_bundle(
            workspace_root=ws,
            output_dir=tmp_path / "b2",
            chunks_spec=[
                {"chunk_id": "c1", "segment_id": "seg_b0001_s0000", "rseed": 11, "output_dir": "run_01"},
                {"chunk_id": "c2", "segment_id": "seg_b0001_s0000", "rseed": 12, "output_dir": "run_01"},
            ],
        )


def test_vsm_bundle_preserves_relative_and_no_recycling_without_dump_blob(tmp_path: Path) -> None:
    ws = tmp_path / "ws_vsm"
    bundle = tmp_path / "bundle_vsm"
    _build_synthetic_workspace(ws, vsm=True)

    with pytest.raises(RemoteLinuxParallelError, match="colliding"):
        prepare_remote_linux_bundle(
            workspace_root=ws,
            output_dir=tmp_path / "b_collide",
            chunk_count=2,
            rseeds=[2026121021, 2026121022],
        )

    with pytest.raises(RemoteLinuxParallelError, match="exceed non-recycling"):
        prepare_remote_linux_bundle(
            workspace_root=ws,
            output_dir=tmp_path / "b_recycle",
            chunk_count=2,
            maxcas=20,
            maxbch=10,
        )

    manifest = prepare_remote_linux_bundle(
        workspace_root=ws,
        output_dir=bundle,
        chunk_count=2,
        maxcas=5,
        maxbch=10,
        imp=24,
    )
    assert manifest["source_provenance"]["source_mode"] == "local_vsm_handoff_v1"
    assert manifest["source_provenance"]["dose_calibration_mode"] == "RELATIVE"
    assert not any(p.suffix == ".dmp" for p in bundle.rglob("*"))
    inp_text = (bundle / "chunks" / "chunk_01" / "phits.inp").read_text(encoding="utf-8")
    assert "file = vsm_source.dmp" in inp_text
    assert "C:\\" not in inp_text


def test_uniform_ct_importance_and_mount_validation() -> None:
    block1, cells1 = render_uniform_ct_importance_block(_FAKE_CT_UNIVERSE, 1)
    assert block1 == ""
    assert cells1 == [5001, 5334]

    block24, _ = render_uniform_ct_importance_block(_FAKE_CT_UNIVERSE, 24)
    assert "[ Importance ]\n part = all\n  reg imp\n 5001 24.0\n 5334 24.0\n" == block24

    with pytest.raises(RemoteLinuxParallelError, match="already defines"):
        sanitize_and_render_chunk_phits_input(
            _PUBLIC_PHITS_TEMPLATE.replace("[ E N D ]", "[ Importance ]\n[ E N D ]"),
            ct_universe_text=_FAKE_CT_UNIVERSE,
            rseed=111,
            maxcas=100,
            maxbch=2,
            omp_threads=4,
            imp=24,
            allowed_assets=("CTusrparam.dat", PUBLIC_SPECTRUM_NAME, "CTuniverse.inp", "CTvoxel.inp", "CTmaterial.dat", "CTtrans.inp", "CTsurf.dat"),
        )

    mounts = (
        "/dev/sda1 / ext4 rw 0 0\n"
        "server:/export /mnt/nfs_share nfs4 rw 0 0\n"
        "drive /content/drive fuse.rclone rw 0 0\n"
        "tmpfs /tmp tmpfs rw 0 0\n"
    )
    assert validate_local_disk_mount(Path("/tmp/phits_work"), proc_mounts_text=mounts) == "tmpfs"
    with pytest.raises(RemoteLinuxParallelError, match="nfs4"):
        validate_local_disk_mount(Path("/mnt/nfs_share/work"), proc_mounts_text=mounts)
    with pytest.raises(RemoteLinuxParallelError, match="fuse.rclone"):
        validate_local_disk_mount(Path("/content/drive/MyDrive"), proc_mounts_text=mounts)


def test_standalone_runner_archive_verification_and_prehook_vsm_dump(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    bundle = tmp_path / "bundle"
    ws_info = _build_synthetic_workspace(ws, vsm=True)
    dump_payload: bytes = ws_info["vsm_info"]["dump_payload"]

    fake_phits_src = tmp_path / "fake_phits_src.py"
    _create_fake_phits_executable(fake_phits_src)
    archive_path = tmp_path / "phits337_ubuntu24.tar.gz"
    archive_sha = _create_tar_gz(
        archive_path,
        {"bin/phits_fake.py": fake_phits_src.read_bytes()},
    )

    manifest = prepare_remote_linux_bundle(
        workspace_root=ws,
        output_dir=bundle,
        chunk_count=2,
        maxcas=5,
        maxbch=10,
        imp=24,
        runtime_archive={
            "archive_filename": "phits337_ubuntu24.tar.gz",
            "expected_sha256": archive_sha,
            "target_os": "ubuntu_24_04",
            "phits_version_series": "3.37",
            "executable_relpath": "bin/phits_fake.py",
        },
    )

    # Pre-hook writes the valid dump onto local scratch disk
    hook_script = tmp_path / "gen_dump.py"
    _write_lf(
        hook_script,
        (
            "import os, pathlib\n"
            f"pathlib.Path(os.environ['DICOMXPHITS_DUMP_TARGET']).write_bytes({dump_payload!r})\n"
        ),
    )

    work_dir = tmp_path / "local_scratch"
    out_root = tmp_path / "returned"
    res = subprocess.run(
        [
            sys.executable,
            str(bundle / RUNNER_SCRIPT_FILENAME),
            "--bundle-dir",
            str(bundle),
            "--chunk-id",
            "chunk_01",
            "--work-dir",
            str(work_dir),
            "--output-root",
            str(out_root),
            "--runtime-archive",
            str(archive_path),
            "--dump-pre-hook",
            f'"{sys.executable}" "{hook_script}"',
            "--skip-ldd-check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr

    chunk_out = out_root / "run_01"
    assert (chunk_out / "phits.out").is_file()
    assert (chunk_out / "deposit-target-3D.out").is_file()
    assert (chunk_out / "deposit-target-3D_err.out").is_file()
    assert not (chunk_out / "vsm_source.dmp").exists()  # multi-GB dump stays out of returned outputs

    receipt = json.loads((chunk_out / CHUNK_RECEIPT_FILENAME).read_text(encoding="utf-8"))
    assert receipt["schema_version"] == CHUNK_RECEIPT_SCHEMA_VERSION
    assert receipt["plan_manifest_sha256"] == manifest["integrity"]["manifest_sha256"]
    assert receipt["runtime_archive_sha256"] == archive_sha
    assert receipt["imp"] == 24

    # Tampered pre-hook dump must abort before launching PHITS
    bad_hook = tmp_path / "bad_dump.py"
    _write_lf(
        bad_hook,
        (
            "import os, pathlib\n"
            f"pathlib.Path(os.environ['DICOMXPHITS_DUMP_TARGET']).write_bytes({(b'X' * len(dump_payload))!r})\n"
        ),
    )
    bad_res = subprocess.run(
        [
            sys.executable,
            str(bundle / RUNNER_SCRIPT_FILENAME),
            "--bundle-dir",
            str(bundle),
            "--chunk-id",
            "chunk_02",
            "--work-dir",
            str(tmp_path / "scratch_bad"),
            "--output-root",
            str(out_root),
            "--runtime-archive",
            str(archive_path),
            "--dump-pre-hook",
            f'"{sys.executable}" "{bad_hook}"',
            "--skip-ldd-check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_res.returncode != 0
    assert "SHA-256 mismatch" in bad_res.stderr
    assert not (tmp_path / "scratch_bad" / "chunk_02" / "phits.out").exists()
    assert not (out_root / "run_02").exists()


def test_verify_vsm_dump_file_direct_helper(tmp_path: Path) -> None:
    payload = b"Z" * (VSM_RECORD_BYTES * 5)
    sha = hashlib.sha256(payload).hexdigest()
    dmp = tmp_path / "vsm_source.dmp"
    dmp.write_bytes(payload)

    ok = verify_vsm_dump_file(
        dmp,
        expected_size_bytes=len(payload),
        expected_record_count=5,
        expected_sha256=sha,
    )
    assert ok["record_count"] == 5

    with pytest.raises(RemoteLinuxParallelError, match="record count"):
        verify_vsm_dump_file(
            dmp,
            expected_size_bytes=len(payload),
            expected_record_count=4,
            expected_sha256=sha,
        )


def test_ingest_clean_chunks_and_reject_mismatched_imp_and_bad_diagnostics(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    bundle = tmp_path / "bundle"
    _build_synthetic_workspace(ws)
    fake_phits = tmp_path / "fake_phits.py"
    _create_fake_phits_executable(fake_phits)

    manifest = prepare_remote_linux_bundle(
        workspace_root=ws,
        output_dir=bundle,
        chunk_count=2,
        imp=16,
    )
    returned = tmp_path / "returned"
    for cid in ("chunk_01", "chunk_02"):
        res = subprocess.run(
            [
                sys.executable,
                str(bundle / RUNNER_SCRIPT_FILENAME),
                "--bundle-dir",
                str(bundle),
                "--chunk-id",
                cid,
                "--work-dir",
                str(tmp_path / "work"),
                "--output-root",
                str(returned),
                "--phits-root",
                str(tmp_path),
                "--phits-executable",
                str(fake_phits),
                "--skip-ldd-check",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    ingest_out = tmp_path / "ingested"
    summary = ingest_remote_linux_chunks(
        plan_manifest_path=bundle / CHUNK_PLAN_FILENAME,
        returned_root=returned,
        output_dir=ingest_out,
        workspace_root=ws,
    )
    assert summary["dose_calibration_mode"] == "GY"
    assert summary["absolute_dose_calibrated"] is True
    assert summary["segments"]["seg_b0001_s0000"]["imp"] == 16
    assert summary["segments"]["seg_b0001_s0000"]["chunk_count"] == 2
    sum_inp = (ingest_out / "sumtally_seg_b0001_s0000.inp").read_text(encoding="utf-8")
    assert "isumtally = 2" in sum_inp
    assert "nfile = 2" in sum_inp

    # Tampered tally SHA-256 fails closed
    (returned / "run_01" / "deposit-target-3D_err.out").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(RemoteLinuxParallelError, match="SHA-256 mismatch"):
        ingest_remote_linux_chunks(
            plan_manifest_path=bundle / CHUNK_PLAN_FILENAME,
            returned_root=returned,
            output_dir=tmp_path / "ingested_bad_sha",
        )

    # Nonzero lost_particles in phits.out fails closed on worker AND ingestion
    (returned / "run_01" / "phits.out").write_text(
        " Number of lost particles = 3 / nlost = 10000\n"
        " Number of geometry recovering = 0\n"
        " Number of unrecovered errors = 0\n",
        encoding="utf-8",
    )
    with pytest.raises(RemoteLinuxParallelError, match="SHA-256 mismatch"):
        ingest_remote_linux_chunks(
            plan_manifest_path=bundle / CHUNK_PLAN_FILENAME,
            returned_root=returned,
            output_dir=tmp_path / "ingested_bad_phits",
        )

    # Mismatched imp within the same beam fails closed under v1 Sumtally policy
    bundle_mix = tmp_path / "bundle_mix"
    prepare_remote_linux_bundle(
        workspace_root=ws,
        output_dir=bundle_mix,
        chunks_spec=[
            {"chunk_id": "c1", "segment_id": "seg_b0001_s0000", "rseed": 21, "imp": 1, "output_dir": "run_01"},
            {"chunk_id": "c2", "segment_id": "seg_b0001_s0000", "rseed": 22, "imp": 24, "output_dir": "run_02"},
        ],
    )
    ret_mix = tmp_path / "ret_mix"
    for cid in ("c1", "c2"):
        res = subprocess.run(
            [
                sys.executable,
                str(bundle_mix / RUNNER_SCRIPT_FILENAME),
                "--bundle-dir",
                str(bundle_mix),
                "--chunk-id",
                cid,
                "--work-dir",
                str(tmp_path / "work_mix"),
                "--output-root",
                str(ret_mix),
                "--phits-root",
                str(tmp_path),
                "--phits-executable",
                str(fake_phits),
                "--skip-ldd-check",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    with pytest.raises(RemoteLinuxParallelError, match="mismatched uniform-CT"):
        ingest_remote_linux_chunks(
            plan_manifest_path=bundle_mix / CHUNK_PLAN_FILENAME,
            returned_root=ret_mix,
            output_dir=tmp_path / "ingested_mix",
        )


def test_multi_beam_distinct_imp_and_cli_entrypoints(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ws = tmp_path / "ws_multi"
    bundle = tmp_path / "bundle_multi"
    _build_synthetic_workspace(ws, segment_ids=("seg_a", "seg_b"))
    fake_phits = tmp_path / "fake_phits.py"
    _create_fake_phits_executable(fake_phits)

    # Multi-beam bundle with distinct imp per beam (imp=24 for seg_a, imp=8 for seg_b)
    manifest = prepare_remote_linux_bundle(
        workspace_root=ws,
        output_dir=bundle,
        chunks_spec=[
            {"chunk_id": "a1", "segment_id": "seg_a", "rseed": 101, "imp": 24, "output_dir": "run_a1"},
            {"chunk_id": "a2", "segment_id": "seg_a", "rseed": 102, "imp": 24, "output_dir": "run_a2"},
            {"chunk_id": "b1", "segment_id": "seg_b", "rseed": 201, "imp": 8, "output_dir": "run_b1"},
        ],
    )
    ret = tmp_path / "ret_multi"
    for c in manifest["chunks"]:
        res = subprocess.run(
            [
                sys.executable,
                str(bundle / RUNNER_SCRIPT_FILENAME),
                "--bundle-dir",
                str(bundle),
                "--chunk-id",
                c["chunk_id"],
                "--work-dir",
                str(tmp_path / "work_multi"),
                "--output-root",
                str(ret),
                "--phits-root",
                str(tmp_path),
                "--phits-executable",
                str(fake_phits),
                "--skip-ldd-check",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr

    out_ing = tmp_path / "ing_multi"
    assert ingest_main(
        [
            "--plan-manifest",
            str(bundle / CHUNK_PLAN_FILENAME),
            "--returned-root",
            str(ret),
            "--output-dir",
            str(out_ing),
            "--workspace-root",
            str(ws),
        ]
    ) == 0
    captured = json.loads(capsys.readouterr().out)
    assert captured == {"verified_chunks": 3, "segments": ["seg_a", "seg_b"]}

    # Also exercise prepare_main CLI directly
    ws_single = tmp_path / "ws_cli"
    _build_synthetic_workspace(ws_single, uncalibrated=True)
    bundle_cli = tmp_path / "bundle_cli"
    assert prepare_main(
        [
            "--workspace-root",
            str(ws_single),
            "--output-dir",
            str(bundle_cli),
            "--chunk-count",
            "2",
            "--imp",
            "8",
        ]
    ) == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["chunks"] == 2
    cli_manifest = json.loads((bundle_cli / CHUNK_PLAN_FILENAME).read_text(encoding="utf-8"))
    assert cli_manifest["source_provenance"]["dose_calibration_mode"] == "RELATIVE"

    # Plan claiming GY for an uncalibrated workspace must fail closed on ingestion
    plan_file = bundle_cli / CHUNK_PLAN_FILENAME
    cli_manifest["source_provenance"]["dose_calibration_mode"] = "GY"
    cli_manifest["integrity"]["manifest_sha256"] = compute_manifest_sha256(cli_manifest)
    _write_lf(plan_file, json.dumps(cli_manifest, indent=2) + "\n")
    with pytest.raises(RemoteLinuxParallelError, match="uncalibrated"):
        ingest_remote_linux_chunks(
            plan_manifest_path=plan_file,
            returned_root=tmp_path / "empty_ret",
            output_dir=tmp_path / "ing_bad_cal",
            workspace_root=ws_single,
        )


def test_runner_rejects_stale_working_dir_and_stale_output_dir(tmp_path: Path) -> None:
    ws = tmp_path / "ws_stale"
    _build_synthetic_workspace(ws)
    bundle1 = tmp_path / "bundle1"
    bundle2 = tmp_path / "bundle2"
    prepare_remote_linux_bundle(workspace_root=ws, output_dir=bundle1, chunk_count=1, maxcas=10, maxbch=1)
    prepare_remote_linux_bundle(workspace_root=ws, output_dir=bundle2, chunk_count=1, maxcas=20, maxbch=1)

    fake_phits = tmp_path / "fake_phits.py"
    _create_fake_phits_executable(fake_phits)
    noop_phits = tmp_path / "noop_phits.py"
    _write_lf(noop_phits, "import sys\n_ = sys.stdin.read()\n")
    if os.name != "nt":
        noop_phits.chmod(noop_phits.stat().st_mode | 0o755)

    work_dir = tmp_path / "shared_work"
    ret1 = tmp_path / "ret1"
    res1 = subprocess.run(
        [
            sys.executable,
            str(bundle1 / RUNNER_SCRIPT_FILENAME),
            "--bundle-dir",
            str(bundle1),
            "--chunk-id",
            "chunk_01",
            "--work-dir",
            str(work_dir),
            "--output-root",
            str(ret1),
            "--phits-root",
            str(tmp_path),
            "--phits-executable",
            str(fake_phits),
            "--skip-ldd-check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res1.returncode == 0, res1.stderr

    # Reusing the same --work-dir for bundle2's chunk_01 must fail closed before launching PHITS
    ret2 = tmp_path / "ret2"
    res2 = subprocess.run(
        [
            sys.executable,
            str(bundle2 / RUNNER_SCRIPT_FILENAME),
            "--bundle-dir",
            str(bundle2),
            "--chunk-id",
            "chunk_01",
            "--work-dir",
            str(work_dir),
            "--output-root",
            str(ret2),
            "--phits-root",
            str(tmp_path),
            "--phits-executable",
            str(noop_phits),
            "--skip-ldd-check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode != 0
    assert "must be empty or nonexistent" in res2.stderr
    assert not (ret2 / "run_01" / CHUNK_RECEIPT_FILENAME).exists()

    # Reusing the same --output-root (with a fresh --work-dir) must also fail closed
    res3 = subprocess.run(
        [
            sys.executable,
            str(bundle2 / RUNNER_SCRIPT_FILENAME),
            "--bundle-dir",
            str(bundle2),
            "--chunk-id",
            "chunk_01",
            "--work-dir",
            str(tmp_path / "fresh_work"),
            "--output-root",
            str(ret1),
            "--phits-root",
            str(tmp_path),
            "--phits-executable",
            str(noop_phits),
            "--skip-ldd-check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res3.returncode != 0
    assert "must be empty or nonexistent" in res3.stderr


def test_bundle_export_rejects_traversal_chunk_id_before_writing(tmp_path: Path) -> None:
    ws = tmp_path / "ws_trav"
    _build_synthetic_workspace(ws)
    bundle = tmp_path / "bundle_trav"
    escaped = tmp_path / "escaped_chunk"

    with pytest.raises(RemoteLinuxParallelError, match="chunk_id"):
        prepare_remote_linux_bundle(
            workspace_root=ws,
            output_dir=bundle,
            chunks_spec=[
                {"chunk_id": "../../escaped_chunk", "segment_id": "seg_b0001_s0000", "rseed": 42}
            ],
        )

    assert not escaped.exists()
    assert not bundle.exists()


def test_runtime_archive_requires_expected_sha256(tmp_path: Path) -> None:
    ws = tmp_path / "ws_arch"
    _build_synthetic_workspace(ws)
    fake_phits_src = tmp_path / "fake_phits_src.py"
    _create_fake_phits_executable(fake_phits_src)
    archive_path = tmp_path / "phits337_ubuntu24.tar.gz"
    archive_sha = _create_tar_gz(
        archive_path,
        {"bin/phits_fake.py": fake_phits_src.read_bytes()},
    )

    with pytest.raises(RemoteLinuxParallelError, match="expected_sha256"):
        prepare_remote_linux_bundle(
            workspace_root=ws,
            output_dir=tmp_path / "bundle_no_sha",
            chunk_count=1,
            runtime_archive={
                "archive_filename": "phits337_ubuntu24.tar.gz",
                "target_os": "ubuntu_24_04",
                "phits_version_series": "3.37",
                "executable_relpath": "bin/phits_fake.py",
            },
        )

    # Even if a manifest is tampered and re-hashed to drop expected_sha256, runner refuses extraction
    bundle = tmp_path / "bundle_tampered"
    prepare_remote_linux_bundle(
        workspace_root=ws,
        output_dir=bundle,
        chunk_count=1,
        runtime_archive={
            "archive_filename": "phits337_ubuntu24.tar.gz",
            "expected_sha256": archive_sha,
            "target_os": "ubuntu_24_04",
            "phits_version_series": "3.37",
            "executable_relpath": "bin/phits_fake.py",
        },
    )
    plan_file = bundle / CHUNK_PLAN_FILENAME
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    del plan["runtime_archive"]["expected_sha256"]
    plan["integrity"]["manifest_sha256"] = compute_manifest_sha256(plan)
    _write_lf(plan_file, json.dumps(plan, indent=2) + "\n")

    work_dir = tmp_path / "work_no_sha"
    res = subprocess.run(
        [
            sys.executable,
            str(bundle / RUNNER_SCRIPT_FILENAME),
            "--bundle-dir",
            str(bundle),
            "--chunk-id",
            "chunk_01",
            "--work-dir",
            str(work_dir),
            "--output-root",
            str(tmp_path / "ret_no_sha"),
            "--runtime-archive",
            str(archive_path),
            "--skip-ldd-check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode != 0
    assert "64-hex expected_sha256" in res.stderr
    assert not (work_dir / "chunk_01" / "_phits_runtime").exists()


def test_bundle_export_and_ingestion_reject_obsolete_or_missing_gantry_geometry_contract(
    tmp_path: Path,
) -> None:
    ws_missing = tmp_path / "ws_missing_contract"
    _build_synthetic_workspace(ws_missing, gantry_geometry_contract=None)
    bundle_missing = tmp_path / "bundle_missing_contract"
    with pytest.raises(RemoteLinuxParallelError, match="v5 collimator"):
        prepare_remote_linux_bundle(workspace_root=ws_missing, output_dir=bundle_missing, chunk_count=1)
    assert not bundle_missing.exists()

    ws_v4 = tmp_path / "ws_v4_contract"
    _build_synthetic_workspace(ws_v4, gantry_geometry_contract=PREVIOUS_GANTRY_GEOMETRY_CONTRACT)
    bundle_v4 = tmp_path / "bundle_v4_contract"
    with pytest.raises(RemoteLinuxParallelError, match="v5 collimator"):
        prepare_remote_linux_bundle(workspace_root=ws_v4, output_dir=bundle_v4, chunk_count=1)
    assert not bundle_v4.exists()

    ws_ok = tmp_path / "ws_ok"
    _build_synthetic_workspace(ws_ok)
    bundle_ok = tmp_path / "bundle_ok"
    prepare_remote_linux_bundle(workspace_root=ws_ok, output_dir=bundle_ok, chunk_count=1)
    plan_file = bundle_ok / CHUNK_PLAN_FILENAME
    for bad_contract in (PREVIOUS_GANTRY_GEOMETRY_CONTRACT, None):
        tampered = json.loads(plan_file.read_text(encoding="utf-8"))
        if bad_contract is None:
            tampered["source_provenance"].pop(GANTRY_GEOMETRY_CONTRACT_FIELD, None)
        else:
            tampered["source_provenance"][GANTRY_GEOMETRY_CONTRACT_FIELD] = bad_contract
        tampered["integrity"]["manifest_sha256"] = compute_manifest_sha256(tampered)
        _write_lf(plan_file, json.dumps(tampered, indent=2) + "\n")
        with pytest.raises(RemoteLinuxParallelError, match="gantry_geometry_contract"):
            validate_chunk_plan_manifest(tampered)
        with pytest.raises(RemoteLinuxParallelError, match="gantry_geometry_contract"):
            ingest_remote_linux_chunks(
                plan_manifest_path=plan_file,
                returned_root=tmp_path / "empty_ret",
                output_dir=tmp_path / "ing_bad_contract",
                workspace_root=ws_ok,
            )
