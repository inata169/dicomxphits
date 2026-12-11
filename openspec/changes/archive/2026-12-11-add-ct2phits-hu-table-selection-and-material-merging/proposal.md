# Change: Add Opt-In CT2PHITS HU Conversion Table Selection and Prepared CT Material Pruning/Merging

## Why

`dicomxphits` currently hardcodes `data/HumanVoxelTable.data` in
`src/dicomxphits/run_ct2phits.py` and `src/dicomxphits/gui_tool_profile.py`.
Users who wish to evaluate or apply an alternate HU conversion table present
in their local RT-PHITS `data/` directory (such as a higher-resolution
multi-bin table or a user-maintained local CT calibration table) must
manually rename or overwrite `data/HumanVoxelTable.data` inside their external
RT-PHITS installation, which is error-prone and leaves no auditable
provenance in workspace manifests or execution summaries.

In addition, high-resolution HU conversion tables (for example, 1,000-bin
tables) instruct `ct2phits_win.exe` to emit up to 1,000 distinct `MAT[...]`
blocks in `CTmaterial.dat`. Passing hundreds of distinct EGS5 (`negs = 1`)
materials directly into PHITS causes PEGS5 data generation to grow
prohibitively large and can fail at runtime, even though a given phantom or CT
volume references only a subset of universes and many active bins share
identical elemental composition differing solely in mass density.

## What Changes

- Preserve `data/HumanVoxelTable.data` as the unchanged public default across
  the CLI, workspace preparation, and GUI, and never bundle facility or
  third-party `.data` tables in this repository.
- Add opt-in HU conversion table selection (`--hu-table`) in
  `dicomxphits-run-ct2phits` and in the guided GUI workflow:
  - Accept only a validated relative path pointing to a regular, non-symlink
    `.data` file strictly inside `<rtphits-root>/data/` (rejecting traversal,
    absolute paths, symlinks, quotes, newlines, and `cmd.exe` metacharacters).
  - Render that validated relative path in `ct2phits.inp`, pass the selected
    table path to `verify_and_correct_ct_voxels()`, perform pre-run and
    post-run SHA-256 verification on the selected table, and record both the
    relative path and SHA-256 digest in `ct2phits_workspace_manifest.json` and
    `ct2phits_execution_summary.json`.
- Add opt-in prepared CT material optimization
  (`--ct-material-optimization {none,prune_only,prune_and_merge}`, defaulting
  to `none`) applied exclusively when writing prepared `CTmaterial.dat` and
  `CTuniverse.inp` in `prepare_ct2phits_assets()` (exposed through
  `dicomxphits-run-ct2phits`, `dicomxphits-prepare-3dcrt-workspace`, and the
  GUI) while leaving raw `DATfiles/` unmodified and keeping all `CTvoxel.inp`
  universe IDs unchanged:
  - `none` (default): preserve byte-for-byte legacy prepared behavior.
  - `prune_only`: remove universes unreferenced by `CTvoxel.dat` and their
    unreferenced `MAT[...]` blocks from prepared `CTuniverse.inp` and
    `CTmaterial.dat`.
  - `prune_and_merge`: prune unused universes, group active universes by exact
    canonical elemental composition, partition sorted densities within each
    composition group into contiguous Sternheimer density bands, select the
    member closest to each band's median density as the representative
    `MAT[rep_id]`, and preserve every active cell's exact original universe ID
    and exact original mass density in prepared `CTuniverse.inp` (remapping
    only the material reference ID).
- Enforce two fail-closed runtime safety guards:
  - Enforce `MAX_PREPARED_CT_MATERIALS = 64` on prepared `CTmaterial.dat` after
    optimization so oversized unmerged multi-bin tables fail cleanly with an
    actionable error before PHITS EGS5 execution.
  - Enforce a fail-closed non-`useGS` transport invariant during PHITS runtime
    input rendering whenever merged materials share a representative `[Material]`
    across multiple distinct cell densities, because PHITS EGS5 per-cell
    density scaling is valid under `negs = 1` without `useGS` whereas `useGS`
    requires uniform cell/material density.
- Extend backward-compatible local GUI settings (`dicomxphits.gui.local.json`)
  and tool-profile inspection to list regular non-symlink `*.data` candidates
  non-recursively inside `<rtphits-root>/data/`, remember the preferred HU
  table relative path and CT material optimization mode, revalidate on
  launch, and fall back safely to defaults when missing or invalid.

## Impact

- Affected specs:
  - `ct2phits-frontend` (modified: opt-in HU conversion table selection,
    prepared CT material optimization, PEGS5 material-count guard, non-`useGS`
    invariant, and provenance metadata)
  - `guided-gui-workflow` (modified: non-recursive `data/*.data` candidate
    discovery, HU table and optimization mode controls, and local preference
    persistence with safe fallback)
- Affected code & documentation (implementation deferred until human approval):
  - New helper module `src/dicomxphits/ct_material_optimization.py` (or
    equivalent focused module)
  - `src/dicomxphits/ct2phits_datfiles.py`
  - `src/dicomxphits/run_ct2phits.py`
  - `src/dicomxphits/prepare_3dcrt_workspace.py`
  - `src/dicomxphits/prepare_ct_calibration.py`
  - `src/dicomxphits/rectangular_phits_renderer.py` (invariant verification)
  - `src/dicomxphits/gui_tool_profile.py`
  - `src/dicomxphits/gui.py`
  - `docs/cli-reference.md` and `docs/gui-user-guide.md`
  - Synthetic unit/integration tests under `tests/`
- Non-regression:
  - Default CLI and GUI runs (`data/HumanVoxelTable.data`, optimization mode
    `none`) produce identical outputs to existing behavior.
  - Raw `DATfiles/` remain untouched audit evidence for every run.
