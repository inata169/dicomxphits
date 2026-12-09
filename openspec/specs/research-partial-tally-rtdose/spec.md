# research-partial-tally-rtdose Specification

## Purpose

Define explicit research-only RT Dose export from a validated saved
partial PHITS tally after a recorded terminal stack overflow or verified
post-batch finalization.

## Requirements

### Requirement: Identifiable Retained Partial Tally Snapshot

Research partial-tally export SHALL require a full-plan workspace with one
active segment whose retained staging comes from `bin/phits_openmp_win.exe`
(`Version = 3.37[0-9]` in `phits.out`, `msdl:` `3.37` or `3.37[0-9]` with 1-2
spaces) or legacy PHITS 3.35, under `0xC00000FD` or Bound Post-Batch Failure
Evidence, with last planned batch reported and final geometry diagnostics
absent. Timeout, stop, positive diagnostics, and mixed versions or patches MUST
be rejected.

#### Scenario: PHITS 3.37 last batch was reported and preceding batch was saved

- **GIVEN** a synthetic prepared case with one active segment and four planned
  batches run under PHITS `3.37x` (`bin/phits_openmp_win.exe`, `Version = 3.370`
  or `3.371`)
- **WHEN** its recorded stack overflow follows the report of batch four and
  the intact retained PHITS `3.37x` tally set records batch three with a
  consistent `msdl:` marker (`3.37` or matching `3.371`)
- **THEN** the preview reports three of four batches saved and final geometry
  diagnostics unavailable
- **AND** the existing stack-overflow evidence and receipt contract still applies

#### Scenario: Retained evidence cannot establish one complete snapshot

- **WHEN** a tally is missing, truncated, mismatched, mixes `3.35` and `3.37x`
  markers, mixes `3.37` and `3.371` or `3.370` and `3.371` markers, disagrees
  between `phits.out` and 3-digit `msdl:`, lacks valid version proof in
  `phits.out`, is changed, linked, outside the workspace, or from another
  invocation
- **THEN** export is unavailable and no source or destination artifact changes

### Requirement: Confirmed Export With Independent Authority

The GUI SHALL offer an explicit research-only export action on an eligible
failed workspace. Preview SHALL be read-only and SHALL present the failed
segment, exit code, saved and planned counts, unavailable diagnostics, and
research-only disposition. Export SHALL require explicit acknowledgement of
that preview. It MUST acquire exclusive workspace mutation ownership,
revalidate the evidence and destination state before writes, and require a
new preview if the confirmed state changed. It MUST revalidate the bound
inputs and intermediates before each tool launch and before final publication.

The system SHALL use private intermediates and a dedicated research output
location. It MUST preserve the source execution records, original tallies,
and any ordinary downstream artifacts. The original PHITS stage MUST remain
failed. The export MUST NOT authorize ordinary Sumtally, RTDOSE, selective
retry, or existing geometry-recovery actions. Export MUST run only the
existing tally aggregation and DICOM conversion operations. It MUST NOT
launch or resume segment particle transport.

#### Scenario: The operator confirms a current snapshot

- **WHEN** the operator acknowledges the exact preview and all evidence still validates
- **THEN** only the explicitly requested research export runs
- **AND** the original failed record and ordinary workflow authority remain unchanged

#### Scenario: The preview is abandoned or becomes stale

- **WHEN** the operator cancels, omits acknowledgement, or a bound input or destination changes before export
- **THEN** no external tool starts and no artifact is published

### Requirement: Preserved Dose Semantics and Verifiable Provenance

Research export SHALL enforce the existing full-plan delivery, coordinate,
calibration, MU, fraction-count, physical dose, and RT Dose validation
contracts on the accepted tally snapshot. It MUST use the saved tally's
normalization and MUST NOT scale the dose by the saved/planned batch ratio.
The final DICOM SHALL include a valid `DoseComment` containing
`RESEARCH ONLY`, `PARTIAL PHITS`, and the saved/planned batch counts. Adding
the comment MUST preserve the numerical and spatial attributes and the
validated frozen-plan reference.

The final output SHALL be published new-only with a versioned JSON receipt
in a separate research export location. The receipt MUST bind the confirmed
preview and source execution, exit code, saved and planned batch counts,
histories per batch, unavailable geometry diagnostics, consumed tally
digests, and final RT Dose SHA-256. Paths in the receipt MUST be
workspace-relative. The export MUST be presented as available only after
both the DICOM and receipt validate. Failure or interruption MUST leave the
source evidence intact and MUST NOT expose a partial bundle as an accepted
export. Re-open MUST validate the `DoseComment`, semantic binding, and digest
against the receipt before presenting an existing result.

#### Scenario: A labelled research dose is published

- **WHEN** a synthetic snapshot completes aggregation and conversion with fake runners
- **THEN** the reopened DICOM has the required comment and its physical dose, placement, and frozen-plan reference satisfy the existing contracts
- **AND** its SHA-256 matches the receipt, with no saved/planned-ratio correction

#### Scenario: A final result is missing or altered

- **WHEN** an export stops partway or its DICOM, required label, or receipt is later missing, mismatched, or altered
- **THEN** no complete research export is reported

### Requirement: Bound Post-Batch Failure Evidence

For an additional nonzero exit, a versioned adapter record MUST bind numeric
exit code, invocation/segment IDs, batch/thread counts, staging ID, and
workspace-relative digests of stdout, stderr, and `phits.out`. For PHITS
`3.37x`, `bin/phits_openmp_win.exe` stdout and `phits.out` (`Version =
3.37[0-9]`) MUST prove last planned batch agrees with `phits.out` and precedes
all workers' finalization records, rejecting timeout, stop, launcher failure,
errors, or ambiguous identity.

#### Scenario: PHITS 3.37 direct child exits follow recorded finalization

- **WHEN** a synthetic nonzero exit outside the stack-overflow route follows
  valid, invocation-bound PHITS `3.37x` (`bin/phits_openmp_win.exe`,
  `Version = 3.370` or `3.371`) finalization evidence and the retained PHITS
  `3.37x` tally passes its existing checks
- **THEN** research preview can offer export and records the observed phase and
  exact exit code for that invocation

#### Scenario: Executable filename lacks version proof in phits.out

- **WHEN** `bin/phits_openmp_win.exe` is recorded but bound `phits.out` lacks
  `Version = 3.37[0-9]` or reports an unsupported version (such as `3.380` or
  `3.3710`)
- **THEN** post-batch failure evidence is unavailable

#### Scenario: Existing PHITS 3.35 receipt is reopened

- **WHEN** a previously issued PHITS 3.35 stack-overflow or post-batch receipt
  and its evidence still validate under their original contract
- **THEN** the GUI verifies the existing export with no evidence migration

### Requirement: Retained Partial Tally Revalidation and Consistency

The operator SHALL select the bound retained staging directory, and
revalidation MUST verify manifest, preparation, execution, preflight, staged
inputs, safe paths, and exact tally set. All required tallies MUST share one
exact raw `msdl:` token matching `phits.out` when 3-digit, matching saved batch
(`prepared - 1 > 0`), `maxcas`, variance mode, seed matching last batch start
seed, and primary mesh/weight. Timestamps or file presence alone MUST grant no
authority.

#### Scenario: Retained tallies match invocation patch and restart metadata

- **WHEN** all retained PHITS `3.37x` tallies agree on raw `msdl:` token,
  saved batch count, variance mode, `maxcas`, and last-batch start seed
- **THEN** revalidation accepts the snapshot as an eligible partial-tally candidate

### Requirement: Post-Batch Receipt Provenance and Legacy 3.35 Compatibility

The GUI preview and export receipt SHALL record eligibility route, observed
phase as finalization followed by process failure, exact exit code, and
saved/planned batch counts, binding terminal evidence and preserving
research-only disposition. Verification SHALL continue supporting legacy PHITS
3.35 receipts without migrating stored evidence. Ordinary downstream, retry, and
geometry-recovery authority MUST remain independent.

#### Scenario: Post-batch export records bounded provenance without widening authority

- **WHEN** an eligible PHITS `3.37x` post-batch export completes
- **THEN** the receipt records finalization-followed-by-failure provenance while
  keeping ordinary workflow stages failed
