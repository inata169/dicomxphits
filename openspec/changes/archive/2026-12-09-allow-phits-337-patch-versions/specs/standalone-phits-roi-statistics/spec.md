# standalone-phits-roi-statistics Delta Specification

## MODIFIED Requirements

### Requirement: Complete pair and normalization validation

The script SHALL support PHITS `3.37x` and legacy PHITS 3.35 T-Deposit `xyz/xy`
combined dose/error `isumtally=2` pairs (`msdl: {\it calculated by \PHITS}` +
1-2 spaces + `3.37` or `3.37[0-9]` with
`phits_3_37_sumtally_isumtally_2_relative_error_v1`, or `3.35` with
`phits_3_35_sumtally_isumtally_2_relative_error_v1`). Every page and both
files MUST share one exact raw `msdl:` token matching recorded semantics;
mixed-version, mixed-patch, or unknown pairs MUST fail closed.

#### Scenario: Apply the complete validation contract to PHITS 3.37 output

- **WHEN** this capability is used on a PHITS `3.37x` combined dose/error pair
  sharing one identical `3.37` or `3.37[0-9]` `msdl:` marker
- **THEN** it validates array completeness, finite non-negative values,
  axis/slice order, matching geometry, identical raw PHITS `3.37x` version
  markers, output roles, source weights, and sumfactor before using any value,
  binds consumed bytes to digests, and verifies the one-fraction Gy basis
  without trusting output headers alone for cGy

#### Scenario: Legacy PHITS 3.35 retained or completed pair is selected

- **WHEN** an existing PHITS 3.35 combined pair passes supported-format checks
  with matching `phits_3_35_sumtally_isumtally_2_relative_error_v1` semantics
  and valid digests
- **THEN** it remains available for the independent report without a recovery
  write or change to the GUI's evidence requirements

#### Scenario: Mixed-version or unproved pair is rejected

- **WHEN** dose and error files mix PHITS `3.35` and `3.37x` markers, mix `3.37`
  and `3.371` or `3.370` and `3.371` markers, report an unsupported version
  (such as `3.38`, `3.3710`, or `3.37a`), or fail metadata, digest,
  source-weight, or normalization checks
- **THEN** the case fails with a specific reason instead of partial parsing, a
  guessed unit, a GUI-version assumption, or an external rerun
