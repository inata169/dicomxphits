from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pydicom
import pytest
from pydicom.dataset import Dataset, FileDataset

PUBLIC_SRC = Path(__file__).resolve().parents[1] / "src"
if str(PUBLIC_SRC) not in sys.path:
    sys.path.insert(0, str(PUBLIC_SRC))

from dicomxphits.ct2phits_datfiles import (
    RAW_CT2PHITS_NAMES,
    Ct2PhitsDatfilesError,
    prepare_ct2phits_assets,
)
from dicomxphits.ct_material_optimization import (
    CT_MATERIAL_OPTIMIZATION_MODES,
    CT_MATERIAL_OPTIMIZATION_NONE,
    CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
    CT_MATERIAL_OPTIMIZATION_PRUNE_ONLY,
    CtMaterialOptimizationError,
    MAX_PREPARED_CT_MATERIALS,
    count_ct_material_blocks,
    optimize_ct_materials,
    parse_active_voxel_universes,
)
from dicomxphits.gui import (
    DEFAULT_CT2PHITS_HU_TABLE,
    GuiConfig,
    _default_values,
    _save_gui_settings,
    build_stage_command,
    stage_by_key,
    validate_stage,
)
from dicomxphits.gui_tool_profile import (
    TOOL_PROFILE_STANDARD,
    list_rtphits_hu_tables,
    resolve_standard_tool_profile,
)
from dicomxphits.prepare_3dcrt_workspace import (
    ExternalToolPaths,
    prepare_public_3dcrt_workspace,
)
from dicomxphits.prepare_ct_calibration import (
    CtCalibrationError,
    assert_non_usegs_transport_invariant,
    build_fixed_field_geometry,
    render_ct_runtime_input,
)
from dicomxphits.run_ct2phits import (
    CT2PHITS_GENERATED_NAMES,
    Ct2PhitsFrontendError,
    render_ct2phits_input,
    run_ct2phits_frontend,
    validate_hu_table_relative_path,
)


def _uid() -> str:
    return pydicom.uid.generate_uid(prefix=None)


def _dataset(path: Path, *, modality: str, sop_class_uid: str) -> FileDataset:
    file_meta = Dataset()
    file_meta.MediaStorageSOPClassUID = sop_class_uid
    file_meta.MediaStorageSOPInstanceUID = _uid()
    file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian
    dataset = FileDataset(
        str(path),
        {},
        file_meta=file_meta,
        preamble=b"\0" * 128,
    )
    dataset.SOPClassUID = sop_class_uid
    dataset.SOPInstanceUID = file_meta.MediaStorageSOPInstanceUID
    dataset.Modality = modality
    return dataset


def _write_ct_series(
    root: Path,
    *,
    frame_uid: str,
    series_uid: str,
    rows: int = 16,
    columns: int = 16,
    z_positions_mm: tuple[float, ...] = (-100.0, -50.0),
) -> tuple[Path, ...]:
    root.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for index, z_mm in enumerate(z_positions_mm, start=1):
        path = root / f"CT{index:06d}.dcm"
        ds = _dataset(path, modality="CT", sop_class_uid=pydicom.uid.CTImageStorage)
        ds.FrameOfReferenceUID = frame_uid
        ds.SeriesInstanceUID = series_uid
        ds.StudyInstanceUID = _uid()
        ds.PatientPosition = "HFS"
        ds.ImageOrientationPatient = [1, 0, 0, 0, 1, 0]
        ds.ImagePositionPatient = [-12.0, -8.0, z_mm]
        ds.PixelSpacing = [1.0, 1.0]
        ds.Rows = rows
        ds.Columns = columns
        ds.SamplesPerPixel = 1
        ds.PhotometricInterpretation = "MONOCHROME2"
        ds.PixelRepresentation = 1
        ds.BitsAllocated = 16
        ds.BitsStored = 16
        ds.HighBit = 15
        ds.RescaleSlope = 1
        ds.RescaleIntercept = 0
        ds.PixelData = np.zeros((rows, columns), dtype="<i2").tobytes()
        ds.save_as(str(path))
        paths.append(path)
    return tuple(paths)


def _write_static_rtplan(path: Path, *, frame_uid: str) -> Path:
    ds = _dataset(path, modality="RTPLAN", sop_class_uid=pydicom.uid.RTPlanStorage)
    ref_frame = Dataset()
    ref_frame.FrameOfReferenceUID = frame_uid
    ds.ReferencedFrameOfReferenceSequence = [ref_frame]

    beam = Dataset()
    beam.BeamNumber = 1
    beam.BeamName = "Field_10x10"
    beam.BeamType = "STATIC"
    beam.RadiationType = "PHOTON"
    beam.TreatmentDeliveryType = "TREATMENT"
    beam.NumberOfControlPoints = 2
    beam.PrimaryDosimeterUnit = "MU"
    beam.SourceAxisDistance = 1000.0

    leaf_boundaries = [-200.0 + i * 5.0 for i in range(81)]
    jaw_x_dev = Dataset()
    jaw_x_dev.RTBeamLimitingDeviceType = "ASYMX"
    jaw_x_dev.NumberOfLeafJawPairs = 1
    jaw_y_dev = Dataset()
    jaw_y_dev.RTBeamLimitingDeviceType = "ASYMY"
    jaw_y_dev.NumberOfLeafJawPairs = 1
    mlc_dev = Dataset()
    mlc_dev.RTBeamLimitingDeviceType = "MLCX"
    mlc_dev.NumberOfLeafJawPairs = 80
    mlc_dev.LeafPositionBoundaries = leaf_boundaries
    beam.BeamLimitingDeviceSequence = [jaw_x_dev, jaw_y_dev, mlc_dev]

    cp0 = Dataset()
    cp0.ControlPointIndex = 0
    cp0.NominalBeamEnergy = 6.0
    cp0.GantryAngle = 0.0
    cp0.BeamLimitingDeviceAngle = 0.0
    cp0.PatientSupportAngle = 0.0
    cp0.IsocenterPosition = [0.0, 10.0, 0.0]
    cp0.CumulativeMetersetWeight = 0.0
    cp0_x = Dataset()
    cp0_x.RTBeamLimitingDeviceType = "ASYMX"
    cp0_x.LeafJawPositions = [-50.0, 50.0]
    cp0_y = Dataset()
    cp0_y.RTBeamLimitingDeviceType = "ASYMY"
    cp0_y.LeafJawPositions = [-50.0, 50.0]
    cp0_mlc = Dataset()
    cp0_mlc.RTBeamLimitingDeviceType = "MLCX"
    cp0_mlc.LeafJawPositions = [-50.0] * 80 + [50.0] * 80
    cp0.BeamLimitingDevicePositionSequence = [cp0_x, cp0_y, cp0_mlc]

    cp1 = Dataset()
    cp1.ControlPointIndex = 1
    cp1.CumulativeMetersetWeight = 1.0

    beam.ControlPointSequence = [cp0, cp1]
    ds.BeamSequence = [beam]

    ref_beam = Dataset()
    ref_beam.ReferencedBeamNumber = 1
    ref_beam.BeamMeterset = 100.0
    fg = Dataset()
    fg.FractionGroupNumber = 1
    fg.NumberOfFractionsPlanned = 1
    fg.ReferencedBeamSequence = [ref_beam]
    ds.FractionGroupSequence = [fg]
    ds.save_as(str(path))
    return path


def _synthetic_1000bin_texts(
    *,
    active_uids: list[int],
    repeat_token_style: str = "negative",
) -> tuple[str, str, str]:
    compositions = (
        (range(5001, 5018), 0.0012, 0.0450, " 7N 0.7800  8O 0.2200"),
        (range(5018, 5108), 0.0480, 0.3050, " 1H 0.1000  6C 0.1000  7N 0.0300  8O 0.7700"),
        (range(5108, 5362), 0.3100, 1.0950, " 1H 0.1119  8O 0.8881"),
        (range(5362, 5836), 1.0980, 2.0080, " 1H 0.0400  6C 0.1500  8O 0.4400  20Ca 0.3700"),
        (range(5836, 6001), 2.0120, 2.3370, " 13Al 1.0000"),
    )
    mat_lines: list[str] = []
    uni_lines: list[str] = []
    for uid_range, rho_lo, rho_hi, comp in compositions:
        bins = list(uid_range)
        for idx, uid in enumerate(bins):
            frac = idx / max(1, len(bins) - 1)
            rho = rho_lo + frac * (rho_hi - rho_lo)
            mat_lines.append(f"MAT[{uid}] $ synthetic bin {uid}\n{comp}\n")
            uni_lines.append(f" {uid} {uid} -{rho:.5f} -99 u={uid}\n")

    if repeat_token_style == "r":
        tokens = [f"{active_uids[0]} 2R"] + [str(uid) for uid in active_uids[1:]]
        voxel_text = " " + " ".join(tokens) + "\n"
    else:
        tokens = [f"{active_uids[0]} -2"] + [str(uid) for uid in active_uids[1:]]
        voxel_text = " " + " ".join(tokens) + "\n"
    return "".join(mat_lines), "".join(uni_lines), voxel_text


def _write_datfiles_dir(
    root: Path,
    *,
    material_text: str,
    universe_text: str,
    voxel_text: str,
    counts: tuple[int, int, int] = (2, 2, 2),
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name in RAW_CT2PHITS_NAMES:
        if name == "CTusrparam.dat":
            content = (
                f"set: c81[{counts[0]}]\n"
                f"set: c82[{counts[1]}]\n"
                f"set: c83[{counts[2]}]\n"
                "set: c84[0.8]\n"
                "set: c85[0.8]\n"
                "set: c86[1.0]\n"
                "set: c87[-1.25]\n"
                "set: c88[-0.85]\n"
                "set: c89[-2.5]\n"
                "set: c90[0.00001]\n"
                "set: c91[-1.20000]\n"
                "set: c92[-0.80000]\n"
                "set: c93[-10.00000]\n"
            )
        elif name == "CTmaterial.dat":
            content = material_text
        elif name == "CTuniverse.dat":
            content = universe_text
        elif name == "CTvoxel.dat":
            content = voxel_text
        elif name == "CTsurf.dat":
            content = (
                " 5000 rpp c87 c87+c84 c88 c88+c85 c89 c89+c86\n"
                " 97 rpp c87 c87+c81*c84 c88 c88+c82*c85 c89 c89+c83*c86\n"
                " 98 500 rpp c87+c90 c87+c81*c84-c90 c88+c90 c88+c82*c85-c90 c89+c90 c89+c83*c86-c90\n"
            )
        elif name == "CTcell.dat":
            content = (
                " infl:{CTuniverse.inp}\n"
                " 5000 0 -5000 lat=1 u=5000\n"
                f" fill= 0:{counts[0]-1} 0:{counts[1]-1} 0:{counts[2]-1}\n"
                " infl:{CTvoxel.inp}\n"
            )
        else:
            content = f"$ synthetic {name}\n"
        (root / name).write_text(content, encoding="utf-8", newline="\n")
    return root


def _fake_standard_phits_install(root: Path, *, extra_tables: tuple[str, ...] = ()) -> Path:
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "phits_openmp_win.exe").write_text("phits\n", encoding="utf-8")
    rtphits = root / "utility" / "RTphits"
    (rtphits / "bin").mkdir(parents=True)
    (rtphits / "data").mkdir(parents=True)
    (rtphits / "RTphits_win.bat").write_text("batch\n", encoding="utf-8")
    (rtphits / "bin" / "phits2dicom_win.exe").write_text("p2d\n", encoding="utf-8")
    (rtphits / "data" / "HumanVoxelTable.data").write_text(
        "synthetic table\n2\n-1000 0.0012 1\n1000 1.0 1\n2000\n# a\n1H 1\n# b\n1H 1\n",
        encoding="utf-8",
    )
    for rel in extra_tables:
        target = rtphits / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            "synthetic table\n2\n-1000 0.0012 1\n1000 1.0 1\n2000\n# a\n1H 1\n# b\n1H 1\n",
            encoding="utf-8",
        )
    return root


def test_validate_hu_table_relative_path_rules() -> None:
    assert validate_hu_table_relative_path(None).as_posix() == "data/HumanVoxelTable.data"
    assert validate_hu_table_relative_path("").as_posix() == "data/HumanVoxelTable.data"
    assert validate_hu_table_relative_path("AltTable.data").as_posix() == "data/AltTable.data"
    assert validate_hu_table_relative_path("data/AltTable.data").as_posix() == "data/AltTable.data"

    for invalid in (
        "../secret.data",
        "data/../secret.data",
        "data/sub/Alt.data",
        "C:/Alt.data",
        "/abs/Alt.data",
        "data\\Alt.data",
        "Alt.txt",
        ".data",
        'bad"name.data',
        "bad\nname.data",
        "bad&name.data",
        " data/Alt.data",
    ):
        with pytest.raises(Ct2PhitsFrontendError):
            validate_hu_table_relative_path(invalid)


def test_opt_in_hu_table_in_run_ct2phits_frontend(tmp_path: Path) -> None:
    frame_uid = _uid()
    ct_root = tmp_path / "source_ct"
    _write_ct_series(ct_root, frame_uid=frame_uid, series_uid=_uid())
    rtplan = _write_static_rtplan(tmp_path / "rtplan.dcm", frame_uid=frame_uid)

    phits_root = _fake_standard_phits_install(
        tmp_path / "phits_install",
        extra_tables=("data/AltSynthetic.data",),
    )
    rtphits_root = phits_root / "utility" / "RTphits"
    alt_table = rtphits_root / "data" / "AltSynthetic.data"
    alt_table.write_text(
        "synthetic alt table\n"
        "4\n"
        " -1000 0.0012 1\n"
        " -500  0.5000 1\n"
        " 0     1.0000 1\n"
        " 500   1.5000 1\n"
        " 2000\n"
        "# gas\n 7N 1.0\n"
        "# soft1\n 1H 0.11\n"
        "# soft2\n 1H 0.11\n"
        "# bone\n 20Ca 1.0\n",
        encoding="utf-8",
    )

    workspace = rtphits_root / "work" / "alt-case"
    alt_mat, alt_uni, alt_vox = _synthetic_1000bin_texts(
        active_uids=[5001, 5108, 5200, 5400],
        repeat_token_style="r",
    )

    def fake_runner(command, cwd, timeout_seconds):
        ws = cwd / "work" / "alt-case"
        inp_lines = (ws / "ct2phits.inp").read_text(encoding="utf-8").splitlines()
        assert inp_lines[1] == '"data/AltSynthetic.data"'
        for name in CT2PHITS_GENERATED_NAMES:
            if name in RAW_CT2PHITS_NAMES:
                continue
            (ws / "DATfiles" / name).write_text(f"$ {name}\n", encoding="utf-8")
        _write_datfiles_dir(
            ws / "DATfiles",
            material_text=alt_mat,
            universe_text=alt_uni,
            voxel_text=alt_vox,
        )
        (ws / "DATfiles" / "CTtrans.dat").write_text("$ cttrans\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    result = run_ct2phits_frontend(
        ct_dicom_root=ct_root,
        rtplan_path=rtplan,
        rtphits_root=rtphits_root,
        workspace_root=workspace,
        confirmed_non_patient_phantom=True,
        hu_table="AltSynthetic.data",
        ct_material_optimization=CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
        runner=fake_runner,
        platform_system="Windows",
    )

    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    summary = json.loads(result.summary_path.read_text(encoding="utf-8"))
    assert manifest["ct2phits_input"]["hu_table_relative_path"] == "data/AltSynthetic.data"
    assert "data/AltSynthetic.data" in manifest["tool_input_sha256"]
    assert "data/HumanVoxelTable.data" not in manifest["tool_input_sha256"]
    assert summary["prepared_assets_metadata"]["hu_table_relative_path"] == "data/AltSynthetic.data"
    report = summary["prepared_assets_metadata"]["ct_material_optimization"]
    assert report["mode"] == "prune_and_merge"
    assert report["raw_material_count"] == 1000
    assert report["prepared_material_count"] <= MAX_PREPARED_CT_MATERIALS
    assert result.datfiles_root.joinpath("CTmaterial.dat").read_text(encoding="utf-8") == alt_mat


def test_opt_in_hu_table_passes_through_voxel_verification(tmp_path: Path) -> None:
    frame_uid = _uid()
    ct_root = tmp_path / "source_ct"
    _write_ct_series(ct_root, frame_uid=frame_uid, series_uid=_uid(), rows=16, columns=16)
    rtplan = _write_static_rtplan(tmp_path / "rtplan.dcm", frame_uid=frame_uid)

    phits_root = _fake_standard_phits_install(
        tmp_path / "phits_install",
        extra_tables=("data/AltFourBin.data",),
    )
    rtphits_root = phits_root / "utility" / "RTphits"
    (rtphits_root / "data" / "AltFourBin.data").write_text(
        "synthetic 4-bin table\n"
        "4\n"
        " -1000 -0.00120 1\n"
        " -500  -0.50000 1\n"
        " 0     -1.00000 1\n"
        " 500   -1.50000 1\n"
        " 2000\n"
        "# air\n"
        " 7N 1.0\n"
        "# lung\n"
        " 1H 0.10 8O 0.90\n"
        "# water\n"
        " 1H 0.11 8O 0.89\n"
        "# bone\n"
        " 20Ca 1.0\n",
        encoding="utf-8",
    )

    workspace = rtphits_root / "work" / "voxel-verify-case"

    def fake_runner(command, cwd, timeout_seconds):
        ws = cwd / "work" / "voxel-verify-case"
        datfiles = ws / "DATfiles"
        counts = (4, 4, 1)
        (datfiles / "CTusrparam.dat").write_text(
            "set: c81[4]\n"
            "set: c82[4]\n"
            "set: c83[1]\n"
            "set: c84[0.40000]\n"
            "set: c85[0.40000]\n"
            "set: c86[10.00000]\n"
            "set: c87[-0.05000]\n"
            "set: c88[-0.05000]\n"
            "set: c89[-2.50000]\n"
            "set: c90[0.00001]\n"
            "set: c91[-1.20000]\n"
            "set: c92[-0.80000]\n"
            "set: c93[-10.00000]\n",
            encoding="utf-8",
        )
        (datfiles / "CTsurf.dat").write_text(
            " 5000 rpp c87 c87+c84 c88 c88+c85 c89 c89+c86\n"
            " 97 rpp c87 c87+c81*c84 c88 c88+c82*c85 c89 c89+c83*c86\n"
            " 98 500 rpp c87+c90 c87+c81*c84-c90 c88+c90 c88+c82*c85-c90 c89+c90 c89+c83*c86-c90\n",
            encoding="utf-8",
        )
        (datfiles / "CTcell.dat").write_text(
            " infl:{CTuniverse.inp}\n"
            " 5000 0 -5000 lat=1 u=5000\n"
            f" fill= 0:{counts[0]-1} 0:{counts[1]-1} 0:{counts[2]-1}\n"
            " infl:{CTvoxel.inp}\n",
            encoding="utf-8",
        )
        (datfiles / "CTmaterial.dat").write_text(
            "MAT[5001]\n 7N 1.0\n"
            "MAT[5002]\n 1H 0.10 8O 0.90\n"
            "MAT[5003]\n 1H 0.11 8O 0.89\n"
            "MAT[5004]\n 20Ca 1.0\n",
            encoding="utf-8",
        )
        (datfiles / "CTuniverse.dat").write_text(
            " 5001 5001 -0.00120 -99 u=5001\n"
            " 5002 5002 -0.50000 -99 u=5002\n"
            " 5003 5003 -1.00000 -99 u=5003\n"
            " 5004 5004 -1.50000 -99 u=5004\n",
            encoding="utf-8",
        )
        (datfiles / "CTvoxel.dat").write_text(" 5003 -15\n", encoding="utf-8")
        (datfiles / "CTmatnamecolor.dat").write_text("$ synthetic\n", encoding="utf-8")
        (datfiles / "phantominfo.dat").write_text("$ synthetic\n", encoding="utf-8")
        (datfiles / "CTtrans.dat").write_text("$ synthetic\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    result = run_ct2phits_frontend(
        ct_dicom_root=ct_root,
        rtplan_path=rtplan,
        rtphits_root=rtphits_root,
        workspace_root=workspace,
        confirmed_non_patient_phantom=True,
        coarse_graining=(4, 4, 2),
        hu_table="data/AltFourBin.data",
        ct_material_optimization=CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
        runner=fake_runner,
        platform_system="Windows",
    )

    summary = json.loads(result.summary_path.read_text(encoding="utf-8"))
    assert summary["status"] == "completed"
    assert summary["voxel_verification"]["voxel_count"] == 16
    assert summary["voxel_verification"]["mismatched_voxels"] == 0
    assert summary["prepared_assets_metadata"]["hu_table_relative_path"] == "data/AltFourBin.data"
    assert summary["prepared_assets_metadata"]["ct_material_optimization"]["prepared_material_count"] == 1


def test_hu_table_tampering_during_execution_fails(tmp_path: Path) -> None:
    frame_uid = _uid()
    ct_root = tmp_path / "source_ct"
    _write_ct_series(ct_root, frame_uid=frame_uid, series_uid=_uid())
    rtplan = _write_static_rtplan(tmp_path / "rtplan.dcm", frame_uid=frame_uid)
    phits_root = _fake_standard_phits_install(
        tmp_path / "phits_install",
        extra_tables=("data/AltSynthetic.data",),
    )
    rtphits_root = phits_root / "utility" / "RTphits"
    workspace = rtphits_root / "work" / "tamper-case"

    def tampering_runner(command, cwd, timeout_seconds):
        (rtphits_root / "data" / "AltSynthetic.data").write_text("tampered\n", encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    with pytest.raises(Ct2PhitsFrontendError, match="tool inputs changed"):
        run_ct2phits_frontend(
            ct_dicom_root=ct_root,
            rtplan_path=rtplan,
            rtphits_root=rtphits_root,
            workspace_root=workspace,
            confirmed_non_patient_phantom=True,
            hu_table="data/AltSynthetic.data",
            runner=tampering_runner,
            platform_system="Windows",
        )


def test_material_optimization_modes_and_sternheimer_bands() -> None:
    active_hetero = [
        5002, 5015,               # Group 1 (air < 0.05) -> 1 band
        5018, 5025, 5055, 5100,   # Group 2 (crosses 0.05 + multiple bands)
        5110, 5180, 5260, 5334,   # Group 3 (water/soft condensed)
        5370, 5500, 5650, 5820,   # Group 4 (bone)
        5850, 5990,               # Group 5 (Al)
    ]
    mat_text, uni_text, vox_text = _synthetic_1000bin_texts(
        active_uids=active_hetero,
        repeat_token_style="r",
    )

    assert parse_active_voxel_universes(vox_text) == tuple(sorted(active_hetero))

    # Mode none fails closed on 1,000 raw MAT[...] blocks (> 64)
    with pytest.raises(CtMaterialOptimizationError, match="exceeding the PEGS5 safety limit of 64"):
        optimize_ct_materials(
            material_text=mat_text,
            universe_text=uni_text,
            voxel_text=vox_text,
            mode=CT_MATERIAL_OPTIMIZATION_NONE,
        )

    # Mode prune_only preserves exact active MAT IDs and removes unreferenced bins
    pruned = optimize_ct_materials(
        material_text=mat_text,
        universe_text=uni_text,
        voxel_text=vox_text,
        mode=CT_MATERIAL_OPTIMIZATION_PRUNE_ONLY,
    )
    assert pruned.report["active_universe_count"] == len(active_hetero)
    assert pruned.report["pruned_universe_count"] == 1000 - len(active_hetero)
    assert pruned.report["prepared_material_count"] == len(active_hetero)
    assert count_ct_material_blocks(pruned.material_text or "") == len(active_hetero)

    # Mode prune_only still fails closed when > 64 active materials exist
    too_many_active = list(range(5001, 5075))  # 74 active bins > 64
    mat_74, uni_74, vox_74 = _synthetic_1000bin_texts(active_uids=too_many_active)
    with pytest.raises(CtMaterialOptimizationError, match="exceeding the PEGS5 safety limit of 64"):
        optimize_ct_materials(
            material_text=mat_74,
            universe_text=uni_74,
            voxel_text=vox_74,
            mode=CT_MATERIAL_OPTIMIZATION_PRUNE_ONLY,
        )

    # Mode prune_and_merge reduces 1,000-bin heterogeneous table across all 5 compositions cleanly <= 64
    all_sampled = list(range(5001, 6001, 5))  # 200 active bins across all 5 compositions
    mat_200, uni_200, vox_200 = _synthetic_1000bin_texts(active_uids=all_sampled)
    merged = optimize_ct_materials(
        material_text=mat_200,
        universe_text=uni_200,
        voxel_text=vox_200,
        mode=CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
    )
    rep_count = merged.report["prepared_material_count"]
    assert rep_count <= MAX_PREPARED_CT_MATERIALS
    assert rep_count < 25  # ~18 Sternheimer bands across 5 compositions
    assert merged.report["merged_density_scaling_active"] is True
    assert merged.report["use_gs_forbidden"] is True
    assert merged.report["density_band_policy"] == {
        "gas_threshold_g_cm3": 0.05,
        "max_density_ratio": 1.5,
        "max_density_span_g_cm3": 0.2,
    }

    # Verify exact original per-cell densities and universe IDs are preserved in CTuniverse.inp
    assert merged.universe_text is not None
    raw_densities = {}
    for line in uni_200.splitlines():
        match = re.search(r"u=(\d+)", line)
        if match is not None:
            raw_densities[int(match.group(1))] = line.split()[2]
    prepared_lines = [line for line in merged.universe_text.splitlines() if line.strip()]
    assert len(prepared_lines) == len(all_sampled)
    for line in prepared_lines:
        uid = int(re.search(r"u=(\d+)", line).group(1))
        assert line.split()[2] == raw_densities[uid]

    # Verify gas bins (5001..5017) all collapsed to a single representative material
    gas_reps = {merged.report["universe_to_material_map"][str(u)] for u in all_sampled if u < 5018}
    assert len(gas_reps) == 1

    # Verify distinct compositions never share a representative material ID
    group_sets = [
        {merged.report["universe_to_material_map"][str(u)] for u in all_sampled if lo <= u < hi}
        for lo, hi in ((5001, 5018), (5018, 5108), (5108, 5362), (5362, 5836), (5836, 6001))
    ]
    for idx_a in range(len(group_sets)):
        for idx_b in range(idx_a + 1, len(group_sets)):
            assert group_sets[idx_a].isdisjoint(group_sets[idx_b])


def test_prepare_assets_mode_none_preserves_bytes_and_homogeneous_merges_to_two(tmp_path: Path) -> None:
    frame_uid = _uid()
    ct_ref = _write_ct_series(tmp_path / "ct", frame_uid=frame_uid, series_uid=_uid())[0]
    rtplan = _write_static_rtplan(tmp_path / "rtplan.dcm", frame_uid=frame_uid)

    mat_2 = "MAT[5001]\n 7N 1.0\nMAT[5002]\n 1H 1.0\n"
    uni_2 = " 5001 5001 -0.00120 -99 u=5001\n 5002 5002 -1.00000 -99 u=5002\n"
    vox_2 = " 5001 5002 -7\n"
    raw_dir = _write_datfiles_dir(
        tmp_path / "raw_small",
        material_text=mat_2,
        universe_text=uni_2,
        voxel_text=vox_2,
    )
    prep_none = prepare_ct2phits_assets(
        raw_datfiles_root=raw_dir,
        ct_reference_dicom=ct_ref,
        rtplan_path=rtplan,
        output_root=tmp_path / "prep_none",
        confirmed_non_patient_phantom=True,
        ct_material_optimization=CT_MATERIAL_OPTIMIZATION_NONE,
    )
    assert prep_none.assets.files["CTmaterial.dat"].read_bytes() == (raw_dir / "CTmaterial.dat").read_bytes()
    assert prep_none.assets.files["CTuniverse.inp"].read_bytes() == (raw_dir / "CTuniverse.dat").read_bytes()
    assert prep_none.optimization_report["merged_density_scaling_active"] is False

    # Homogeneous water+air phantom inside 1,000-bin table yields exact 2 materials
    mat_1000, uni_1000, vox_homog = _synthetic_1000bin_texts(active_uids=[5001, 5334])
    raw_1000 = _write_datfiles_dir(
        tmp_path / "raw_1000",
        material_text=mat_1000,
        universe_text=uni_1000,
        voxel_text=vox_homog,
    )
    prep_homog = prepare_ct2phits_assets(
        raw_datfiles_root=raw_1000,
        ct_reference_dicom=ct_ref,
        rtplan_path=rtplan,
        output_root=tmp_path / "prep_homog",
        confirmed_non_patient_phantom=True,
        ct_material_optimization=CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
    )
    assert prep_homog.optimization_report["prepared_material_count"] == 2
    assert prep_homog.assets.merged_density_scaling_active is False


def test_non_usegs_transport_invariant_and_3dcrt_workspace_integration(tmp_path: Path) -> None:
    geom = build_fixed_field_geometry(10)
    rendered = render_ct_runtime_input(
        geom,
        voxel_counts=(2, 2, 2),
        output_3d="deposit-target-3D.out",
        output_pdd="deposit-pdd.out",
        totfact_per_mu="8.7608E+11",
        merged_density_scaling_active=True,
    )
    assert_non_usegs_transport_invariant(rendered, merged_density_scaling_active=True)

    with_usegs = rendered.replace(" negs = 1", " negs = 1\n useGS = 1")
    with pytest.raises(CtCalibrationError, match="forbids useGS"):
        assert_non_usegs_transport_invariant(with_usegs, merged_density_scaling_active=True)

    without_negs = rendered.replace(" negs = 1", " negs = 0")
    with pytest.raises(CtCalibrationError, match="requires negs = 1"):
        assert_non_usegs_transport_invariant(without_negs, merged_density_scaling_active=True)

    # Full 3D-CRT workspace preparation with synthetic 1,000-bin table & 80 active bins (> 64 limit)
    frame_uid = _uid()
    ct_ref = _write_ct_series(tmp_path / "ct_ws", frame_uid=frame_uid, series_uid=_uid())[0]
    rtplan = _write_static_rtplan(tmp_path / "rtplan_ws.dcm", frame_uid=frame_uid)
    active_80 = list(range(5001, 5801, 10))
    mat_1000, uni_1000, vox_80 = _synthetic_1000bin_texts(active_uids=active_80)
    ct2_ws = tmp_path / "ct2_ws"
    raw_dir = _write_datfiles_dir(
        ct2_ws / "DATfiles",
        material_text=mat_1000,
        universe_text=uni_1000,
        voxel_text=vox_80,
    )
    (ct2_ws / "ct2phits_workspace_manifest.json").write_text(
        json.dumps({"status": "completed", "ct2phits_input": {"hu_table_relative_path": "data/AltSynthetic.data"}}),
        encoding="utf-8",
    )
    (ct2_ws / "ct2phits_execution_summary.json").write_text(
        json.dumps({"status": "completed"}),
        encoding="utf-8",
    )

    phits_root = _fake_standard_phits_install(tmp_path / "phits_install")
    paths = ExternalToolPaths(
        phits_root_folder=str(phits_root),
        phits_executable_path=str(phits_root / "bin" / "phits_openmp_win.exe"),
        phits2dicom_executable_path=str(phits_root / "utility" / "RTphits" / "bin" / "phits2dicom_win.exe"),
    )

    with pytest.raises(Ct2PhitsDatfilesError, match="exceeding the PEGS5 safety limit of 64"):
        prepare_public_3dcrt_workspace(
            rtplan_path=rtplan,
            workspace_root=tmp_path / "work_none",
            paths=paths,
            ct_datfiles_root=raw_dir,
            ct_reference_dicom=ct_ref,
            confirmed_non_patient_phantom=True,
            ct_material_optimization=CT_MATERIAL_OPTIMIZATION_NONE,
        )

    ws_out = tmp_path / "work_merged"
    summary = prepare_public_3dcrt_workspace(
        rtplan_path=rtplan,
        workspace_root=ws_out,
        paths=paths,
        ct_datfiles_root=raw_dir,
        ct_reference_dicom=ct_ref,
        confirmed_non_patient_phantom=True,
        ct_material_optimization=CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
    )
    gen = summary["phits_generation"]
    assert gen["ct_material_optimization"]["mode"] == "prune_and_merge"
    assert gen["ct_material_optimization"]["hu_table_relative_path"] == "data/AltSynthetic.data"
    assert gen["ct_material_optimization"]["prepared_material_count"] <= MAX_PREPARED_CT_MATERIALS
    assert gen["ct_material_optimization"]["merged_density_scaling_active"] is True
    assert count_ct_material_blocks((ws_out / "CTmaterial.dat").read_text(encoding="utf-8")) <= MAX_PREPARED_CT_MATERIALS
    assert len([ln for ln in (ws_out / "CTuniverse.inp").read_text(encoding="utf-8").splitlines() if ln.strip()]) == len(active_80)
    # Raw DATfiles stay untouched
    assert count_ct_material_blocks((raw_dir / "CTmaterial.dat").read_text(encoding="utf-8")) == 1000


def test_gui_table_discovery_command_building_and_settings_roundtrip(tmp_path: Path) -> None:
    phits_root = _fake_standard_phits_install(
        tmp_path / "phits_install",
        extra_tables=("data/B_Table.data", "data/A_Table.data", "data/nested/Ignored.data"),
    )
    rtphits_root = phits_root / "utility" / "RTphits"
    (rtphits_root / "data" / "notes.txt").write_text("ignore\n", encoding="utf-8")

    # Non-recursive enumeration puts HumanVoxelTable.data first and ignores nested/non-.data files
    tables = list_rtphits_hu_tables(rtphits_root)
    assert tables == ("data/HumanVoxelTable.data", "data/A_Table.data", "data/B_Table.data")
    res = resolve_standard_tool_profile(phits_root)
    assert res.ready
    assert res.available_hu_tables == tables

    # GUI stage command omits defaults and forwards explicit non-defaults
    plan = tmp_path / "plan.dcm"
    plan.write_text("plan", encoding="utf-8")
    ct_dir = tmp_path / "ct"
    ct_dir.mkdir()
    ct_ref = ct_dir / "CT000001.dcm"
    ct_ref.write_text("ct", encoding="utf-8")
    datfiles = tmp_path / "DATfiles"
    datfiles.mkdir()
    template = tmp_path / "template.dcm"
    template.write_text("tpl", encoding="utf-8")

    default_cfg = GuiConfig(
        rtplan_path=str(plan),
        workspace_root=str(tmp_path / "ws_out"),
        phits_root_folder=str(phits_root),
        phits_executable_path=str(phits_root / "bin" / "phits_openmp_win.exe"),
        phits2dicom_executable_path=str(rtphits_root / "bin" / "phits2dicom_win.exe"),
        rtdose_template_dicom=str(template),
        ct_reference_dicom=str(ct_ref),
        machine_config_path="",
        ct_datfiles_root=str(datfiles),
        confirmed_non_patient_phantom=True,
        source_rtplan_path=str(plan),
        ct_dicom_root=str(ct_dir),
        rtphits_root=str(rtphits_root),
        ct2phits_workspace_root=str(rtphits_root / "work" / "case1"),
    )
    cmd_default = build_stage_command(default_cfg, stage_by_key("run_ct2phits"))
    assert "--hu-table" not in cmd_default
    assert "--ct-material-optimization" not in cmd_default

    opt_cfg = replace(
        default_cfg,
        ct2phits_hu_table="data/A_Table.data",
        ct_material_optimization=CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
    )
    validate_stage(opt_cfg, stage_by_key("run_ct2phits"))
    validate_stage(opt_cfg, stage_by_key("prepare_workspace"))
    cmd_ct2 = build_stage_command(opt_cfg, stage_by_key("run_ct2phits"))
    assert "--hu-table" in cmd_ct2 and cmd_ct2[cmd_ct2.index("--hu-table") + 1] == "data/A_Table.data"
    assert cmd_ct2[cmd_ct2.index("--ct-material-optimization") + 1] == "prune_and_merge"
    cmd_prep = build_stage_command(opt_cfg, stage_by_key("prepare_workspace"))
    assert cmd_prep[cmd_prep.index("--ct-material-optimization") + 1] == "prune_and_merge"

    # Settings persistence & fallback when alternate table disappears
    settings_path = tmp_path / "gui.local.json"
    _save_gui_settings(
        {
            "tool_profile_mode": TOOL_PROFILE_STANDARD,
            "phits_installation_folder": str(phits_root),
            "ct2phits_hu_table": "data/A_Table.data",
            "ct_material_optimization": "prune_and_merge",
        },
        {},
        settings_path,
    )
    restored = _default_values(settings_path)
    assert restored["ct2phits_hu_table"] == "data/A_Table.data"
    assert restored["ct_material_optimization"] == "prune_and_merge"

    # Delete A_Table.data and verify safe fallback to default table on relaunch
    (rtphits_root / "data" / "A_Table.data").unlink()
    restored_after_delete = _default_values(settings_path)
    assert restored_after_delete["ct2phits_hu_table"] == DEFAULT_CT2PHITS_HU_TABLE
    assert restored_after_delete["ct_material_optimization"] == "prune_and_merge"

    # Invalid settings values fall back cleanly
    settings_path.write_text(
        json.dumps(
            {
                "settings_version": 5,
                "ct2phits_hu_table": "../escape.data",
                "ct_material_optimization": "invalid_mode",
            }
        ),
        encoding="utf-8",
    )
    restored_invalid = _default_values(settings_path)
    assert restored_invalid["ct2phits_hu_table"] == DEFAULT_CT2PHITS_HU_TABLE
    assert restored_invalid["ct_material_optimization"] == CT_MATERIAL_OPTIMIZATION_NONE
