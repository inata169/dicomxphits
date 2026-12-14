## 0. Pre-Implementation Human Decisions & Approval

- [ ] 0.1 Review and approve OpenSpec change `add-colab-phits-parallel-workflow` (`proposal.md`, `design.md`, and `specs/colab-phits-parallel-execution/spec.md`) before any runtime code changes.
- [ ] 0.2 Decide open design points in `design.md` (CLI/module naming, chunk-manifest schema version, heterogeneous-`imp` merge policy, and optional ephemeral local VSM dump generation hook scope).

## 1. Portable Linux Execution Bundle Exporter & Path Validator

- [ ] 1.1 Implement an opt-in portable bundle exporter that stages prepared CT/PHITS inputs using normalized relative paths (`infl:{...}`, relative tally outputs, POSIX line endings) with zero host-specific Windows paths (`C:\...`, drive letters, or user home directories).
- [ ] 1.2 Ensure exported bundles exclude PHITS executables, XS libraries, patient DICOM files, facility calibration secrets, and unapproved multi-GB `.dmp` blobs unless explicitly requested.
- [ ] 1.3 Emit a canonical chunk plan manifest listing chunk IDs, distinct transport `rseed` values, `maxcas`, `maxbch`, `OMP_NUM_THREADS`, uniform-CT `[Importance]` value (`imp`), and isolated output directories (`run_01/`, `run_02/`, ...).

## 2. Colab Bootstrap, Antigravity CLI (`agy`) Setup, and Local-SSD Runner

- [ ] 2.1 Provide documented Antigravity CLI (`agy`) bootstrap instructions and validation script checks for user-supplied private `PHITS337.zip` archives (supporting `MyDrive` shortcuts, interactive password prompt without persistence, `/content/phits_work/` local-SSD unpacking, `chmod +x`, `ldd` dependency checks, environment variables, lightweight bundled sample test, and optional user-private `phits337_ubuntu24_colab.tar.gz` caching).
- [ ] 2.2 Implement the reusable cloud runner template (`run_phits_colab.py`) that extracts/verifies PHITS onto local `/content/` SSD, runs a single assigned chunk from `/content/...` (never directly over `/content/drive/...`), copies validated outputs back to the chunk's isolated Drive directory, and finishes with guarded `runtime.unassign()`.

## 3. Multi-Session Seed Separation & Optional Local VSM Generation Hook

- [ ] 3.1 Enforce strict per-chunk `rseed` uniqueness, `rseed != sampling.dump_seed`, isolated output folders, and `maxcas * maxbch <= sampling.histories` for `no_recycling` `s-type = 17` sources across concurrent Colab sessions.
- [ ] 3.2 (If approved in 0.2) Add a manifest-verified ephemeral local dump-generation pre-hook under `/content/` so large-history `s-type = 17` chunks need not transfer multi-GB `.dmp` files through Google Drive, while verifying dump SHA-256, byte size, and record count before PHITS launch.

## 4. Uniform-CT `[Importance]` Metadata & Fail-Closed Host Re-Integration

- [ ] 4.1 Validate optional uniform-CT `[Importance]` rendering (outer air/collimator = `1`, all CT material universes in `CTuniverse.inp` = `imp >= 1`) and record `imp` in chunk execution metadata.
- [ ] 4.2 Implement return-to-host chunk ingestion verifier requiring clean `phits.out` geometry diagnostics (`lost_particles == 0`, `geometry_recovering == 0`, `unrecovered_errors == 0`) and matching expected `rseed`/`histories`/`imp` provenance before host `Sumtally (isumtally = 2)` and `phits2dicom` RT Dose export.
- [ ] 4.3 Enforce variance-compatibility checks when combining same-beam chunks (`reject` mismatched `imp` under default history-count `isumtally = 2`) and preserve existing uncalibrated `RELATIVE` / `GY`-blocking contracts end-to-end.

## 5. Synthetic Tests, Public-Tree Checks, Documentation, and OpenSpec Cleanup

- [ ] 5.1 Add offline synthetic unit and workflow tests (no network calls, no real Google Drive or PHITS binary required; cover bundle portability, relative path checks, chunk manifest validation, `rseed`/output isolation, `imp` variance-compatibility gating, and fail-closed geometry diagnostics on returned tallies).
- [ ] 5.2 Add user-facing documentation covering private-use licensing rules, local-SSD vs Drive execution, and return-to-host RT Dose workflow (with zero Drive IDs, passwords, UIDs, or personal paths).
- [ ] 5.3 Run full `AGENTS.md` checks (`compileall`, `pytest`, `verify_public_tree.py`, `git diff --check`), promote accepted deltas to `openspec/specs/`, archive this change under `openspec/changes/archive/YYYY-MM-DD-add-colab-phits-parallel-workflow/`, and run `openspec validate --strict`.
