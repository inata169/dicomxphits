"""Synthetic retained tallies and fake external runners only."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pydicom
import pytest

from dicomxphits.gantry_geometry import (
    CURRENT_GANTRY_GEOMETRY_CONTRACT,
    GANTRY_GEOMETRY_CONTRACT_FIELD,
)
from dicomxphits.phits_terminal_evidence import (
    OPENMP_335,
    OPENMP_337,
    PHASE,
    STACK_OVERFLOW,
    capture_terminal_evidence,
)
from dicomxphits.prepare_3dcrt_workspace import ExternalToolPaths, write_libpath
from dicomxphits.research_partial_rtdose import (
    LEGACY_SCHEMA, SCHEMA, ExportInputs, OUTPUT_DIRECTORY, RECEIPT, export, preview, verify,
)
from dicomxphits.research_partial_tally import has_partial_tally_candidate
from dicomxphits.run_segments import run_segments
from dicomxphits.safe_output import WorkspaceOutputGuard
from dicomxphits.segment_retry import digest_object
from dicomxphits.workspace_recovery import validate_segment_execution_for_downstream
from test_phits_live_observation import header, tally
from test_prepare_rtdose import write_coordinate_rtdose, write_dicom, write_workspace
from test_research_geometry_recovery_evidence import snapshot


_FINAL_BATCH = "bat[ 4] ncas = 40. : date = 2000-01-01 : time = 10h 30m 11s\n"
_FINAL_WORKERS = [f"OpenMP FINALIZE {worker}/ 10 @ IP(MPI)= 0\n" for worker in range(10, 0, -1)]
_FINAL_STDOUT = _FINAL_BATCH + "".join(_FINAL_WORKERS)
_SUMMARY = Path("analysis/segment_execution_summary.json")


def case(tmp_path, *, damage=None, exit_code=STACK_OVERFLOW, stdout="", stderr="",
         phits_version="3.37", executable_name=None):
    root, _ = write_workspace(tmp_path, number_of_fractions=3)
    manifest_path = root / "segments/segment_manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest[GANTRY_GEOMETRY_CONTRACT_FIELD] = CURRENT_GANTRY_GEOMETRY_CONTRACT
    segment = manifest["segments"][0]
    segment["phits_input_path"] = "segments/seg_b0001_s0000/phits.inp"
    manifest_path.write_text(json.dumps(manifest))
    primary = segment["expected_output_path"]
    pdd = str(Path(primary).with_name("deposit-pdd.out").as_posix())
    dose_header = header(False).replace("dose.out", primary)
    pdd_header = dose_header.replace(primary, pdd).replace("axis = xy", "axis = z")
    pdd_header = pdd_header.replace("nx = 2", "nx = 1").replace("ny = 2", "ny = 1")
    (root / segment["phits_input_path"]).write_text(
        "$OMP = 10\n[ Parameters ]\n infl:{libpath.inp}\n icntl = 0\n maxcas = 10\n maxbch = 4\n"
        f"[ T-Deposit ]\n{dose_header}[ T-Deposit ]\n{pdd_header}[ E N D ]\n"
    )
    for name in ("phits_generation_summary.json", "public_preparation_workspace_summary.json"):
        (root / "analysis" / name).write_text('{"synthetic": true}')
    for name in ("sumtally_generation_summary.json", "sumtally_execution_summary.json"):
        (root / "analysis" / name).unlink()
    shutil.rmtree(root / "sumtally")
    (root / primary).unlink()

    tools = tmp_path / "fake-tools"
    tools.mkdir()
    exe_name = executable_name or (OPENMP_337 if phits_version == "3.37" else OPENMP_335)
    exe = tools / exe_name
    converter = tools / "synthetic-converter.exe"
    for file in (exe, converter):
        file.write_text("synthetic identity, never executed")
    paths = ExternalToolPaths(str(tools), str(exe), str(converter))
    write_libpath(root, phits_root_folder=str(tools))
    ct, template = tmp_path / "ct.dcm", tmp_path / "template.dcm"
    write_dicom(ct)
    write_dicom(template, modality="RTDOSE")
    inputs = ExportInputs(paths, root / "RTPLAN.dcm", ct, template)
    dose_raw = tally(histories=3, phits_version=phits_version).replace(b"file = dose.out", f"file = {primary}".encode())
    error_version = "3.35" if damage == "mixed_error_version" else phits_version
    error_raw = tally("error", histories=3, phits_version=error_version).replace(b"file = dose.out", f"file = {primary}".encode())
    dose_raw = dose_raw.replace(b"# istdev = 2", b"# istdev = 1")
    error_raw = error_raw.replace(b"# istdev = 2", b"# istdev = 1")
    if damage == "different_weight":
        error_raw = error_raw.replace(b"# resc2 = 3", b"# resc2 = 4")

    def fake_segment(command, **kwargs):
        staged = Path(kwargs["cwd"])
        (staged / primary).write_bytes(dose_raw)
        (staged / primary).with_name("deposit-target-3D_err.out").write_bytes(error_raw)
        restart = dose_raw.split(b"# Information for Restart Calculation\n", 1)[1].decode()
        rows = "-1.5000E+00 -5.0000E-01 1.0 0.1\n-5.0000E-01 5.0000E-01 2.0 0.2\n"
        if damage == "truncated_pdd":
            rows = rows.splitlines()[0] + "\n"
        pdd_version = "3.35" if damage == "mixed_pdd_version" else phits_version
        pdd_msdl = "" if damage == "pdd_missing_msdl" else rf"msdl: {{\it calculated by \PHITS  {pdd_version}}}" + "\n"
        (staged / pdd).write_text(
            f"[ T-Deposit ]\n{pdd_header}#newpage:\n{pdd_msdl}{rows}# Information for Restart Calculation\n{restart}"
        )
        batch_count = 3 if damage == "short_run" else 4
        seed = "1" * 64 if damage == "wrong_seed" else "0" * 64
        version_line = ""
        if damage == "missing_phits_version":
            version_line = ""
        elif damage == "wrong_phits_version":
            version_line = "Version =  3.350\n"
        else:
            version_line = f"Version =  {phits_version}0\n"
        log = version_line + "".join(
            f"bat[ {index} ] ncas = {index * 10}.\n bitrseed = {seed}\n"
            for index in range(1, batch_count + 1)
        )
        if damage == "known_lost":
            log += "Number of lost particles = 1 / nlost = 1000\n"
        if damage == "input_error":
            log = "*** Error! Invalid PHITS input\n" + log
        if damage == "extra_tally":
            (staged / primary).with_name("extra.out").write_text("synthetic extra tally")
        (staged / "phits.out").write_text(log)
        if damage == "timeout":
            raise subprocess.TimeoutExpired(command, 1, output=stdout, stderr=stderr)
        if damage == "launcher_failure":
            raise OSError("synthetic launcher or controller failure")
        return subprocess.CompletedProcess(command, exit_code, stdout, stderr)

    if damage in ("timeout", "launcher_failure"):
        with pytest.raises(subprocess.TimeoutExpired if damage == "timeout" else OSError):
            run_segments(workspace_root=root, paths=paths, runner=fake_segment)
        return root, inputs, None, manifest, json.loads((root / _SUMMARY).read_text())
    result = run_segments(workspace_root=root, paths=paths, runner=fake_segment)
    staging = result["segments"][0]["retained_staging"]["staging_directory"]
    return root, inputs, staging, manifest, result


def runners(calls, *, stop=False):
    def fake_sumtally(command, **kwargs):
        calls.append("sumtally")
        assert "icntl = 13" in kwargs["stdin"].read()
        directory = Path(kwargs["cwd"])
        weights = (directory / "sumtally.inp").read_text()
        assert "isumtally = 2" in weights and "sumfactor = 100" in weights
        (directory / "deposit-target-3D_sum.out").write_text("[ T-Deposit ]\n" + header())
        (directory / "phits.out").write_text("synthetic aggregation companion\n")
        return subprocess.CompletedProcess(command, 0, "", "")

    class FakeConverter:
        returncode = 12 if stop else 0

        def communicate(self, input):
            lines = input.splitlines()
            assert lines[6:8] == ["2", "3"]
            dose = Path(lines[3]).with_suffix(".dcm")
            write_coordinate_rtdose(dose)
            dataset = pydicom.dcmread(dose)
            dataset.NumberOfFrames = dataset.Rows = dataset.Columns = 2
            dataset.PixelSpacing = [10, 10]
            dataset.GridFrameOffsetVector = [0, 10]
            dataset.PixelData = np.arange(8, dtype=np.uint16).tobytes()
            dataset.save_as(dose)
            return "synthetic", None

    def fake_converter(*args, **kwargs):
        calls.append("converter")
        return FakeConverter()

    return {"sumtally_runner": fake_sumtally, "converter_runner": fake_converter}


def test_confirmed_export_uses_only_saved_statistics_and_reopens(tmp_path):
    root, inputs, staging, manifest, failed = case(tmp_path)
    before = snapshot(root)
    frozen = preview(root, staging, inputs)
    assert snapshot(root) == before
    assert frozen["plan"]["snapshot"]["saved_batches"] == 3
    calls = []
    receipt = export(root, staging, inputs, expected_digest=frozen["plan_digest"],
                     acknowledge_research_only=True, **runners(calls))
    assert calls == ["sumtally", "converter"]
    assert all((root / path).read_bytes() == data for path, data in before.items())
    assert verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference) == receipt
    dose_path = root / receipt["rtdose"]["path"]
    dose = pydicom.dcmread(dose_path)
    assert dose.DoseComment == "RESEARCH ONLY - PARTIAL PHITS 3/4"
    assert dose.DoseUnits == "GY" and dose.DoseSummationType == "PLAN"
    assert float(dose.DoseGridScaling) == 0.125
    assert np.array_equal(dose.pixel_array, np.arange(8).reshape(2, 2, 2).transpose(1, 0, 2)[:, :, ::-1])
    assert dose.ReferencedRTPlanSequence[0].ReferencedSOPInstanceUID == manifest["plan_uid"]
    assert str(root) not in json.dumps(receipt)
    with pytest.raises(ValueError):
        validate_segment_execution_for_downstream(root, manifest, failed)

    dose.DoseComment = "altered"
    dose.save_as(dose_path)
    with pytest.raises(ValueError, match="missing or changed"):
        verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference)


@pytest.mark.parametrize("damage", ["short_run", "wrong_seed", "known_lost",
                                   "different_weight", "truncated_pdd", "extra_tally",
                                   "mixed_error_version", "mixed_pdd_version",
                                   "pdd_missing_msdl", "missing_phits_version",
                                   "wrong_phits_version"])
def test_ineligible_snapshot_is_read_only(tmp_path, damage):
    root, inputs, staging, _, _ = case(tmp_path, damage=damage)
    before = snapshot(root)
    with pytest.raises(ValueError):
        preview(root, staging, inputs)
    assert snapshot(root) == before


@pytest.mark.parametrize("code", [7, 0xC0000005])
def test_bound_finalization_allows_different_nonzero_exits(tmp_path, code):
    root, inputs, staging, manifest, failed = case(tmp_path, exit_code=code, stdout=_FINAL_STDOUT)
    assert has_partial_tally_candidate(failed)
    frozen = preview(root, staging, inputs)
    saved = frozen["plan"]["snapshot"]
    assert (saved["saved_batches"], saved["planned_batches"], saved["exit_code"]) == (3, 4, code)
    assert saved["failure_evidence"] == {
        "route": "bound_post_batch", "phase": PHASE,
        "terminal_evidence": failed["segments"][0]["terminal_evidence"],
    }
    assert all(log["sha256"] for log in saved["failure_evidence"]["terminal_evidence"]["logs"].values())
    calls = []
    receipt = export(root, staging, inputs, expected_digest=frozen["plan_digest"],
                     acknowledge_research_only=True, **runners(calls))
    assert receipt["schema_version"] == SCHEMA
    assert calls == ["sumtally", "converter"]
    assert verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference) == receipt
    with pytest.raises(ValueError):
        validate_segment_execution_for_downstream(root, manifest, failed)
    stdout = root / failed["segments"][0]["terminal_evidence"]["logs"]["stdout"]["path"]
    stdout.write_bytes(stdout.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="changed while being read"):
        verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference)


@pytest.mark.parametrize("stdout,stderr,code", [
    ("", "", 7),
    (_FINAL_BATCH + "".join(_FINAL_WORKERS[:-1]), "", 7),
    ("".join(_FINAL_WORKERS) + _FINAL_BATCH, "", 7),
    (_FINAL_STDOUT + _FINAL_WORKERS[0], "", 7),
    (_FINAL_STDOUT.replace("40.", "30."), "", 7),
    (_FINAL_STDOUT, "Fatal transport error\n", 7),
    (_FINAL_STDOUT, "unrecognized diagnostic\n", 7),
    (_FINAL_STDOUT, "", 0xC000013A),
])
def test_unproven_terminal_sequence_cannot_offer_export(tmp_path, stdout, stderr, code):
    root, inputs, staging, _, failed = case(tmp_path, exit_code=code, stdout=stdout, stderr=stderr)
    assert not has_partial_tally_candidate(failed)
    assert "terminal_evidence" not in failed["segments"][0]
    with pytest.raises(ValueError, match="lacks an eligible exit"):
        preview(root, staging, inputs)
    assert not (root / OUTPUT_DIRECTORY).exists()


@pytest.mark.parametrize("damage", ["known_lost", "input_error", "wrong_seed", "short_run"])
def test_console_sequence_cannot_override_inconsistent_staging(tmp_path, damage):
    root, inputs, staging, _, _ = case(tmp_path, damage=damage, exit_code=7, stdout=_FINAL_STDOUT)
    with pytest.raises(ValueError):
        preview(root, staging, inputs)
    assert not (root / OUTPUT_DIRECTORY).exists()


@pytest.mark.parametrize("damage", ["timeout", "launcher_failure"])
def test_controller_failures_do_not_record_a_native_exit(tmp_path, damage):
    root, inputs, _, _, failed = case(tmp_path, damage=damage, exit_code=7, stdout=_FINAL_STDOUT)
    assert failed["stage_status"] == "gate_failed"
    assert not has_partial_tally_candidate(failed)
    assert "terminal_evidence" not in failed["segments"][0]
    with pytest.raises(ValueError, match="one failed active segment"):
        preview(root, "analysis/.phits-segment-run-missing", inputs)


@pytest.mark.parametrize("change", ["remove_binding", "run_id", "stop", "stderr"])
def test_bound_logs_are_rechecked_before_launch(tmp_path, change):
    root, inputs, staging, _, failed = case(tmp_path, exit_code=7, stdout=_FINAL_STDOUT)
    frozen = preview(root, staging, inputs)
    record = failed["segments"][0]["terminal_evidence"]
    if change == "stderr":
        (root / record["logs"]["stderr"]["path"]).write_text("changed")
    else:
        if change == "remove_binding":
            del failed["segments"][0]["terminal_evidence"]
        elif change == "run_id":
            record["run_id"] = "another-run"
        else:
            segment = failed["segments"][0]
            failed["stop_control_enabled"] = True
            failed["stop_requested"] = {
                "request_id": "stop", "workspace_root": str(root), "run_id": failed["run_id"],
                "acknowledged_at": segment["started_at"],
                "acknowledged_elapsed_seconds": segment["started_elapsed_seconds"],
                "boundary_segment": {key: segment[key] for key in
                                     ("segment_id", "manifest_ordinal", "active_ordinal")},
            }
        (root / _SUMMARY).write_text(json.dumps(failed))
    calls = []
    error = "lacks an eligible exit|does not match the failed invocation|changed while being read"
    with pytest.raises(ValueError, match=error):
        export(root, staging, inputs, expected_digest=frozen["plan_digest"],
               acknowledge_research_only=True, **runners(calls))
    assert not calls and not (root / RECEIPT).exists()


def test_legacy_stack_overflow_receipt_can_be_verified_without_rewriting(tmp_path):
    root, inputs, staging, _, _ = case(tmp_path)
    frozen = preview(root, staging, inputs)
    receipt = export(root, staging, inputs, expected_digest=frozen["plan_digest"],
                     acknowledge_research_only=True, **runners([]))
    assert receipt["plan"]["snapshot"].pop("failure_evidence") == {
        "route": "recorded_stack_overflow", "phase": "unavailable",
    }
    receipt["schema_version"] = LEGACY_SCHEMA
    receipt["plan_digest"] = digest_object(receipt["plan"])
    del receipt["receipt_content_sha256"]
    receipt["receipt_content_sha256"] = digest_object(receipt)
    old_bytes = (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    (root / RECEIPT).write_bytes(old_bytes)
    assert verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference) == receipt
    assert (root / RECEIPT).read_bytes() == old_bytes


def test_confirmation_and_current_evidence_required_before_launch(tmp_path):
    root, inputs, staging, _, _ = case(tmp_path)
    frozen = preview(root, staging, inputs)
    calls = []
    with pytest.raises(ValueError, match="acknowledgement"):
        export(root, staging, inputs, expected_digest=frozen["plan_digest"],
               acknowledge_research_only=False, **runners(calls))
    inputs.template.write_bytes(inputs.template.read_bytes() + b" ")
    with pytest.raises(ValueError, match="evidence changed"):
        export(root, staging, inputs, expected_digest=frozen["plan_digest"],
               acknowledge_research_only=True, **runners(calls))
    assert not calls and not (root / OUTPUT_DIRECTORY).exists()


def test_interrupted_conversion_has_no_accepted_export_and_can_retry(tmp_path):
    root, inputs, staging, _, _ = case(tmp_path)
    frozen = preview(root, staging, inputs)
    with pytest.raises(ValueError, match="conversion"):
        export(root, staging, inputs, expected_digest=frozen["plan_digest"],
               acknowledge_research_only=True, **runners([], stop=True))
    assert not (root / RECEIPT).exists()
    assert preview(root, staging, inputs) == frozen
    export(root, staging, inputs, expected_digest=frozen["plan_digest"],
           acknowledge_research_only=True, **runners([]))
    (root / RECEIPT).write_bytes((root / RECEIPT).read_bytes() + b" ")
    with pytest.raises(ValueError, match="receipt is malformed or changed"):
        verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference)


@pytest.mark.parametrize("prefix,name,allowed", [
    (".sumtally-run-", "sumtally.inp", []),
    (".p2d-", "ct.dcm", ["sumtally"]),
])
def test_changed_tool_staging_copy_blocks_launch(tmp_path, monkeypatch, prefix, name, allowed):
    root, inputs, staging, _, _ = case(tmp_path)
    frozen = preview(root, staging, inputs)
    original = WorkspaceOutputGuard.copy_file

    def corrupt_copy(guard, source, destination, **kwargs):
        path = original(guard, source, destination, **kwargs)
        if path.name == name and any(part.startswith(prefix) for part in path.parts):
            path.write_bytes(path.read_bytes() + b"unexpected change")
        return path

    monkeypatch.setattr(WorkspaceOutputGuard, "copy_file", corrupt_copy)
    calls = []
    with pytest.raises(ValueError, match="private research export input changed"):
        export(root, staging, inputs, expected_digest=frozen["plan_digest"],
               acknowledge_research_only=True, **runners(calls))
    assert calls == allowed and not (root / RECEIPT).exists()


@pytest.mark.skipif(os.environ.get("DICOMXPHITS_TEST_TK") != "1", reason="requires a Tk desktop")
@pytest.mark.parametrize("inside,bound", [(True, False), (False, False), (True, True)])
def test_partial_export_button_displays_the_review_or_selection_error(tmp_path, monkeypatch, inside, bound):
    import sys
    import tkinter as tk
    from tkinter import filedialog

    from dicomxphits import gui, research_partial_rtdose
    from dicomxphits.gui_dialogs import GuiMessages
    from dicomxphits.gui_tool_profile import ToolProfileResolution

    workspace, inputs, staging, _, _ = case(
        tmp_path, exit_code=7 if bound else STACK_OVERFLOW, stdout=_FINAL_STDOUT if bound else "",
    )
    tool = inputs.tools
    profile = ToolProfileResolution(
        "custom", None, tool.phits_root_folder, tool.phits_root_folder,
        tool.phits_root_folder, tool.phits_executable_path, tool.phits2dicom_executable_path, (),
    )
    defaults = gui._base_default_values()
    defaults.update(profile.values(), workspace_root=str(workspace), rtplan_path=str(inputs.rtplan),
                    ct_reference_dicom=str(inputs.ct_reference), rtdose_template_dicom=str(inputs.template))
    monkeypatch.setattr(gui, "_default_values", lambda: defaults)
    monkeypatch.setattr(gui, "_browse_directories", lambda: {})
    monkeypatch.setattr(gui, "resolve_tool_profile", lambda _: profile)
    monkeypatch.setattr(filedialog, "askdirectory", lambda **_: str(workspace / staging if inside else tmp_path))
    monkeypatch.setattr(research_partial_rtdose, "export", lambda *a, **k: pytest.fail("unexpected export"))
    messages, failures = [], []

    def show(self, title, message, *, kind, confirm=False, accept="Yes", cancel="No"):
        messages.append((title, message, kind, confirm))
        self.parent.after_idle(self.parent.quit)
        return False

    monkeypatch.setattr(GuiMessages, "_show", show)
    original_mainloop = tk.Tk.mainloop

    def exercise(window):
        button = sys._getframe(1).f_locals["action_buttons"]["research_partial_export"]
        window.withdraw()
        window.report_callback_exception = lambda *error: (failures.append(error), window.quit())
        window.after(0, button.invoke)
        window.after(8000, window.quit)
        try:
            original_mainloop(window)
        finally:
            window.destroy()

    monkeypatch.setattr(tk.Tk, "mainloop", exercise)
    assert gui._build_gui() == 0
    assert not failures
    assert len(messages) == 1
    title, message, kind, confirm = messages[0]
    assert title == "Research partial tally RT Dose"
    assert confirm is inside
    if inside:
        assert kind == "warning" and "3/4 batches" in message
        assert ("OpenMP finalization was observed" if bound else "Recorded stack overflow") in message
    else:
        assert kind == "error" and "within the current workspace" in message


@pytest.mark.parametrize("damage", ["missing_phits_version", "wrong_phits_version"])
def test_post_batch_capture_rejects_unproven_phits_out_version(tmp_path, damage):
    root, inputs, staging, _, failed = case(tmp_path, damage=damage, exit_code=7, stdout=_FINAL_STDOUT)
    assert not has_partial_tally_candidate(failed)
    assert "terminal_evidence" not in failed["segments"][0]
    with pytest.raises(ValueError):
        preview(root, staging, inputs)


def test_capture_terminal_evidence_rejects_missing_or_wrong_phits_version(tmp_path):
    staged_input = tmp_path / "phits.inp"
    staged_input.write_text(
        "$OMP = 2\n[ Parameters ]\n maxcas = 10\n maxbch = 1\n[ T-Deposit ]\n"
        + header(False),
        encoding="utf-8",
    )
    stdout_text = "bat[ 1] ncas = 10.\nOpenMP FINALIZE 1/ 2 @ IP(MPI)= 0\nOpenMP FINALIZE 2/ 2 @ IP(MPI)= 0\n"
    stdout_path = tmp_path / "stdout.txt"
    stderr_path = tmp_path / "stderr.txt"
    stdout_path.write_bytes(stdout_text.replace("\n", os.linesep).encode("utf-8"))
    stderr_path.write_bytes(b"")
    phits_out = tmp_path / "phits.out"
    result = subprocess.CompletedProcess([OPENMP_337], 7, stdout_text, "")
    with WorkspaceOutputGuard(tmp_path) as guard:
        for text in ("bat[ 1] ncas = 10.\n", "Version = 3.350\n"):
            phits_out.write_text(text, encoding="utf-8")
            raw = phits_out.read_bytes()
            import hashlib
            retained = {
                "run_id": "run",
                "segment_id": "seg",
                "staging_directory": "analysis/.phits-segment-run-1",
                "missing_required_outputs": [],
                "outputs": [{
                    "output_path": "phits.out",
                    "path": "phits.out",
                    "size": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }],
            }
            assert capture_terminal_evidence(
                tmp_path, staged_input, "dose.out", OPENMP_337,
                {"OMP_NUM_THREADS": "2"}, result, retained, stdout_path, stderr_path, guard,
            ) is None
        phits_out.write_text("Version =  3.370\n", encoding="utf-8")
        raw = phits_out.read_bytes()
        import hashlib
        retained = {
            "run_id": "run",
            "segment_id": "seg",
            "staging_directory": "analysis/.phits-segment-run-1",
            "missing_required_outputs": [],
            "outputs": [{
                "output_path": "phits.out",
                "path": "phits.out",
                "size": len(raw),
                "sha256": hashlib.sha256(raw).hexdigest(),
            }],
        }
        assert capture_terminal_evidence(
            tmp_path, staged_input, "dose.out", OPENMP_335,
            {"OMP_NUM_THREADS": "2"}, subprocess.CompletedProcess([OPENMP_335], 7, stdout_text, ""),
            retained, stdout_path, stderr_path, guard,
        ) is None
        assert capture_terminal_evidence(
            tmp_path, staged_input, "dose.out", OPENMP_337,
            {"OMP_NUM_THREADS": "2"}, result, retained, stdout_path, stderr_path, guard,
        ) is not None


def test_new_preview_rejects_unexported_legacy_phits_335_workspace(tmp_path):
    root, inputs, staging, _, _ = case(tmp_path, phits_version="3.35")
    with pytest.raises(ValueError, match="PHITS 3.37"):
        preview(root, staging, inputs)


@pytest.mark.parametrize("route", ["legacy_stack_overflow", "post_batch"])
def test_previously_issued_phits_335_receipt_verifies_read_only(tmp_path, monkeypatch, route):
    import dicomxphits.research_partial_tally as rpt
    from dicomxphits.phits_observation_format import PHITS_VERSION_335

    is_post_batch = route == "post_batch"
    root, inputs, staging, _, _ = case(
        tmp_path,
        exit_code=7 if is_post_batch else STACK_OVERFLOW,
        stdout=_FINAL_STDOUT if is_post_batch else "",
        phits_version="3.35",
    )
    if is_post_batch:
        # Simulate a receipt issued under the historical PHITS 3.35 post-batch contract.
        summary_path = root / _SUMMARY
        summary = json.loads(summary_path.read_text())
        seg_result = summary["segments"][0]
        import hashlib
        stdout_path = Path(seg_result["stdout_log_path"])
        stderr_path = Path(seg_result["stderr_log_path"])
        phits_out_rec = next(
            o for o in seg_result["retained_staging"]["outputs"]
            if o["output_path"] == "phits.out"
        )
        stdout_bytes = stdout_path.read_bytes()
        stderr_bytes = stderr_path.read_bytes()
        seg_result["terminal_evidence"] = {
            "schema_version": "dicomxphits_phits_terminal_evidence_v1",
            "run_id": summary["run_id"],
            "segment_id": seg_result["segment_id"],
            "exit_code": 7,
            "runtime": {"maxcas": 10, "maxbch": 4, "threads": 10},
            "staging_directory": staging,
            "logs": {
                "stdout": {
                    "path": stdout_path.relative_to(root).as_posix(),
                    "size": len(stdout_bytes),
                    "sha256": hashlib.sha256(stdout_bytes).hexdigest(),
                },
                "stderr": {
                    "path": stderr_path.relative_to(root).as_posix(),
                    "size": len(stderr_bytes),
                    "sha256": hashlib.sha256(stderr_bytes).hexdigest(),
                },
                "phits_out": phits_out_rec,
            },
        }
        summary_path.write_text(json.dumps(summary))

    # Authorize export under a legacy 3.35 test double to obtain a previously issued receipt,
    # then restore normal 3.37 enforcement for verify().
    monkeypatch.setattr(rpt, "OPENMP_337", OPENMP_335)
    monkeypatch.setattr(rpt, "PHITS_VERSION_337", PHITS_VERSION_335)
    frozen = preview(root, staging, inputs)
    receipt = export(root, staging, inputs, expected_digest=frozen["plan_digest"],
                     acknowledge_research_only=True, **runners([]))
    monkeypatch.undo()

    if route == "legacy_stack_overflow":
        receipt["plan"]["snapshot"].pop("failure_evidence")
        receipt["schema_version"] = LEGACY_SCHEMA
        receipt["plan_digest"] = digest_object(receipt["plan"])
        del receipt["receipt_content_sha256"]
        receipt["receipt_content_sha256"] = digest_object(receipt)
        (root / RECEIPT).write_bytes(
            (json.dumps(receipt, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        )

    before_receipt = (root / RECEIPT).read_bytes()
    assert verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference) == receipt
    assert (root / RECEIPT).read_bytes() == before_receipt

    # Tampering a retained 3.35 log with 3.370 fails closed under verification.
    log_path = root / receipt["plan"]["snapshot"]["phits_log"]["path"]
    log_path.write_text(log_path.read_text().replace("3.350", "3.370"))
    with pytest.raises(ValueError):
        verify(root, rtplan=inputs.rtplan, ct_reference=inputs.ct_reference)


@pytest.mark.parametrize("route", ["stack_overflow", "post_batch"])
@pytest.mark.parametrize("tally_marker,one_space", [("3.37", False), ("3.371", True)])
def test_partial_tally_accepts_phits_3371_with_matching_or_2digit_msdl(
    tmp_path, route, tally_marker, one_space
):
    is_post_batch = route == "post_batch"
    root, inputs, staging, _, _ = case(
        tmp_path,
        exit_code=7 if is_post_batch else STACK_OVERFLOW,
        stdout=_FINAL_STDOUT if is_post_batch else "",
        phits_version="3.37",
    )
    staging_dir = root / staging
    phits_out = staging_dir / "phits.out"
    phits_out.write_text(
        phits_out.read_text(encoding="utf-8").replace("Version =  3.370", "Version =  3.371"),
        encoding="utf-8",
    )
    space = " " if one_space else "  "
    replacement_msdl = rf"msdl: {{\it calculated by \PHITS{space}{tally_marker}}}".encode("ascii")
    for name in ("deposit-target-3D.out", "deposit-target-3D_err.out", "deposit-pdd.out"):
        tally_path = staging_dir / "segments/seg_b0001_s0000" / name
        tally_path.write_bytes(
            tally_path.read_bytes().replace(rb"msdl: {\it calculated by \PHITS  3.37}", replacement_msdl)
        )
    # Rebind staging and summary digests to the authored 3.371 synthetic outputs.
    import hashlib
    summary_path = root / _SUMMARY
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    seg_result = summary["segments"][0]
    retained = seg_result["retained_staging"]
    for item in retained["outputs"]:
        out_path = staging_dir / item["output_path"]
        raw = out_path.read_bytes()
        item["size"] = len(raw)
        item["sha256"] = hashlib.sha256(raw).hexdigest()
        if item["output_path"] == "phits.out":
            seg_result["phits_out_sha256"] = item["sha256"]
            (root / "segments/seg_b0001_s0000/phits.out").write_bytes(raw)
            if is_post_batch:
                seg_result["terminal_evidence"]["logs"]["phits_out"] = dict(item)
    summary_path.write_text(json.dumps(summary), encoding="utf-8")

    frozen = preview(root, staging, inputs)
    assert frozen["plan"]["snapshot"]["saved_batches"] == 3
    if is_post_batch:
        assert frozen["plan"]["snapshot"]["failure_evidence"]["route"] == "bound_post_batch"


@pytest.mark.parametrize(
    "mismatch_kind",
    ["log_3370_vs_tally_3371", "dose_337_vs_err_3371", "primary_3371_vs_pdd_337", "unsupported_3380", "unsupported_33710"],
)
def test_partial_tally_rejects_337x_patch_mismatches_and_out_of_range_versions(tmp_path, mismatch_kind):
    import hashlib
    root, inputs, staging, _, _ = case(tmp_path, phits_version="3.37")
    staging_dir = root / staging
    seg_dir = staging_dir / "segments/seg_b0001_s0000"
    phits_out = staging_dir / "phits.out"
    if mismatch_kind == "log_3370_vs_tally_3371":
        for name in ("deposit-target-3D.out", "deposit-target-3D_err.out", "deposit-pdd.out"):
            p = seg_dir / name
            p.write_bytes(p.read_bytes().replace(rb"msdl: {\it calculated by \PHITS  3.37}", rb"msdl: {\it calculated by \PHITS 3.371}"))
    elif mismatch_kind == "dose_337_vs_err_3371":
        p = seg_dir / "deposit-target-3D_err.out"
        p.write_bytes(p.read_bytes().replace(rb"msdl: {\it calculated by \PHITS  3.37}", rb"msdl: {\it calculated by \PHITS  3.371}"))
    elif mismatch_kind == "primary_3371_vs_pdd_337":
        phits_out.write_text(phits_out.read_text().replace("Version =  3.370", "Version =  3.371"), encoding="utf-8")
        for name in ("deposit-target-3D.out", "deposit-target-3D_err.out"):
            p = seg_dir / name
            p.write_bytes(p.read_bytes().replace(rb"msdl: {\it calculated by \PHITS  3.37}", rb"msdl: {\it calculated by \PHITS  3.371}"))
    elif mismatch_kind == "unsupported_3380":
        phits_out.write_text(phits_out.read_text().replace("Version =  3.370", "Version =  3.380"), encoding="utf-8")
    elif mismatch_kind == "unsupported_33710":
        phits_out.write_text(phits_out.read_text().replace("Version =  3.370", "Version =  3.3710"), encoding="utf-8")

    summary_path = root / _SUMMARY
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    seg_result = summary["segments"][0]
    for item in seg_result["retained_staging"]["outputs"]:
        out_path = staging_dir / item["output_path"]
        raw = out_path.read_bytes()
        item["size"] = len(raw)
        item["sha256"] = hashlib.sha256(raw).hexdigest()
        if item["output_path"] == "phits.out":
            seg_result["phits_out_sha256"] = item["sha256"]
            (root / "segments/seg_b0001_s0000/phits.out").write_bytes(raw)
    summary_path.write_text(json.dumps(summary), encoding="utf-8")

    with pytest.raises(ValueError, match=r"PHITS log|Retained depth tally|pair-mismatch|unsupported-identity"):
        preview(root, staging, inputs)
