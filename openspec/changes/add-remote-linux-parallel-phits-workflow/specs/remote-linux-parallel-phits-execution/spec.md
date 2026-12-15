# remote-linux-parallel-phits-execution Specification

## Purpose

Define the opt-in, fail-closed workflow, portability, licensing and residency
boundaries, multi-worker chunk independence, uniform-CT variance-reduction
metadata, and return-to-host ingestion contracts for executing PHITS 3.37x
Monte Carlo chunks in parallel across user-managed Linux workstations or
region-pinned private cloud VMs.

## ADDED Requirements

### Requirement: Portable Linux Execution Bundle Export Without Tool Redistribution

Bundle preparation for remote Linux execution SHALL export only study inputs,
normalized relative include and tally references (`infl:{...}` and relative
output paths), POSIX LF line endings, a reusable local-disk runner template, and
chunk manifest metadata. It MUST reject host-specific absolute Windows paths,
UNC/network paths, personal workstation paths, patient identifiers, credentials,
SSH keys, cloud URLs/IDs, proprietary PHITS binaries, and cross-section
libraries.

#### Scenario: Portable Linux bundle exported cleanly

- **WHEN** remote bundle export runs on a valid prepared 3D-CRT workspace
- **THEN** exported PHITS inputs use relative `infl:` and tally paths with LF
  line endings, contain zero host-specific absolute paths or personal
  identifiers, and include no PHITS binaries or nuclear data files

#### Scenario: Bundle contains host-locked absolute path or credential

- **WHEN** an input template or configuration retains a Windows absolute path,
  unresolved host dependency, password literal, or private path
- **THEN** remote bundle export fails closed before generating the chunk plan

### Requirement: User-Managed Linux Runtime Verification and Local-Disk Execution

Worker runners SHALL consume only a user-supplied PHITS 3.37x Linux runtime
(or SHA-256-verified user `.tar.gz`), MUST NOT persist credentials, keys, or
cloud URLs, and MUST execute PHITS on local worker disk rather than network
storage. Public docs SHALL state operator access-isolation and regional
residency responsibility.

#### Scenario: User-supplied PHITS runtime verified and executed on local disk

- **WHEN** a worker runner executes an assigned chunk on a user-managed Linux
  host with a verified PHITS 3.37x Linux executable (or SHA-256-verified
  user-private `.tar.gz` unpacked to local scratch)
- **THEN** it checks executable permissions, shared library availability (`ldd`),
  and runtime environment variables (`PHITSPATH`, `PATH`, `OMP_NUM_THREADS`), runs
  PHITS strictly on local disk, and emits a SHA-256-bound execution receipt and
  compact outputs into the chunk's isolated output directory

#### Scenario: Credential or unverified runtime archive detected

- **WHEN** configuration or runner generation attempts to embed a password,
  SSH key, or unverified runtime archive mismatching its expected SHA-256
- **THEN** validation fails closed and refuses to launch PHITS

### Requirement: Multi-Worker Independent Chunking and Output Isolation

A parallel multi-worker chunk plan SHALL assign each chunk a unique `chunk_id`,
a unique positive transport `rseed` (distinct from peer chunks and from
`sampling.dump_seed` for `s-type = 17`), bounded histories satisfying
`maxcas * maxbch <= sampling.histories` for `no_recycling` sources, and an
isolated output directory (`run_01/`, `run_02/`, ...).

#### Scenario: Multi-worker chunk plan generated

- **WHEN** a researcher prepares a 4-worker parallel chunk plan for a single
  beam
- **THEN** `remote_linux_chunk_plan_manifest.json` records 4 distinct `chunk_id`
  values, 4 strictly distinct `rseed` values, and 4 non-overlapping output
  directories

#### Scenario: Duplicate seed or colliding output folder detected

- **WHEN** two entries in a chunk plan share the same `rseed` or target the
  same output directory
- **THEN** plan validation fails closed before any worker execution is
  authorized

### Requirement: Optional Local-Disk Dump Staging and Pre-Hook Integrity Verification

For `vsm_source_handoff_v1` (`s-type = 17`) sources, bundles MAY omit `.dmp`
files when paired with local worker `.dmp` staging or a generic user-supplied
local pre-hook. Any staged or materialized `.dmp` MUST pass byte-size,
`80`-byte record-count, and SHA-256 checks before launching PHITS, without
coupling to private repositories.

#### Scenario: Pre-hook materialized dump verified on worker local disk

- **WHEN** a worker session materializes a local `.dmp` onto worker scratch disk
  via direct staging or an operator-supplied local pre-hook command
- **THEN** the worker verifies byte size, record count, and SHA-256 digest
  against the manifest before launching PHITS and keeps multi-GB `.dmp` blobs
  out of compact return archives

#### Scenario: Staged or pre-hook dump fails integrity check

- **WHEN** a worker `.dmp` differs in byte size, record count, or SHA-256 digest
  from its manifest specification
- **THEN** the worker aborts fail-closed before launching PHITS

### Requirement: Uniform-CT `[Importance]` Metadata and Aggregation Safety

Remote chunk preparation SHALL support uniform-CT `[Importance]` splitting
(`part = all`, outer air and collimator set to `1`, and every `CTuniverse.inp`
material cell set to `imp = N >= 1`) and MUST record `imp` in both the chunk
plan manifest and each worker execution receipt. Default history-count
`Sumtally` (`isumtally = 2`) merging of same-beam chunks MUST reject mismatched
`imp` values across merged chunks.

#### Scenario: Uniform-imp chunks prepared and merged safely

- **WHEN** all returned chunks for a beam share identical uniform-CT
  `[Importance] = 16` metadata and pass clean geometry verification
- **THEN** host `Sumtally (isumtally = 2)` accepts the chunks using
  proportional history weights and preserves `Gy/source` normalization

#### Scenario: Mismatched-imp same-beam chunks under history-count Sumtally

- **WHEN** host ingestion attempts to merge a non-VR (`imp = 1`) chunk and a
  VR (`imp = 24`) chunk of the same beam using standard history-count weights
- **THEN** host ingestion fails closed with a variance-mismatch error

### Requirement: Fail-Closed Host Ingestion and Provenance Verification

Host ingestion SHALL accept returned worker chunks into `Sumtally` and
`phits2dicom` RT Dose export only when all expected tallies and execution
receipts exist, match `remote_linux_chunk_plan_manifest.json` provenance and
SHA-256 digests, and report zero `lost_particles`, `geometry_recovering`, and
`unrecovered_errors`, while preserving `RELATIVE` / `GY` calibration boundaries.

#### Scenario: Clean worker chunk outputs ingested into host Sumtally and RTDOSE

- **WHEN** all planned worker chunks return valid receipts with `lost = 0`,
  `geometry_recovering = 0`, `unrecovered = 0`, and SHA-256-verified non-empty
  3D tallies matching chunk provenance
- **THEN** host `Sumtally` and `phits2dicom` may synthesize the combined
  3D-CRT RT Dose output preserving the workspace's calibration state

#### Scenario: Worker returns nonzero lost particles or missing outputs

- **WHEN** any returned worker `phits.out` reports nonzero `lost_particles` or
  `unrecovered_errors`, fails SHA-256 receipt verification, or lacks a required
  tally file
- **THEN** host ingestion rejects the incomplete batch and prevents RT Dose
  publication
