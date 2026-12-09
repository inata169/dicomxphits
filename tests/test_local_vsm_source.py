from __future__ import annotations

import hashlib
import json
import math
import os
import struct
import subprocess
import threading
from copy import deepcopy
from pathlib import Path

import pydicom
import pytest

from dicomxphits.gantry_geometry import (
    CURRENT_GANTRY_GEOMETRY_CONTRACT,
    GANTRY_GEOMETRY_CONTRACT_FIELD,
    LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT,
    LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT,
    GantryGeometryContractError,
    apply_iec_gantry_target_origin_transform,
    render_vsm_source_transform_tr4,
)
from dicomxphits.gui import format_workspace_source_model_status
from dicomxphits.local_vsm_source import (
    DEFAULT_VSM_MANIFEST_NAME,
    LOCAL_VSM_SOURCE_METADATA_FIELD,
    VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH,
    LocalVsmSourceError,
    canonical_vsm_manifest_sha256,
    derive_vsm_rseed,
    validate_local_vsm_handoff,
    workspace_dose_calibration_status,
)
from dicomxphits.prepare_3dcrt_workspace import (
    ExternalToolPaths,
    main as prepare_3dcrt_workspace_main,
    prepare_public_3dcrt_workspace,
)
from dicomxphits.prepare_ct_calibration import render_ct_runtime_input
from dicomxphits.prepare_rtdose import prepare_rtdose
from dicomxphits.prepare_sumtally import generate_sumtally, run_sumtally
from dicomxphits.public_dose_contract import StalePublicDoseFactorError
from dicomxphits.public_spectrum import PUBLIC_SPECTRUM_NAME
from dicomxphits.rectangular_geometry import build_intermediate_geometry
from dicomxphits.run_segments import phits_staging_contract, run_segments
from dicomxphits.safe_output import WorkspaceOutputGuard
from dicomxphits.segment_preflight import PreparationCancelled
from dicomxphits.segment_retry import capture_binding, plan_incomplete
from dicomxphits.segment_stop import StopControl
from dicomxphits.sumtally_inputs import generate_sum_inp
from dicomxphits.workspace_recovery import inspect_existing_workspace
from test_prepare_3dcrt_workspace import (
    install_manifest_export,
    machine_config,
    rectangular_segment,
    write_ct_assets,
)
from test_prepare_rtdose import (
    write_coordinate_rtdose,
    write_dicom,
    write_rtplan,
)


def _synthetic_dmp_bytes(n_records: int = 20) -> bytes:
    rec = struct.pack(
        "<i9di",
        72,
        22.0,
        0.0,
        0.0,
        27.21,
        0.0,
        0.0,
        1.0,
        2.0,
        1.0,
        72,
    )
    return rec * n_records


def _build_vsm_manifest(
    *,
    dump_bytes: bytes,
    n_records: int = 20,
    model_variant: str = "baseline",
    phits_totfact: float = 1.0,
    dump_filename: str = "vsm_source.dmp",
    dump_seed: int = 424242,
) -> dict:
    dump_sha = hashlib.sha256(dump_bytes).hexdigest()
    manifest = {
        "schema_version": "vsm_source_handoff_v1",
        "producer": {
            "repository": "dicomxphits-vsm-lab",
            "module": "vsm_source_handoff",
            "code_git_commit": "44e9fa9",
            "code_git_dirty": False,
            "target_phits_version": "3.37",
        },
        "beam": {
            "beam_mode": "6MV_FF",
            "model_variant": model_variant,
            "direction_mode": "focal_residual",
        },
        "inputs": {
            "vsm_model_filename": "vsm_model_synthetic.json",
            "vsm_model_sha256": "a" * 64,
            "weights_filename": "weights_synthetic.npz" if model_variant == "optimized" else None,
            "weights_sha256": ("b" * 64) if model_variant == "optimized" else None,
            "selected_lambda": 0.1 if model_variant == "optimized" else None,
        },
        "sampling": {
            "histories": n_records,
            "dump_seed": dump_seed,
            "weighting_mode": "unit_weight",
            "importance_sampling": False,
            "include_charged": True,
            "subtract_charged_rest_mass": True,
            "charged_rest_mass_mev": 0.511,
            "recycling_policy": "no_recycling",
            "species_kf_map": {"photon": 22, "electron": 11, "positron": -11},
            "species_counts": {"photon": n_records, "electron": 0, "positron": 0},
        },
        "physics_and_geometry": {
            "units": {"length": "cm", "energy": "MeV", "angle": "deg"},
            "coordinate_system": "phits_beam_right_handed_target_origin",
            "sad_cm": 100.0,
            "emission_plane_z_cm": 27.21,
            "radial_support_cm": [0.0, 25.0],
            "energy_domain_mev": [0.01, 6.0],
            "gantry_angle_deg": 0.0,
            "pre_rotated": False,
            "gantry_rotation_owner": "dicomxphits_source_trcl3",
            "recommended_transport_cutoffs_mev": {
                "emin(2)": 0.01,
                "emin(12)": 0.189,
                "emin(13)": 0.189,
                "emin(14)": 0.01,
            },
        },
        "normalization": {
            "particle_weight_value": 1.0,
            "source_weight_normalization_z": phits_totfact,
            "phits_totfact": phits_totfact,
            "normalization_scope": "relative_source_yield_only_not_gy_per_mu",
        },
        "dump": {
            "filename": dump_filename,
            "phits_s_type": 17,
            "phits_dump_code": 9,
            "columns": ["kf", "x", "y", "z", "u", "v", "w", "e", "wt"],
            "fortran_unformatted_endianness": "little",
            "record_bytes": 80,
            "payload_bytes": 72,
            "n_records": n_records,
            "size_bytes": len(dump_bytes),
            "sha256": dump_sha,
            "audit": {
                "min_wt": 1.0,
                "max_wt": 1.0,
                "mean_wt": 1.0,
                "min_energy_mev": 2.0,
                "max_energy_mev": 2.0,
                "max_radius_cm": 0.0,
                "error_count": 0,
            },
        },
        "validation_scope": {
            "input_generation_supported_max_field_cm": 40.0,
            "transport_verified_fields_cm": ["3x3", "5x5", "10x10", "20x20", "30x30"],
            "measured_dose_verified_fields_cm": ["3x3", "5x5", "10x10", "20x20", "30x30"],
            "unverified_boundaries": ["measured_dose_above_30x30_cm2"],
            "absolute_dose_calibrated": False,
            "clinical_use_authorized": False,
        },
        "integrity": {
            "algorithm": "sha256",
            "canonicalization": "json_utf8_sort_keys_compact_excluding_manifest_sha256",
        },
    }
    manifest["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(manifest)
    return manifest


def _write_vsm_handoff_dir(
    root: Path,
    *,
    n_records: int = 20,
    model_variant: str = "baseline",
    phits_totfact: float = 1.0,
    dump_filename: str = "vsm_source.dmp",
    manifest_name: str = DEFAULT_VSM_MANIFEST_NAME,
    dump_seed: int = 424242,
    manifest_mutator=None,
) -> tuple[Path, dict]:
    root.mkdir(parents=True, exist_ok=True)
    dump_bytes = _synthetic_dmp_bytes(n_records=n_records)
    (root / dump_filename).write_bytes(dump_bytes)
    manifest = _build_vsm_manifest(
        dump_bytes=dump_bytes,
        n_records=n_records,
        model_variant=model_variant,
        phits_totfact=phits_totfact,
        dump_filename=dump_filename,
        dump_seed=dump_seed,
    )
    if manifest_mutator is not None:
        manifest_mutator(manifest)
    (root / manifest_name).write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return root, manifest


def _write_ct_handoff_fixture(tmp_path: Path) -> tuple[Path, Path, Path, ExternalToolPaths]:
    assets = write_ct_assets(tmp_path, voxel_counts=(2, 2, 2))
    ct_ref = tmp_path / "CT000001.dcm"
    write_dicom(ct_ref, modality="CT")
    rtplan = tmp_path / "RTPLAN.dcm"
    write_rtplan(rtplan, beam_metersets={1: 100.0})
    tools_root = tmp_path / "fake_phits"
    exe = tools_root / "bin" / "phits_openmp_win.exe"
    conv = tools_root / "utility" / "RTphits" / "bin" / "phits2dicom_win.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    conv.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text("synthetic phits", encoding="utf-8")
    conv.write_text("synthetic phits2dicom", encoding="utf-8")
    return rtplan, assets, ct_ref, ExternalToolPaths(
        phits_root_folder=str(tools_root),
        phits_executable_path=str(exe),
        phits2dicom_executable_path=str(conv),
    )


def _install_two_segment_manifest(monkeypatch: pytest.MonkeyPatch, *, field_half_mm: float = 50.0) -> None:
    seg1 = rectangular_segment(
        segment_id="seg_b0001_s0000",
        beam_number=1,
        segment_index=0,
        gantry_angle_deg=0.0,
        collimator_angle_deg=0.0,
        resolved_jaw_positions_mm={
            "x1": -field_half_mm,
            "x2": field_half_mm,
            "y1": -field_half_mm,
            "y2": field_half_mm,
        },
        resolved_mlc_positions_mm={
            "bank_a": [-field_half_mm] * 80,
            "bank_b": [field_half_mm] * 80,
        },
        beam_meterset_mu=100.0,
        segment_mu=50.0,
        mu_weight=50.0,
        expected_output_path="segments/seg_b0001_s0000/deposit-target-3D.out",
    )
    seg2 = rectangular_segment(
        segment_id="seg_b0001_s0001",
        beam_number=1,
        segment_index=1,
        gantry_angle_deg=90.0,
        collimator_angle_deg=30.0,
        resolved_jaw_positions_mm={
            "x1": -field_half_mm,
            "x2": field_half_mm,
            "y1": -field_half_mm,
            "y2": field_half_mm,
        },
        resolved_mlc_positions_mm={
            "bank_a": [-field_half_mm] * 80,
            "bank_b": [field_half_mm] * 80,
        },
        beam_meterset_mu=100.0,
        segment_mu=50.0,
        mu_weight=50.0,
        expected_output_path="segments/seg_b0001_s0001/deposit-target-3D.out",
    )
    install_manifest_export(
        monkeypatch,
        {
            "schema_version": "segment_manifest_v2",
            "case_id": "synthetic_vsm",
            "workflow_mode": "full_plan",
            "plan_uid": "1.2.826.0.1.3680043.8.498.100",
            "plan_total_mu": 100.0,
            "included_total_mu": 100.0,
            "dose_normalization_mu": 100.0,
            "segments": [seg1, seg2],
        },
    )


def test_builtin_public_6mv_immutability_and_20cm_aperture_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_two_segment_manifest(monkeypatch, field_half_mm=50.0)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)

    ws_default = tmp_path / "ws_default"
    summary_default = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws_default,
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
    )
    assert summary_default["phits_generation"][GANTRY_GEOMETRY_CONTRACT_FIELD] == CURRENT_GANTRY_GEOMETRY_CONTRACT
    assert (ws_default / PUBLIC_SPECTRUM_NAME).is_file()
    inp_default = (ws_default / "segments/seg_b0001_s0000/phits.inp").read_text(encoding="utf-8")
    assert "s-type = 5" in inp_default
    assert "totfact = 8.7608E+11" in inp_default
    assert "emin(12) = 0.7" in inp_default

    # 20 x 20 cm2 effective aperture guard blocks > 20 cm for built-in 6 MV and < 40 cm VSM.
    def _cap_20cm(m: dict) -> None:
        m["validation_scope"]["input_generation_supported_max_field_cm"] = 20.0
        m["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(m)

    vsm_dir, _ = _write_vsm_handoff_dir(
        tmp_path / "vsm_handoff", n_records=20, manifest_mutator=_cap_20cm
    )
    _install_two_segment_manifest(monkeypatch, field_half_mm=150.0)  # 30 cm > 20 cm
    ws_wide = tmp_path / "ws_wide"
    with pytest.raises(ValueError, match="public aperture scope"):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=ws_wide,
            paths=paths,
            ct_datfiles_root=assets,
            ct_reference_dicom=ct_ref,
            confirmed_non_patient_phantom=True,
            maxcas=10,
            maxbch=2,
            omp_threads=2,
            vsm_source_dir=vsm_dir,
        )
    assert not (ws_wide / "segments/seg_b0001_s0000/phits.inp").exists()
    assert not (ws_wide / VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH).exists()


@pytest.mark.parametrize("gantry_deg", [0.0, 45.0, 90.0, 180.0, 270.0, 315.0])
@pytest.mark.parametrize("collimator_deg", [0.0, 30.0, 90.0])
def test_vsm_tr4_coordinate_alignment_and_collimator_separation(
    tmp_path: Path, gantry_deg: float, collimator_deg: float
) -> None:
    vsm_dir, _ = _write_vsm_handoff_dir(tmp_path / "vsm", n_records=20)
    handoff = validate_local_vsm_handoff(vsm_dir)

    pos_g, dir_g = apply_iec_gantry_target_origin_transform(
        (0.0, 0.0, handoff.emission_plane_z_cm),
        (0.0, 0.0, 1.0),
        gantry_deg=gantry_deg,
        sad_cm=handoff.sad_cm,
    )
    g_rad = math.radians(gantry_deg)
    expected_pos = (
        -72.79 * math.sin(g_rad),
        0.0,
        -72.79 * math.cos(g_rad),
    )
    expected_dir = (math.sin(g_rad), 0.0, math.cos(g_rad))
    assert pos_g == pytest.approx(expected_pos, abs=1.0e-9)
    assert dir_g == pytest.approx(expected_dir, abs=1.0e-9)

    segment = rectangular_segment(
        gantry_angle_deg=gantry_deg,
        collimator_angle_deg=collimator_deg,
        couch_angle_deg=0.0,
    )
    geom = build_intermediate_geometry(segment, machine_config())
    rendered = render_ct_runtime_input(
        geom,
        voxel_counts=(2, 2, 2),
        output_3d="segments/seg/deposit-target-3D.out",
        output_pdd="segments/seg/deposit-pdd.out",
        totfact_per_mu=None,
        maxcas_per_batch=10,
        batches=2,
        omp_threads=2,
        vsm_source=handoff,
        vsm_rseed=derive_vsm_rseed(
            segment_id="seg",
            manifest_sha256=handoff.manifest_sha256,
            dump_seed=handoff.dump_seed,
        ),
    )
    assert "s-type = 17" in rendered
    assert "trcl = 4" in rendered
    assert "tr4   " in rendered
    assert " 901 0 -901 fill=1 trcl=2 u=2" in rendered
    assert "trcl = 2" not in rendered.split("[ Surface ]")[0]
    assert "dom" not in rendered.split("[ Surface ]")[0]
    assert PUBLIC_SPECTRUM_NAME not in rendered

    with pytest.raises(GantryGeometryContractError, match="couch angle 0"):
        render_vsm_source_transform_tr4(gantry_deg=gantry_deg, couch_deg=5.0)


@pytest.mark.parametrize(
    "tamper_kind",
    [
        "nan_json",
        "duplicate_key",
        "wrong_section",
        "bad_self_hash",
        "pre_rotated",
        "nonzero_gantry",
        "path_traversal",
        "dump_1byte_corrupt",
        "nonzero_audit_error",
        "overlapping_emission_z",
    ],
)
def test_vsm_manifest_and_dump_tamper_fail_closed_no_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tamper_kind: str
) -> None:
    vsm_dir = tmp_path / "bad_vsm"
    _write_vsm_handoff_dir(vsm_dir, n_records=20)
    manifest_path = vsm_dir / DEFAULT_VSM_MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if tamper_kind == "nan_json":
        raw = manifest_path.read_text(encoding="utf-8").replace("0.511", "NaN")
        manifest_path.write_text(raw, encoding="utf-8")
    elif tamper_kind == "duplicate_key":
        raw = manifest_path.read_text(encoding="utf-8").replace(
            '"beam_mode": "6MV_FF"',
            '"beam_mode": "6MV_FF",\n    "beam_mode": "6MV_FF"',
        )
        manifest_path.write_text(raw, encoding="utf-8")
    elif tamper_kind == "wrong_section":
        manifest.pop("validation_scope")
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif tamper_kind == "bad_self_hash":
        manifest["integrity"]["manifest_sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif tamper_kind == "pre_rotated":
        manifest["physics_and_geometry"]["pre_rotated"] = True
        manifest["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(manifest)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif tamper_kind == "nonzero_gantry":
        manifest["physics_and_geometry"]["gantry_angle_deg"] = 90.0
        manifest["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(manifest)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif tamper_kind == "path_traversal":
        manifest["dump"]["filename"] = "../vsm_source.dmp"
        manifest["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(manifest)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif tamper_kind == "dump_1byte_corrupt":
        dmp = vsm_dir / "vsm_source.dmp"
        data = bytearray(dmp.read_bytes())
        data[10] ^= 0x01
        dmp.write_bytes(bytes(data))
    elif tamper_kind == "nonzero_audit_error":
        manifest["dump"]["audit"]["error_count"] = 1
        manifest["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(manifest)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    elif tamper_kind == "overlapping_emission_z":
        manifest["physics_and_geometry"]["emission_plane_z_cm"] = 60.0  # z_iso = -40 > -46.1
        manifest["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(manifest)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    _install_two_segment_manifest(monkeypatch)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)
    ws = tmp_path / "ws_rejected"
    with pytest.raises(LocalVsmSourceError):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=ws,
            paths=paths,
            ct_datfiles_root=assets,
            ct_reference_dicom=ct_ref,
            confirmed_non_patient_phantom=True,
            maxcas=10,
            maxbch=2,
            omp_threads=2,
            vsm_source_dir=vsm_dir,
        )
    assert not ws.exists()


def test_non_recycling_rseed_cutoffs_and_stale_totfact_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vsm_dir, _ = _write_vsm_handoff_dir(
        tmp_path / "vsm_opt",
        n_records=20,
        model_variant="optimized",
        phits_totfact=3.14159,
        dump_seed=777,
    )
    _install_two_segment_manifest(monkeypatch)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)

    # Requesting 21 > 20 histories fails closed before workspace creation.
    ws_over = tmp_path / "ws_over"
    with pytest.raises(LocalVsmSourceError, match="exceed non-recycling"):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=ws_over,
            paths=paths,
            ct_datfiles_root=assets,
            ct_reference_dicom=ct_ref,
            confirmed_non_patient_phantom=True,
            maxcas=7,
            maxbch=3,
            omp_threads=2,
            vsm_source_dir=vsm_dir,
        )
    assert not ws_over.exists()

    # Explicitly requesting built-in 8.7608E+11 calibration fails closed.
    ws_stale = tmp_path / "ws_stale"
    with pytest.raises(StalePublicDoseFactorError):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=ws_stale,
            paths=paths,
            ct_datfiles_root=assets,
            ct_reference_dicom=ct_ref,
            confirmed_non_patient_phantom=True,
            apply_approved_totfact=True,
            maxcas=10,
            maxbch=2,
            omp_threads=2,
            vsm_source_dir=vsm_dir,
        )
    assert not ws_stale.exists()

    # Valid exact 10 * 2 == 20 succeeds and renders expected parameters.
    ws_ok = tmp_path / "ws_ok"
    summary = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws_ok,
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )
    assert not (ws_ok / PUBLIC_SPECTRUM_NAME).exists()
    assert (ws_ok / VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH).is_file()
    assert not (ws_ok / "vsm_source.dmp").exists()
    gen = summary["phits_generation"]
    assert gen[GANTRY_GEOMETRY_CONTRACT_FIELD] == LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT
    assert gen["dose_calibration"]["absolute_dose_calibrated"] is False
    assert gen["dose_calibration"]["totfact_per_mu_applied"] is False
    inp_text = (ws_ok / "segments/seg_b0001_s0000/phits.inp").read_text(encoding="utf-8")
    assert "emin(2) = 0.01" in inp_text
    assert "emin(12) = 0.189" in inp_text
    assert "emin(13) = 0.189" in inp_text
    assert "emin(14) = 0.01" in inp_text
    assert "totfact = 3.14159" in inp_text
    assert "8.7608E+11" not in inp_text
    rseed = gen["segment_runtime"]["rseed_by_segment"]["seg_b0001_s0000"]
    assert rseed > 0 and rseed != 777
    assert f"rseed = {rseed}" in inp_text

    # CLI opt-in (--vsm-source-dir and --vsm-manifest-name) works end-to-end.
    ws_cli = tmp_path / "ws_cli"
    exit_code = prepare_3dcrt_workspace_main(
        [
            "--rtplan",
            str(rtplan),
            "--workspace-root",
            str(ws_cli),
            "--phits-root-folder",
            paths.phits_root_folder,
            "--phits-executable-path",
            paths.phits_executable_path,
            "--phits2dicom-executable-path",
            paths.phits2dicom_executable_path or "",
            "--ct-datfiles-root",
            str(assets),
            "--ct-reference-dicom",
            str(ct_ref),
            "--confirm-non-patient-phantom",
            "--maxcas",
            "10",
            "--maxbch",
            "2",
            "--omp-threads",
            "2",
            "--vsm-source-dir",
            str(vsm_dir),
            "--vsm-manifest-name",
            DEFAULT_VSM_MANIFEST_NAME,
        ]
    )
    assert exit_code == 0
    assert (ws_cli / VSM_MANIFEST_SNAPSHOT_RELATIVE_PATH).is_file()
    assert "s-type = 17" in (ws_cli / "segments/seg_b0001_s0000/phits.inp").read_text(encoding="utf-8")


def _default_tally_text() -> str:
    from dicomxphits.calculation_config import public_default_calculation_config

    mesh = public_default_calculation_config().renderer_mesh()["axes"]
    return (
        "[ T-Deposit ]\n"
        f" xmin = {mesh['x']['minimum_cm']}\n"
        f" xmax = {mesh['x']['maximum_cm']}\n"
        f" nx = {mesh['x']['bin_count']}\n"
        f" ymin = {mesh['y']['minimum_cm']}\n"
        f" ymax = {mesh['y']['maximum_cm']}\n"
        f" ny = {mesh['y']['bin_count']}\n"
        f" zmin = {mesh['z']['minimum_cm']}\n"
        f" zmax = {mesh['z']['maximum_cm']}\n"
        f" nz = {mesh['z']['bin_count']}\n"
    )


def _clean_runner_for_vsm(workspace_root: Path, *, fail_segments: set[str] | None = None):
    fail_segments = fail_segments or set()
    tally_text = _default_tally_text()

    def _run(command, **kwargs):
        staged_cwd = Path(kwargs["cwd"])
        rel = kwargs["input"].strip().removeprefix("file = ")
        seg_id = Path(rel).parent.name
        out_3d = staged_cwd / "segments" / seg_id / "deposit-target-3D.out"
        err_3d = staged_cwd / "segments" / seg_id / "deposit-target-3D_err.out"
        pdd = staged_cwd / "segments" / seg_id / "deposit-pdd.out"
        out_3d.parent.mkdir(parents=True, exist_ok=True)
        out_3d.write_text(tally_text, encoding="utf-8")
        err_3d.write_text(tally_text, encoding="utf-8")
        pdd.write_text(tally_text, encoding="utf-8")
        if seg_id in fail_segments:
            (staged_cwd / "phits.out").write_text(
                "Number of lost particles = 5\n", encoding="utf-8"
            )
            return subprocess.CompletedProcess(command, 0, "lost\n", "")
        (staged_cwd / "phits.out").write_text(
            "Version = 3.370\n"
            "Number of lost particles = 0 / nlost = 10\n"
            "Number of geometry recovering = 0\n"
            "Number of unrecovered errors = 0\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    return _run


def test_section_aware_staging_prelaunch_tamper_and_preflight_cancel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vsm_dir, _ = _write_vsm_handoff_dir(tmp_path / "vsm", n_records=20)
    _install_two_segment_manifest(monkeypatch)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)
    ws = tmp_path / "ws"
    prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws,
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )

    with WorkspaceOutputGuard(ws, read_only=True) as guard:
        inputs, outputs = phits_staging_contract(
            workspace_root=ws,
            phits_input=ws / "segments/seg_b0001_s0000/phits.inp",
            guard=guard,
        )
    assert all(p.name != "vsm_source.dmp" for p in inputs)
    assert all(p.name != "vsm_source.dmp" for p in outputs)

    manifest = json.loads((ws / "segments/segment_manifest.json").read_text(encoding="utf-8"))
    binding = capture_binding(ws, manifest, paths)
    assert not binding["retry_unavailable"]
    assert binding["external_source_binding"]["dump_sha256"] == manifest[LOCAL_VSM_SOURCE_METADATA_FIELD]["dump_sha256"]

    # Unvalidated s-type = 17 / 18 remains rejected into retry_unavailable.
    bad_inp = ws / "segments/seg_b0001_s0001/phits.inp"
    original_bad_text = bad_inp.read_text(encoding="utf-8")
    bad_inp.write_text(original_bad_text.replace("s-type = 17", "s-type = 18"), encoding="utf-8")
    assert capture_binding(ws, manifest, paths)["retry_unavailable"]
    bad_inp.write_text(original_bad_text, encoding="utf-8")

    # Cancellation during .dmp hashing works through segment_preflight.checkpoint.
    from dicomxphits import segment_preflight

    class _CancellingSession:
        receipt = {"child_committed": False}

        def publish(self, *args, **kwargs):
            return None

        def commit(self):
            self.receipt["child_committed"] = True

        def handle_cancel(self, request):
            return False

        def checkpoint(self, *args, **kwargs):
            raise PreparationCancelled("cancelled during VSM dump hashing")

    token = segment_preflight._current.set(_CancellingSession())
    try:
        with pytest.raises(PreparationCancelled):
            run_segments(workspace_root=ws, paths=paths, runner=_clean_runner_for_vsm(ws))
    finally:
        segment_preflight._current.reset(token)

    # Post-prepare .dmp tamper fails closed BEFORE launching PHITS.
    dmp = vsm_dir / "vsm_source.dmp"
    orig_dmp = dmp.read_bytes()
    tampered = bytearray(orig_dmp)
    tampered[0] ^= 0xFF
    dmp.write_bytes(bytes(tampered))
    launched = []
    with pytest.raises(LocalVsmSourceError, match="SHA-256"):
        run_segments(
            workspace_root=ws,
            paths=paths,
            runner=lambda *a, **kw: launched.append(1),
        )
    assert not launched
    gate_summary = json.loads(
        (ws / "analysis/segment_execution_summary.json").read_text(encoding="utf-8")
    )
    assert gate_summary["stage_status"] == "gate_failed"
    dmp.write_bytes(orig_dmp)


def test_stop_retry_failed_staging_relocation_sumtally_rtdose_and_gui_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vsm_dir, _ = _write_vsm_handoff_dir(
        tmp_path / "vsm", n_records=20, model_variant="baseline", phits_totfact=1.0
    )
    _install_two_segment_manifest(monkeypatch)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)
    ws = tmp_path / "ws"
    prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws,
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )

    # 1. Failed-staging retention records external digests without copying .dmp.
    ws_fail = tmp_path / "ws_fail"
    prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws_fail,
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )
    failed_summary = run_segments(
        workspace_root=ws_fail,
        paths=paths,
        runner=_clean_runner_for_vsm(ws_fail, fail_segments={"seg_b0001_s0000"}),
    )
    assert failed_summary["stage_status"] == "failed"
    retained = failed_summary["segments"][0]["retained_staging"]
    assert retained["external_source_binding"]["dump_sha256"] == hashlib.sha256((vsm_dir / "vsm_source.dmp").read_bytes()).hexdigest()
    assert not list((ws_fail / "analysis").rglob("*.dmp"))

    # 2. Cooperative STOP after seg 1 -> selective retry of seg 2 only.
    control = StopControl()
    acknowledged = threading.Event()
    base_runner = _clean_runner_for_vsm(ws)
    calls: list[str] = []

    def stop_on_seg1(command, **kwargs):
        rel = kwargs["input"].strip().removeprefix("file = ")
        seg_id = Path(rel).parent.name
        calls.append(seg_id)
        if seg_id == "seg_b0001_s0000":
            control.feed(
                json.dumps(
                    {
                        "operation": "stop-after-current",
                        "workspace_root": str(ws.resolve()),
                        "run_id": "vsm-stop-run",
                        "request_id": "req-1",
                    }
                ).encode("utf-8")
                + b"\n"
            )
            assert acknowledged.wait(10)
        return base_runner(command, **kwargs)

    def watch_ack(path: Path, summary: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(summary), encoding="utf-8")
        if summary.get("stop_requested"):
            acknowledged.set()

    stopped = run_segments(
        workspace_root=ws,
        paths=paths,
        stop_control=control,
        run_id_factory=lambda: "vsm-stop-run",
        runner=stop_on_seg1,
        summary_writer=watch_ack,
    )
    assert stopped["stage_status"] == "stopped"
    assert calls == ["seg_b0001_s0000"]

    # Post-STOP .dmp tamper rejects retry planning.
    dmp = vsm_dir / "vsm_source.dmp"
    orig_dmp = dmp.read_bytes()
    dmp.write_bytes(b"corrupted" + orig_dmp[9:])
    with pytest.raises(LocalVsmSourceError):
        plan_incomplete(ws, paths)
    dmp.write_bytes(orig_dmp)

    assert plan_incomplete(ws, paths)["scheduled"] == ["seg_b0001_s0001"]
    retry_calls: list[str] = []

    def retry_runner(command, **kwargs):
        rel = kwargs["input"].strip().removeprefix("file = ")
        retry_calls.append(Path(rel).parent.name)
        return base_runner(command, **kwargs)

    resumed = run_segments(
        workspace_root=ws, paths=paths, run_incomplete=True, runner=retry_runner
    )
    assert resumed["stage_status"] == "success"
    assert retry_calls == ["seg_b0001_s0001"]

    # 3. Relocate workspace + delete external .dmp -> Sumtally recovery works via dummy s-type = 1.
    relocated = tmp_path / "relocated_ws"
    ws.rename(relocated)
    (vsm_dir / "vsm_source.dmp").unlink()
    (vsm_dir / DEFAULT_VSM_MANIFEST_NAME).unlink()

    inspection = inspect_existing_workspace(relocated)
    assert inspection.state == "ready"
    assert inspection.next_stage == "generate_sumtally"
    assert inspection.stage_sequence == ("generate_sumtally", "run_sumtally")
    assert "Local 6 MV FF VSM (baseline, vsm_source_handoff_v1)" in format_workspace_source_model_status(relocated)

    sum_gen = generate_sumtally(workspace_root=relocated, paths=paths)
    assert sum_gen["rt_dose_conversion_hint"]["input_dose_unit"] == "RELATIVE"
    assert sum_gen["rt_dose_conversion_hint"]["absolute_dose_calibrated"] is False
    sum_inp_text = (relocated / "sumtally/phits_sum.inp").read_text(encoding="utf-8")
    assert "s-type = 1" in sum_inp_text
    assert "s-type = 17" not in sum_inp_text
    assert "vsm_source.dmp" not in sum_inp_text

    def sumtally_runner(command, **kwargs):
        cwd = Path(kwargs["cwd"])
        out = cwd / sum_gen["outputs"]["sumtally_output"].split("/")[-1]
        err = out.with_name(out.stem + "_err" + out.suffix)
        tally_text = _default_tally_text()
        out.write_text(tally_text, encoding="utf-8")
        err.write_text(tally_text, encoding="utf-8")
        (cwd / "phits.out").write_text(
            "Version = 3.370\n"
            "Number of lost particles = 0 / nlost = 10\n"
            "Number of geometry recovering = 0\n"
            "Number of unrecovered errors = 0\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    sum_run = run_sumtally(workspace_root=relocated, paths=paths, runner=sumtally_runner)
    assert sum_run["stage_status"] == "success"

    # After Sumtally on uncalibrated VSM: inspection blocks RTDOSE, and prepare_rtdose fails closed before phits2dicom.
    after_sum = inspect_existing_workspace(relocated)
    assert after_sum.can_create_rtdose is False
    assert after_sum.next_stage is None
    assert workspace_dose_calibration_status(relocated)["absolute_dose_calibrated"] is False

    template = tmp_path / "template.dcm"
    write_coordinate_rtdose(template)
    with pytest.raises(ValueError, match="Absolute-dose \\(GY\\) RTDOSE conversion blocked"):
        prepare_rtdose(
            workspace_root=relocated,
            paths=paths,
            paths_config={},
            template_dicom=template,
            rtplan_path=rtplan,
            ct_reference_dicom=ct_ref,
        )
    assert not (relocated / "rtdose").exists()
