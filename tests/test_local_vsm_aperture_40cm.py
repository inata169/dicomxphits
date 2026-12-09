from __future__ import annotations

import hashlib
import json
import struct
import subprocess
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from dicomxphits.calculation_config import (
    public_default_calculation_config,
)
from dicomxphits.gantry_geometry import (
    GANTRY_GEOMETRY_CONTRACT_FIELD,
    LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT,
    LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT,
)
from dicomxphits.local_vsm_source import (
    DEFAULT_VSM_MANIFEST_NAME,
    LocalVsmSourceError,
    canonical_vsm_manifest_sha256,
    validate_local_vsm_handoff,
    workspace_dose_calibration_status,
)
from dicomxphits.machine_config import public_default_machine_config
from dicomxphits.prepare_3dcrt_workspace import (
    ExternalToolPaths,
    prepare_public_3dcrt_workspace,
)
from dicomxphits.prepare_ct_calibration import (
    CtCalibrationError,
    build_fixed_field_geometry,
)
from dicomxphits.prepare_rtdose import prepare_rtdose
from dicomxphits.prepare_sumtally import generate_sumtally, run_sumtally
from dicomxphits.public_aperture_guard import (
    BUILT_IN_PUBLIC_20CM,
    LOCAL_VSM_40CM,
    PUBLIC_APERTURE_DECISION_FIELD,
    require_v1_effective_apertures,
    resolve_effective_aperture_policy,
)
from dicomxphits.public_dose_contract import StalePublicDoseFactorError
from dicomxphits.rectangular_geometry import (
    RectangularGeometryError,
    build_intermediate_geometry,
)
from dicomxphits.rectangular_phits_renderer import (
    RectangularPhitsRendererError,
    validate_accelerator_container_containment,
)
from dicomxphits.run_segments import run_segments
from dicomxphits.segment_retry import plan_incomplete
from dicomxphits.workspace_recovery import inspect_existing_workspace
from test_prepare_3dcrt_workspace import (
    machine_config as small_machine_config,
    rectangular_segment,
    write_ct_assets,
)
from test_prepare_rtdose import (
    write_coordinate_rtdose,
    write_dicom,
    write_rtplan,
)
from test_rtplan_rectangular_contract import exact_mlc_state_without_x_jaw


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


def _write_vsm_handoff_dir(
    root: Path,
    *,
    max_field_cm: float = 40.0,
    n_records: int = 20,
    model_variant: str = "baseline",
) -> tuple[Path, dict]:
    root.mkdir(parents=True, exist_ok=True)
    dump_bytes = _synthetic_dmp_bytes(n_records=n_records)
    dump_filename = "vsm_source.dmp"
    (root / dump_filename).write_bytes(dump_bytes)
    dummy_sha = hashlib.sha256(b"vsm-40cm-test").hexdigest()
    dump_sha = hashlib.sha256(dump_bytes).hexdigest()
    manifest = {
        "schema_version": "vsm_source_handoff_v1",
        "producer": {
            "repo": "dicomxphits-vsm-lab",
            "git_commit": "0" * 40,
            "generated_at_utc": "2026-12-09T00:00:00Z",
            "phits_version": "3.37",
            "target_phits_version": "3.37",
        },
        "beam": {
            "beam_mode": "6MV_FF",
            "model_variant": model_variant,
            "direction_mode": "focal_residual",
        },
        "inputs": {
            "vsm_model_filename": "vsm_model.json",
            "vsm_model_sha256": dummy_sha,
            "weights_filename": None,
            "weights_sha256": None,
            "selected_lambda": None,
        },
        "sampling": {
            "histories": n_records,
            "dump_seed": 424242,
            "weighting_mode": "unit_weight",
            "importance_sampling": False,
            "include_charged": True,
            "subtract_charged_rest_mass": True,
            "charged_rest_mass_mev": 0.511,
            "recycling_policy": "no_recycling",
        },
        "physics_and_geometry": {
            "units": {"length": "cm", "energy": "MeV", "angle": "deg"},
            "coordinate_system": "phits_beam_right_handed_target_origin",
            "sad_cm": 100.0,
            "emission_plane_z_cm": 27.21,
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
            "per_source_particle_mev_cm2_g": True,
            "phits_totfact": 1.0,
            "particle_weight_value": 1.0,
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
            "audit": {"records_checked": n_records, "error_count": 0},
        },
        "validation_scope": {
            "input_generation_supported_max_field_cm": max_field_cm,
            "transport_verified_fields_cm": ["3x3", "5x5", "10x10", "20x20", "30x30"],
            "measured_dose_verified_fields_cm": ["3x3", "5x5", "10x10", "20x20", "30x30"],
            "unverified_boundaries": [
                "measured_dose_above_30x30_cm2",
                "off_axis_r_gt_5cm_unoptimized",
                "non_agility_simplified_mlc",
                "clinical_use_unauthorized",
            ],
            "absolute_dose_calibrated": False,
            "clinical_use_authorized": False,
        },
        "integrity": {
            "algorithm": "sha256",
            "canonicalization": "json_utf8_sort_keys_compact_excluding_manifest_sha256",
        },
    }
    manifest["integrity"]["manifest_sha256"] = canonical_vsm_manifest_sha256(manifest)
    (root / DEFAULT_VSM_MANIFEST_NAME).write_text(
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


def _install_custom_aperture_manifest(
    monkeypatch: pytest.MonkeyPatch,
    *,
    x1: float,
    x2: float,
    y1: float,
    y2: float,
    cp_x_min: str | None = None,
    cp_x_max: str | None = None,
    cp_y_min: str | None = None,
    cp_y_max: str | None = None,
    seg1_gantry: float = 0.0,
    seg1_collimator: float = 0.0,
    seg2_gantry: float = 90.0,
    seg2_collimator: float = 15.0,
) -> None:
    seg1 = rectangular_segment(
        segment_id="seg_b0001_s0000",
        beam_number=1,
        segment_index=0,
        gantry_angle_deg=seg1_gantry,
        collimator_angle_deg=seg1_collimator,
        resolved_jaw_positions_mm={"x1": x1, "x2": x2, "y1": y1, "y2": y2},
        resolved_mlc_positions_mm={"bank_a": [x1] * 80, "bank_b": [x2] * 80},
        beam_meterset_mu=100.0,
        segment_mu=50.0,
        mu_weight=50.0,
        expected_output_path="segments/seg_b0001_s0000/deposit-target-3D.out",
    )
    seg2 = rectangular_segment(
        segment_id="seg_b0001_s0001",
        beam_number=1,
        segment_index=1,
        gantry_angle_deg=seg2_gantry,
        collimator_angle_deg=seg2_collimator,
        resolved_jaw_positions_mm={"x1": x1, "x2": x2, "y1": y1, "y2": y2},
        resolved_mlc_positions_mm={"bank_a": [x1] * 80, "bank_b": [x2] * 80},
        beam_meterset_mu=100.0,
        segment_mu=50.0,
        mu_weight=50.0,
        expected_output_path="segments/seg_b0001_s0001/deposit-target-3D.out",
    )
    manifest = {
        "schema_version": "segment_manifest_v2",
        "case_id": "synthetic_vsm_40cm",
        "workflow_mode": "full_plan",
        "plan_uid": "1.2.826.0.1.3680043.8.498.140",
        "plan_total_mu": 100.0,
        "included_total_mu": 100.0,
        "dose_normalization_mu": 100.0,
        "segments": [seg1, seg2],
    }
    import dicomxphits.prepare_3dcrt_workspace as ws_mod
    from dicomxphits.public_beam_model import PUBLIC_BEAM_MODEL_EVIDENCE_FIELD

    cp_state = exact_mlc_state_without_x_jaw(
        jaw_positions_decimal_mm={
            "ASYMY": [
                cp_y_min or format(Decimal(str(y1)), ".3f"),
                cp_y_max or format(Decimal(str(y2)), ".3f"),
            ]
        },
        mlc_positions_decimal_mm={
            "MLCX": {
                "bank_1": [cp_x_min or format(Decimal(str(x1)), ".3f")] * 4,
                "bank_2": [cp_x_max or format(Decimal(str(x2)), ".3f")] * 4,
            }
        },
        mlc_leaf_boundaries_decimal_mm={
            "MLCX": ["-200.000", "-100.000", "0.000", "100.000", "200.000"]
        },
    )
    beam_mock = {"BeamNumber": 1}
    monkeypatch.setattr(ws_mod, "load_rtplan", lambda path: {"BeamSequence": [beam_mock]})
    monkeypatch.setattr(ws_mod, "load_sampling_policy", lambda path: ({"policy": "synthetic"}, None))
    monkeypatch.setattr(
        ws_mod,
        "build_manifest",
        lambda *a, **kw: (deepcopy(manifest), [], []),
    )

    def _write_outputs_fake(case_root, built_manifest, beam_rows, cp_rows):
        out = Path(case_root) / "segments" / "segment_manifest.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(built_manifest), encoding="utf-8")

    monkeypatch.setattr(ws_mod, "write_outputs", _write_outputs_fake)
    monkeypatch.setattr(ws_mod, "dcm_get", lambda ds, name, default=None: [beam_mock] if name == "BeamSequence" else (str(manifest["case_id"]) if name == "RTPlanLabel" else default))
    monkeypatch.setattr(ws_mod, "beam_number", lambda beam: 1)
    monkeypatch.setattr(ws_mod, "carried_control_point_states", lambda beam: [cp_state])

    def _ok_beam_model(ds, *, included_beam_numbers):
        return {PUBLIC_BEAM_MODEL_EVIDENCE_FIELD: "synthetic_6mv_ok"}

    monkeypatch.setattr(ws_mod, "validate_public_beam_model", _ok_beam_model)

    def _fake_prepare_ct2phits_assets(**kwargs):
        root = Path(kwargs["output_root"])
        root.mkdir(parents=True, exist_ok=True)
        (root / "CTusrparam.dat").write_text(
            "set: c81[2]\nset: c82[2]\nset: c83[2]\n",
            encoding="utf-8",
        )
        for name in (
            "CTtrans.inp",
            "CTsurf.dat",
            "CTmaterial.dat",
            "CTuniverse.inp",
            "CTvoxel.inp",
        ):
            (root / name).write_text(f"$ synthetic {name}\n", encoding="utf-8")
        assets_obj = ws_mod.validate_ct_assets(
            root,
            confirmed_non_patient_phantom=True,
        )
        return ws_mod.PreparedCt2PhitsSet(
            assets=assets_obj,
            raw_sha256={"CTusrparam.dat": "synthetic"},
            ct_origin_dicom_cm=(0.0, 0.0, 0.0),
            rtplan_isocenter_dicom_cm=(0.0, 0.0, 0.0),
            ct_shift_iec_cm=(0.0, 0.0, 0.0),
            frame_of_reference_uid="synthetic-frame",
            ct_series_instance_uid="synthetic-series",
            ct_slice_count=1,
        )

    monkeypatch.setattr(ws_mod, "prepare_ct2phits_assets", _fake_prepare_ct2phits_assets)


def _mesh_tally_text(mesh: dict) -> str:
    axes = mesh["axes"]
    return (
        "[ T-Deposit ]\n"
        f" xmin = {axes['x']['minimum_cm']}\n"
        f" xmax = {axes['x']['maximum_cm']}\n"
        f" nx = {axes['x']['bin_count']}\n"
        f" ymin = {axes['y']['minimum_cm']}\n"
        f" ymax = {axes['y']['maximum_cm']}\n"
        f" ny = {axes['y']['bin_count']}\n"
        f" zmin = {axes['z']['minimum_cm']}\n"
        f" zmax = {axes['z']['maximum_cm']}\n"
        f" nz = {axes['z']['bin_count']}\n"
    )


@pytest.mark.parametrize(
    ("x1", "x2", "y1", "y2"),
    [
        (-200.0, 200.0, -200.0, 200.0),       # Exact centered 40 x 40 cm2
        (-200.0, 50.0, -100.0, 150.0),       # Asymmetric at -200.000 mm edge
        (-199.999, 200.0, -200.0, 199.999),  # Edge near 40 cm
    ],
)
def test_40cm_exact_and_asymmetric_acceptance_containment_and_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, x1: float, x2: float, y1: float, y2: float
) -> None:
    vsm_dir, _ = _write_vsm_handoff_dir(tmp_path / "vsm", max_field_cm=40.0)
    _install_custom_aperture_manifest(monkeypatch, x1=x1, x2=x2, y1=y1, y2=y2)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)

    ws = tmp_path / "ws_40"
    summary = prepare_public_3dcrt_workspace(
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
    gen = summary["phits_generation"]
    assert gen[GANTRY_GEOMETRY_CONTRACT_FIELD] == LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT
    assert gen["aperture_policy"]["policy_id"] == "local_vsm_40cm"
    assert gen["aperture_policy"]["support_box_mm"] == {
        "x_min": "-200.000",
        "x_max": "200.000",
        "y_min": "-200.000",
        "y_max": "200.000",
    }
    assert gen["accelerator_containment"]["status"] == "passed"
    assert gen["accelerator_containment"]["max_r_xy_cm"] < 80.0
    assert gen["accelerator_containment"]["max_r_xyz_cm"] < 150.0
    assert gen["accelerator_containment"]["leaf_depth_mm"] == 200.0
    assert "measured_dose_above_30x30_cm2" in gen["validation_scope"]["unverified_boundaries"]
    assert gen["dose_calibration"]["absolute_dose_calibrated"] is False

    manifest = json.loads((ws / "segments/segment_manifest.json").read_text(encoding="utf-8"))
    assert manifest[GANTRY_GEOMETRY_CONTRACT_FIELD] == LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT
    assert manifest[PUBLIC_APERTURE_DECISION_FIELD]["policy_id"] == "local_vsm_40cm"
    assert "measured_dose_above_30x30_cm2" in manifest[PUBLIC_APERTURE_DECISION_FIELD]["unverified_boundaries"]


def test_overrun_beyond_40cm_rejected_exact_decimal_no_clipping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cp0 = exact_mlc_state_without_x_jaw(
        control_point_index=0,
        jaw_positions_decimal_mm={"ASYMY": ["-50.000", "50.000"]},
        mlc_positions_decimal_mm={"MLCX": {"bank_1": ["-50.000"] * 4, "bank_2": ["50.000"] * 4}},
        mlc_leaf_boundaries_decimal_mm={"MLCX": ["-200.000", "-100.000", "0.000", "100.000", "200.000"]},
    )
    for bad_bounds in (
        {
            "ASYMY": ["-200.000", "200.000"],
            "MLCX": (["-200.001"] * 4, ["200.000"] * 4),
            "boundaries": ["-200.000", "-100.000", "0.000", "100.000", "200.000"],
        },
        {
            "ASYMY": ["-199.999", "200.001"],
            "MLCX": (["-200.000"] * 4, ["200.000"] * 4),
            "boundaries": ["-200.000", "-100.000", "0.000", "100.000", "200.001"],
        },
    ):
        cp1 = exact_mlc_state_without_x_jaw(
            control_point_index=1,
            jaw_positions_decimal_mm={"ASYMY": bad_bounds["ASYMY"]},
            mlc_positions_decimal_mm={
                "MLCX": {"bank_1": bad_bounds["MLCX"][0], "bank_2": bad_bounds["MLCX"][1]}
            },
            mlc_leaf_boundaries_decimal_mm={"MLCX": bad_bounds["boundaries"]},
        )
        with pytest.raises(ValueError, match="control_point=1"):
            require_v1_effective_apertures([(1, [cp0, cp1])], policy=LOCAL_VSM_40CM)

    # Also verify prepare_public_3dcrt_workspace fails closed without writing PHITS inputs on -200.001 mm.
    vsm_dir, _ = _write_vsm_handoff_dir(tmp_path / "vsm", max_field_cm=40.0)
    _install_custom_aperture_manifest(monkeypatch, x1=-200.001, x2=200.0, y1=-200.0, y2=200.0)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)
    ws_over = tmp_path / "ws_over_40"
    with pytest.raises(ValueError, match="200.001"):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=ws_over,
            paths=paths,
            ct_datfiles_root=assets,
            ct_reference_dicom=ct_ref,
            confirmed_non_patient_phantom=True,
            maxcas=10,
            maxbch=2,
            omp_threads=2,
            vsm_source_dir=vsm_dir,
        )
    assert not (ws_over / "segments/seg_b0001_s0000/phits.inp").exists()


def test_builtin_6mv_lock_and_self_claim_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Forged dict / self-claim cannot unlock LOCAL_VSM_40CM.
    custom_cfg = deepcopy(public_default_machine_config())
    custom_cfg["allow_40cm"] = True  # arbitrary self-claim ignored
    assert resolve_effective_aperture_policy(vsm_handoff=None, machine_config=custom_cfg) == BUILT_IN_PUBLIC_20CM
    with pytest.raises(ValueError, match="ValidatedLocalVsmHandoff"):
        resolve_effective_aperture_policy(vsm_handoff={"supports_40cm_aperture": True})

    # 2. VSM manifest capped at 20.0 cm stays locked at 20 x 20 cm2.
    vsm_20_dir, _ = _write_vsm_handoff_dir(tmp_path / "vsm20", max_field_cm=20.0)
    handoff_20 = validate_local_vsm_handoff(vsm_20_dir)
    assert resolve_effective_aperture_policy(vsm_handoff=handoff_20) == BUILT_IN_PUBLIC_20CM

    # 3. Built-in 6 MV (no VSM) rejects 20.001 cm (100.005 mm half width).
    _install_custom_aperture_manifest(monkeypatch, x1=-100.005, x2=100.005, y1=-100.0, y2=100.0)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)
    with pytest.raises(ValueError, match="100.005"):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=tmp_path / "ws_builtin_reject",
            paths=paths,
            ct_datfiles_root=assets,
            ct_reference_dicom=ct_ref,
            confirmed_non_patient_phantom=True,
            maxcas=10,
            maxbch=2,
            omp_threads=2,
        )

    # 4. Custom s-type=5 machine config also rejects > 20 cm under built-in policy.
    seg = rectangular_segment(
        resolved_jaw_positions_mm={"x1": -100.005, "x2": 100.005, "y1": -50.0, "y2": 50.0},
        resolved_mlc_positions_mm={"bank_a": [-100.005] * 4, "bank_b": [100.005] * 4},
    )
    with pytest.raises(RectangularGeometryError, match="100.005"):
        build_intermediate_geometry(seg, small_machine_config(), aperture_policy=BUILT_IN_PUBLIC_20CM)


def test_accelerator_container_negative_containment_and_ct_calibration_lock() -> None:
    seg = rectangular_segment(
        resolved_jaw_positions_mm={"x1": -200.0, "x2": 200.0, "y1": -200.0, "y2": 200.0},
        resolved_mlc_positions_mm={"bank_a": [-200.0] * 4, "bank_b": [200.0] * 4},
    )
    geom = build_intermediate_geometry(seg, small_machine_config(), aperture_policy=LOCAL_VSM_40CM)
    bad_geom = deepcopy(geom)
    bad_geom["mlc_geometry"]["leaf_depth_cm"] = 75.0  # exceeds 13 cz 80.0
    with pytest.raises(RectangularPhitsRendererError, match="container cylinder"):
        validate_accelerator_container_containment(bad_geom)

    # prepare_ct_calibration.py stays locked to 1..20 cm.
    with pytest.raises(CtCalibrationError, match="between 1 and 20 cm"):
        build_fixed_field_geometry(21)


def test_tally_coverage_advisory_and_40cm_downsteam_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vsm_dir, _ = _write_vsm_handoff_dir(tmp_path / "vsm40", max_field_cm=40.0)
    _install_custom_aperture_manifest(monkeypatch, x1=-200.0, x2=200.0, y1=-200.0, y2=200.0)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)

    # 1. Default 30.3 x 30.3 cm2 tally stays untouched and emits tally_coverage_advisory.
    ws_default_tally = tmp_path / "ws_advisory"
    summary_adv = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws_default_tally,
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )
    gen_adv = summary_adv["phits_generation"]
    advisory = gen_adv["tally_coverage_advisory"]
    assert advisory["status"] == "advisory_aperture_exceeds_3d_tally_transverse_bounds"
    assert advisory["default_tally_mutated"] is False
    inp_text = (ws_default_tally / "segments/seg_b0001_s0000/phits.inp").read_text(encoding="utf-8")
    assert "xmin = -15.15" in inp_text
    assert "xmax = 15.15" in inp_text

    # 2. Stale 8.7608E+11 calibration stays rejected for 40 cm VSM.
    with pytest.raises(StalePublicDoseFactorError):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=tmp_path / "ws_stale_40",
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

    # 3. Custom calculation_config covering rotated 40 x 40 cm2 clears advisory and completes run -> Sumtally (RELATIVE) -> blocks GY RTDOSE.
    calc_cfg = tmp_path / "calc_40cm.json"
    calc_cfg.write_text(
        json.dumps(
            {
                "schema_version": "dicomxphits_public_calculation_config_v1",
                "dose_tally_3d": {
                    "center_min_mm": [-260, -260, -260],
                    "center_max_mm": [260, 260, 260],
                    "voxel_size_mm": [10, 10, 10],
                },
            }
        ),
        encoding="utf-8",
    )
    ws_full = tmp_path / "ws_full_40"
    summary_full = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws_full,
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        calculation_config_path=calc_cfg,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )
    assert "tally_coverage_advisory" not in summary_full["phits_generation"]

    from dicomxphits.calculation_config import load_calculation_config

    wide_tally = _mesh_tally_text(load_calculation_config(calc_cfg).renderer_mesh())

    def seg_runner(command, **kwargs):
        cwd = Path(kwargs["cwd"])
        rel = kwargs["input"].strip().removeprefix("file = ")
        seg_id = Path(rel).parent.name
        for name in ("deposit-target-3D.out", "deposit-target-3D_err.out", "deposit-pdd.out"):
            out = cwd / "segments" / seg_id / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(wide_tally, encoding="utf-8")
        (cwd / "phits.out").write_text(
            "Version = 3.370\n"
            "Number of lost particles = 0 / nlost = 10\n"
            "Number of geometry recovering = 0\n"
            "Number of unrecovered errors = 0\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    assert run_segments(workspace_root=ws_full, paths=paths, runner=seg_runner)["stage_status"] == "success"
    assert plan_incomplete(ws_full, paths)["scheduled"] == []

    # Relocate + delete external dump -> Sumtally recovery succeeds in RELATIVE mode, RTDOSE GY remains blocked.
    relocated = tmp_path / "relocated_40"
    ws_full.rename(relocated)
    (vsm_dir / "vsm_source.dmp").unlink()
    inspection = inspect_existing_workspace(relocated)
    assert inspection.state == "ready"
    assert inspection.next_stage == "generate_sumtally"
    sum_gen = generate_sumtally(workspace_root=relocated, paths=paths)
    assert sum_gen["rt_dose_conversion_hint"]["input_dose_unit"] == "RELATIVE"

    def sum_runner(command, **kwargs):
        cwd = Path(kwargs["cwd"])
        out = cwd / sum_gen["outputs"]["sumtally_output"].split("/")[-1]
        err = out.with_name(out.stem + "_err" + out.suffix)
        out.write_text(wide_tally, encoding="utf-8")
        err.write_text(wide_tally, encoding="utf-8")
        (cwd / "phits.out").write_text(
            "Version = 3.370\nNumber of lost particles = 0 / nlost = 10\n",
            encoding="utf-8",
        )
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    assert run_sumtally(workspace_root=relocated, paths=paths, runner=sum_runner)["stage_status"] == "success"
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


def test_rotated_aperture_tally_coverage_advisory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    vsm_dir, _ = _write_vsm_handoff_dir(tmp_path / "vsm", max_field_cm=40.0)
    rtplan, assets, ct_ref, paths = _write_ct_handoff_fixture(tmp_path)

    # 30 x 30 cm2 (+/-150 mm) at gantry=0, collimator=0 fits inside +/-151.5 mm and +/-101.5..+201.5 mm -> no advisory.
    _install_custom_aperture_manifest(
        monkeypatch,
        x1=-150.0,
        x2=150.0,
        y1=-150.0,
        y2=150.0,
        seg1_gantry=0.0,
        seg1_collimator=0.0,
        seg2_gantry=0.0,
        seg2_collimator=0.0,
    )
    ws_unrot = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=tmp_path / "ws_30_g0_c0",
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )
    assert "tally_coverage_advisory" not in ws_unrot["phits_generation"]

    # 30 x 30 cm2 at gantry=0, collimator=45 reaches +/-212.13 mm in X/Y -> advisory required!
    _install_custom_aperture_manifest(
        monkeypatch,
        x1=-150.0,
        x2=150.0,
        y1=-150.0,
        y2=150.0,
        seg1_gantry=0.0,
        seg1_collimator=45.0,
        seg2_gantry=0.0,
        seg2_collimator=45.0,
    )
    ws_c45 = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=tmp_path / "ws_30_g0_c45",
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )
    adv_c45 = ws_c45["phits_generation"]["tally_coverage_advisory"]
    assert adv_c45["exceeding_control_points"][0]["exceeded_axes"] == ["x", "y"]
    assert adv_c45["exceeding_control_points"][0]["tally_frame_bounds_mm"]["x_max_mm"] == pytest.approx(212.132, abs=1.0e-3)
    assert adv_c45["exceeding_control_points"][0]["tally_frame_bounds_mm"]["y_max_mm"] == pytest.approx(212.132, abs=1.0e-3)

    # 30 x 30 cm2 at gantry=90, collimator=0 maps collimator X onto tally Z (-150 mm < -101.5 mm) -> advisory required!
    _install_custom_aperture_manifest(
        monkeypatch,
        x1=-150.0,
        x2=150.0,
        y1=-150.0,
        y2=150.0,
        seg1_gantry=90.0,
        seg1_collimator=0.0,
        seg2_gantry=90.0,
        seg2_collimator=0.0,
    )
    ws_g90 = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=tmp_path / "ws_30_g90_c0",
        paths=paths,
        ct_datfiles_root=assets,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        maxcas=10,
        maxbch=2,
        omp_threads=2,
        vsm_source_dir=vsm_dir,
    )
    adv_g90 = ws_g90["phits_generation"]["tally_coverage_advisory"]
    assert adv_g90["exceeding_control_points"][0]["exceeded_axes"] == ["z"]
    assert adv_g90["exceeding_control_points"][0]["tally_frame_bounds_mm"]["z_min_mm"] == pytest.approx(-150.0, abs=1.0e-6)
