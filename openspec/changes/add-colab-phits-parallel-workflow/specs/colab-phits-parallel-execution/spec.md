# colab-phits-parallel-execution Specification

## Purpose

Define the opt-in, fail-closed workflow, portability, licensing-boundary,
multi-session chunk independence, uniform-CT variance-reduction metadata, and
return-to-host ingestion contracts for executing PHITS 3.37x Monte Carlo
chunks in parallel across ephemeral cloud Linux sessions such as Google Colab.

## ADDED Requirements

### Requirement: Portable Execution Bundle Export Without Tool Redistribution

Bundle preparation for remote cloud execution SHALL export only study inputs,
relative include and tally references (`infl:{...}` and relative output paths),
and chunk manifest metadata. It MUST reject host-specific absolute Windows
paths, drive/network paths, patient identifiers, facility credentials,
proprietary PHITS binaries, and cross-section libraries.

#### Scenario: Portable bundle exported cleanly

- **WHEN** remote bundle export runs on a valid prepared 3D-CRT workspace
- **THEN** exported PHITS inputs use relative `infl:` and tally paths,
  contain zero host-specific absolute paths or personal identifiers, and
  include no PHITS binaries or nuclear data files

#### Scenario: Bundle contains host-locked absolute path

- **WHEN** an input template retains a Windows absolute path or unresolved host
  dependency outside the supported relative contract
- **THEN** remote bundle export fails closed before generating the chunk plan

### Requirement: User-Supplied PHITS 3.37x Bootstrap and Local-SSD Staging

Cloud bootstrap and runner templates SHALL consume only a user-supplied private
PHITS 3.37x archive (`PHITS337.zip` or a user-private cached Linux `.tar.gz`),
MUST keep archives and outputs non-public, MUST prompt interactively without
persisting ZIP passwords, and MUST unpack and execute PHITS on local SSD
(`/content/...`) rather than executing over mounted Google Drive.

#### Scenario: User-supplied PHITS runs from ephemeral local SSD

- **WHEN** a Colab runner script prepares a worker session from a user-private
  archive containing a verified Ubuntu 24.04 PHITS executable and shared
  libraries
- **THEN** it unpacks and executes PHITS under local `/content/...`, verifies
  executable permissions and runtime environment variables (`PHITSPATH`, `PATH`,
  `OMP_NUM_THREADS`), and copies only compact outputs back to Drive

#### Scenario: Archive password persisted in generated artifact

- **WHEN** configuration or runner generation attempts to embed a ZIP password
  or non-interactive credential literal in scripts, notebooks, or manifests
- **THEN** validation fails closed and refuses to emit the credential

### Requirement: Multi-Session Independent Chunking and Output Isolation

A parallel multi-session chunk plan SHALL assign each worker chunk a unique
`chunk_id`, a unique positive transport `rseed` (distinct from peer chunks and
from `sampling.dump_seed` for `s-type = 17`), bounded histories satisfying
`maxcas * maxbch <= sampling.histories` for `no_recycling` sources, and an
isolated output directory (`run_01/`, `run_02/`, ...).

#### Scenario: Multi-session chunk plan generated

- **WHEN** a researcher prepares a 4-worker parallel chunk plan for a single
  beam
- **THEN** the chunk manifest records 4 distinct `chunk_id` values, 4 strictly
  distinct `rseed` values, and 4 non-overlapping output directories

#### Scenario: Duplicate seed or colliding output folder detected

- **WHEN** two entries in a chunk plan share the same `rseed` or target the
  same Drive output directory
- **THEN** plan validation fails closed before any worker execution is
  authorized

### Requirement: Optional Ephemeral Local VSM Dump Generation Hook

When configured for local `vsm_source_handoff_v1` (`s-type = 17`) sources, the
workflow MAY omit multi-gigabyte `.dmp` files from Drive transfer when paired
with an approved local dump-generation pre-hook under `/content/`. Every staged
or generated `.dmp` MUST pass byte-size, record-count, and SHA-256 verification
matching the handoff contract before launching PHITS.

#### Scenario: Ephemeral local dump generated and verified on worker SSD

- **WHEN** a worker session uses an approved local dump-generation pre-hook on
  `/content/` with locked manifest inputs
- **THEN** the worker generates the local `.dmp` onto `/content/`, verifies its
  size, record count, and SHA-256 digest before launching PHITS, and avoids
  uploading multi-GB `.dmp` blobs to persistent Drive output storage

#### Scenario: Generated or staged dump fails integrity check

- **WHEN** a worker dump differs in byte size, record count, or SHA-256 digest
  from its manifest specification
- **THEN** the worker aborts before launching PHITS

### Requirement: Uniform-CT `[Importance]` Metadata and Aggregation Safety

Remote chunk preparation SHALL support uniform-CT `[Importance]` splitting
(`part = all`, outer air and collimator set to `1`, and every `CTuniverse.inp`
material cell set to `imp = N >= 1`) and MUST record `imp` in chunk metadata.
Default history-count `Sumtally` (`isumtally = 2`) merging of same-beam chunks
MUST reject mismatched `imp` values across merged chunks.

#### Scenario: Uniform-imp chunks prepared and merged safely

- **WHEN** all returned chunks for a beam share identical uniform-CT
  `[Importance] = 16` metadata and pass clean geometry verification
- **THEN** host `Sumtally (isumtally = 2)` accepts the chunks using
  proportional history weights and preserves `Gy/source` normalization

#### Scenario: Mismatched-imp same-beam chunks under history-count Sumtally

- **WHEN** host ingestion attempts to merge a non-VR (`imp = 1`) chunk and a
  VR (`imp = 24`) chunk of the same beam using standard history-count weights
- **THEN** host ingestion fails closed with a variance-mismatch error

### Requirement: Fail-Closed Host Ingestion and Guarded Runtime Teardown

Host ingestion SHALL accept returned cloud chunks into `Sumtally` and
`phits2dicom` RT Dose export only when all expected tallies exist, match plan
provenance, and report zero `lost_particles`, `geometry_recovering`, and
`unrecovered_errors`, while preserving `RELATIVE` boundaries. Automated batch
templates SHALL invoke `runtime.unassign()` after completion or error exit.

#### Scenario: Clean cloud chunk outputs ingested into host Sumtally and RTDOSE

- **WHEN** all planned worker chunks return `lost = 0`, `geometry_recovering = 0`,
  `unrecovered = 0`, and valid non-empty 3D tallies matching chunk provenance
- **THEN** host `Sumtally` and `phits2dicom` may synthesize the combined
  3D-CRT RT Dose output preserving the workspace's calibration state

#### Scenario: Worker returns nonzero lost particles or missing outputs

- **WHEN** any returned worker `phits.out` reports nonzero `lost_particles` or
  `unrecovered_errors`, or lacks a required tally file
- **THEN** host ingestion rejects the incomplete batch and prevents RT Dose
  publication

#### Scenario: Batch template includes guarded session teardown

- **WHEN** the reusable Colab batch template finishes copying validated outputs
  to isolated Drive storage (or exits after an error trap)
- **THEN** it invokes `runtime.unassign()` to release the Colab runtime
