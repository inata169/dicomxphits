## ADDED Requirements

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
