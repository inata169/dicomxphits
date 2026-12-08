# phits-live-observation Delta Specification

## MODIFIED Requirements

### Requirement: Explicit Supported Batch Observation

Observation SHALL support only positively identified PHITS 3.37 Windows OpenMP
output (`bin/phits_openmp_win.exe`, `Version = 3.370` in `phits.out`, and
matching OpenMP worker records) with reviewed syntax and bound prepared runtime
values. A filename or layout alone MUST NOT establish version compatibility.
The GUI SHALL show observed remaining batches and prepared total separately,
requiring an integer remaining count between zero and the prepared total and
rejecting within-run regressions. It MUST NOT derive completion, histories,
percent progress or ETA from that counter. Other modes, versions or
unrecognized records SHALL report unsupported without changing the simulation.

#### Scenario: Supported counter

- **WHEN** a complete supported PHITS 3.37 record reports 7 remaining against a
  prepared budget of 10
- **THEN** the GUI labels these as observed remaining and prepared total, not 3
  verified completed batches

#### Scenario: Version or counter is ambiguous

- **WHEN** identity is absent, `Version` is not `3.370`, syntax is unknown, or
  the counter is contradictory
- **THEN** batch detail is unavailable rather than inferred from
  `bin/phits_openmp_win.exe` or a fragment

### Requirement: Explicit Live Batch-Variance Pair Support

Live observation SHALL accept the public generator's single explicit
`istdev = -1` input directive without changing the input or treating that
directive as sufficient output compatibility evidence. Duplicate, malformed,
or other explicit variance directives SHALL remain unsupported.

For positively identified PHITS 3.37 Windows OpenMP fresh primary 3D dose/error
pairs (`msdl: {\it calculated by \PHITS  3.37}`), live Isocenter-voxel
observation SHALL support both history-variance metadata (`istdev = 2`) and
reviewed batch-variance metadata (`istdev = 1`). Both files MUST agree on
PHITS version marker, variance mode, mesh, role pairing, source-weight and
count metadata, prepared maxcas, and restart/seed identity. Batch-variance
counts MUST be positive integral values no greater than prepared maxbch.
Unknown, mixed-version, partial, non-finite, or contradictory records MUST
yield unavailable.

The observer SHALL display only the reported finite positive Isocenter-voxel
relative error multiplied by 100, with the existing positive-dose and unique
bin-interior requirements. It MUST NOT recompute variance, convert batches to
histories, derive convergence/ETA, or change any calculation setting. The
extended PHITS 3.37 parser identity MUST NOT falsely identify batch-variance
acceptance as the legacy history-only format or as PHITS 3.35.

Existing ownership, provenance, read bounds, successive-sample confirmation,
staleness, reset, and non-authoritative behavior SHALL remain unchanged. This
extension SHALL NOT widen accepted modes in Sumtally, Structure evaluation, or
other shared-parser callers outside live observation.

#### Scenario: Generated default input

- **WHEN** a public-generated input contains a single `istdev = -1`
- **THEN** observation setup accepts it while output identity and pair validation
  remain mandatory

#### Scenario: Complete PHITS 3.37 batch-variance pair

- **WHEN** a fresh matching PHITS 3.37 batch-variance pair satisfies the
  prepared runtime budget and all existing live observation checks
- **THEN** the GUI may show its provisional single Isocenter-voxel
  relative-error percentage with the PHITS 3.37 parser identity without changing
  the simulation

#### Scenario: Mixed-version or invalid variance metadata

- **WHEN** the pair mixes PHITS 3.35 and 3.37 markers, has differing variance
  modes, invalid batch counts, a conflicting seed, or an unsupported variance
  code
- **THEN** no new voxel error value is published and execution/completion
  authority is unchanged

#### Scenario: Existing history-variance observation

- **WHEN** a matching PHITS 3.37 history-variance pair satisfies the supported
  format
- **THEN** its live observation remains available under the same existing guards

#### Scenario: Shared post-completion consumers

- **WHEN** a shared parser is used outside live observation
- **THEN** this extension does not grant that caller new batch-variance
  acceptance
