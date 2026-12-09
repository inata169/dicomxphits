## MODIFIED Requirements

### Requirement: Built-In Public 6 MV Model Immutability Under Local VSM Coexistence

The built-in public 6 MV model (`s-type = 5`, 59-bin spectrum, `v5` geometry,
`0.7 MeV` cutoffs, `totfact_per_MU = 8.7608E+11`) SHALL remain locked to
`20 x 20 cm2` (`[-100.000, +100.000] mm` X/Y, max width `200.000 mm`).
`40 x 40 cm2` (`[-200.000, +200.000] mm`, max width `400.000 mm`) SHALL be
authorized only via code-verified `vsm_source_handoff_v1` (`>= 40.0 cm`),
40 cm geometry contract, VSM transport/`no_recycling`, and HFS coplanar
3D-CRT; self-claims MUST fail.

#### Scenario: Default workspace preparation remains byte-identical

- **WHEN** workspace preparation runs without selecting a local VSM source
- **THEN** the rendered PHITS segment inputs, calibration binding, and aperture
  guard decisions remain unchanged from the pre-change built-in public 6 MV
  workflow

#### Scenario: Exact 40 x 40 cm2 aperture is accepted for an approved local VSM combination

- **WHEN** an approved local VSM workspace receives a fixed-field 3D-CRT plan
  whose effective aperture at every Control Point lies inside
  `[-200.000, +200.000] mm` with axis widths `<= 400.000 mm`, including exact
  `[-200.000, +200.000] mm`
- **THEN** exact-decimal aperture evaluation accepts the plan and records the
  `40 x 40 cm2` policy identity and per-Control-Point bounds

#### Scenario: Overrun beyond 40 x 40 cm2 is rejected without tolerance or clipping

- **WHEN** any Control Point of an approved local VSM plan has an effective
  bound below `-200.000 mm` (such as `-200.001 mm`), above `+200.000 mm`
  (such as `+200.001 mm`), or width exceeding `400.000 mm`
- **THEN** preparation fails closed without clipping, recentering, rounding, or
  applying tolerance

#### Scenario: Built-in public 6 MV rejects 20.001 cm even with Change B active

- **WHEN** a plan exceeding `[-100.000, +100.000] mm` is submitted to the
  built-in public 6 MV workflow or a custom `s-type = 5` machine configuration
- **THEN** preparation rejects the plan at the `20 x 20 cm2` boundary and
  creates no PHITS inputs
