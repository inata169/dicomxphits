# Design: Extend Approved Local VSM Aperture Boundary to 40 x 40 cm2

## Context

Change A (`add-local-6mv-vsm-source`) enables opt-in ingestion of
`vsm_source_handoff_v1` at the existing `20 x 20 cm2` aperture boundary.
Change B enables fixed-field 3D-CRT input generation up to `40 x 40 cm2`
(`[-200.000, +200.000] mm` at isocenter, SAD `100 cm`) strictly for verified
local VSM combinations while keeping the built-in public 6 MV model locked at
`20 x 20 cm2`.

## Compatibility Matrix (Authoritative Code Gate — No Self-Claim Overrides)

| Source Model | Geometry Mode & Contract | Transport Cutoffs & Constraints | Authorized Effective Aperture Box (Exact Decimal) | Absolute-Dose `GY` Authorized? |
|---|---|---|---|---|
| Built-in public 6 MV (`s-type = 5`, 59-bin spectrum, `dom` 20 cm cone) | `rectangular_3dcrt` (`v5`) | `0.01 / 0.7 / 0.7 / 0.01 MeV`, HFS, `couch = 0 deg` | `[-100.000, +100.000] mm`, max width `200.000 mm` (**immutable**) | Yes (`8.7608E+11`, built-in `v5` only) |
| Custom `machine_config` with built-in `s-type = 5` | `rectangular_3dcrt` (`v5`) | User cutoffs, HFS, `couch = 0 deg` | `[-100.000, +100.000] mm`, max width `200.000 mm` (**never widened**) | No (`--relative-dose-only` required) |
| Validated local VSM (`vsm_source_handoff_v1`, `input_generation_supported_max_field_cm >= 40.0`) | `rectangular_3dcrt` (approved 40 cm-capable local-VSM contract) | `0.01 / 0.189 / 0.189 / 0.01 MeV`, `no_recycling`, `rseed != dump_seed`, HFS, `couch = 0 deg` | `[-200.000, +200.000] mm`, max width `400.000 mm` | **No** (blocked until separate model-specific calibration) |
| Local VSM with `input_generation_supported_max_field_cm < 40.0` or non-40 cm contract | Any | Any | `[-100.000, +100.000] mm` (or fail closed if requested > 20 cm) | No |

No user flag, `machine_config` JSON field, or manifest self-claim can
authorize `40 x 40 cm2` outside the third row above.

## Decisions

### 1. Unified Exact-Decimal Aperture Policy
- Replace the duplicated hard-coded `PUBLIC_APERTURE_LIMIT_MM` /
  `PUBLIC_APERTURE_MAX_WIDTH_MM` (`100.000` / `200.000 mm`) checks currently in
  **both** `src/dicomxphits/public_aperture_guard.py` and
  `src/dicomxphits/rectangular_geometry.py` with a single immutable
  `AperturePolicy` dataclass (`policy_id`, `half_limit_mm: Decimal`,
  `max_width_mm: Decimal`, `source_model_class`, `geometry_contract`).
- Default policy remains `BUILT_IN_PUBLIC_20CM` (`100.000 mm`, `200.000 mm`).
- `LOCAL_VSM_40CM` (`200.000 mm`, `400.000 mm`) is issued only by the
  code-verified compatibility-matrix resolver after confirming every row-3
  condition above.
- `src/dicomxphits/prepare_ct_calibration.py` (`1..20 cm` public calibration
  fields) remains strictly locked to `<= 20 cm`.
- Exact-decimal semantics are preserved across **every Control Point** after
  inheritance: zero tolerance, zero rounding, zero clipping, zero recentering.
  `-200.001 mm`, `+200.001 mm`, or width `400.001 mm` MUST fail closed.
- Record `policy_id`, `support_box_mm`, `max_axis_width_mm`, and
  `unverified_boundaries` in `segment_manifest.json` and
  `phits_generation_summary.json`.

### 2. 40 x 40 cm2 Geometry Containment & Boundary Audit
Audited against `src/dicomxphits/machine_config.py`,
`src/dicomxphits/rectangular_geometry.py`,
`src/dicomxphits/rectangular_phits_renderer.py`, and
`src/dicomxphits/prepare_ct_calibration.py`:
- **MLC leaf coverage**: 80 leaf pairs x `5.0 mm` covers `[-200, +200] mm`
  along Y at isocenter (`[-9.66, +9.66] cm` at `projection_scale = 0.483`).
- **Outer container clearance**:
  - MLC outer X at `+200 mm` (`+9.66 cm`) + `20.0 cm` leaf depth = `29.66 cm`;
    corner radius `sqrt(29.66^2 + 9.66^2) = 31.19 cm < 80.0 cm` (`13 cz 80.0`).
  - Y-diaphragm outer extent `max(|x|, |y|) + 10.0 = 30.0 cm`; corner radius
    `sqrt(30^2 + 30^2) = 42.43 cm < 80.0 cm` (`13 cz 80.0`), and bounding
    sphere `sqrt(30^2 + 30^2 + 60.07^2) = 73.5 cm < 150.0 cm` (`901 so 150.0`).
  - All accelerator cells remain strictly inside `cell 2` (`11 -12 -13`).
- **Source-plane & CT clearance**:
  - Unrotated VSM emission plane at `z_iso = -72.79 cm` sits `12.72 cm`
    upstream of `cell 2` (`11 pz -60.07001`).
  - Preflight verifies emitted accelerator bounds sit strictly within
    `13 cz 80.0` / `901 so 150.0` and `z_iso < z_min`.
- **Source cone exclusion**: `PUBLIC_SOURCE_CONE_PHITS_EXPRESSION`
  (`atan(sqrt(20**2+20**2)/2.0/100.0)*180.0/pi`) applies ONLY to built-in
  `s-type = 5` and is never emitted for VSM `s-type = 17`.
- **Documented geometric caveats requiring explicit human decision prior to
  implementation / physical validation (NOT guessed here)**:
  1. Vertical (non-divergent) MLC (`scale 0.483`) and Y-diaphragm (`scale 0.571`)
     walls slightly clip divergent four-corner rays at the downstream exit
     planes (`z = -50.07 -> 0.4993`, `z = -41.2 -> 0.588`), and `40 x 40 cm2`
     corner Y-rays at `z = -50.07` (`±9.986 cm`) pass outside the MLC leaf
     stack (`±9.66 cm`), relying on the Y-diaphragm.
  2. With `leaf_depth_mm = 200.0 mm`, a closed leaf pair parked near an extreme
     edge (`±200 mm`) leaves small back-of-leaf shielding margin (`~0.68 cm`
     beyond `-9.66 cm` before finite source radius `r <= 5-10 cm`). Whether to
     preserve `leaf_depth_mm = 200.0 mm` as the documented research
     approximation or widen it in the new 40 cm-capable geometry contract is a
     physics decision for human approval before implementation.

### 3. 3D Dose Tally Grid Coverage Advisory (No Silent Mutation)
- The legacy default 3D tally (`101 x 101 x 101`, `3 mm` -> `[-15.15, +15.15]`
  cm = `30.3 x 30.3 cm2`) is narrower than `40 x 40 cm2`.
- Per `openspec/specs/configurable-dose-tally/spec.md`, Change B MUST NOT
  silently widen or mutate the legacy default tally.
- Instead, when any active Control Point effective aperture exceeds the
  effective 3D tally transverse footprint, preparation records an explicit
  structured warning (`tally_coverage_advisory`) in
  `phits_generation_summary.json` directing the caller to supply
  `--calculation-config-path` within existing limits (`<= 1,000` bins/axis,
  `<= 10,000,000` total voxels).

### 4. Policy & Public-Scope Documentation Updates (Human-Approved)
- `AI_AGENT_RULES.md`: retain built-in public 6 MV at `20 x 20 cm2`, and permit
  the approved Change B two-tier `40 x 40 cm2` boundary only for validated
  local VSM + 40 cm-capable geometry + VSM transport combinations.
- `README.md`: update `Supported Scope` with a clear two-row table separating
  built-in `20 x 20 cm2` from opt-in local VSM `40 x 40 cm2` (explicitly
  noting `> 30 x 30 cm2` measured dose, `r > 5 cm`, real Agility MLC, and
  clinical use remain unverified/unauthorized).
- `openspec/project.md`: document the same two-tier aperture scope and
  calibration separation.
- `docs/cli-reference.md` and `docs/gui-user-guide.md`: document the option,
  advisory, and bounds. (`AGENTS.md` needs no edit.)

## Synthetic Test Plan (No Real PHITS / Real DICOM / Facility Data)

1. **Exact `40 x 40 cm2` acceptance**: Synthetic plans with `[-200.000, +200.000]
   mm` square and asymmetric fields (e.g. `[-200.000, +50.000]`, `[-199.999,
   +200.000]`) pass across all Control Points under approved local VSM + 40 cm
   geometry; emitted MLC/Y-diaphragm surfaces stay strictly inside `13 cz 80.0`
   and `901 so 150.0`.
2. **Boundary overrun rejection (zero tolerance/rounding/clipping/recentering)**:
   `-200.001 mm`, `+200.001 mm`, or width `400.001 mm` on any Control Point (such
   as CP1 following a narrower CP0) fails closed without writing PHITS inputs.
3. **Built-in 6 MV lock & self-claim rejection**: Built-in `s-type = 5` and
   custom `machine_config` with `s-type = 5` continue to reject `20.001 cm`;
   a manifest self-claim or invalid VSM variant cannot bypass the compatibility
   matrix.
4. **Tally coverage advisory**: Preparing a `40 x 40 cm2` plan without custom
   `calculation_config` preserves the exact legacy `30.3 x 30.3 cm2` tally block
   and emits `tally_coverage_advisory`; providing a covering `calculation_config`
   clears the advisory.
5. **Unverified-boundary provenance**: `phits_generation_summary.json` retains
   `validation_scope.unverified_boundaries` and keeps `absolute_dose_calibrated = false`.

## Separate Completion Gates

- **Software Readiness Gate (Change B PR merge criteria)**:
  Change A archived first, OpenSpec proposal + policy-doc updates human-approved,
  Change B implementation + synthetic tests complete, full public checks pass
  (`compileall`, `pytest -q -p no:cacheprovider`, `tools/verify_public_tree.py`,
  `git diff --check`), Windows/Ubuntu CI pass, OpenSpec delta promoted &
  archived. Does NOT verify `40 x 40 cm2` real transport or physical dose.
- **Physical Dose Validation Gate (Separate human-approved external study)**:
  Out-of-repo PHITS 3.37 `40 x 40 cm2` transport & leakage verification (`lost = 0`,
  `recovering = 0`), model-specific `totfact_per_MU` calibration, and measured
  dose validation for `> 30 x 30 cm2` and off-axis `r > 5 cm`.

## Open Human Decisions Checklist (Resolve Before Change B Implementation)

1. **Rectangular MLC `leaf_depth_mm` (`200.0 mm`) & non-divergent walls for
   `40 x 40 cm2`**: Decide whether the new 40 cm-capable local-VSM geometry
   contract retains `leaf_depth_mm = 200.0 mm` (as an explicit research
   approximation with caveat) or increases `leaf_depth_mm` before any `40 x 40`
   physical study.
2. **Explicit approval of `AI_AGENT_RULES.md`, `README.md`, and
   `openspec/project.md` scope edits**: Human authorization required prior to
   merging Change B.
3. **Separate real `40 x 40 cm2` PHITS 3.37 transport & measured-dose study**:
   Requires explicit post-implementation human authorization outside the repo.
