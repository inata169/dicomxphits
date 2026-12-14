# Design: Opt-In Google Colab Parallel PHITS 3.37 Execution Workflow

## Context

High-statistics 3D Monte Carlo dose evaluation (`0.027 cc` voxel resolution) requires `10^8`–`10^10` effective histories depending on field aperture and variance-reduction efficiency. While downstream uniform-CT `[Importance]` variance reduction yields major figure-of-merit (FOM) gains on small and medium fields without altering source normalization or DICOM geometry, large fields (`30 x 30 cm2` and larger) already transmit a large fraction of source photons into the CT volume and saturate CT-splitting FOM at roughly `2x`. Parallelizing independent Monte Carlo chunks across ephemeral Google Colab CPU High-RAM runtimes (`Ubuntu 24.04 LTS`, prebuilt PHITS 3.37x Linux binary) complements workstation variance reduction cleanly.

## Architectural Decisions & Trade-Offs

### 1. Strict Licensing & Private-Use Guardrails
- **Decision**: `dicomxphits` exports only workspace inputs, scripts, and manifests; it NEVER bundles, fetches from public mirrors, or redistributes PHITS binaries, cross-section (`XS`) libraries, or ZIP passwords.
- **User Responsibility**: Users supply their own licensed `PHITS337.zip` in private Google Drive storage (`MyDrive`, using a Drive shortcut if sourced from another account they own) with notebook, archive, and output folders kept strictly private (`not shared publicly`).
- **Password Safety**: Any encrypted archive password is requested interactively at runtime via standard terminal/Antigravity CLI (`agy`) prompting and MUST NOT be stored in notebooks, config files, scripts, logs, or repository commits.

### 2. Ephemeral Local-SSD Execution vs. Mounted Drive I/O
- **Decision**: Never execute PHITS or read XS cross-section tables directly from mounted `/content/drive/...`.
- **Rationale**: Mounted Drive FUSE I/O causes severe latency degradation on frequent XS library reads and tally writes. Instead:
  1. Unpack PHITS into local container SSD (`/content/phits_work/`).
  2. During initial setup via `agy`, validate the prebuilt Ubuntu 24.04 PHITS executable (`chmod +x` on binary and `bin/phits.sh`, check shared libraries via `ldd`, install any missing OS shared libraries via `apt-get`, set `PHITSPATH`, `PATH`, and `OMP_NUM_THREADS`, and verify a lightweight bundled sample input passes).
  3. Build an optional user-private slim Ubuntu 24.04 archive (`phits337_ubuntu24_colab.tar.gz` containing only the Linux binary and required XS libraries, stripping Windows/macOS binaries) stored on the user's private Drive for fast subsequent session startup.
  4. Copy inputs to local SSD, execute PHITS on `/content/...`, copy only compact validated outputs (`phits.out`, `batch.out`, tallies, stdout/stderr logs) back to per-session Drive output folders, and call `from google.colab import runtime; runtime.unassign()` on completion or guarded exit to prevent idle compute-unit drain.

### 3. Avoiding Multi-Gigabyte `.dmp` Transfers Over Google Drive
- **Trade-Off**: For local `vsm_source_handoff_v1` (`s-type = 17`) runs, transferring >10 GB binary phase-space `.dmp` files from local workstation to Drive and re-downloading across `N` Colab workers creates a severe bandwidth and storage bottleneck.
- **Decision**: Keep direct `.dmp` staging optional for small dumps, and provide an opt-in ephemeral local dump-generation hook on `/content/` driven by compact model specification JSON + locked source metadata (remaining strictly outside the repository until separately approved). Any generated or staged `.dmp` on local SSD MUST still satisfy `vsm_source_handoff_v1` manifest SHA-256, byte-size, record-count, and `no_recycling` verification prior to PHITS launch.

### 4. Multi-Session Independence & Output Isolation
- **Decision**: Each worker session/chunk executes an explicit `(chunk_id, rseed, maxcas, maxbch, output_dir)` assignment recorded in a host-side multi-chunk plan manifest:
  - Distinct positive integer `rseed` per chunk (and `rseed != sampling.dump_seed` for `s-type = 17`).
  - Distinct isolated output paths (`run_01/`, `run_02/`, ...) so concurrent Colab sessions never overwrite each other's tallies or `phits.out`.
  - Enforced `maxcas * maxbch <= sampling.histories` per independent dump when `no_recycling` applies.

### 5. Uniform-CT `[Importance]` Variance Reduction Compatibility & Aggregation
- **Background**: Adding `[ Importance ]` (`part = all`) with outer air and collimator cells at `imp = 1` and every voxel-lattice material universe in `CTuniverse.inp` at a uniform value `imp = N` scales CT particle tracks uniformly at the outer CT boundary without splitting or Russian roulette across internal organ/air/bone boundaries, preserving exact `Gy/source` expectation across arbitrary gantry/collimator angles and heterogeneous CT phantoms.
- **Aggregation Safety**:
  - Every chunk metadata record MUST capture whether uniform-CT `[Importance]` was active and its exact `imp` value `N` (default `1`).
  - On the same beam/segment, host `Sumtally (isumtally = 2)` history-count weighting MAY combine chunks only when all merged chunks share compatible variance characteristics (identical `imp = N` and matching weighting mode). Mixing unequal-variance runs (e.g., `imp = 1` vs `imp = 24`) under naive history-count weights injects high variance back into the combined mean and MUST be rejected unless an explicit inverse-variance weighting path (`w_k ~ 1 / sigma_k^2`) is opted into.
  - Across distinct beams/segments of a multi-field 3D-CRT plan (where each tally already has units `Gy/source`), different beams MAY independently use different optimal `imp` values before standard MU-weighted `Sumtally` + `phits2dicom` RT Dose conversion.

### 6. Fail-Closed Return-to-Host Ingestion
- **Decision**: Tallies returned from Colab workers MUST pass the same geometry diagnostic contract as local executions before host `Sumtally` or `phits2dicom`:
  - `phits.out` exists and parses cleanly with `lost_particles == 0`, `geometry_recovering == 0`, and `unrecovered_errors == 0`.
  - Required tally files (`*_err.out`, `phits.out`, chunk metadata) are non-empty, hash-verified upon retrieval, and bound to their originating chunk plan without silent partial merging.
  - Dose unit and calibration semantics (`RELATIVE` vs `GY`) remain strictly preserved; cloud execution never bypasses existing local-VSM uncalibrated `GY` blocks.

## Open Decisions Before Implementation

1. Exact CLI / helper entrypoint placement for portable bundle export and return-tally ingestion (`prepare-colab-bundle` / `ingest-colab-chunks` vs existing workspace scripts).
2. Exact JSON schema fields and version string for the multi-session chunk manifest and slim runtime archive verification.
3. Whether inverse-variance weighting for heterogeneous-`imp` single-beam chunks belongs in the initial implementation or stays fail-closed (require uniform `imp` per single-beam merge in v1).
4. Optional encrypted/hash-locked hook format if compact local VSM dump generation on `/content/` is enabled alongside external local VSM repositories.
