## ADDED Requirements

### Requirement: Validated External VSM Source Binding for STOP and Retry

Execution binding for a local VSM workspace SHALL record the validated
`vsm_source_handoff_v1` manifest and dump paths, sizes, and SHA-256 digests in
`external_source_binding`. Cooperative STOP and selective retry SHALL be enabled
only when `s-type = 17` matches that binding; unvalidated `s-type = 17`,
`s-type = 18`, or external `file(N)` forms MUST remain unavailable for retry.

#### Scenario: Local VSM invocation is stopped and selectively retried

- **WHEN** a multi-segment local VSM invocation acknowledges a segment-boundary
  STOP request after one segment succeeds and the user later confirms retry
  with unchanged manifest and dump digests
- **THEN** the retained success is preserved unchanged and only pending
  segments execute in fresh staging

#### Scenario: External VSM dump changes before selective retry

- **WHEN** the bound external `.dmp` or manifest digest differs when retry is
  planned or executed
- **THEN** retry is rejected before launching any segment and advises preparing
  a new workspace

### Requirement: Compact Failed-Staging Retention for External VSM

When preserving retained staging after a segment geometry-diagnostic failure,
the adapter SHALL bind the external VSM manifest and `.dmp` SHA-256 evidence
without copying the multi-GB binary `.dmp` into the retained staging directory.

#### Scenario: Local VSM segment fails geometry diagnostics

- **WHEN** a local VSM segment fails geometry diagnostics and staging is
  retained
- **THEN** failed-staging evidence binds the external `.dmp` digest without
  duplicating the `.dmp` file into `analysis/`
