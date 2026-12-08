# Design: Update Runtime Support to PHITS 3.37

## Context

`dicomxphits` previously bound its Windows runtime checks to PHITS 3.35 (`phits335_win_openmp.exe`, `Version = 3.350`, `msdl: {\it calculated by \PHITS  3.35}`). A bounded synthetic smoke check of PHITS 3.37 Windows OpenMP established:

- OpenMP executable path: `bin/phits_openmp_win.exe` (versionless filename).
- RT-PHITS layout: `utility/RTphits/RTphits_win.bat`, `utility/RTphits/data/HumanVoxelTable.data`, and `utility/RTphits/bin/phits2dicom_win.exe` are unchanged.
- `phits.out` version banner: `Version =  3.370` (parsed by `Version\s*=\s*(\S+)` as `"3.370"`).
- `[ T-Deposit ]` and Sumtally (`isumtally = 2`) output version marker: `msdl: {\it calculated by \PHITS  3.37}`.
- OpenMP worker stdout lines (`OpenMP PARALLEL PROCESS ...`, `bat[ ... ] ncas = ...`, `OpenMP FINALIZE ...`), `batch.out` structure, `[ T-Deposit ]` echoed fields, and `# Information for Restart Calculation` 6-line block match the existing PHITS 3.35 structures.

## Key Design Decisions

### 1. Standard Tool Profile and Custom Layout Preservation
- Update `STANDARD_WINDOWS_LAYOUT_ID` to `"phits-3.37-windows"` and `PHITS_EXECUTABLE_RELATIVE` to `Path("bin") / "phits_openmp_win.exe"`.
- Missing `bin/phits_openmp_win.exe` MUST fail standard-profile readiness even if `bin/phits_win.exe` (serial) or `bin/phits335_win_openmp.exe` is present.
- Legacy GUI settings compatibility: when flat saved settings point to a valid PHITS 3.37 standard folder, standard mode activates; when flat saved settings point to a valid custom layout (including an explicit user-configured PHITS 3.35 installation), they remain preserved in explicit custom-layout mode without silent rewriting.

### 2. Positive Version Identity Instead of Filename Trust
- Because `phits_openmp_win.exe` does not embed `337` in its filename, executable name alone MUST NOT establish PHITS 3.37 identity.
- **Live observation (`phits_observation.py`, `phits_observation_format.py`)**:
  - Require `Path(tool["executable"]) == Path(tool["root"]) / "bin/phits_openmp_win.exe"`, `Version = 3.370` in `phits.out`, complete OpenMP worker identity, and `msdl: {\it calculated by \PHITS  3.37}` in both dose and error tallies.
  - Add versioned live parser identifiers `phits-3.37-windows-openmp-xyz-xy-variance-v2` (and `phits-3.37-windows-openmp-xyz-xy-history-v1` where retained) while keeping historical 3.35 parser identifiers distinguishable.
- **Terminal evidence & research partial-tally export (`phits_terminal_evidence.py`, `research_partial_tally.py`)**:
  - For new PHITS 3.37 post-batch and partial-tally evidence, require `phits_openmp_win.exe` together with positive `Version = 3.370` in the bound `phits.out` log and `msdl: {\it calculated by \PHITS  3.37}` in the retained tally pair.
  - Continue read-only verification of previously issued PHITS 3.35 stack-overflow and post-batch receipts under their original contract without migrating stored receipts.

### 3. Strict Single-Version Pair Invariant & Legacy 3.35 Read-Only Compatibility
- Across live observation (`deposit-target-3D.out` + `_err.out`), post-completion Structure `r.err` (`structure_relative_error.py`), and standalone ROI statistics (`tools/phits_roi_stats.py`):
  - Supported T-Deposit `msdl:` markers are `msdl: {\it calculated by \PHITS  3.37}` (current) and `msdl: {\it calculated by \PHITS  3.35}` (legacy read-only).
  - Any dose/error pair MUST have identical PHITS version markers in both files. A mixed `3.35` / `3.37` pair MUST fail closed.
  - Sumtally combined pair semantics add `phits_3_37_sumtally_isumtally_2_relative_error_v1` while retaining read-only support for `phits_3_35_sumtally_isumtally_2_relative_error_v1`, binding each receipt/pair to its matched version.

### 4. Physics, Scope, and Calibration Boundary
- This change updates runtime tool identification and output format support only.
- It MUST NOT alter `public_beam_model.py`, `public_spectrum.py`, `public_aperture_guard.py`, `machine_config.py`, `rectangular_geometry.py`, `rectangular_phits_renderer.py`, `prepare_ct_calibration.py`, or `totfact_per_MU` (`8.7608E+11 source/MU`).
- Any PHITS 3.37 vs 3.35 numerical dose comparison for the built-in public 6 MV research model remains outside automated tests and requires separate human approval.
