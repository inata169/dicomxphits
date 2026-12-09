## ADDED Requirements

### Requirement: Section-Aware Staging for Local VSM Source Inputs

The direct PHITS segment adapter SHALL parse PHITS input sections so a
`file = ...` directive inside `[Source]` for a validated local VSM workspace is
classified as a read-only external source input rather than a declared tally
output. The adapter MUST NOT copy multi-GB `.dmp` files into per-segment staging
directories or treat `.dmp` as writable or removable.

#### Scenario: Local VSM segment stages without copying or modifying the dump

- **WHEN** the direct segment adapter stages and runs a validated local VSM
  segment with a mock PHITS runner
- **THEN** workspace-local text inputs are staged as usual, the external `.dmp`
  is verified read-only without per-segment duplication or mutation, and no
  `*_err` companion is required for the `.dmp` path

### Requirement: Pre-Launch External VSM Dump Verification

Before committing a PHITS child process for a local VSM segment, the adapter
SHALL revalidate the bound external VSM manifest and dump integrity (through
`segment_preflight.checkpoint()`) and MUST fail closed without launching PHITS
if the external files changed or became invalid.

#### Scenario: External `.dmp` is tampered with before segment launch

- **WHEN** the external `.dmp` file bytes or size change between workspace
  preparation and segment execution
- **THEN** pre-launch validation fails closed before committing the PHITS child
  process
