# research-partial-tally-rtdose Delta Specification

## MODIFIED Requirements

### Requirement: Identifiable Retained Partial Tally Snapshot

Research partial-tally export SHALL require a prepared public fixed-field
3D-CRT full-plan workspace with exactly one active treatment segment. That
segment MUST have authoritative retained-staging evidence either from a
positively identified PHITS 3.37 Windows OpenMP invocation
(`bin/phits_openmp_win.exe` with `Version = 3.370` in bound `phits.out` and
`msdl: {\it calculated by \PHITS  3.37}` in retained tallies) or from a
previously issued, unmodified legacy PHITS 3.35 Windows OpenMP contract. The
invocation MUST qualify under either the recorded Windows status `0xC00000FD`
contract or the Bound Post-Batch Failure Evidence requirement. Recorded
progress from that invocation MUST establish that the last planned batch was
reported and the final geometry diagnostic summary is absent. Timeout, user
stop, known positive geometry diagnostics, mixed-version pairs, contradictory
evidence, and ambiguous provenance MUST be rejected. Missing diagnostics MUST
remain recorded as unavailable.

The operator SHALL explicitly select the bound retained staging directory.
The system MUST revalidate the workspace manifest, preparation, execution
identity, preflight when present, staged inputs, and every consumed output
against the existing authoritative records. It MUST require safe
workspace-relative paths and the exact manifest-derived tally set. Each
required tally MUST pass bounded format and content checks. The primary dose
and error pair MUST match the prepared mesh, contain finite data for every
bin, and agree on the PHITS version marker, saved batch, histories per batch,
variance mode, source weight, and restart seed. Each other required tally MUST
agree on the PHITS version marker, saved batch, histories per batch, variance
mode, and restart seed. The saved batch count MUST be positive and exactly one
below the prepared budget. The saved restart seed MUST agree with the recorded
start seed of the reported last batch.
Progress, timestamps, or file presence alone MUST grant no export authority.

#### Scenario: PHITS 3.37 last batch was reported and preceding batch was saved

- **GIVEN** a synthetic prepared case with one active segment and four planned
  batches run under PHITS 3.37 (`bin/phits_openmp_win.exe`, `Version = 3.370`)
- **WHEN** its recorded stack overflow follows the report of batch four and
  the intact retained PHITS 3.37 tally set records batch three
- **THEN** the preview reports three of four batches saved and final geometry
  diagnostics unavailable
- **AND** the existing stack-overflow evidence and receipt contract still applies

#### Scenario: Retained evidence cannot establish one complete snapshot

- **WHEN** a tally is missing, truncated, mismatched, mixes PHITS 3.35 and 3.37
  markers, lacks matching version proof in `phits.out`, is changed, linked,
  outside the workspace, or from another invocation
- **THEN** export is unavailable and no source or destination artifact changes

### Requirement: Bound Post-Batch Failure Evidence

For an additional nonzero exit, the system SHALL require a versioned record
created by the segment adapter when the directly launched PHITS child
returns. It MUST bind the unmodified numeric child exit code, invocation
and segment identities, prepared batch and effective thread counts, the
retained staging identity, and SHA-256 digests of stdout, stderr and
`phits.out` at safe workspace-relative paths. A retained log without
the recorded invocation binding MUST NOT grant this eligibility.

For PHITS 3.37 invocations, the bounded validator SHALL establish from the
bound `bin/phits_openmp_win.exe` stdout and `phits.out` (`Version = 3.370`)
records that the last planned batch report agrees with `phits.out` and precedes
the complete supported finalization records for the prepared workers. The
validator MUST reject a timeout, user stop, launcher or controller failure, an
input, transport, or geometry error that contradicts the observed sequence,
unverified PHITS version identity, and evidence that is missing, malformed, out
of sequence or otherwise ambiguous. A nonzero code alone MUST NOT attest to the
exit phase. The supported sequence SHALL be described as observed finalization
followed by process failure.

The GUI preview and export receipt SHALL record the eligibility route,
observed phase, original exit code and saved and planned batch counts.
The new receipt SHALL bind the terminal evidence and MUST preserve the
existing revalidation and research-only disposition. Verification SHALL
continue to support previously issued PHITS 3.35 stack-overflow and post-batch
receipts under their original contract without migrating stored evidence.
Ordinary downstream, retry, and geometry-recovery authority MUST remain
independent of the new evidence.

#### Scenario: PHITS 3.37 direct child exits follow recorded finalization

- **WHEN** a synthetic nonzero exit outside the stack-overflow route follows
  valid, invocation-bound PHITS 3.37 (`bin/phits_openmp_win.exe`,
  `Version = 3.370`) finalization evidence and the retained PHITS 3.37 tally
  passes its existing checks
- **THEN** research preview can offer export and records the observed phase and
  exact exit code for that invocation

#### Scenario: Executable filename lacks version proof in phits.out

- **WHEN** `bin/phits_openmp_win.exe` is recorded but bound `phits.out` lacks
  `Version = 3.370` or reports an unsupported version
- **THEN** post-batch failure evidence is unavailable

#### Scenario: Existing PHITS 3.35 receipt is reopened

- **WHEN** a previously issued PHITS 3.35 stack-overflow or post-batch receipt
  and its evidence still validate under their original contract
- **THEN** the GUI verifies the existing export with no evidence migration
