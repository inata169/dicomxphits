# standalone-phits-roi-statistics Delta Specification

## MODIFIED Requirements

### Requirement: Complete pair and normalization validation

The script SHALL support reviewed PHITS 3.37 and legacy PHITS 3.35 T-Deposit
uniform `xyz/xy` combined dose/error outputs with `isumtally=2`
(`msdl: {\it calculated by \PHITS  3.37}` with
`phits_3_37_sumtally_isumtally_2_relative_error_v1`, or
`msdl: {\it calculated by \PHITS  3.35}` with
`phits_3_35_sumtally_isumtally_2_relative_error_v1`). Both files in a
dose/error pair MUST carry the exact same PHITS version marker and MUST agree
with the recorded pair semantics; mixed-version or unknown-version outputs
MUST fail closed.

#### Scenario: Apply the complete validation contract to PHITS 3.37 output

- **WHEN** this capability is used on a PHITS 3.37 combined dose/error pair
- **THEN** it validates array completeness, finite non-negative values,
  axis/slice order, matching geometry, identical PHITS 3.37 version markers,
  output roles, source weights, and sumfactor before using any value, binds
  consumed bytes to digests, and verifies the one-fraction Gy basis without
  trusting output headers alone for cGy

#### Scenario: Legacy PHITS 3.35 retained or completed pair is selected

- **WHEN** an existing PHITS 3.35 combined pair passes supported-format checks
  with matching `phits_3_35_sumtally_isumtally_2_relative_error_v1` semantics
  and valid digests
- **THEN** it remains available for the independent report without a recovery
  write or change to the GUI's evidence requirements

#### Scenario: Mixed-version or unproved pair is rejected

- **WHEN** dose and error files mix PHITS 3.35 and 3.37 markers, report an
  unsupported version, or fail metadata, digest, source-weight, or
  normalization checks
- **THEN** the case fails with a specific reason instead of partial parsing, a
  guessed unit, a GUI-version assumption, or an external rerun
