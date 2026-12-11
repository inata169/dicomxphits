## MODIFIED Requirements

### Requirement: Existing DATfiles and Coordinate Handoff

The frontend SHALL pass the eight raw downstream DATfiles to
`validate_raw_ct2phits_datfiles()` and SHALL call
`prepare_ct2phits_assets()` without reimplementing HU calibration or coordinate
physics. It SHALL verify raw hashes stay unchanged during handoff. Generated
`CTtrans.dat` is inventory-only; preparation SHALL create `CTtrans.inp` and
the other five prepared assets, optionally applying material optimization to
prepared assets only.

#### Scenario: Valid downstream handoff

- **WHEN** all generated outputs and DICOM frame relationships pass validation
  with optimization mode `none`
- **THEN** the frontend records hashes for the eight raw DATfiles and six
  unmodified prepared assets and marks the stage completed

#### Scenario: Opt-in optimization during downstream handoff

- **WHEN** optimization mode `prune_only` or `prune_and_merge` is requested
- **THEN** raw `DATfiles/` hashes remain unaltered audit evidence while
  prepared `CTmaterial.dat` and `CTuniverse.inp` reflect the requested
  optimization, `CTvoxel.inp` preserves original universe IDs, and the summary
  records both raw and prepared hashes plus optimization provenance

#### Scenario: Raw files change during handoff

- **WHEN** any raw DATfile hash changes between validation and asset preparation
- **THEN** the frontend rejects the handoff and marks the stage failed

## ADDED Requirements

### Requirement: Opt-In HU Conversion Table Selection

`dicomxphits` SHALL keep `data/HumanVoxelTable.data` as the public default HU
table and MUST NOT bundle third-party or facility `.data` files. Callers MAY
specify `--hu-table` as a relative path to a regular non-symlink `.data` file
directly inside `<rtphits-root>/data/`. The frontend SHALL render that path into
`ct2phits.inp`, pass it to voxel verification, check pre/post SHA-256 hashes,
and record path and digest in the manifest.

#### Scenario: Default HU conversion table preserved

- **WHEN** `--hu-table` is omitted
- **THEN** the frontend uses `data/HumanVoxelTable.data`, writes that path into
  `ct2phits.inp`, records `ct2phits_input.hu_table_relative_path` and its
  SHA-256 digest, and maintains legacy output compatibility

#### Scenario: Explicit alternate `.data` table selected

- **WHEN** `--hu-table <name>.data` or `--hu-table data/<name>.data` points to
  a regular non-symlink file inside `<rtphits-root>/data/`
- **THEN** the frontend normalizes it to `data/<name>.data`, uses it for
  `ct2phits.inp`, voxel verification, and pre/post SHA-256 checks, and records
  its path and digest in `ct2phits_workspace_manifest.json`

#### Scenario: Invalid or escaping HU table path rejected

- **WHEN** `--hu-table` uses path traversal, escapes `<rtphits-root>/data/`,
  targets a symbolic link or non-`.data` file, or contains quotes, newlines, or
  `cmd.exe` metacharacters
- **THEN** the frontend rejects execution before workspace creation

#### Scenario: Selected HU table modified during execution

- **WHEN** the selected `.data` file changes while `RTphits_win.bat` or
  downstream verification runs
- **THEN** the frontend rejects the output before downstream handoff

### Requirement: Opt-In Prepared CT Material Pruning

Prepared CT asset generation (`prepare_ct2phits_assets()` and 3D-CRT workspace
preparation) SHALL accept `--ct-material-optimization` with modes `none`
(default), `prune_only`, and `prune_and_merge`. Mode `none` SHALL copy
`CTmaterial.dat` and `CTuniverse.dat` unchanged. Modes `prune_only` and
`prune_and_merge` SHALL drop unreferenced universes and unused materials while
leaving raw `DATfiles/` and `CTvoxel.inp` universe IDs untouched.

#### Scenario: Mode `none` preserves legacy byte-for-byte assets

- **WHEN** `--ct-material-optimization` is omitted or set to `none`
- **THEN** prepared `CTmaterial.dat` and `CTuniverse.inp` are byte-identical
  to unoptimized `CTmaterial.dat` and `CTuniverse.dat`

#### Scenario: Mode `prune_only` removes unused universes cleanly

- **WHEN** `CTvoxel.dat` (including PHITS `nR` repeat notation) references only
  a subset of universes defined in `CTuniverse.dat` and `prune_only` is chosen
- **THEN** prepared `CTuniverse.inp` and `CTmaterial.dat` retain only
  referenced universes and materials, `CTvoxel.inp` keeps original universe
  IDs, and raw `DATfiles/` remain unmodified

### Requirement: Sternheimer Density-Band Material Merging

In `prune_and_merge` mode, active universes SHALL be grouped by exact canonical
elemental composition parsed from `CTmaterial.dat` and partitioned by mass
density into Sternheimer bands (`rho < 0.05 g/cm^3` as one gas band; higher
densities split when `rho / band_min_rho > 1.50` or `rho - band_min_rho > 0.20`
`g/cm^3`). Each band SHALL emit one median-closest representative `MAT[rep_id]`
while keeping exact cell densities in prepared `CTuniverse.inp`.

#### Scenario: Multi-bin composition and Sternheimer density-band merging

- **WHEN** synthetic multi-bin CT assets contain active universes across
  multiple compositions and densities under mode `prune_and_merge`
- **THEN** distinct elemental compositions never merge, densities split at the
  gas threshold (`0.05 g/cm^3`), ratio `> 1.50`, and span `> 0.20 g/cm^3`,
  prepared `CTuniverse.inp` preserves every active cell's exact original
  universe ID and density, and prepared `CTmaterial.dat` emits only the
  representative `MAT[rep_id]` blocks

### Requirement: PEGS5 Material Count Guard and Non-useGS Invariant

Prepared `CTmaterial.dat` SHALL NOT exceed `64` distinct `MAT[...]` blocks
under any optimization mode. Whenever merged materials share one `[Material]`
across distinct cell densities (`merged_density_scaling_active`), PHITS runtime
rendering SHALL verify fail-closed that `negs = 1` is active and `useGS` is not
enabled in `[ Parameters ]`.

#### Scenario: Unmerged oversized material table fails closed

- **WHEN** prepared `CTmaterial.dat` contains more than `64` distinct
  `MAT[...]` blocks (such as an unmerged 1,000-bin table under `none` or
  `prune_only`)
- **THEN** preparation fails closed before workspace acceptance with an error
  recommending `--ct-material-optimization prune_and_merge`

#### Scenario: Compact table within limit passes guard

- **WHEN** `prune_and_merge` or a compact table yields `64` or fewer `MAT[...]`
  blocks
- **THEN** prepared CT asset validation accepts the material set

#### Scenario: Merged density scaling forbids `useGS`

- **WHEN** PHITS runtime inputs are rendered for assets with
  `merged_density_scaling_active = true`
- **THEN** rendering passes under `negs = 1` and fails closed if `useGS`
  appears in `[ Parameters ]`

### Requirement: Prepared CT Material Optimization Provenance

Summaries and prepared asset metadata SHALL record the HU table relative path,
optimization mode, raw/active/pruned universe counts, raw/prepared material
counts, PEGS5 limit, band policy parameters, `merged_density_scaling_active`,
`use_gs_forbidden`, and the deterministic universe-to-material mapping.

#### Scenario: Downstream 3D-CRT workspace records optimization provenance

- **WHEN** `dicomxphits-prepare-3dcrt-workspace` prepares a workspace with
  `--ct-material-optimization`
- **THEN** `phits_generation_summary.json` records `ct_material_optimization`
  with all counts, density-band policy constants, non-`useGS` flags, and
  representative-band mappings
