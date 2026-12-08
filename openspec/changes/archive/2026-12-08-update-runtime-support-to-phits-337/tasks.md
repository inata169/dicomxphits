## 1. Tool Profile and GUI Presentation
- [x] 1.1 Update `src/dicomxphits/gui_tool_profile.py` to define `STANDARD_WINDOWS_LAYOUT_ID = "phits-3.37-windows"` and `PHITS_EXECUTABLE_RELATIVE = Path("bin") / "phits_openmp_win.exe"`, preserving unchanged RT-PHITS relative paths and custom-layout fallback for legacy PHITS 3.35 settings.
- [x] 1.2 Update `src/dicomxphits/gui.py` labels and tool-profile messaging from PHITS 3.35 to PHITS 3.37 without weakening custom-layout or stage gating.

## 2. Live Observation and Format Parsing
- [x] 2.1 Update `src/dicomxphits/phits_observation.py` and `src/dicomxphits/phits_observation_format.py` to positively identify PHITS 3.37 Windows OpenMP (`bin/phits_openmp_win.exe`, `Version = 3.370`, `msdl: {\it calculated by \PHITS  3.37}`), introduce versioned 3.37 parser IDs, and reject mixed-version dose/error pairs.
- [x] 2.2 Update `tools/benchmark_live_observation.py` synthetic fixtures to align with PHITS 3.37 output markers.

## 3. Terminal Evidence and Research Partial-Tally Export
- [x] 3.1 Update `src/dicomxphits/phits_terminal_evidence.py` and `src/dicomxphits/research_partial_tally.py` to require `phits_openmp_win.exe` plus positive `Version = 3.370` in `phits.out` and matching `3.37` tally markers for new PHITS 3.37 captures/exports, while preserving read-only verification of previously issued PHITS 3.35 receipts without migration.

## 4. Post-Completion Structure r.err and Standalone ROI Statistics
- [x] 4.1 Update `src/dicomxphits/structure_relative_error.py` to record and validate `phits_3_37_sumtally_isumtally_2_relative_error_v1` (`msdl: {\it calculated by \PHITS  3.37}`), retain read-only support for saved `3.35` pairs, and fail closed on mixed-version pairs.
- [x] 4.2 Update `tools/phits_roi_stats.py` to validate both PHITS 3.37 and legacy PHITS 3.35 `isumtally=2` pairs strictly while rejecting mixed or unknown versions.

## 5. Synthetic Verification, Documentation, and OpenSpec Cleanup
- [x] 5.1 Add and update synthetic pytest coverage for standard PHITS 3.37 layout resolution, `3.37` live observation, mixed-version pair rejection, `3.37` post-batch/partial-tally export, legacy `3.35` receipt/pair read-only preservation, Structure `r.err`, and standalone ROI statistics.
- [x] 5.2 Update relevant documentation referencing PHITS 3.35 standard installation layout while keeping `totfact_per_MU` calibration history accurate.
- [x] 5.3 Run `python -m compileall src`, `python -m pytest -q -p no:cacheprovider`, `python tools/verify_public_tree.py`, and `git diff --check`, then promote accepted deltas to `openspec/specs/` and archive this change before completion handoff. (Note: OpenSpec CLI is not installed in this environment; manual structural review performed. Real PHITS 3.37 execution and 3.37 vs 3.35 numerical dose comparison remain outside this change.)
