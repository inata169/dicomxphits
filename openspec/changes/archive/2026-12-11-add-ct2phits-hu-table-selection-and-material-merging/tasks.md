## 0. Pre-Implementation Human Approval Gate
- [x] 0.1 Review and approve `proposal.md`, `design.md`, and delta specs (`specs/ct2phits-frontend/spec.md`, `specs/guided-gui-workflow/spec.md`) before modifying runtime source files or `openspec/specs/`.

## 1. Opt-In HU Conversion Table Selection (Frontend & CLI)
- [x] 1.1 Implement validated relative HU table path resolution (`validate_hu_table_relative_path` / helper) accepting `data/HumanVoxelTable.data` (default) or another regular non-symlink `.data` file directly under `<rtphits-root>/data/`, rejecting traversal, absolute paths, subdirectories, symlinks, quotes, newlines, and `CMD_ARGUMENT_METACHARACTERS`.
- [x] 1.2 Add `--hu-table` option to `dicomxphits-run-ct2phits` (`src/dicomxphits/run_ct2phits.py`), render the validated relative path into `ct2phits.inp`, pass the resolved table path to `verify_and_correct_ct_voxels()`, perform pre-run and post-run SHA-256 verification on the selected table, and record relative path + SHA-256 in `ct2phits_workspace_manifest.json`.
- [x] 1.3 Confirm `src/dicomxphits/ct_voxel_verification.py` handles arbitrary multi-bin synthetic `.data` tables without regression.

## 2. Prepared CT Material Pruning & Sternheimer Density-Band Merging (Plan A)
- [x] 2.1 Implement `src/dicomxphits/ct_material_optimization.py` with:
  - `CTvoxel.dat` fill-array parser supporting explicit integers and PHITS `nR` repeat notation to extract active universe IDs;
  - `CTuniverse.dat` and `CTmaterial.dat` parsers extracting cell density lines and canonical elemental composition keys;
  - `none`, `prune_only`, and `prune_and_merge` modes (preserving exact active universe IDs and exact per-cell densities while remapping `<mat_id>` to band-representative `MAT[rep_id]`, `rho < 0.05` gas band, `max_density_ratio = 1.50`, `max_density_span_g_cm3 = 0.20`);
  - `MAX_PREPARED_CT_MATERIALS = 64` fail-closed PEGS5 material-count guard and structured provenance report generation.
- [x] 2.2 Wire `ct_material_optimization` mode (`none` default) into `prepare_ct2phits_assets()` (`src/dicomxphits/ct2phits_datfiles.py`), keeping raw `DATfiles/` and `CTvoxel.inp` universe IDs untouched and surfacing `optimization_report` on `PreparedCt2PhitsSet` and `CtAssetSet` metadata.
- [x] 2.3 Expose `--ct-material-optimization {none,prune_only,prune_and_merge}` on `dicomxphits-run-ct2phits` (`src/dicomxphits/run_ct2phits.py`) and `dicomxphits-prepare-3dcrt-workspace` (`src/dicomxphits/prepare_3dcrt_workspace.py`), recording provenance in `ct2phits_execution_summary.json` and `phits_generation_summary.json`.

## 3. Non-useGS Transport Invariant
- [x] 3.1 Track `merged_density_scaling_active` and `use_gs_forbidden` in CT asset metadata (`src/dicomxphits/prepare_ct_calibration.py`) and assert fail-closed during PHITS runtime input rendering that `negs = 1` is active and `useGS` is absent whenever merged density scaling is used.

## 4. Guided GUI Workflow Integration
- [x] 4.1 Extend `src/dicomxphits/gui_tool_profile.py` to enumerate non-recursive regular non-symlink `*.data` candidate files directly under `<rtphits-root>/data/` while retaining `data/HumanVoxelTable.data` as the required baseline marker.
- [x] 4.2 Extend `src/dicomxphits/gui.py` with HU table and CT material optimization selectors, backward-compatible local settings persistence (`ct2phits_hu_table`, `ct_material_optimization`) with launch revalidation and safe default fallback, and non-shell CLI argument forwarding to CT2PHITS and 3D-CRT preparation.

## 5. Synthetic Tests, Documentation, and OpenSpec Completion
- [x] 5.1 Add synthetic unit and integration tests covering default compatibility, opt-in HU table validation and security rejections, `none`/`prune_only`/`prune_and_merge` behavior on synthetic multi-bin tables and repeat-syntax voxels, `MAX_PREPARED_CT_MATERIALS = 64` guard, non-`useGS` invariant, and GUI profile discovery + local settings persistence (without monkeypatching `os.name` or running external binaries).
- [x] 5.2 Update `docs/cli-reference.md` and `docs/gui-user-guide.md` documenting `--hu-table`, `--ct-material-optimization`, provenance fields, and safe GUI defaults.
- [x] 5.3 Run full repository checks (`python -m compileall src`, `python -m pytest -q -p no:cacheprovider`, `python tools/verify_public_tree.py`, `git diff --check`, `git status --short`), promote OpenSpec deltas into `openspec/specs/`, archive the change directory with `--strict` validation, and prepare completion report.

## Post-Implementation External Validation (Deferred Out-of-Repo Study)
- Perform out-of-repo PHITS 3.37 heterogeneous phantom verification comparing unmerged vs. `prune_and_merge` prepared CT materials under separate human authorization (not part of CI or public automated tests).
