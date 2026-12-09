## ADDED Requirements

### Requirement: Built-In Public 6 MV Model Immutability Under Local VSM Coexistence

Adding opt-in support for locally generated `vsm_source_handoff_v1` sources
SHALL NOT alter the built-in public 6 MV research model's source definition,
bundled 59-bin photon spectrum, `v5` rectangular geometry, transport cutoffs,
centered `20 x 20 cm2` effective aperture guard, or approved
`totfact_per_MU = 8.7608E+11` binding. Local VSM selection SHALL remain
explicitly opt-in and SHALL preserve the existing `20 x 20 cm2` effective
aperture boundary within this change.

#### Scenario: Default workspace preparation remains byte-identical

- **WHEN** workspace preparation runs without selecting a local VSM source
- **THEN** the rendered PHITS segment inputs, calibration binding, and aperture
  guard decisions remain unchanged from the pre-change built-in public 6 MV
  workflow
