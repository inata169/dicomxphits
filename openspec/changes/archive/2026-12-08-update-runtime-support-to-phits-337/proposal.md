# Change: Update Runtime Support to PHITS 3.37

## Why

Upcoming `dicomxphits` development (including the planned local 6 MV FF virtual source model integration) standardizes runtime execution on PHITS 3.37 Windows OpenMP. Currently, PHITS 3.35 assumptions are hard-coded across the standard Windows tool profile (`bin/phits335_win_openmp.exe`), live observation identity and tally parsing (`Version = 3.350`, `msdl: {\it calculated by \PHITS  3.35}`), post-batch terminal evidence (`phits335_win_openmp.exe`), research partial-tally RT Dose export, post-completion Structure `r.err` semantics (`phits_3_35_sumtally_isumtally_2_relative_error_v1`), and standalone ROI statistics.

A bounded format check against PHITS 3.37 Windows OpenMP established three concrete runtime differences and invariants:
1. The standard Windows OpenMP executable name changed from `bin/phits335_win_openmp.exe` to `bin/phits_openmp_win.exe`.
2. `phits.out` reports `Version =  3.370`, and `[ T-Deposit ]` / Sumtally outputs print `msdl: {\it calculated by \PHITS  3.37}` (with two spaces before `3.37`).
3. The RT-PHITS relative layout (`utility/RTphits/RTphits_win.bat`, `utility/RTphits/data/HumanVoxelTable.data`, `utility/RTphits/bin/phits2dicom_win.exe`), OpenMP worker startup/finalization stdout lines, `batch.out` syntax, `[ T-Deposit ]` echoed fields, and `# Information for Restart Calculation` metadata block remain consistent with the existing parsers.

Because `bin/phits_openmp_win.exe` no longer embeds the version number in its filename, positive output identity verification and strict single-version pairing must be updated explicitly before PHITS 3.37 runs can be supported without silently breaking or weakening existing safety gates.

## What Changes

- Switch the standard Windows tool-profile layout from PHITS 3.35 (`phits-3.35-windows`, `bin/phits335_win_openmp.exe`) to PHITS 3.37 (`phits-3.37-windows`, `bin/phits_openmp_win.exe`), while keeping the RT-PHITS relative paths unchanged.
- Update live observation (`phits-live-observation`) to positively identify PHITS 3.37 Windows OpenMP (`bin/phits_openmp_win.exe`, `Version = 3.370` in `phits.out`, OpenMP worker identity, and `msdl: {\it calculated by \PHITS  3.37}` in primary 3D dose/error pairs), record versioned 3.37 parser identities, and reject mixed-version dose/error pairs.
- Update post-batch terminal evidence and research partial-tally RT Dose export (`research-partial-tally-rtdose`) so new PHITS 3.37 OpenMP invocations bind `bin/phits_openmp_win.exe` together with positive `Version = 3.370` in `phits.out` and `msdl: {\it calculated by \PHITS  3.37}` in retained tallies, while preserving read-only verification of previously issued PHITS 3.35 receipts without migration.
- Update post-completion Structure relative-error evaluation (`post-completion-structure-relative-error`) and standalone PHITS ROI statistics (`standalone-phits-roi-statistics`) to accept reviewed PHITS 3.37 Sumtally `isumtally=2` combined dose/error semantics (`phits_3_37_sumtally_isumtally_2_relative_error_v1`, `msdl: {\it calculated by \PHITS  3.37}`) alongside read-only verification of historical PHITS 3.35 combined pairs (`phits_3_35_sumtally_isumtally_2_relative_error_v1`, `msdl: {\it calculated by \PHITS  3.35}`), failing closed on mixed-version or unknown-version pairs.
- Keep all physics, geometry, `20 x 20 cm2` effective-aperture guard, DICOM coordinate semantics, and numerical `totfact_per_MU` (`8.7608E+11 source/MU`) unchanged; note explicitly that any PHITS 3.37 vs 3.35 numerical dose equivalence check for the built-in public 6 MV model remains a separate human-approved scientific verification.

## Impact

- Affected specs:
  - `guided-gui-workflow`
  - `phits-live-observation`
  - `research-partial-tally-rtdose`
  - `post-completion-structure-relative-error`
  - `standalone-phits-roi-statistics`
- Affected code (implementation deferred until proposal approval):
  - `src/dicomxphits/gui_tool_profile.py`, `src/dicomxphits/gui.py`
  - `src/dicomxphits/phits_observation.py`, `src/dicomxphits/phits_observation_format.py`
  - `src/dicomxphits/phits_terminal_evidence.py`, `src/dicomxphits/research_partial_tally.py`
  - `src/dicomxphits/structure_relative_error.py`
  - `tools/phits_roi_stats.py`, `tools/benchmark_live_observation.py`
  - Synthetic tests and user/developer documentation
- Non-goals:
  - Does not add local VSM source support (deferred to `add-local-6mv-vsm-source`).
  - Does not widen the `20 x 20 cm2` aperture guard (deferred to `extend-local-vsm-aperture-to-40cm`).
  - Does not alter `totfact_per_MU`, transport cutoffs, source spectra, or collimator geometry.
  - Does not run external PHITS executables in repository CI or automated tests.
