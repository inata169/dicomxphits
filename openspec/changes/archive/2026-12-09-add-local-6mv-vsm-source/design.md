# Design: Opt-In Local 6 MV FF VSM Source (`vsm_source_handoff_v1`)

## Context

`dicomxphits-vsm-lab` (`feat/vsm-source-handoff-v1`, commit `44e9fa9`) exports
local 6 MV FF VSM particle dumps under the `vsm_source_handoff_v1` contract.
Each exported handoff directory contains **exactly two files** (no phantom,
tally, or execution runner):

1. Binary dump (default `vsm_source.dmp`):
   - PHITS `3.37` `s-type = 17`, `dump = 9`, Fortran unformatted little-endian
     (`<i9di`, 80 bytes/record, 72-byte payload).
   - 9 columns: `["kf", "x", "y", "z", "u", "v", "w", "e", "wt"]`.
   - `kf`: `photon = 22`, `electron = 11`, `positron = -11`.
   - `x, y, z`: cm in target-origin right-handed coordinates at gantry `0 deg`,
     emission plane `z = emission_plane_z_cm` (default `27.21` cm from target).
   - `u, v, w`: unit direction cosines (`u^2 + v^2 + w^2 = 1`).
   - `e`: MeV kinetic energy (`0.511 MeV` rest mass subtracted for `e-`/`e+`).
   - `wt`: strictly `1.0` (probabilistic absorption unit weight, no importance
     sampling).
2. Manifest JSON (default `vsm_source_handoff_manifest.json`):
   - `allow_nan = False`, exact 10 top-level sections:
     1. `schema_version`: `"vsm_source_handoff_v1"`
     2. `producer`: `repository` (`"dicomxphits-vsm-lab"`), `module`
        (`"vsm_source_handoff"`), `code_git_commit`, `code_git_dirty`,
        `target_phits_version` (`"3.37"`)
     3. `beam`: `beam_mode` (`"6MV_FF"`), `model_variant` (`"baseline"` |
        `"optimized"`), `direction_mode` (`"focal_residual"` | `"raw_uniform"`)
     4. `inputs`: `vsm_model_filename` (basename), `vsm_model_sha256`,
        `weights_filename` (basename or `null`), `weights_sha256` (or `null`),
        `selected_lambda` (`float` or `null`)
     5. `sampling`: `histories`, `dump_seed`, `weighting_mode`
        (`"unit_weight"`), `importance_sampling` (`false`), `include_charged`
        (`true`), `subtract_charged_rest_mass` (`true`),
        `charged_rest_mass_mev` (`0.511`), `recycling_policy` (`"no_recycling"`),
        `species_kf_map`, `species_counts`
     6. `physics_and_geometry`: `units` (`{"length": "cm", "energy": "MeV",
        "angle": "deg"}`), `coordinate_system`
        (`"phits_beam_right_handed_target_origin"`), `sad_cm` (`100.0`),
        `emission_plane_z_cm`, `radial_support_cm`, `energy_domain_mev`,
        `gantry_angle_deg` (`0.0`), `pre_rotated` (`false`),
        `gantry_rotation_owner` (`"dicomxphits_source_trcl3"`),
        `recommended_transport_cutoffs_mev` (`{"emin(2)": 0.01, "emin(12)": 0.189,
        "emin(13)": 0.189, "emin(14)": 0.01}`)
     7. `normalization`: `particle_weight_value` (`1.0`),
        `source_weight_normalization_z`, `phits_totfact`, `normalization_scope`
        (`"relative_source_yield_only_not_gy_per_mu"`)
     8. `dump`: `filename` (basename), `phits_s_type` (`17`), `phits_dump_code`
        (`9`), `columns`, `fortran_unformatted_endianness` (`"little"`),
        `record_bytes` (`80`), `payload_bytes` (`72`), `n_records`,
        `size_bytes`, `sha256`, `audit` (`min_wt`/`max_wt`/`mean_wt = 1.0`,
        `min_energy_mev`, `max_energy_mev`, `max_radius_cm`, zero audit errors)
     9. `validation_scope`: `input_generation_supported_max_field_cm` (`40.0`),
        `transport_verified_fields_cm` (`["3x3", "5x5", "10x10", "20x20", "30x30"]`),
        `measured_dose_verified_fields_cm` (`["3x3", "5x5", "10x10", "20x20", "30x30"]`),
        `unverified_boundaries`, `absolute_dose_calibrated` (`false`),
        `clinical_use_authorized` (`false`)
     10. `integrity`: `algorithm` (`"sha256"`), `canonicalization`
        (`"json_utf8_sort_keys_compact_excluding_manifest_sha256"`),
        `manifest_sha256`
   - Canonical self-hash rule: drop `integrity.manifest_sha256`, serialize via
     `json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")`,
     and compute lowercase 64-hex SHA-256.

`dicomxphits` must accept this source strictly as an explicit opt-in research
model without altering any byte or contract of the built-in public 6 MV model.

## Goals / Non-Goals

- Goals:
  - Zero regression or behavioral change on the default built-in public 6 MV
    workflow.
  - Full fail-closed verification of `vsm_source_handoff_v1` at workspace
    preparation and immediately before PHITS segment execution.
  - Exact single-owner coordinate alignment between target-origin VSM dumps and
    isocenter-origin `dicomxphits` accelerator/CT geometry.
  - Safe handling of multi-GB binary `.dmp` files across staging, preflight
    cancellation, cooperative STOP, selective retry, failed-staging retention,
    Sumtally, and workspace relocation.
  - Unconditional separation of `normalization.phits_totfact` (relative yield)
    from `totfact_per_MU` (`Gy/MU`) so uncalibrated outputs can never be labeled
    as `DoseUnits = GY`.
- Non-Goals:
  - Widening the `20 x 20 cm2` aperture guard (deferred to Change B:
    `extend-local-vsm-aperture-to-40cm`).
  - Deriving or embedding a Gy/MU calibration factor for any local VSM model.
  - Supporting `importance_sampling = true`, particle recycling, FFF beams,
    IMRT/VMAT, nonzero couch angles, or real Agility curved/interdigitated MLC.
  - Running real PHITS or physical dose validation as part of automated CI.

## Codebase Audit Findings (Implementation Landmines Addressed by This Design)

1. **`src/dicomxphits/run_segments.py` (`PHITS_OUTPUT_PATTERN`)**:
   Currently scans all lines without section context (`^\s*(?:file|sfile)\s*=\s*([^\s#$]+)`).
   With `s-type = 17`, `[Source]` uses `file = ...` for the **read-only input
   dump**. Without section-aware parsing, `phits_staging_contract()` and
   `persistent_segment_outputs()` would misclassify the `.dmp` path as a
   declared tally output, demand a `*_err` companion, check for write
   collisions, or attempt to unlink/copy it.
2. **`src/dicomxphits/segment_retry.py` (`capture_binding`) &
   `src/dicomxphits/segment_stop.py`**:
   `capture_binding()` currently flags any `s-type = 17|18` or `file(N)` match
   into `retry_unavailable`, and `segment_stop.py` rejects cooperative STOP
   whenever `retry_unavailable` is non-empty. Both must recognize validated
   `vsm_source_handoff_v1` bindings explicitly while keeping all unvalidated
   external file forms rejected.
3. **`src/dicomxphits/sumtally_inputs.py` (`generate_sum_inp`)**:
   Leaving `[Source] s-type = 17` inside a `icntl = 13` Sumtally wrapper causes
   PHITS 3.37 to emit `dump error 17` with exit code `0` when the `.dmp` path
   is absent. Prior PHITS 3.37 smoke verification established that replacing
   `[Source]` with a harmless dummy `s-type = 1` photon source in `icntl = 13`
   produces byte-identical Sumtally outputs to keeping an existing `.dmp` while
   completely avoiding any `.dmp` runtime dependency.
4. **`src/dicomxphits/prepare_sumtally.py` (`RT_DOSE_CONVERSION_HINT`) &
   `src/dicomxphits/prepare_rtdose.py` (`mark_rtdose_absolute`)**:
   `prepare_sumtally.py` currently emits `input_dose_unit = "GY"` unconditionally
   and `prepare_rtdose.py` unconditionally applies
   `public_absolute_dose_semantics()` / `mark_rtdose_absolute()` (referencing
   `8.7608E+11`). Both must inspect explicit workspace `dose_calibration`
   provenance and fail closed on `GY` when `absolute_dose_calibrated = false`.

## Decisions

### 1. Explicit Opt-In Source Selection & Built-In Immutability
- Workspace preparation adds an explicit option (`--vsm-source-dir <dir>` plus
  optional `--vsm-manifest-name` defaulting to
  `vsm_source_handoff_manifest.json`).
- Omitting `--vsm-source-dir` executes the exact existing built-in public 6 MV
  path (`s-type = 5`, bundled 59-bin spectrum, `0.7 MeV` e-/e+ cutoffs,
  `v5` geometry, `totfact_per_MU = 8.7608E+11`).
- Supplying `--vsm-source-dir` NEVER falls back to the built-in 6 MV model on
  any error, and rejects incompatible built-in calibration flags (requesting the
  built-in `8.7608E+11` factor fails closed with `StalePublicDoseFactorError`
  / explicit calibration-separation error).

### 2. Fail-Closed `vsm_source_handoff_v1` Verification
`src/dicomxphits/local_vsm_source.py` validates before mutating any workspace
artifact:
- Strict JSON parsing with `parse_constant` rejecting `NaN`, `Infinity`,
  `-Infinity`, and duplicate keys; exact 10 top-level sections listed above.
- Canonical self-hash verification matching `integrity.manifest_sha256`.
- Required invariants:
  - `schema_version == "vsm_source_handoff_v1"`
  - `producer.target_phits_version == "3.37"`
  - `beam.beam_mode == "6MV_FF"` and `beam.model_variant in {"baseline", "optimized"}`
  - `sampling.weighting_mode == "unit_weight"`, `importance_sampling is False`,
    `include_charged is True`, `subtract_charged_rest_mass is True`,
    `charged_rest_mass_mev == 0.511`, `recycling_policy == "no_recycling"`,
    `histories > 0`, `dump_seed > 0`
  - `physics_and_geometry.coordinate_system == "phits_beam_right_handed_target_origin"`,
    `sad_cm == 100.0`, `gantry_angle_deg == 0.0`, `pre_rotated is False`,
    `gantry_rotation_owner == "dicomxphits_source_trcl3"`,
    `emission_plane_z_cm` finite and strictly upstream of the accelerator
    upstream plane (`emission_plane_z_cm - sad_cm < mlc_upstream_z_cm`, e.g.
    `27.21 - 100.0 = -72.79 cm < -60.07 cm`)
  - `normalization.particle_weight_value == 1.0`,
    `normalization.phits_totfact` finite positive,
    `normalization.normalization_scope == "relative_source_yield_only_not_gy_per_mu"`
  - `validation_scope.absolute_dose_calibrated is False`,
    `validation_scope.clinical_use_authorized is False`
  - `dump.filename` (and `inputs.*_filename` when non-null) MUST be a safe
    single basename (no `/`, `\`, `..`, drive letters, or symlinks/reparse
    points); `dump.phits_s_type == 17`, `dump.phits_dump_code == 9`,
    `dump.columns == ["kf", "x", "y", "z", "u", "v", "w", "e", "wt"]`,
    `dump.fortran_unformatted_endianness == "little"`, `record_bytes == 80`,
    `payload_bytes == 72`, `size_bytes == n_records * 80`,
    `n_records == sampling.histories`, zero audit errors, and actual file size
    + streaming SHA-256 (with `segment_preflight.checkpoint()`) MUST match
    `dump.size_bytes` and `dump.sha256`.

### 3. Single-Owner Coordinate Transform (`target-origin` -> `isocenter-origin` + IEC Gantry)
- `vsm_source.dmp` particles are in target-origin coordinates at gantry `0 deg`
  with `z_target = emission_plane_z_cm` (default `27.21 cm`).
- `dicomxphits` accelerator cells (`cell 2`, `z in [-60.07, -41.20] cm`) and CT
  voxel universe (`cell 1201`) are in isocenter-origin coordinates with target
  at `(0, 0, -100)` cm and `tr3` rotating around isocenter `(0, 0, 0)` (per
  `src/dicomxphits/prepare_ct_calibration.py`).
- Prior PHITS 3.37 smoke testing confirmed that `[Source] s-type = 17` +
  `trcl = 3` rotates identically to built-in `s-type = 5` at `g = 0, 90, 270 deg`
  with `lost = 0`. However, because `tr3` has zero translation `(0, 0, 0)`,
  translating target-origin `z_target` to isocenter-origin `z_iso = z_target - S`
  requires composition with `o = (-S sin g, 0, -S cos g)`:
  `r_global = R_g (r_target + (0, 0, -S)^T) = (-S sin g, 0, -S cos g)^T + R_g r_target`,
  `u_global = R_g u_target`,
  where `S = sad_cm = 100.0 cm` and `R_g` is the exact rotation matrix defined
  for `tr3` in `src/dicomxphits/gantry_geometry.py`.
- Implementation renders a dedicated `[Transform]` entry `tr4` (leaving `tr2`,
  `tr3`, and `tr500` untouched) derived from the single authoritative
  `gantry_geometry.py` function (`m = 1`), and attaches `trcl = 4` to
  `[Source]`. Collimator rotation (`tr2`) remains strictly scoped to the
  accelerator universe (`cell 901 fill=1 trcl=2 u=2`) and MUST NOT rotate the
  VSM source.
- **Mandatory pre-implementation PHITS 3.37 smoke gate**:
  Confirm via a separately approved real PHITS 3.37 run outside the
  repository that `s-type = 17` with `trcl = 4` (`o = (-S sin g, 0, -S cos g)`,
  `R = R_g`, `m = 1`) applies `r' = o + R r` (rather than `R(r + o)`) and
  rotates `(u, v, w)` consistently across `g = 0, 45, 90, 180, 270 deg` with
  `lost = 0` and clean emission-plane / dose-centroid agreement.
- Provenance contract: bind local VSM workspaces with a distinct combined
  transport-geometry contract identifier (e.g.,
  `dicomxphits_local_vsm_iec_gantry_mlcx_collimator_ct_accelerator_geometry_v1`)
  so built-in `v5` and local VSM evidence can never be conflated.

### 4. Non-Recycling, RNG Seed Separation, Cutoffs, and `totfact`
- Preparation enforces `maxcas * maxbch <= sampling.histories` (fail-closed if
  exceeded, even by 1 history).
- Preparation generates a deterministic positive integer `rseed` (derived from
  segment identity and manifest digest, guaranteed `1 <= rseed <= 2**31 - 1` and
  `rseed != sampling.dump_seed`) and writes `rseed = <value>` into
  `[Parameters]` while preserving `istdev = -1`, `negs = 1`, `igamma = 2`, and
  `ipnint = 0`.
- Transport cutoffs in `[Parameters]` come from
  `physics_and_geometry.recommended_transport_cutoffs_mev`
  (`emin(2)=0.01`, `emin(12)=0.189`, `emin(13)=0.189`, `emin(14)=0.01` MeV)
  rather than the built-in model's `0.7 MeV` electron/positron cutoffs.
- `[Source]` writes `totfact = <normalization.phits_totfact>` (`1.0` for
  `baseline`, `Z` for `optimized`) with an explicit comment stating relative
  source-yield normalization only, NOT `Gy/MU`. No `dom` cone
  (`PUBLIC_SOURCE_CONE_PHITS_EXPRESSION`) and no `infl:{...spectrum...}` are
  emitted for `s-type = 17`.

### 5. Large `.dmp` Storage, Staging, Preflight, STOP, Retry, and Relocation
- **Storage**: Workspace preparation copies ONLY the small verified JSON
  manifest snapshot into `analysis/vsm_source_handoff_manifest_snapshot.json`
  and records the user-supplied handoff directory, manifest SHA-256, and dump
  SHA-256/size in workspace preparation metadata. The multi-GB `.dmp` is NEVER
  copied into the workspace or per-segment staging, NEVER modified, and NEVER
  deleted by `dicomxphits`.
- **Section-aware staging (`run_segments.py`)**: Parse PHITS sections so
  `file = ...` inside `[Source]` is classified as a read-only external source
  dependency, NOT a declared tally output (`PHITS_OUTPUT_PATTERN` applies only
  to `[T-*]` sections and `file(6)` in `[Parameters]`).
- **Pre-launch verification**: Before committing a PHITS child process,
  revalidate the external VSM handoff manifest and dump (symlink/reparse check,
  file size, and streaming SHA-256 through `segment_preflight.checkpoint()` so
  GUI preparation cancellation remains responsive on multi-GB files).
- **STOP & selective retry (`segment_retry.py`, `segment_stop.py`)**:
  Extend `execution_binding` to record an `external_source_binding` object
  (`manifest_path`, `manifest_sha256`, `dump_path`, `dump_sha256`,
  `dump_size_bytes`, `schema_version = "vsm_source_handoff_v1"`). Allow
  `s-type = 17` in `capture_binding()` ONLY when it matches the validated
  workspace `external_source_binding`. Failed-staging retention records the
  external digests without duplicating `.dmp` into `analysis/.phits-segment-run-*`.
- **Relocation (`workspace_recovery.py`)**: Strictly preserve
  `portable-workspace-recovery`: never auto-search or auto-rebind an external
  `.dmp` by basename on a new machine. Completed PHITS segment outputs can still
  proceed through Sumtally recovery without `.dmp` because Sumtally uses a
  dummy `s-type = 1` source. Selective retry of incomplete VSM segments requires
  the original workspace root and matching external VSM digests (or a newly
  prepared workspace).

### 6. Sumtally (`icntl = 13`) & Fail-Closed RTDOSE Calibration Gate
- In `sumtally_inputs.py:generate_sum_inp()`, whenever the base input contains a
  `[Source]` section with `s-type = 17` (or `dump =`), replace the `[Source]`
  section body in the generated `*_sum.inp` with a minimal harmless dummy
  `s-type = 1` photon source (no `file =`, no `dump =`).
- End-to-end dose-semantics gating:
  - Workspace preparation writes explicit `dose_calibration` provenance into
    `segment_manifest.json` and `phits_generation_summary.json`:
    - Built-in public 6 MV (`apply_approved_totfact=True`):
      `absolute_dose_calibrated = true`, `calibration_model = "built_in_public_6mv_v5"`,
      `totfact_per_mu = "8.7608E+11"`.
    - Local VSM (Change A):
      `absolute_dose_calibrated = false`,
      `normalization_scope = "relative_source_yield_only_not_gy_per_mu"`,
      `totfact_per_mu_applied = false`, `phits_source_totfact = <Z or 1.0>`.
  - `prepare_sumtally.py` inspects this provenance: when
    `absolute_dose_calibrated` is not `true`, it MUST NOT emit
    `input_dose_unit = "GY"` or absolute-dose RTDOSE hints (it records
    `input_dose_unit = "RELATIVE"` and `absolute_dose_calibrated = false`).
  - `prepare_rtdose.py` fails closed before `phits2dicom` for any request
    targeting `GY` / absolute-dose RTDOSE whenever
    `absolute_dose_calibrated` is not explicitly proven `true` by a
    model-matched, human-approved calibration contract.

## Synthetic Test Plan (No Real PHITS / Real DICOM / Facility Data)

1. **Built-in public 6 MV immutability**: Default preparation produces
   byte-identical PHITS inputs (`s-type = 5`, 59-bin spectrum, `dom`, `0.7 MeV`
   cutoffs, `v5`, `totfact = 8.7608E+11`); `prepare_ct_calibration.py` keeps
   its `1..20 cm` scope unchanged.
2. **Coordinate transforms & non-duplication**: Synthetic plans across `g = 0,
   45, 90, 180, 270, 315 deg` and `c = 0, 30, 90 deg` verify `tr4` maps
   `(0, 0, emission_plane_z_cm)` and `(0, 0, 1)` onto the exact `tr3` central
   axis, `tr2` applies only to the accelerator universe, and `pre_rotated = true`,
   `gantry_angle_deg != 0.0`, `couch != 0.0`, or overlapping `emission_plane_z_cm`
   fail closed.
3. **Manifest & dump tamper detection**: Invalid JSON (`NaN`/`Infinity`,
   duplicate keys, wrong section set), modified `integrity.manifest_sha256`,
   path traversal/symlink in `dump.filename`, 1-byte `.dmp` corruption,
   size/record mismatch, and **post-prepare pre-run `.dmp` tampering** all fail
   closed with zero fallback to the built-in model.
4. **Non-recycling & RNG separation**: `maxcas * maxbch == histories` passes;
   `histories + 1` fails closed; rendered `rseed` is positive and differs from
   `sampling.dump_seed`.
5. **Section-aware staging, STOP, retry, failed staging, relocation**: Mock
   runner verifies `[Source] file =` is never copied per segment or treated as a
   declared tally output (`*_err` not required), `PreparationCancelled` works
   during `.dmp` hashing, boundary STOP produces exit 4 and retries only
   pending segments, post-STOP `.dmp` tamper rejects retry, failed staging omits
   `.dmp` copy, and relocation never basename-searches `.dmp` while still
   allowing completed segments to run Sumtally via dummy `s-type = 1`.
6. **Stale `8.7608E+11` rejection & uncalibrated `GY` RTDOSE block**: Local VSM
   rejects `apply_approved_totfact=True` (`8.7608E+11`); renders `totfact = 1.0`
   (`baseline`) or `Z` (`optimized`); `prepare_sumtally` omits `GY` hints;
   `prepare_rtdose` fails closed before `phits2dicom` for `GY` requests.

## Separate Completion Gates

- **Software Readiness Gate (Change A PR merge criteria)**:
  OpenSpec proposal approved, Change A implementation + synthetic test suite
  complete, `compileall` + `pytest -q -p no:cacheprovider` +
  `tools/verify_public_tree.py` + `git diff --check` + Windows/Ubuntu CI
  pass, zero protected/personal data, OpenSpec delta promoted & archived.
  Establishes software contract & synthetic behavior only — NOT real-PHITS
  physics or Gy/MU validity.
- **Physical Dose Validation Gate (Separate human-approved external study)**:
  Out-of-repo PHITS 3.37 smoke test (`tr4`, `g = 0/45/90/180/270 deg`, `lost = 0`),
  model-specific (`vsm_model_sha256` / `weights_sha256` / `selected_lambda`)
  `10 x 10 cm2` reference calibration + human acceptance of new `totfact_per_MU`,
  and independent comparison against measured/TPS water-phantom dose. Neither gate
  substitutes for the other and neither authorizes clinical use.

## Open Human Decisions Checklist (Resolve Before Implementation)

1. **PHITS 3.37 `tr4` translation+rotation smoke verification & manifest
   `gantry_rotation_owner` check**: Run an approved minimal PHITS 3.37 smoke
   outside the repo confirming `trcl = 4` semantics (`r' = o + R r` vs
   `R(r + o)`) and confirm accepting the fixed manifest string
   `"dicomxphits_source_trcl3"` as representing single-owner `dicomxphits`
   gantry transform even when rendered via dedicated `[Source] trcl = 4`.
2. **Uncalibrated Sumtally / explicit `RELATIVE` RTDOSE policy**: Confirm
   recommended behavior — allow Sumtally in explicit `RELATIVE` mode (blocking
   `GY` conversion hints) while unconditionally blocking `DoseUnits = GY`
   RTDOSE until separate calibration approval.
3. **GUI scope**: Confirm recommended split — CLI support + read-only GUI status
   display (preventing misleading built-in 6 MV labels on reopened VSM
   workspaces) in Change A, deferring interactive VSM picker UI to a separate
   change.
