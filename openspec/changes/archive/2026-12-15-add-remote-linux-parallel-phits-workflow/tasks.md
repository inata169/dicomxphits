## 0. Pre-Implementation Human Decisions & Approval

- [x] 0.1 Review and approve OpenSpec change `add-remote-linux-parallel-phits-workflow` (`proposal.md`, `design.md`, and `specs/remote-linux-parallel-phits-execution/spec.md`) before any runtime code changes.
- [x] 0.2 Confirm remaining open decisions in `design.md` (generalized module/CLI/schema names, v1 fail-closed uniform-`imp` single-beam merge policy, and optional generic `s-type = 17` local-disk dump pre-hook contract).

## 1. Portable Linux Execution Bundle Exporter & Chunk Plan Manifest

- [x] 1.1 Implement opt-in `dicomxphits-prepare-linux-bundle` (`src/dicomxphits/remote_linux_parallel.py:prepare_main`) to stage prepared CT/PHITS inputs with normalized relative `infl:{...}` includes, relative tally paths, and POSIX LF line endings, rejecting Windows absolute paths, UNC/network paths, personal paths, credentials, PHITS binaries, and XS libraries.
- [x] 1.2 Emit canonical self-hashed `remote_linux_chunk_plan_manifest.json` (`schema_version = "dicomxphits_remote_linux_chunk_plan_v1"`) recording chunk IDs, distinct `rseed` values, `maxcas`, `maxbch`, `omp_threads`, uniform-CT `[Importance]` (`imp`), isolated `run_XX/` output directories, and optional user-private Linux runtime archive SHA-256 metadata.
- [x] 1.3 Emit the reusable local-disk worker script template (`run_phits_linux_chunk.py`) alongside the portable bundle without embedding passwords, SSH keys, or cloud URLs/IDs.

## 2. User-Managed Linux Runtime Verification & Local-Disk Worker Runner

- [x] 2.1 Implement runtime verification checks in `run_phits_linux_chunk.py` for user-supplied PHITS 3.37x Linux executables or SHA-256-verified user-private `.tar.gz` archives: enforce local-disk scratch execution (rejecting network-mounted working directories when detected), check `chmod +x` and `ldd` shared library dependencies, validate `PHITSPATH` / `PATH` / `OMP_NUM_THREADS`, and support optional preflight smoke execution.
- [x] 2.2 Emit self-hashed `run_XX/chunk_execution_receipt.json` (`schema_version = "dicomxphits_remote_linux_chunk_receipt_v1"`) capturing `plan_manifest_sha256`, `rseed`, `maxcas`, `maxbch`, `omp_threads`, `imp`, `phits_out_sha256`, parsed geometry diagnostics, and `tally_files_sha256`.

## 3. Multi-Worker Seed Separation & Optional Local-Disk Dump Staging Hook

- [x] 3.1 Enforce strict per-chunk `rseed` uniqueness, `rseed != sampling.dump_seed`, isolated `run_XX/` output folders, and `maxcas * maxbch <= sampling.histories` for `no_recycling` `s-type = 17` sources across concurrent workers.
- [x] 3.2 Support optional `.dmp` omission from portable bundles paired with worker local-disk `.dmp` staging or a generic user-supplied local pre-hook command, aborting fail-closed unless byte size, `80`-byte record count, and SHA-256 match the manifest.

## 4. Uniform-CT `[Importance]` Metadata & Fail-Closed Host Ingestion

- [x] 4.1 Validate optional uniform-CT `[Importance]` rendering (outer air/collimator = `1`, all CT material universes in `CTuniverse.inp` = `imp >= 1`) and record `imp` in both the chunk plan manifest and execution receipts.
- [x] 4.2 Implement opt-in `dicomxphits-ingest-linux-chunks` (`src/dicomxphits/remote_linux_parallel.py:ingest_main`) requiring clean `phits.out` geometry diagnostics (`lost_particles == 0`, `geometry_recovering == 0`, `unrecovered_errors == 0`), receipt SHA-256 verification, and matching provenance before host `Sumtally (isumtally = 2)` and `phits2dicom` RT Dose export.
- [x] 4.3 Enforce v1 variance-compatibility gating (`reject` mismatched `imp` values under same-beam `isumtally = 2` merging) and preserve existing uncalibrated `RELATIVE` / `GY`-blocking contracts end-to-end.

## 5. Synthetic Tests, Public-Tree Checks, Documentation, and OpenSpec Cleanup

- [x] 5.1 Add offline synthetic unit and workflow tests (no network calls, no real cloud VM or PHITS binary required; cover bundle portability, relative path / LF checks, chunk manifest & receipt schema validation, `rseed`/output isolation, `imp` variance-compatibility gating, `.dmp` integrity checks, and fail-closed geometry diagnostics on returned tallies).
- [x] 5.2 Update `README.md` (Supported Environment boundary preserving Windows guided GUI while documenting opt-in Linux parallel bundle/ingestion CLIs) and `docs/cli-reference.md` (including explicit operator responsibility for PHITS licensing, third-party access isolation, and regional/export-control residency, with zero personal paths, URLs, credentials, or UIDs).
- [x] 5.3 Run full `AGENTS.md` checks (`compileall`, `pytest`, `verify_public_tree.py`, `git diff --check`), promote accepted deltas to `openspec/specs/`, archive this change under `openspec/changes/archive/YYYY-MM-DD-add-remote-linux-parallel-phits-workflow/`, and run `openspec validate --strict`.
