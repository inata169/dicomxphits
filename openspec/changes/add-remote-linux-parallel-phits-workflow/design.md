# Design: Opt-In Remote Linux Parallel PHITS 3.37 Execution Workflow

## Context

High-statistics 3D Monte Carlo dose evaluation (`0.027 cc` voxel resolution) requires `10^8`–`10^10` effective histories depending on field aperture and variance-reduction efficiency. While downstream uniform-CT `[Importance]` variance reduction yields major figure-of-merit (FOM) gains on small and medium fields without altering source normalization or DICOM geometry, large fields (`30 x 30 cm2` and larger) already transmit a large fraction of source photons into the CT volume and saturate CT-splitting FOM at roughly `2x`. Distributing independent Monte Carlo chunks across multiple user-managed Linux workstations or region-pinned private cloud VMs (for example, domestic-region AWS EC2 or GCP Compute Engine instances) complements single-workstation variance reduction cleanly without altering PHITS physics or DICOM geometry contracts.

This design supersedes the unimplemented Colab-specific proposal (`add-colab-phits-parallel-workflow`) so `dicomxphits` stays platform-neutral and avoids recommending unmanaged consumer cloud notebooks/drives where physical data residency and third-party access isolation cannot be pinned.

## Architectural Decisions & Trade-Offs

### 1. Licensing, Access-Control & Regional Residency Guardrails
- **Decision**: `dicomxphits` exports only workspace inputs, generic runner templates, and chunk manifests; it NEVER bundles, fetches from mirrors, or redistributes PHITS binaries, cross-section (`XS`) libraries, archive passwords, SSH keys, or facility/cloud identifiers.
- **Operator Responsibility**: Operators supply their own licensed PHITS 3.37x Linux installation or private Linux archive on compute nodes under their exclusive administrative control (e.g., private Linux hosts or region-pinned AWS/GCP VMs with SSH key-only authentication and disabled password login), keeping inputs limited to confirmed non-patient phantoms and complying with PHITS licensing, third-party access prevention, and applicable export-control / regional residency rules.
- **Zero Credential Persistence**: Generated manifests, runner templates, logs, and documentation MUST NOT embed passwords, tokens, private keys, cloud project/bucket IDs, or personal workstation paths.

### 2. Portable Linux Bundle & User-Managed Local-Disk Execution
- **Decision**: Never execute PHITS or read XS cross-section tables directly over high-latency network-mounted storage (NFS, SMB, or FUSE object mounts).
- **Workflow**:
  1. Export a self-contained portable Linux bundle containing sanitized PHITS inputs with relative `infl:{...}` includes, relative tally paths, POSIX LF line endings, `remote_linux_chunk_plan_manifest.json`, and a reusable runner template (`run_phits_linux_chunk.py`).
  2. On each Linux worker, stage or verify the user-supplied PHITS 3.37x Linux runtime on local worker disk (`/tmp/...`, `/var/tmp/...`, or local NVMe/SSD scratch) — optionally unpacking a user-private slim Linux `.tar.gz` whose SHA-256 matches the operator-provided manifest metadata.
  3. Verify executable permissions (`chmod +x`), shared library dependencies via `ldd`, runtime environment variables (`PHITSPATH`, `PATH`, `OMP_NUM_THREADS`), and optionally a lightweight smoke input before chunk execution.
  4. Execute one assigned chunk on local worker disk, emit `run_XX/chunk_execution_receipt.json`, and copy only compact outputs (`phits.out`, `batch.out`, tallies, stdout/stderr logs, receipt) back to the designated retrieval location.

### 3. Multi-Worker Independence & Output Isolation
- **Decision**: Each worker chunk executes an explicit `(chunk_id, segment_id, rseed, maxcas, maxbch, omp_threads, imp, output_dir)` assignment recorded in `remote_linux_chunk_plan_manifest.json`:
  - Strictly unique positive integer `rseed` per chunk (and `rseed != sampling.dump_seed` for `s-type = 17`).
  - Strictly unique isolated output directory (`run_01/`, `run_02/`, ...) so concurrent workers never overwrite each other's tallies or `phits.out`.
  - Enforced `maxcas * maxbch <= sampling.histories` per independent dump when `no_recycling` applies.

### 4. Optional Local-Disk Dump Staging & Pre-Hook for `s-type = 17`
- **Trade-Off**: For local `vsm_source_handoff_v1` (`s-type = 17`) runs, transferring >10 GB binary phase-space `.dmp` files across networks to `N` remote workers creates severe bandwidth and storage overhead.
- **Decision**: Support two options while keeping `dicomxphits` completely decoupled from external private repositories:
  1. Direct staging of a verified `.dmp` file onto worker local disk; or
  2. Omitting `.dmp` from bundle transfer when paired with an explicit user-supplied local pre-hook command on the worker that materializes the `.dmp` onto local disk before PHITS launch.
- **Invariant**: Either way, the worker runner MUST verify the resulting `.dmp` byte size, record count (`80`-byte record framing), and SHA-256 digest against the manifest specification before launching PHITS, and MUST abort if any check fails.

### 5. Uniform-CT `[Importance]` Metadata & Aggregation Safety
- **Background**: Adding `[ Importance ]` (`part = all`) with outer air and collimator cells at `imp = 1` and every voxel-lattice material universe in `CTuniverse.inp` at a uniform value `imp = N >= 1` scales CT particle tracks uniformly at the outer CT boundary without splitting or Russian roulette across internal organ/air/bone boundaries, preserving exact `Gy/source` expectation across arbitrary gantry/collimator angles and heterogeneous CT phantoms.
- **Aggregation Safety**:
  - Every chunk plan entry and execution receipt MUST capture whether uniform-CT `[Importance]` was active and its exact `imp` value `N` (default `1`).
  - On the same beam/segment, host `Sumtally (isumtally = 2)` history-count weighting MAY combine chunks only when all merged chunks share compatible variance characteristics (identical `imp = N` and matching weighting mode). Mixing unequal-variance runs (e.g., `imp = 1` vs `imp = 24`) under naive history-count weights injects high variance back into the combined mean and MUST fail closed.
  - Across distinct beams/segments of a multi-field 3D-CRT plan (where each tally already has units `Gy/source`), different beams MAY independently use different optimal `imp` values before standard MU-weighted `Sumtally` + `phits2dicom` RT Dose conversion.

### 6. Fail-Closed Return-to-Host Ingestion & Manifest/Receipt Schemas
- **Decision**: Tallies returned from remote Linux workers MUST pass the same geometry diagnostic contract as local executions before host `Sumtally` or `phits2dicom`:
  - `phits.out` exists and parses cleanly with `lost_particles == 0`, `geometry_recovering == 0`, and `unrecovered_errors == 0`.
  - Required tally files (`*_err.out`, `phits.out`, `chunk_execution_receipt.json`) are non-empty, SHA-256 verified upon retrieval, and bound to `remote_linux_chunk_plan_manifest.json` (`plan_manifest_sha256`, `chunk_id`, `rseed`, `maxcas`, `maxbch`, `imp`) without silent partial merging.
  - Dose unit and calibration semantics (`RELATIVE` vs `GY`) remain strictly preserved; remote execution never bypasses existing local-VSM uncalibrated `GY` blocks.

## Approved Pre-Implementation Decisions

1. **Dedicated Opt-In Module, CLIs & Runner Template**: Keep all existing CLIs unchanged, add two dedicated opt-in commands in `pyproject.toml` backed by `src/dicomxphits/remote_linux_parallel.py`:
   - `dicomxphits-prepare-linux-bundle = "dicomxphits.remote_linux_parallel:prepare_main"`
   - `dicomxphits-ingest-linux-chunks = "dicomxphits.remote_linux_parallel:ingest_main"`
   - Emit `run_phits_linux_chunk.py` as the reusable local-disk worker script template.
2. **Canonical Self-Hashed Manifest & Receipt Schemas**:
   - Chunk plan manifest (`remote_linux_chunk_plan_manifest.json`, `schema_version = "dicomxphits_remote_linux_chunk_plan_v1"`): `bundle_id`, `created_at_utc`, `source_provenance` (`segment_manifest_sha256`, `dose_calibration_mode`, `source_mode`, optional `vsm_manifest_sha256` / `vsm_dump_seed` / `vsm_histories`), `variance_reduction` (`mode`: `"none" | "uniform_ct_importance"`, `imp >= 1`), optional `runtime_archive` (`archive_filename`, `expected_sha256`, `target_os`, `phits_version_series`, `executable_relpath`), `chunks[]` (`chunk_id`, `segment_id`, `rseed`, `maxcas`, `maxbch`, `omp_threads`, `imp`, `output_dir`, `input_relpath`, `expected_tallies`), and `integrity` (`canonicalization`, `input_files_sha256`, `manifest_sha256`).
   - Worker execution receipt (`run_XX/chunk_execution_receipt.json`, `schema_version = "dicomxphits_remote_linux_chunk_receipt_v1"`): `chunk_id`, `segment_id`, `plan_manifest_sha256`, `rseed`, `maxcas`, `maxbch`, `omp_threads`, `imp`, `phits_out_sha256`, `geometry_diagnostics` (`lost_particles`, `geometry_recovering`, `unrecovered_errors`), `tally_files_sha256`, optional `runtime_archive_sha256`, and `completed_at_utc`, with zero embedded credentials, cloud URLs, or personal paths.
3. **v1 Same-Beam Heterogeneous-`imp` Merge Policy**: Keep v1 strictly fail-closed on variance mismatches: same-beam `Sumtally (isumtally = 2)` merging requires identical uniform-CT `imp` across all merged chunks, and voxel-wise inverse-variance weighting is deferred out of v1.
4. **Optional `s-type = 17` Local-Disk `.dmp` Staging & Generic Pre-Hook**: Allow omitting `.dmp` files from portable bundles when paired with worker local-disk `.dmp` staging or a generic user-supplied local pre-hook command, with zero coupling to external private repositories and mandatory pre-launch byte-size, `80`-byte record-count, and SHA-256 fail-closed verification.

## Open Decisions Before Implementation

All pre-implementation design decisions above were approved by the primary user on 2026-12-15; no open design blockers remain before runtime implementation.
