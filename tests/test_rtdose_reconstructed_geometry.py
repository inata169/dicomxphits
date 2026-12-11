from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pydicom
import pytest
from pydicom.dataset import Dataset

from dicomxphits.calculation_config import (
    load_calculation_config,
    public_default_calculation_config,
)
from dicomxphits.prepare_3dcrt_workspace import (
    persist_rectangular_manifest_paths,
    preflight_rectangular_segments,
)
from dicomxphits.prepare_rtdose import prepare_rtdose
from dicomxphits.rtdose_plan_references import validate_full_plan_context
from dicomxphits.rtplan_manifest_construction import build_manifest
from dicomxphits.sumtally_inputs import file_sha256, manifest_sha256
from test_prepare_3dcrt_workspace import write_calculation_config
from test_prepare_rtdose import (
    paths,
    rewrite_sumtally_manifest_digests,
    write_dicom,
    write_rtplan,
    write_workspace,
)


@pytest.fixture
def reconstructed_workspace(tmp_path: Path):
    workspace = tmp_path / "workspace"
    rtplan_path = write_rtplan(
        workspace / "RTPLAN.dcm", beam_metersets={1: 80.0, 2: 120.0}
    )
    plan = pydicom.dcmread(rtplan_path)
    for beam in plan.BeamSequence:
        beam.FinalCumulativeMetersetWeight = 1.0
        cp = beam.ControlPointSequence[0]
        cp.ControlPointIndex = 0
        cp.CumulativeMetersetWeight = 0.0
        cp.GantryAngle = 10.0
        cp.BeamLimitingDeviceAngle = 20.0
        cp.PatientSupportAngle = 0.0
        devices = []
        positions = []
        for kind, values in (
            ("ASYMX", [-40.0, 40.0]),
            ("ASYMY", [-50.0, 50.0]),
            ("MLCX", [-20.0] * 4 + [20.0] * 4),
        ):
            device = Dataset()
            device.RTBeamLimitingDeviceType = kind
            device.NumberOfLeafJawPairs = len(values) // 2
            if kind == "MLCX":
                device.LeafPositionBoundaries = [-50.0, -25.0, 0.0, 25.0, 50.0]
            devices.append(device)
            position = Dataset()
            position.RTBeamLimitingDeviceType = kind
            position.LeafJawPositions = values
            positions.append(position)
        beam.BeamLimitingDeviceSequence = devices
        cp.BeamLimitingDevicePositionSequence = positions
    plan.save_as(rtplan_path)
    ct_path = workspace / "CT.dcm"
    write_dicom(ct_path)
    manifest, _, _ = build_manifest(
        pydicom.dcmread(rtplan_path),
        case_id="synthetic_reconstructed_geometry",
        workflow_mode="full_plan",
        include_beams=None,
        dose_normalization_mu=None,
        output_name="deposit-target-3D.out",
        sampling_policy={},
    )
    manifest_path = workspace / "segments" / "segment_manifest.json"
    manifest_path.parent.mkdir()
    return workspace, rtplan_path, ct_path, manifest_path, manifest


@pytest.mark.parametrize("calculation_mode", ["legacy", "default", "custom"])
def test_reconstructed_binding_accepts_prepared_calculation_metadata(
    reconstructed_workspace, tmp_path, calculation_mode
):
    workspace, rtplan_path, ct_path, manifest_path, manifest = reconstructed_workspace
    original_segments = deepcopy(manifest["segments"])
    if calculation_mode == "legacy":
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        config = (
            public_default_calculation_config()
            if calculation_mode == "default"
            else load_calculation_config(write_calculation_config(tmp_path))
        )
        persist_rectangular_manifest_paths(
            manifest=manifest,
            prepared_segments=preflight_rectangular_segments(
                manifest=manifest, case_root=workspace
            ),
            manifest_path=manifest_path,
            calculation_geometry_sha256=config.semantic_sha256,
            calculation_tally_geometry_sha256=config.tally_geometry_sha256(),
        )
        for segment in manifest["segments"]:
            assert segment["calculation_geometry_sha256"] == config.semantic_sha256
            assert segment["calculation_tally_geometry_sha256"] == (
                config.tally_geometry_sha256()
            )
    assert not (workspace / "ct2phits_workspace_manifest.json").exists()
    manifest_before = manifest_path.read_bytes()
    plan_before = file_sha256(rtplan_path)

    evidence = validate_full_plan_context(
        rtplan_path=rtplan_path,
        workspace_root=workspace,
        ct_reference_path=ct_path,
    )

    assert evidence["coverage_validated"] is True
    assert evidence["referenced_beam_numbers"] == [1, 2]
    assert evidence["rtplan_binding"] == {
        "mode": "reconstructed_segment_geometry",
        "segment_geometry_sha256": manifest_sha256({
            "segments": [
                {key: value for key, value in segment.items() if key != "phits_input_path"}
                for segment in original_segments
            ]
        }),
        "validated": True,
    }
    assert evidence["manifest_sha256"] == manifest_sha256(manifest)
    assert manifest_path.read_bytes() == manifest_before
    assert file_sha256(rtplan_path) == plan_before


@pytest.mark.parametrize("change", ["gantry", "jaw", "mlc", "unexpected_field"])
def test_reconstructed_binding_still_rejects_changed_plan_geometry(
    reconstructed_workspace, change
):
    workspace, rtplan_path, ct_path, manifest_path, manifest = reconstructed_workspace
    config = public_default_calculation_config()
    persist_rectangular_manifest_paths(
        manifest=manifest,
        prepared_segments=preflight_rectangular_segments(
            manifest=manifest, case_root=workspace
        ),
        manifest_path=manifest_path,
        calculation_geometry_sha256=config.semantic_sha256,
        calculation_tally_geometry_sha256=config.tally_geometry_sha256(),
    )
    if change == "unexpected_field":
        manifest["segments"][0]["unexpected_rtplan_field"] = True
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        plan = pydicom.dcmread(rtplan_path)
        cp = plan.BeamSequence[0].ControlPointSequence[0]
        if change == "gantry":
            cp.GantryAngle = 11.0
        else:
            position = cp.BeamLimitingDevicePositionSequence[0 if change == "jaw" else 2]
            position.LeafJawPositions[0] = -21.0
        plan.save_as(rtplan_path)

    with pytest.raises(
        ValueError,
        match="Frozen RT Plan segment geometry does not match the prepared manifest",
    ):
        validate_full_plan_context(
            rtplan_path=rtplan_path,
            workspace_root=workspace,
            ct_reference_path=ct_path,
        )


@pytest.mark.parametrize(
    "field", ["calculation_geometry_sha256", "calculation_tally_geometry_sha256"]
)
def test_rtdose_still_rejects_calculation_metadata_changed_after_sumtally(
    tmp_path, field
):
    workspace, files = write_workspace(tmp_path)
    manifest_path = workspace / "segments" / "segment_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    config = public_default_calculation_config()
    manifest["segments"][0].update({
        "calculation_geometry_sha256": config.semantic_sha256,
        "calculation_tally_geometry_sha256": config.tally_geometry_sha256(),
    })
    rewrite_sumtally_manifest_digests(workspace, manifest)
    manifest["segments"][0][field] = "0" * 64
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    template = tmp_path / "template.dcm"
    ct = tmp_path / "CT.dcm"
    write_dicom(template, modality="RTDOSE")
    write_dicom(ct)

    with pytest.raises(ValueError, match="does not match Sumtally Generate evidence"):
        prepare_rtdose(
            workspace_root=workspace,
            paths=paths(),
            paths_config={},
            template_dicom=template,
            ct_reference_dicom=ct,
            phits_out=files["phits_out"],
            command_argv=["prepare"],
        )
