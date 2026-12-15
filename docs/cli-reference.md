# CLI and Technical Reference

This document contains the detailed command-line examples and technical stage
contracts for dicomxphits. Start with the repository [README](../README.md) and
the [GUI User Guide](gui-user-guide.md) when using the guided Windows workflow.

The real-tool examples below use Windows PowerShell and placeholder paths
outside the repository. They require separately obtained licensed tools and an
explicitly confirmed non-patient phantom; they are not Dev Container commands.

## CT2PHITS Manual Clipping and Coarse Graining

Start with the `dicomxphits-run-ct2phits` command in the
[README](../README.md#ct2phits-frontend-adapter). Omit these optional arguments
to convert the full validated source volume with the `8 8 2` default:

- `--pixel-clipping NX_MIN NX_MAX NY_MIN NY_MAX` selects inclusive,
  one-based source columns and rows.
- `--slice-range FIRST LAST` selects inclusive positions in validated ascending
  physical-Z slice order, not DICOM InstanceNumber values.
- `--coarse-graining X Y Z` sets the number of source indices per output voxel.
  X and Y must be equal positive integers; Z must be from 1 through 4.
- `--hu-table RELATIVE_PATH` opts into an alternate regular, non-symlink
  `.data` HU conversion table located directly inside `<rtphits-root>/data/`
  (for example `data/MyTable.data` or `MyTable.data`). Omit it to use the
  unchanged public default `data/HumanVoxelTable.data`.
- `--ct-material-optimization {none,prune_only,prune_and_merge}` selects how
  prepared `CTmaterial.dat` and `CTuniverse.inp` are written while keeping raw
  `DATfiles/` and `CTvoxel.inp` universe IDs untouched (`none` default copies
  verbatim; `prune_only` drops unreferenced universes/materials; `prune_and_merge`
  prunes unused universes and merges identical-composition universes within
  Sternheimer density bands while preserving every cell's exact original mass
  density). Prepared `CTmaterial.dat` is fail-closed guarded at `64` materials,
  and merged density scaling enforces `negs = 1` without `useGS`.

Each selected axis must contain at least one complete group. Incomplete groups
at the high end are discarded and the requested and retained bounds are
recorded separately. Review the GUI warning before a guided conversion, or
review the CLI manifest and summary for the retained range. A crop or
non-default-factor result is accepted only after the output grid, material
definitions, and every voxel material match the frozen source CT and
conversion table. The source CT and RT Plan snapshots remain complete and
unchanged. The selected first slice supplies clipped phantom placement; the
full-series origin remains source evidence. No automatic couch segmentation
occurs: any unwanted object inside the box remains. See the
[GUI operating manual](instruction/_manual/gui-manual.en.md) for linked
Axial/Coronal/Sagittal selection.

The independent `run_phits_roi_stats_gui.bat` launcher and
`tools/phits_roi_stats.py` analyse a completed Sumtally case outside the guided
workflow. Their inputs, results, and report gates are documented in the
[PHITS ROI statistics guide](phits-roi-statistics.md).

## Non-Patient Phantom CT Water Replacement

Create a calculation-only derived CT series from an explicit whole-layer ROI
and a separate clean-water reference ROI:

This is an independent, manually invoked CLI. It is not a GUI action and is
not called automatically by the guided workflow or any CT2PHITS, workspace,
PHITS, Sumtally, or RTDOSE stage.

```powershell
dicomxphits-replace-ct-layer-with-water `
  --ct-dir "C:\outside-repo\phantom\source-ct" `
  --rtstruct "C:\outside-repo\phantom\RTSTRUCT.dcm" `
  --target-roi "Water_CC13_2cm" `
  --reference-roi "Water_reference" `
  --output-dir "C:\outside-repo\phantom\derived-water-ct" `
  --confirm-non-patient-phantom
```

The source CT and RTSTRUCT remain unchanged. The output is a new CT series with
new series and instance UIDs, JSON/text QC reports, and a comparison PNG. The
command fails closed on structural ambiguity and stops on QC warnings unless
the operator separately supplies `--accept-qc-warnings` after review. The
original RTSTRUCT is not rewritten and continues to reference the source CT.

See the complete ROI, pixel representation, QC, Monaco reassociation, and
CT2PHITS boundary in the
[Phantom CT Water Replacement Guide](phantom-ct-water-replacement.md).

## Prepare Workspace Adapter

The workspace adapter prepares the v1.1.x starting workspace:

```powershell
dicomxphits-prepare-3dcrt-workspace `
  --rtplan "C:\path\to\RTphits\work\case-id\RTPLAN.dcm" `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --phits-root-folder "C:\path\to\phits" `
  --phits-executable-path "C:\path\to\phits\bin\phits_openmp_win.exe" `
  --phits2dicom-executable-path "C:\path\to\phits\utility\RTphits\bin\phits2dicom_win.exe" `
  --maxcas 1000000 `
  --maxbch 10 `
  --omp-threads 8 `
  --calculation-config-path "C:\outside-repo\calculation.json" `
  --ct-datfiles-root "C:\path\to\RTphits\work\case-id\DATfiles" `
  --ct-reference-dicom "C:\path\to\RTphits\work\case-id\CT\CT000001.dcm" `
  --confirm-non-patient-phantom
```

The stage writes a strict segment manifest, `libpath.inp`, generated PHITS input
files, and `analysis/public_preparation_workspace_summary.json`. PHITS execution
is intentionally not performed by this adapter. Strict 3D-CRT segment manifest
and rectangular PHITS input generation use the built-in public research model
and package-owned helper code inside this repository. They do not require a
machine-config argument, private `scripts/` imports, vendor/facility inputs, or
the original IAEA files.

`--calculation-config-path` is optional. Omit it for the byte-compatible legacy
3D tally (`30.3 x 30.3 cm2`). A supplied file is validated before workspace mutation and is bound
to every active segment; it does not change the PDD tally. Actual segment and
Sumtally output mesh geometry remains authoritative for Sumtally and RTDOSE.

`--ct-material-optimization {none,prune_only,prune_and_merge}` is also supported
on `dicomxphits-prepare-3dcrt-workspace` (default `none`) so workflows prepared
from `--ct-datfiles-root` benefit from unused-universe pruning and Sternheimer
density-band PEGS5 merging (`<= 64` materials, non-`useGS` invariant enforced,
provenance recorded in `phits_generation_summary.json` under
`ct_material_optimization`) while raw `DATfiles/` stay unaltered.

`--vsm-source-dir` (with optional `--vsm-manifest-name`) opts into a locally
generated `vsm_source_handoff_v1` particle source (`s-type = 17`, `trcl = 4`,
`no_recycling`) instead of the built-in `s-type = 5` model. While the built-in
public 6 MV model remains locked to `20 x 20 cm2` (`[-100.000, +100.000] mm`),
a verified `40.0 cm`-capable local VSM combination authorizes exact-decimal
fixed-field apertures up to `40 x 40 cm2` (`[-200.000, +200.000] mm`, retaining
`leaf_depth_mm = 200.0 mm` as a documented research approximation). Local VSM
workspaces remain uncalibrated (`RELATIVE` Sumtally only; `DoseUnits = GY`
RTDOSE conversion and stale `8.7608E+11` factors fail closed), preserve
`validation_scope.unverified_boundaries` (including unverified `> 30 x 30 cm2`
measured dose, off-axis `r > 5 cm`, real Agility MLC, and non-clinical status),
and emit `tally_coverage_advisory` in `phits_generation_summary.json` without
mutating the default `30.3 x 30.3 cm2` tally when active apertures exceed it.

Run the generated active segments explicitly before Sumtally:

```powershell
dicomxphits-run-segments `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --phits-executable-path "C:\path\to\phits\bin\phits_openmp_win.exe"
```

The segment runner invokes the PHITS executable using PHITS's `file = ...`
launcher input contract and runs from the workspace root, so all generated
include paths resolve correctly. It reads the required `$OMP = N` directive
and passes `OMP_NUM_THREADS=N` to the direct OpenMP executable. Do not remove
the dollar sign or run a segment by changing the working directory to
`segments/<segment-id>`.

## Sumtally Adapter

The Sumtally adapters prepare and run one all-active-segments totalfield
Sumtally job:

```powershell
dicomxphits-generate-sumtally `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --phits-root-folder "C:\path\to\phits"

dicomxphits-run-sumtally `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --phits-executable-path "C:\path\to\phits\bin\phits_openmp_win.exe"
```

The generated Sumtally output is MU-weighted all-segments totalfield output. It
is not a per-beam `beamMU` output. Sumtally input and wrapper generation use
package-owned helper code and do not require private `scripts/` imports.

### Retained relative-error recovery

An unchanged workspace whose successful historical Sumtally Run recorded no
combined relative-error evidence may be eligible for bounded recovery from the
single retained staging directory produced by that same run. Preview is
read-only and requires both paths explicitly; it never searches for a staging
directory or starts PHITS, Sumtally, phits2dicom, or another external tool:

```powershell
dicomxphits-recover-sumtally-relative-error `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --staging-directory "C:\outside-repo\dicomxphits-work\case-id\.sumtally-run-0123456789abcdef"
```

After reviewing the returned `recovery_plan_sha256`, apply requires that exact
digest and revalidates the complete plan under the workspace execution lease:

```powershell
dicomxphits-recover-sumtally-relative-error `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --staging-directory "C:\outside-repo\dicomxphits-work\case-id\.sumtally-run-0123456789abcdef" `
  --apply `
  --expected-plan-sha256 "<sha256 returned by preview>"
```

Apply creates only the missing official `*_err.out` and the fixed supplemental
receipt `analysis/sumtally_relative_error_recovery_summary.json`, both new-only.
It does not rewrite the original summaries, dose, RTDOSE evidence, or retained
staging tree. The receipt authorizes only the existing explicit post-completion
Structure relative-error evaluation. It does not change Sumtally or RTDOSE
completion, clinical meaning, convergence, stopping, or patient-QA status.
Relocated workspaces, conflicting destinations, stale evidence, invalid
receipts, and arbitrary legacy repairs fail closed. Do not delete the retained
staging tree as part of this workflow.

## RTDOSE Adapter

The RTDOSE adapters prepare and run conversion for the preceding all-segments
totalfield Sumtally output:

```powershell
dicomxphits-prepare-rtdose `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --rtplan "C:\path\to\RTphits\work\case-id\RTPLAN.dcm" `
  --template-dicom "templates\phits2dicom_rtdose_template.dcm" `
  --ct-reference-dicom "C:\path\to\RTphits\work\case-id\CT\CT000001.dcm" `
  --phits-out "C:\outside-repo\dicomxphits-work\case-id\sumtally\phits.out"

dicomxphits-run-rtdose `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --phits2dicom-executable-path "C:\path\to\phits\utility\RTphits\bin\phits2dicom_win.exe"
```

`--template-dicom` must be a phits2dicom-compatible RTDOSE base template that
already contains the DICOM tags phits2dicom overwrites. The public tree includes
`templates/phits2dicom_rtdose_template.dcm`, a sanitized project-authored
RTDOSE template with dummy identity values and zeroed PixelData. Clinical RTDOSE
files that are missing required overwrite tags are rejected during prepare.
Official PHITS or RTphits sample files are not bundled in this repository.

`--rtplan` must identify the same frozen RT Plan used to prepare the 3D-CRT
workspace. The adapter verifies its SOP Instance UID, Frame of Reference, and
complete treatment-beam coverage against `segments/segment_manifest.json`.
It also verifies the complete frozen RT Plan file against the SHA-256 recorded
by the adjacent completed CT2PHITS workspace manifest. A legacy handoff without
that digest must reproduce the same segment geometry when rebuilt from the RT
Plan and the recorded sampling policy.

Referenced non-treatment beams such as `SETUP` are allowed only when the
manifest retains them as skipped, zero-segment-MU evidence; they are excluded
from active treatment coverage. The existing full-plan total and normalization
MU values continue to include every fraction-group referenced beam. Their
referenced beam meterset may be zero, but must be finite and nonnegative.
Only active treatment-segment MU contributes to Sumtally file weights and
`sumfactor`; complete MU totals must reconcile as active treatment MU plus
validated skipped non-treatment BeamMeterset. Template plan references are not
accepted as provenance.

Sumtally Generate and Sumtally Run record the canonical SHA-256 of that segment
manifest and the SHA-256 values of the generated PHITS wrapper and
`sumtally.inp`. Sumtally Run rejects a `--sum-input` override unless it resolves
to the wrapper recorded by Generate, and rejects either generated input when
its content has changed. Generate also records every active segment output and
all recursively resolved `infl` files consumed by the wrapper. Run verifies the
complete dependency set and every digest before PHITS launch. RTDOSE Prepare
requires the Generate and Run evidence to match. Sumtally Run also requires the
expected dose output to be newly created or byte-changed by that invocation,
records its SHA-256, and RTDOSE Prepare verifies that digest before copying the
dose and companion `phits.out` into `rtdose/DATfiles`.

The documented ImagePositionPatient title patch is applied only to those
private copies; Prepare records before/after source hashes and fails if either
upstream file changes. RTDOSE Run verifies both the unchanged upstream evidence
and the prepared-copy digests.

An older workspace changed by the historical in-place IPP title patch remains
reusable only when restoring the hash-bound segment T-Deposit title, including
the historical LF/CRLF normalization, exactly reproduces the Sumtally Run
SHA-256. Recovery bytes are used only for the private converter copy. Any
additional or ambiguous difference fails closed. An older successful handoff
without explicit mesh fields otherwise remains reusable when its segment
outputs and accepted Sumtally output match their recorded SHA-256 values and
contain one consistent mesh header. If reconstruction cannot be proven, rerun
Sumtally Generate and Sumtally Run before rerunning RTDOSE Prepare and Run.

Existing segment PHITS outputs remain reusable without PHITS transport only
when their manifest records the current
`dicomxphits_iec_gantry_mlcx_collimator_ct_accelerator_geometry_v5` contract
and every active segment records unambiguous zero values for PHITS Category-I
`Number of lost particles`, `Number of geometry recovering`, and
`Number of unrecovered errors`. Transport evidence with v4 or older, missing,
mixed, or ambiguous geometry provenance or geometry diagnostics requires a
newly prepared workspace and PHITS, Sumtally, and RTDOSE recalculation
regardless of recorded gantry, collimator, MLC, field, or CT FOV values.
Mirroring or relabeling only the final DICOM is not a repair for transport
performed with an obsolete geometry convention.

The v5 renderer excludes the complete transformed accelerator cell from the CT
wrapper. It does not crop the CT, apply an FOV threshold, change SAD/SSD, or
narrow the circumscribed source cone. The unchanged public
`8.7608E+11 source/MU` factor was explicitly reaccepted for v5 on 2026-08-31
from human-reviewed repository-safe evidence that the reference calibration
geometry was non-overlapping and transport-equivalent. That reacceptance did
not include an external PHITS dose comparison. A pre-v5 factor binding remains
stale and is rejected.

For a workspace with stale or factor-one weighted-average evidence, reopen it
with **Open existing case…** and select **Create DICOM RT Dose**. The contextual
confirmation lists the downstream stages and preserves old Sumtally/RTDOSE
files before replacement. Existing digest-bound segment PHITS outputs remain
reusable when the gantry-geometry rule above also passes; PHITS transport does
not need to be rerun solely for this normalization correction. Old Sumtally or
DICOM outputs must not be repaired with an empirical scale factor.

The adapter writes `phits2dicom.inp` as UTF-8 LF stdin content with
slash-normalized paths and records its SHA-256 during RTDOSE Prepare. RTDOSE Run
rejects the file if it changed before converter launch. Prepare also records
the SHA-256 of every file named by that input: the workspace template, CT
reference, staged Sumtally dose copy, and staged companion `phits.out`. Run
revalidates all four files immediately before conversion. The converter output
must also be new or have a changed SHA-256; a timestamp-only change fails before
plan-reference synchronization.

For PHITS `isumtally = 2`,
`X = F * sum((r_j / sum(r)) * X_j)`. The workflow uses active
treatment-segment MU as `r_j` and their sum as `F`, so the Sumtally result is
`sum(active_segment_mu * segment_dose_per_mu)` in `GY`. The approved
public-model `totfact_per_MU` is applied in each PHITS segment and the treatment
MU is applied once by Sumtally.

This Sumtally result is one delivery of the single accepted Fraction Group.
RTDOSE Prepare requires its positive integer `NumberOfFractionsPlanned`, keeps
the active-MU public-model base factor at `1.0`, and passes
`1.0 * NumberOfFractionsPlanned` to PHITS2DICOM exactly once. The generated
RTDOSE is therefore the PLAN course dose in `GY`. Its summaries record
`approved_public_model_totfact_per_mu_applied_in_phits`, the base factor,
fraction count, effective factor, equation, and frozen-plan binding. Missing,
invalid, ambiguous, or changed fraction evidence fails before converter
execution; the workflow does not multiply an already converted PixelData array.

After conversion, `dicomxphits-run-rtdose` synchronizes the output to
`DoseSummationType = PLAN` with exactly one reference to the validated frozen
RT Plan, then creates the accepted `.fixed.dcm` output next to the Sumtally
`.out` file. For the default workflow its path is
`<workspace>/sumtally/deposit-target-3D_sum_all_active_segments_totalfield.fixed.dcm`.
The execution summary records the exact path in
`coordinate_corrected_rtdose_output`.

This final output maps the supported PHITS tally `(y, z, reversed x)` bin-centre
layout to the DICOM patient grid through the frozen-plan isocenter and
`I + 10 * (-x, z, y)` millimetre mapping. The converter CT slice position is
compatibility metadata, not final placement evidence. Stored dose values and
`DoseGridScaling` are preserved. The final DICOM is reopened and its first,
centre, edge, and final voxel positions must match the bound tally geometry with
zero relative tolerance and `1e-6 mm` absolute component tolerance. The run
fails instead of accepting an output whose coordinate placement, PLAN
reference, or mesh evidence is missing.

This output is absolute dose only for the defined public education and research
reference model. It does not claim clinical commissioning, universal machine
`Gy/MU` accuracy, certification by a vendor, or agreement with a physical
Elekta unit.

## GPR-comparing Handoff

[GPR-comparing](https://github.com/inata169/GPR-comparing) remains an external
research tool and is not bundled. The public boundary can either record an
explicit knowledge-based skip when the tool is not configured, prepare the
exact external command, or execute it after checking that both RTDOSE inputs
use `GY` and share a `FrameOfReferenceUID`:

```powershell
dicomxphits-run-gpr-compare `
  --reference-rtdose "C:\outside-repo\reference-rtdose.dcm" `
  --evaluation-rtdose "C:\outside-repo\dicomxphits-work\case-id\sumtally\deposit-target-3D_sum_all_active_segments_totalfield.fixed.dcm" `
  --output-dir "C:\outside-repo\dicomxphits-work\case-id\gpr" `
  --gpr-root "C:\path\to\GPR-comparing" `
  --dd 3 `
  --dta 3 `
  --cutoff 10 `
  --execute
```

The handoff requires a fresh `run3d.json` from the external process and records
the gamma criteria and pass rate. The example explicitly selects global
`3% / 3 mm` with a `10%` cutoff to match the accepted historical GPR evidence.
The CLI defaults are `3% / 2 mm` with a `10%` cutoff, so criteria must not be
omitted when reproducing the accepted result. The handoff makes no
clinical-validity claim.

## Remote Linux Parallel Execution (Opt-In)

For high-statistics 3D-CRT studies on user-managed Linux workstations or
region-pinned private cloud VMs, two opt-in CLIs export a portable Linux
execution bundle and verify returned worker chunks fail-closed before host
`Sumtally` and `phits2dicom` RT Dose export:

```powershell
dicomxphits-prepare-linux-bundle `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id" `
  --output-dir "C:\outside-repo\linux-bundle" `
  --chunk-count 4 `
  --omp-threads 16 `
  --imp 1
```

Each exported bundle uses POSIX LF line endings, relative `infl:{...}`
includes, distinct positive 31-bit `rseed` values, isolated `run_XX/` output
folders, self-hashed `remote_linux_chunk_plan_manifest.json`, and the
standalone local-disk worker runner `run_phits_linux_chunk.py`. On each Linux
worker (local scratch disk only; network/FUSE mounts fail closed):

```bash
python3 run_phits_linux_chunk.py \
  --bundle-dir /path/to/linux-bundle \
  --chunk-id chunk_01 \
  --work-dir /tmp/phits_work \
  --output-root /path/to/returned_chunks \
  --phits-root /path/to/phits \
  --phits-executable /path/to/phits/bin/phits_lin_openmp
```

Return compact outputs (`phits.out`, tallies, and `chunk_execution_receipt.json`)
and verify them fail-closed on the host (`lost_particles == 0`,
`geometry_recovering == 0`, `unrecovered_errors == 0`, matching digests, and
uniform `[Importance]` per beam under v1 `isumtally = 2`):

```powershell
dicomxphits-ingest-linux-chunks `
  --plan-manifest "C:\outside-repo\linux-bundle\remote_linux_chunk_plan_manifest.json" `
  --returned-root "C:\outside-repo\returned_chunks" `
  --output-dir "C:\outside-repo\ingested_chunks" `
  --workspace-root "C:\outside-repo\dicomxphits-work\case-id"
```

Operators supply their own licensed Linux PHITS 3.37x runtime and remain
responsible for third-party access isolation, regional/export-control
residency, and confirmed non-patient inputs. Uncalibrated and local VSM
workspaces remain strictly `RELATIVE` only.

## Advanced and Maintenance Commands

`dicomxphits-prepare-ct-calibration` prepares the explicit CT calibration
workflow; it is not part of the normal guided case sequence.
`dicomxphits-fix-rtdose-coordinates` exposes the standalone RTDOSE coordinate
correction operation for controlled maintenance or investigation. The normal
RTDOSE Run stage performs its accepted correction handoff automatically.
