# local-vsm-source Specification

## Purpose

Define the opt-in, fail-closed ingestion, coordinate alignment, execution
binding, Sumtally decoupling, and calibration-separation contract for locally
generated 6 MV FF virtual source model (VSM) particle handoffs conforming to
`vsm_source_handoff_v1`.

## Requirements

### Requirement: Opt-In Local VSM Selection Without Built-In Fallback

Workspace preparation SHALL accept a locally generated 6 MV FF VSM source only
when explicitly requested by the caller and MUST preserve the built-in public
6 MV model as the unchanged default when omitted. Any validation or runtime
failure on a requested local VSM handoff MUST fail closed before workspace
mutation and MUST NOT fall back to the built-in public 6 MV model.

#### Scenario: Valid local VSM handoff is explicitly selected

- **WHEN** workspace preparation receives a valid `vsm_source_handoff_v1`
  directory (`baseline` or `optimized`) with matching manifest and dump digests
- **THEN** preparation validates all contract fields, records a verified
  manifest snapshot in workspace analysis metadata, and renders `s-type = 17`
  PHITS segment inputs

### Requirement: Fail-Closed Manifest Integrity and Contract Validation

Before mutating workspace artifacts, preparation SHALL parse the VSM manifest
strictly (`NaN`, `Infinity`, and duplicate keys rejected) and require exact
10-section `vsm_source_handoff_v1` structure, matching canonical
`integrity.manifest_sha256`, `target_phits_version = "3.37"`, `6MV_FF`,
`unit_weight`, `importance_sampling = false`, `include_charged = true`,
`subtract_charged_rest_mass = true`, `recycling_policy = "no_recycling"`,
`pre_rotated = false`, and `gantry_angle_deg = 0.0`.

#### Scenario: Invalid or tampered VSM manifest is rejected

- **WHEN** the manifest contains `NaN`, modified fields violating
  `integrity.manifest_sha256`, missing or extra top-level sections, or
  disallowed sampling or pre-rotation flags
- **THEN** preparation fails before creating workspace artifacts without
  falling back to the built-in public 6 MV model

### Requirement: Fail-Closed Binary Dump Integrity and Path Safety

Preparation SHALL reject any VSM manifest filename outside a safe single
basename, any symlink or reparse point, any nonzero dump audit error count, or
any `.dmp` file whose byte size, record count, or streaming SHA-256 differs
from the manifest (`phits_s_type = 17`, `dump = 9`, little-endian 80-byte
records matching `sampling.histories`).

#### Scenario: Tampered dump or path traversal is rejected

- **WHEN** `dump.filename` uses path traversal or a symlink, or the `.dmp`
  size, record count, or SHA-256 differs from `dump.size_bytes` or
  `dump.sha256`
- **THEN** preparation fails closed before creating workspace artifacts

### Requirement: Non-Recycling History Bound and RNG Seed Separation

For a local VSM workspace, preparation SHALL enforce
`maxcas * maxbch <= sampling.histories` and MUST reject any requested history
total exceeding `sampling.histories`. Preparation SHALL write a positive
integer `rseed` in `[Parameters]` that differs from `sampling.dump_seed`.

#### Scenario: Requested histories exceed dump histories

- **WHEN** `maxcas * maxbch` is strictly greater than `sampling.histories`
- **THEN** workspace preparation fails closed before writing any PHITS input

### Requirement: VSM Transport Cutoffs and Relative Source Normalization

For a local VSM workspace, preparation SHALL apply
`physics_and_geometry.recommended_transport_cutoffs_mev` (`emin(2) = 0.01`,
`emin(12) = 0.189`, `emin(13) = 0.189`, `emin(14) = 0.01` MeV) and set
`[Source]` `totfact` to `normalization.phits_totfact` for relative yield only,
without emitting the built-in `s-type = 5` `dom` cone or 59-bin spectrum.

#### Scenario: VSM transport parameters and RNG seed are rendered

- **WHEN** `maxcas * maxbch <= sampling.histories` for a valid local VSM handoff
- **THEN** every generated segment input uses `emin(2)=0.01`, `emin(12)=0.189`,
  `emin(13)=0.189`, `emin(14)=0.01`, a positive `rseed != sampling.dump_seed`,
  and `totfact = normalization.phits_totfact`

### Requirement: Sumtally Dump Independence for `s-type = 17`

When generating an `icntl = 13` Sumtally wrapper from a base input whose
`[Source]` uses `s-type = 17` or `dump =`, Sumtally generation SHALL replace
that `[Source]` block with a harmless dummy `s-type = 1` source that references
no external dump file.

#### Scenario: Sumtally wrapper is generated for a local VSM workspace

- **WHEN** Sumtally Generate builds `*_sum.inp` from a local VSM segment input
- **THEN** the generated wrapper sets `icntl = 13`, contains no `s-type = 17`
  or `.dmp` file reference, and uses a self-contained dummy `s-type = 1` source

### Requirement: Relative-Yield Separation and Uncalibrated Absolute-Dose Blocking

A local VSM workspace whose manifest declares
`normalization_scope = "relative_source_yield_only_not_gy_per_mu"` or
`absolute_dose_calibrated = false` MUST NOT apply the built-in public
`totfact_per_MU` (`8.7608E+11`) and MUST NOT authorize absolute-dose (`GY`)
Sumtally conversion hints or `DoseUnits = GY` RTDOSE outputs until a separate
model-specific calibration is approved.

#### Scenario: Built-in public dose factor is requested for local VSM

- **WHEN** a caller attempts to apply the built-in public `totfact_per_MU`
  (`8.7608E+11`) to a local VSM workspace
- **THEN** workspace preparation fails closed with a stale/inapplicable
  dose-factor error before creating workspace artifacts

#### Scenario: Absolute-dose RTDOSE is requested for an uncalibrated VSM workspace

- **WHEN** RTDOSE Prepare is invoked with `GY` absolute-dose semantics on a
  local VSM workspace where `absolute_dose_calibrated` is false
- **THEN** RTDOSE Prepare fails closed before launching `phits2dicom` and
  produces no `GY`-labeled RTDOSE

### Requirement: 40 cm Unverified-Boundary Provenance

When a local VSM workspace uses an approved `40 x 40 cm2` aperture policy,
preparation SHALL preserve `validation_scope.unverified_boundaries` in
workspace metadata, recording that measured dose above `30 x 30 cm2`, off-axis
`r > 5 cm`, real Agility MLC modeling, and clinical use remain unverified or
unauthorized.

#### Scenario: 40 cm workspace preserves unverified-boundary metadata

- **WHEN** workspace preparation succeeds with the `40 x 40 cm2` local VSM
  policy
- **THEN** `phits_generation_summary.json` retains
  `validation_scope.unverified_boundaries` and `absolute_dose_calibrated = false`

### Requirement: 40 cm Tally-Coverage Advisory Without Silent Mutation

When any active Control Point effective aperture exceeds the configured 3D dose
tally transverse bounds, preparation SHALL record a structured
`tally_coverage_advisory` in `phits_generation_summary.json` without silently
modifying the legacy default or configured 3D tally mesh.

#### Scenario: 40 x 40 cm2 plan prepared with legacy 30.3 cm default tally

- **WHEN** a `40 x 40 cm2` local VSM plan is prepared without a custom
  `calculation_config`
- **THEN** the legacy `30.3 x 30.3 cm2` 3D tally remains unchanged and
  `phits_generation_summary.json` records a structured `tally_coverage_advisory`
  recommending an explicit `calculation_config`
