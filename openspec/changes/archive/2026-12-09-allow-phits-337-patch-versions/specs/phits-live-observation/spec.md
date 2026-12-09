# phits-live-observation Delta Specification

## MODIFIED Requirements

### Requirement: Explicit Supported Batch Observation

Observation SHALL support only positively identified PHITS `3.37x` Windows
OpenMP output (`bin/phits_openmp_win.exe`, a single `Version = 3.37[0-9]`
banner in `phits.out`, and matching OpenMP worker records) with bound
runtime values. Filenames alone MUST NOT establish compatibility. The GUI SHALL
show observed remaining batches and prepared total separately (`0 <= remaining
<= prepared`, no within-run regressions) and MUST NOT derive completion,
histories, percent progress, or ETA.

#### Scenario: Supported counter

- **WHEN** a complete supported PHITS `3.37x` record (`Version = 3.370` or
  `3.371`) reports 7 remaining against a prepared budget of 10
- **THEN** the GUI labels these as observed remaining and prepared total, not 3
  verified completed batches

#### Scenario: Version or counter is ambiguous

- **WHEN** identity is absent, `Version` is outside `3.37[0-9]` (such as
  `3.380`, `3.3710`, or `3.37a`), syntax is unknown, or the counter is
  contradictory
- **THEN** batch detail is unavailable rather than inferred from
  `bin/phits_openmp_win.exe` or a fragment

### Requirement: Explicit Live Batch-Variance Pair Support

Live observation SHALL accept one `istdev = -1` directive and, for positively
identified PHITS `3.37x` fresh 3D dose/error pairs (`msdl: {\it calculated by
\PHITS}` + 1-2 spaces + `3.37` or `3.37[0-9]`), support `istdev = 2` and
`istdev = 1` (`1 <= batches <= maxbch`). All pages and both files MUST share
one exact raw `msdl:` token matching `phits.out` when 3-digit, plus variance,
mesh, role, weight, count, maxcas, and seed metadata.

#### Scenario: Generated default input

- **WHEN** a public-generated input contains a single `istdev = -1`
- **THEN** observation setup accepts it while output identity and pair validation
  remain mandatory

#### Scenario: Complete PHITS 3.37 batch-variance pair

- **WHEN** a fresh matching PHITS `3.37x` batch-variance pair (such as `3.370`
  with `3.37` or `3.371` with `3.37` or `3.371`) satisfies the prepared runtime
  budget and all existing live observation checks
- **THEN** the GUI may show its provisional single Isocenter-voxel
  relative-error percentage with the PHITS 3.37 parser identity without changing
  the simulation

#### Scenario: Mixed-version or invalid variance metadata

- **WHEN** the pair mixes `3.35` and `3.37x` markers, mixes `3.37` and `3.371`
  or `3.370` and `3.371` markers, disagrees between `phits.out` (`3.370`) and
  3-digit `msdl:` (`3.371`), or has differing variance modes, invalid batch
  counts, a conflicting seed, or an unsupported variance code
- **THEN** no new voxel error value is published and execution/completion
  authority is unchanged

#### Scenario: Existing history-variance observation

- **WHEN** a matching PHITS `3.37x` history-variance pair satisfies the
  supported format
- **THEN** its live observation remains available under the same existing guards

#### Scenario: Shared post-completion consumers

- **WHEN** a shared parser is used outside live observation
- **THEN** this extension does not grant that caller new batch-variance
  acceptance

## ADDED Requirements

### Requirement: Live Observation Relative-Error Display and Scope

The observer SHALL display only finite positive Isocenter-voxel relative error
times 100 when paired dose is finite positive and `(0, 0, 0)` lies inside one
voxel. It MUST NOT recompute variance, convert batches to histories, derive
convergence or ETA, alter settings, or misidentify `3.37` batch variance as
history-only or `3.35`. Ownership, bounds, confirmation, staleness, reset, and
non-authority SHALL stay unchanged without widening Sumtally or Structure modes.

#### Scenario: Live observation preserves non-authoritative boundary

- **WHEN** a PHITS `3.37x` live pair is displayed in the GUI
- **THEN** it reports only the provisional Isocenter-voxel reference without
  modifying settings or granting downstream authority
