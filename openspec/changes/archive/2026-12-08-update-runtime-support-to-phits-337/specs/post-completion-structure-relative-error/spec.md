# post-completion-structure-relative-error Delta Specification

## MODIFIED Requirements

### Requirement: Authoritative combined dose and error evidence

The evaluator SHALL use only the validated all-active-segments Sumtally
combined 3D dose and its paired combined statistical-relative-error grid. It
SHALL bind both grids to terminal Sumtally success, the current workspace,
canonical manifest, mesh geometry, supported combined-`r.err` semantics (both
reviewed PHITS 3.37 `phits_3_37_sumtally_isumtally_2_relative_error_v1` with
`msdl: {\it calculated by \PHITS  3.37}` and legacy read-only PHITS 3.35
`phits_3_35_sumtally_isumtally_2_relative_error_v1` with
`msdl: {\it calculated by \PHITS  3.35}`), and immutable file and evidence
digests. Both files in the combined dose/error pair MUST share the exact same
PHITS version marker and MUST match the recorded pair semantics; mixed-version
or unknown-version pairs MUST fail closed. Combined-error parsing and its
pairing with combined dose SHALL be implemented and verified before the
evaluator is available.

The required combined-error evidence SHALL come either directly from the
terminal Sumtally execution summary or from the one exact validated
`sumtally_relative_error_recovery_summary.json` supplemental receipt defined by
the accepted recovery contract. Supplemental evidence is eligible only when
the terminal execution succeeded, direct combined-error evidence is absent,
and the current official dose/error files independently revalidate against the
unchanged execution, generation, manifest, geometry, semantic, and digest
bindings. The evaluator MUST NOT rewrite the terminal summary, scan for
receipts, or let supplemental evidence affect any other stage authority.

The evaluator MUST NOT use live or per-segment values, `deposit-pdd.out`, a
historical workspace result, a retained staging file directly, or an
unverified output as a fallback.

#### Scenario: Valid direct PHITS 3.37 combined evidence is available

- **WHEN** current terminal Sumtally evidence directly proves a PHITS 3.37
  combined dose and error pair (`msdl: {\it calculated by \PHITS  3.37}`),
  their matching mesh, immutable digests, and
  `phits_3_37_sumtally_isumtally_2_relative_error_v1` semantics
- **THEN** those paired grids are the sole numerical source for evaluation

#### Scenario: Valid legacy PHITS 3.35 combined evidence is reopened

- **WHEN** an existing workspace provides a validated PHITS 3.35 combined
  dose/error pair (`msdl: {\it calculated by \PHITS  3.35}`) with matching
  `phits_3_35_sumtally_isumtally_2_relative_error_v1` semantics
- **THEN** evaluation continues to verify and consume those paired grids
  read-only without migrating summaries

#### Scenario: Combined pair mixes versions or meaning is unproved

- **WHEN** combined dose and error files disagree on PHITS version (`3.35` vs
  `3.37`) or fail semantics, pairing, terminal success, manifest, geometry, or
  digest bindings
- **THEN** evaluation is unavailable without falling back to retained staging,
  PDD, live, per-segment, historical, or unverified data
