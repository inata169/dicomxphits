# dicomxphits GUI User Guide (v1.1.x)

For clinical medical physicists and fourth-year university students studying medical physics

The linked CT clipping preview described below is in v1.1.2; it is not
included in the historical v1.1.1 tag. The separate PHITS ROI statistics
window is also in v1.1.2 and is documented in the
[standalone guide](phits-roi-statistics.md).

> **Important**
> dicomxphits v1.1.x is a fixed-field 3D-CRT workflow for education and research. It is not for clinical commissioning, patient-specific QA, or treatment decisions. The GUI may be used only with appropriately authorized **non-patient phantom data**. IMRT, dynamic MLC delivery, and VMAT are outside its supported scope.

## 1. What the GUI does

dicomxphits prepares PHITS calculations from DICOM RT Plan and CT data, runs the explicit calculation stages, and converts the result to DICOM RT Dose. The GUI divides this workflow into five pages:

1. **CT2PHITS** converts the CT images into voxel data used by PHITS.
2. **Workspace** reads the RT Plan and generates fixed-field PHITS inputs.
3. **PHITS** runs the Monte Carlo calculation for each irradiation segment.
4. **Sumtally** combines the segment results with MU weighting.
5. **RTDOSE** converts the combined dose to DICOM RT Dose and corrects its patient coordinates.

The GUI deliberately keeps the external-tool stages separate. Each stage records a JSON summary and logs so that you can determine what ran, which inputs were used, and where a failure occurred.

The final GUI output is normally:

```text
<3D-CRT workspace>\sumtally\
  deposit-target-3D_sum_all_active_segments_totalfield.fixed.dcm
```

The RTDOSE page displays this exact final path as **Final DICOM
patient-coordinate output**. The same path remains recorded in
`coordinate_corrected_rtdose_output` within
`analysis/rtdose_conversion_execution_summary.json` for audit.

## 2. Supported scope

| Item | v1.1.x scope |
| --- | --- |
| Intended use | Education and research only |
| Operating system | Windows host |
| Python | 3.12 only; 3.11 and earlier and 3.13 and later are unsupported |
| Delivery type | Fixed-field 3D-CRT |
| Aperture boundary (built-in 6 MV default) | X and Y within -100.000 to +100.000 mm in collimator coordinates; width no greater than 200.000 mm (`20 × 20 cm²`, immutable) |
| Aperture boundary (CLI opt-in local VSM `40 cm`) | X and Y within -200.000 to +200.000 mm (`40 × 40 cm²`) only with validated `vsm_source_handoff_v1` >= `40.0 cm`; `RELATIVE` dose only (`GY` RTDOSE blocked and shown as `Blocked (RELATIVE)` in GUI existing-case inspection) |
| Largest centered square field | `20 × 20 cm²` (built-in public 6 MV) / `40 × 40 cm²` (opt-in local VSM) |
| Input | Non-patient phantom CT DICOM and RT Plan |
| Not supported | Patient data, IMRT, dynamic MLC, VMAT, clinical commissioning, or patient QA |

The workflow does not clip an aperture to make it fit. A plan outside the boundary is rejected.

## 3. Prerequisites

### Software

- Python 3.12 on Windows
- The dicomxphits repository
- A separately and legitimately obtained PHITS installation
- The RT-PHITS files supplied with that installation
- Tkinter, normally included with the Windows Python distribution

PHITS, RT-PHITS, and phits2dicom are not distributed with dicomxphits.

The standard profile expects this layout below the selected PHITS installation folder:

```text
<PHITS installation folder>\
├─ bin\phits_openmp_win.exe
└─ utility\RTphits\
   ├─ RTphits_win.bat
   ├─ data\HumanVoxelTable.data
   └─ bin\phits2dicom_win.exe
```

If your installation uses a different layout, select **Custom layout (advanced)** and provide each path explicitly.

### Input data

- A complete CT DICOM series for one phantom
- A DICOM RT Plan using the same Frame of Reference as that CT
- A fixed-field 3D-CRT plan
- Finite, positive MU for every active treatment beam; any SETUP beam must
  have finite, non-negative MU and is excluded from treatment dose

If the CT folder contains more than one series, identify the intended `SeriesInstanceUID` before starting.

### Output location

Create calculation workspaces outside the repository. Do not add real data, licensed PHITS files, or generated calculation results to Git.

## 4. Install and launch

Open PowerShell in the repository root. Do not launch the GUI from the Linux Dev Container terminal.

```powershell
py -3.12 --version
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\launchers\run_gui_venv.cmd
```

Confirm that the first command reports `Python 3.12.x`.

If the `py` launcher is unavailable, replace the first two commands only when `python --version` reports Python 3.12:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\launchers\run_gui_venv.cmd
```

The `.cmd` launcher adds the repository-local `.venv\Scripts` directory to the
GUI process PATH. It does not create the virtual environment or install
dependencies for you.

The equivalent `.\launchers\run_gui_venv.ps1` launcher may be used where local
PowerShell policy permits unsigned repository scripts. If a Download ZIP copy
produces `PSSecurityException` or a digital-signature error, do not weaken the
machine or organization execution policy; use `run_gui_venv.cmd` instead.

The bounded, human-reported Windows check completed after this launcher change
is recorded in [Windows GUI Launcher Validation -
2026-08-06](windows-gui-launcher-validation-2026-08-06.md). That record omits
external paths and results and is not clinical validation or a general Windows
compatibility claim.

## 5. One-time tool setup

1. Open **1 CT2PHITS** in the left sidebar.
2. Select **Tool settings • Show saved paths**.
3. For a normal installation, select **Standard PHITS 3.37-style layout**.
4. Under **PHITS installation folder**, select the top-level PHITS directory.
5. Confirm that **RTDOSE template** points to:

   ```text
   templates\phits2dicom_rtdose_template.dcm
   ```

6. Select **Validate and save setup**.
7. Setup is complete when the status reads `Ready — phits-3.37-windows`.
8. Select **Tool settings • Back to case setup**.

This setup validation checks required paths only. It does not run PHITS or another external tool.

For PHITS `3.37` output verification, `dicomxphits` accepts bounded `3.37x` patch-series markers (`Version = 3.37[0-9]` in `phits.out`, and `msdl: {\it calculated by \PHITS}` with `3.37` or `3.37[0-9]` in tallies) while enforcing exact raw-marker matching across paired files and failing closed on mixed patches or non-`3.37x` versions. Real PHITS `3.371` outputs have not yet been empirically verified here; verify one synthetic phantom run before long runs on `3.371`.

Stable tool paths, runtime preferences, HU conversion table selection (`data/HumanVoxelTable.data` default), CT material optimization preference (`none` default), and the most recent Browse locations may be saved. On launch, saved HU table and optimization preferences are revalidated and fall back safely to defaults when missing or invalid. The RT Plan, CT folder, case output, non-patient confirmation, and overwrite permission are never restored automatically.

### Continue an existing calculation after restart

Do not repeat Workspace Prepare or PHITS to reopen a calculated case.

1. On the first page, select **Open existing case…**.
2. Select the existing `*-3dcrt` workspace folder.
3. The GUI verifies the manifest, PHITS execution evidence, every active PHITS
   output, and its recorded SHA-256 without running an external tool.
4. In the standard PHITS layout, the GUI also checks the one corresponding
   `*-ct2phits` folder below the validated RT-PHITS `work` directory. If that
   handoff cannot be verified automatically, select its case folder once with
   **Select CT2PHITS workspace…**. Do not select the frozen plan, CT slice, and
   DATfiles separately.
5. Select **5 RTDOSE**, review the recovery explanation, then select
   **Create DICOM RT Dose**.

The GUI states which downstream stages are required. After confirmation, it
preserves conflicting Sumtally and RTDOSE files under
`<workspace>\recovery_history\`, then runs only the required suffix of
Sumtally Generate, Sumtally Run, RTDOSE Prepare, and RTDOSE Run. Workspace
Prepare and PHITS are disabled while the verified existing case is open. A
failure stops the sequence at that stage; it does not rerun PHITS.

## 6. Standard GUI workflow

### Step 1: CT2PHITS

Select **1 CT2PHITS**.

1. Under **RT Plan (source)**, select the non-patient phantom RT Plan.
2. Under **CT DICOM folder**, select the folder containing the corresponding CT series.
3. Review **CT2PHITS case output**.
   - In the standard profile, it is derived automatically below `<RT-PHITS root>\work\`.
   - The directory must not exist before the run.
4. If the CT folder contains multiple series, enter the intended UID in **Series UID (optional)** under Tool settings.
5. Normally, keep **HU table** at `data/HumanVoxelTable.data` and **Material optimization** at `none`. To use another `.data` table present directly inside `<RT-PHITS root>\data\` without renaming files inside RT-PHITS, choose it from **HU table** under Tool settings; for high-resolution multi-bin tables, select `prune_and_merge` under **Material optimization** so unused universes are pruned and identical compositions are merged by Sternheimer density bands (`<= 64` PEGS5 materials, exact cell densities retained).
6. Normally, keep the **Timeout (seconds)** default of `300`.
7. Select **I confirm non-patient phantom data**.
8. To retain only a manually chosen CT box, open **CT images / Clipping range…**.
   Inspect the linked Axial, Coronal, and Sagittal views; choose opposite
   corners in one view or edit the six inclusive source-index fields. Select
   **Apply** to use the box for this case. The GUI does not recognize a couch
   or remove unwanted material that remains inside the box.
9. Set the case-local **Coarse graining** fields if needed. X and Y must be
   the same positive integer; Z must be from 1 through 4. The default is
   `8 8 2`. At least one complete coarse voxel must fit on every axis.
10. Select **Run CT2PHITS**. If incomplete groups at the high end will be
    discarded, review the warning's retained bounds before continuing.
11. Review the Activity log and sidebar status. For a crop or non-default
    factors, the frontend verifies the grid and every material voxel against
    the frozen CT and selected conversion table before accepting the handoff.

After success, the GUI automatically hands these items to the next stage:

- **Frozen RT Plan**: the stable RT Plan snapshot copied into the CT2PHITS workspace
- **CT reference**: the selected reference slice from the CT series
- **CT2PHITS DATfiles**: the raw files produced by CT2PHITS

Confirm that the handoff status reads **Verified frozen handoff**. All downstream stages use the Frozen RT Plan, not the mutable source file.

### Step 2: Workspace

Select **2 Workspace**.

1. Choose the parent location for **3D-CRT workspace**.
   - **Browse…** proposes a new workspace name below the selected parent.
   - Keep it outside the repository.
2. Confirm that **Geometry mode** is `rectangular_3dcrt`.
3. Normally, leave **Machine config (optional)** empty. This selects the built-in public rectangular research model.
4. Leave **Calculation config (optional)** empty for the legacy 101 x 101 x 101,
   3 mm 3D tally. To prepare a different regular mesh, Browse to a valid v1
   calculation JSON. The selection applies only to the new workspace, is not
   saved in GUI settings, and does not change the PDD tally. See
   [Calculation Configuration](calculation-configuration.md).
5. For a first exercise, review the runtime controls and keep their defaults unless you have a specific reason to change them.

   | Setting | Default | Meaning |
   | --- | ---: | --- |
   | `maxcas` | 1,000,000 | Histories per batch |
   | `maxbch` | 10 | Number of batches |
   | OpenMP threads | 8 | Parallel threads for segment execution |

6. Select **Prepare workspace**.

PHITS does not run during this stage. dicomxphits validates the RT Plan, MU,
aperture, CT/RT coordinate relationship, and optional calculation mesh before
changing the workspace, then generates PHITS inputs for the plan segments.

Important outputs include:

```text
<workspace>\
├─ libpath.inp
├─ segments\segment_manifest.json
└─ analysis\
   ├─ phits_generation_summary.json
   └─ public_preparation_workspace_summary.json
```

### Step 3: PHITS

Select **3 PHITS**.

1. Confirm that **PHITS executable** points to the intended OpenMP executable.
2. Select **Run PHITS segments**.
3. Calculations may take a long time. Keep the GUI open and wait until the top status returns to `Ready`.
4. Confirm that the Activity log reports success and gives a summary path.

The runner follows the workspace manifest and executes every active segment. Sumtally cannot succeed until every required segment output is present.

> `$OMP = N` is official PHITS OpenMP syntax, not a comment. Do not remove the dollar sign from generated inputs.

### Step 4: Sumtally

Select **4 Sumtally**.

1. Select **Generate Sumtally**.
2. After generation succeeds, select **Run Sumtally**.
3. Confirm success for both actions in the Activity log.

Generate creates the aggregation inputs; Run executes the aggregation with PHITS.
The result is one MU-weighted `totalfield` covering all active treatment
segments. SETUP beams contribute neither weight nor `sumfactor`. Treatment
MU is applied once by Sumtally, producing one delivery of the selected Fraction
Group. The result is not a per-beam `beamMU` output.

### Step 5: RTDOSE

Select **5 RTDOSE**.

1. Confirm that **RTDOSE template** points to the public template.
2. **CT reference** is the read-only path handed forward from CT2PHITS.
3. Confirm that **phits2dicom executable** points to the correct Windows executable.
4. Select **Prepare RTDOSE**.
5. When the status becomes **Prepared** and the log says `Next: click Run RTDOSE`, select **Run RTDOSE**.
6. After completion, open `analysis/rtdose_conversion_execution_summary.json`.
7. Use the `.fixed.dcm` path recorded in `coordinate_corrected_rtdose_output` as the final output.

**Prepare RTDOSE** prepares and verifies the conversion inputs and evidence.
**Run RTDOSE** is the action that invokes phits2dicom and creates the DICOM
output. The GUI reports **Completed** only when the Prepare summary is bound to
the current Sumtally evidence and the Run summary records the exact current
Prepare-summary digest. Stale success summaries cannot enable **Run RTDOSE**.

Prepare also requires one unambiguous Fraction Group and its positive integer
`NumberOfFractionsPlanned`. The public-model base factor remains `1.0`; the
effective phits2dicom factor is that base multiplied once by the planned
fraction count, so the output represents
`course dose = dose per fraction * NumberOfFractionsPlanned`. Missing, invalid,
changed, or legacy fraction evidence returns the RTDOSE stage to regeneration
instead of silently assuming one fraction. Fraction scaling is performed by
the converter and is not applied later to final DICOM PixelData.

The final RT Dose is written with `DoseUnits = GY` and `DoseSummationType = PLAN`; its Frozen RT Plan reference and coordinates are checked. It is still research absolute dose for the defined public model and does not demonstrate agreement with a clinical machine.

## 7. How to confirm success

After each action, confirm all three:

1. The top status returns to `Ready`.
2. The sidebar status shows the stage as successful.
3. The **Activity log** reports success and gives the summary JSON path.

The main summaries are:

| Stage | Summary |
| --- | --- |
| Workspace | `analysis/public_preparation_workspace_summary.json` |
| PHITS | `analysis/segment_execution_summary.json` |
| Sumtally Generate | `analysis/sumtally_generation_summary.json` |
| Sumtally Run | `analysis/sumtally_execution_summary.json` |
| RTDOSE Prepare | `analysis/rtdose_conversion_prepare_summary.json` |
| RTDOSE Run | `analysis/rtdose_conversion_execution_summary.json` |

The summaries preserve traceability such as commands, major input and output paths, return codes, and file hashes.

## 8. Common problems

### Tool setup shows `Needs attention`

- Open **Tool settings**.
- Confirm that PHITS installation folder is the top-level PHITS directory.
- Check that the expected standard-layout files and folders exist.
- For a nonstandard installation, select **Custom layout (advanced)** and provide all four effective paths.
- Run **Validate and save setup** again.

### `Confirm that the CT and RT Plan describe non-patient phantom data`

Select **I confirm non-patient phantom data**. If the input contains patient data, stop the workflow.

### `CT2PHITS workspace must be new and must not exist`

Choose a new output name that does not yet exist. Do not delete or overwrite an earlier result merely to reuse its name.

### `workspace root already contains files`

Workspace Prepare is only for a new workspace. For a calculated workspace,
return to the first page and use **Open existing case…**. The guided recovery
action identifies and preserves only the conflicting downstream evidence; do
not repeat Workspace Prepare.

### A missing `sumtally_generation_summary.json` path is reported

Use **Open existing case…** and select the existing 3D-CRT workspace. If the
remaining Sumtally or RTDOSE evidence proves matching PHITS output SHA-256
values, the GUI offers **Create DICOM RT Dose** and rebuilds Sumtally without
PHITS transport. If those digests cannot be proved, the GUI stops rather than
guessing that existing PHITS files are valid.

### An action button is disabled

A required external-tool path may be unresolved, another stage may still be running, or the RTDOSE state may restrict the action. Review Tool settings, the top status, and the Activity log.

### The CT folder contains multiple series

Enter the intended `SeriesInstanceUID` under **Series UID (optional)**. The GUI does not recursively search for DICOM, so select the folder containing the intended series explicitly.

### RTDOSE already shows `Prepared`

For a new case that remains open in the same GUI process, do not repeat
Prepare; select **Run RTDOSE**. After a restart, use **Open existing case…** and
**Create DICOM RT Dose**. The GUI runs only RTDOSE Run when the current Prepare
evidence still validates.

### A stage failed and the cause is unclear

- Read the last error in the Activity log.
- Open the summary JSON path shown by the GUI.
- Review `failure_reason`, `return_code`, the recorded stdout/stderr log paths (for example, `stdout_path` and `stderr_path`), and the recorded input and output paths. Field names vary slightly by stage.
- If CT2PHITS timed out and `process_tree_termination_error` is not null, a human must confirm that no child process remains before reusing the external workspace.

### PHITS finished with `return_code: 0` but failed with `PHITS reported nonzero geometry diagnostics`

`dicomxphits` checks the three PHITS Category-I geometry diagnostic counters (`lost_particles`, `geometry_recovering`, and `unrecovered_errors`) in `phits.out` fail-closed. Even when PHITS exits with `return_code: 0`, any nonzero counter (including `geometry_recovering > 0`) causes the runner to reject the segment rather than publishing its tally output for Sumtally, while preserving the collected `phits_outputs\beam_XXXX_segment_YYYY\phits.out` and `analysis\segment_execution_summary.json` for inspection.

Do not manually copy files from temporary staging directories or edit `phits.out`, `segment_execution_summary.json`, or `segment_preflight.json` to bypass this gate:

1. On **3 PHITS**, select **Review saved geometry recovery…** and explicitly choose the retained directory directly under `analysis/.phits-segment-run-<id>`. The application does not search for a candidate or rerun PHITS.
2. Review the workspace, failed segment, all diagnostic counts and region-pair counts, final batch, and exact tally set. Eligibility requires exactly one geometry-failed segment, return code zero, zero lost and unrecovered counts, a positive recovering total matching the complete pair distribution, and final batch equal to prepared `maxbch`. Recovering counts have no acceptance cap; this is not a physics-validity claim. An `nlost` value does not authorize lost particles.
3. Enter a research-only reason without names, identifiers, or absolute paths, then explicitly confirm whether to continue. Cancel, closing the dialog, an empty reason, stale evidence, or invalid eligibility creates no receipt. Acceptance only publishes validated saved tallies and a new receipt; it launches no external tool.
4. Use **Re-read research acceptance** to verify the saved state. The PHITS status remains failed and a research-only notice appears on PHITS, Sumtally, and RTDOSE pages. Invoke **Generate Sumtally**, **Run Sumtally**, **Prepare RTDOSE**, and **Run RTDOSE** separately. Every stage checks the receipt again and records its SHA-256 and accepted segment in `research_exception`; DICOM attributes are unchanged by acceptance.

Only prospective runs with formal retained-staging invocation evidence are eligible. Historical records without it, prototype receipts, and manually edited records cannot be retrofitted. Acceptance does not recover deleted tallies. If acceptance is unavailable, no recalculation starts automatically. A separately chosen **Run incomplete segments…** action is the ordinary retry route when its existing evidence permits it. PHITS execution and retry refuse any artifact at the research-receipt path, even if malformed.

The same backend is available from the CLI (use a workspace-relative staging path):

```text
dicomxphits-accept-geometry-recovery --workspace-root <workspace> --preview --staging-directory analysis/.phits-segment-run-<id>
dicomxphits-accept-geometry-recovery --workspace-root <workspace> --apply --staging-directory analysis/.phits-segment-run-<id> --plan-digest <preview-digest> --acknowledge-research-only --reason "Reviewed saved recovery distribution for research"
dicomxphits-accept-geometry-recovery --workspace-root <workspace> --verify-only
```

The receipt at `analysis/research_geometry_recovery_acceptance.json` supplements the original evidence. Never zero diagnostic counts, relabel a failed execution as success, recompute hashes to hide an edit, or use the overwrite checkbox to authorize an exception. Output remains research-only: not for clinical use, commissioning, patient QA, or vendor certification.

### PHITS OpenMP failed after reporting the last batch

For an eligible single-segment fixed-field 3D-CRT case, the **3 PHITS** page
offers **Export partial tally as research RT Dose…**. Select the retained
staging directory for that invocation directly below `analysis`. The preview
shows the saved and planned batch counts, the original exit code, the
failure evidence, and the unavailable final geometry diagnostics. Export
requires a complete matching tally snapshot from exactly one batch before
the planned total, with its restart seed matching the start of the final
batch. Two forms of PHITS 3.37 Windows OpenMP evidence qualify:

- A recorded stack overflow (`0xC00000FD`) with the last batch reported.
- Another nonzero exit from the PHITS process, with stdout, stderr and
  `phits.out` bound to the same execution when it ended. The logs must
  show the last planned batch followed by finalization records for every
  configured OpenMP worker.

User stops, timeouts, launcher or controller failures, geometry errors
and contradictory or unrecognized diagnostics block the additional
route. Earlier runs with other exit codes require the terminal evidence
record. Existing stack-overflow receipts can still be verified.

Confirm the preview to aggregate the saved tally and create a research-only
DICOM RT Dose. The export runs Sumtally and phits2dicom and performs no new
particle transport. The PHITS stage stays failed. The ordinary output status
and files are preserved. The research DICOM and its provenance receipt are
under `research_partial_rtdose/`. On a reopened workspace, use
**Verify saved research RT Dose…** to validate the pair and show its location.

## 9. Using an existing CT2PHITS handoff

Normally, begin at Step 1. Use **Use an existing validated CT2PHITS handoff (advanced)** on the Workspace page only when you already have a validated handoff. Provide:

- Frozen RT Plan
- CT reference
- DATfiles

The existence of these paths alone is not enough. Use the unchanged handoff associated with the completed CT2PHITS summary.

## 10. Outside the GUI: GPR comparison

The five GUI pages end with the coordinate-corrected RT Dose. Gamma analysis with the external [GPR-comparing](https://github.com/inata169/GPR-comparing) project is not part of the GUI. If needed, follow **GPR-comparing Handoff** in the repository README and run it explicitly from the CLI.

The accepted historical reproduction setting is global 3%/3 mm with a 10% cutoff. The CLI default is 3%/2 mm, so do not omit the criteria when reproducing that evidence.

## 11. Learning guide

On your first run, trace the workflow rather than looking only at the final RT Dose.

| Physics or clinical concept | Where to inspect it |
| --- | --- |
| RT Plan beams, Control Points, and MU | `segments/segment_manifest.json` |
| Monte Carlo histories | `maxcas` and `maxbch` on the Workspace page |
| Parallel calculation | OpenMP threads and `$OMP` in generated inputs |
| Calculation of each irradiation segment | `segments/` and `segment_execution_summary.json` |
| MU-weighted dose aggregation | Sumtally summaries |
| DICOM coordinates and RT Plan reference | RTDOSE execution summary and the `.fixed.dcm` file |

The educational value of dicomxphits is that it exposes the relationship among DICOM, the field model, Monte Carlo transport, MU weighting, and DICOM RT Dose one stage at a time.

## 12. Minimum completion checklist

- [ ] Launched the GUI with Python 3.12
- [ ] Tool setup reports `Ready`
- [ ] Confirmed that the inputs are non-patient phantom data
- [ ] CT2PHITS reports **Verified frozen handoff**
- [ ] Workspace Prepare succeeded
- [ ] Every PHITS segment completed successfully
- [ ] Sumtally Generate and Run succeeded
- [ ] RTDOSE Prepare reached **Prepared**
- [ ] RTDOSE Run succeeded
- [ ] Located the `.fixed.dcm` recorded in the execution summary
- [ ] Did not use the output for a clinical decision or patient QA

## Related documentation

- [dicomxphits README](../README.md)
- [Workflow stages and gates](workflow_stages.md)
- [Manual smoke workflow](manual_smoke_workflow.md)
- [CT2PHITS frontend handoff](ct2phits-frontend-handoff.md)
- [Independent PHITS ROI statistics and desktop GUI](phits-roi-statistics.md)
- [GPR-comparing](https://github.com/inata169/GPR-comparing)
