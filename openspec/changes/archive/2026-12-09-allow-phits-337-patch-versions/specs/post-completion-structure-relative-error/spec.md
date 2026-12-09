# post-completion-structure-relative-error Delta Specification

## MODIFIED Requirements

### Requirement: Authoritative combined dose and error evidence

The evaluator SHALL use only validated all-active-segments Sumtally combined 3D
dose/error grids bound to terminal success, workspace, manifest, mesh, digests,
and `phits_3_37_sumtally_isumtally_2_relative_error_v1` (`msdl: {\it calculated
by \PHITS}` + 1-2 spaces + `3.37` or `3.37[0-9]`) or legacy
`phits_3_35_sumtally_isumtally_2_relative_error_v1` (`3.35`). Every page and
both files MUST share one exact raw `msdl:` token; mixed-version or mixed-patch
pairs MUST fail closed.

#### Scenario: Valid direct PHITS 3.37 combined evidence is available

- **WHEN** current terminal Sumtally evidence directly proves a PHITS `3.37x`
  combined dose and error pair sharing one identical `3.37` or `3.37[0-9]`
  `msdl:` marker, their matching mesh, immutable digests, and
  `phits_3_37_sumtally_isumtally_2_relative_error_v1` semantics
- **THEN** those paired grids are the sole numerical source for evaluation

#### Scenario: Valid legacy PHITS 3.35 combined evidence is reopened

- **WHEN** an existing workspace provides a validated PHITS 3.35 combined
  dose/error pair (`msdl: {\it calculated by \PHITS  3.35}`) with matching
  `phits_3_35_sumtally_isumtally_2_relative_error_v1` semantics
- **THEN** evaluation continues to verify and consume those paired grids
  read-only without migrating summaries

#### Scenario: Combined pair mixes versions or meaning is unproved

- **WHEN** combined dose and error files disagree on PHITS version or patch
  (`3.35` vs `3.37x`, `3.37` vs `3.371`, `3.370` vs `3.371`) or fail semantics,
  pairing, terminal success, manifest, geometry, or digest bindings
- **THEN** evaluation is unavailable without falling back to retained staging,
  PDD, live, per-segment, historical, or unverified data

## ADDED Requirements

### Requirement: Supplemental Combined-Error Receipt and Non-Fallback

Required combined-error evidence SHALL come from the terminal Sumtally summary
or the exact validated `sumtally_relative_error_recovery_summary.json` receipt
when terminal execution succeeded, direct error is absent, and official files
revalidate against unchanged bindings. The evaluator MUST NOT rewrite
summaries, scan receipts, grant stage authority, or fall back to live,
per-segment, `deposit-pdd.out`, historical, retained-staging, or unverified
outputs.

#### Scenario: Supplemental receipt validates alongside PHITS 3.37x outputs

- **WHEN** direct combined-error evidence is absent after terminal Sumtally
  success and the exact supplemental receipt and PHITS `3.37x` pair validate
- **THEN** evaluation consumes those paired grids read-only without rewriting
  summaries
