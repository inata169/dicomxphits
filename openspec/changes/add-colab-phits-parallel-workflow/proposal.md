# Change: Add Opt-In Google Colab Parallel PHITS 3.37 Execution Workflow

## Why

Sub-percent per-voxel statistical precision (`r.err < 1.0%` at `0.027 cc` voxel resolution) for 3D-CRT Monte Carlo dose evaluation across small through large fields (`3 x 3` to `40 x 40 cm2`) can exceed single-workstation turnaround—particularly for large fields where CT-domain transport saturates uniform-CT variance reduction (`[Importance]`) speedup at roughly `2x` while smaller fields already benefit strongly from variance reduction alone. Running independent random-number chunks in parallel across ephemeral cloud Linux workers such as Google Colab CPU High-RAM instances (`Ubuntu 24.04 LTS`, prebuilt PHITS 3.37x Linux binary, Antigravity CLI `agy` bootstrap automation) provides linear wall-clock scaling without modifying PHITS physics, DICOM coordinate contracts, or local single-workstation defaults.

Today, `dicomxphits` lacks a documented, fail-closed workflow and OpenSpec contract for exporting a portable Linux execution bundle, bootstrapping user-supplied PHITS 3.37x in ephemeral local-SSD storage (avoiding slow Google Drive I/O and strict-license redistribution), separating multi-session RNG seeds and output directories, avoiding multi-gigabyte binary `.dmp` transfers via optional local dump regeneration hooks, preserving uniform-CT `[Importance]` variance-reduction metadata across chunks, and ingesting verified cloud tallies back into host `Sumtally (isumtally = 2)` and `phits2dicom` RT Dose generation.

## What Changes

- Propose a new opt-in capability (`colab-phits-parallel-execution`) defining the reproducible preparation, cloud execution automation, variance-reduction compatibility, and return-to-host verification contract for running PHITS 3.37x chunks on Google Colab alongside Antigravity CLI (`agy`) setup tooling.
- Define a portable Linux execution bundle export contract using relative `infl:` paths and sanitized relative input references without bundling proprietary PHITS binaries, cross-section (`XS`) libraries, or facility-specific data.
- Standardize the user-supplied PHITS 3.37x bootstrap and ephemeral local-SSD runtime contract: locate user-owned `PHITS337.zip` on private Google Drive (supporting Drive shortcuts into `MyDrive`), prompt interactively when ZIP-encrypted without persisting passwords, unpack and run exclusively on ephemeral local SSD (`/content/...`) rather than mounted Drive, verify Ubuntu 24.04 binary dependencies (`ldd`), run a lightweight bundled sample smoke test, optionally cache a user-private slim Ubuntu 24.04 `.tar.gz` archive (Linux binaries + required XS data only), and terminate compute sessions deterministically (`runtime.unassign()`).
- Enforce multi-session independent chunking hygiene: strictly distinct transport `rseed` values per worker/chunk, isolated output subdirectories (`run_01/`, `run_02/`, ...), non-recycling source bounds (`maxcas * maxbch <= sampling.histories` for `s-type = 17`), and an optional manifest-driven local VSM dump generation hook on `/content/` from compact model inputs to eliminate >10 GB Drive phase-space transfers.
- Require explicit recording of uniform-CT `[Importance]` metadata (`imp`) per chunk and fail closed against naive unweighted/history-count `Sumtally` mixing when same-beam chunks have mismatched `[Importance]` variances (requiring homogeneous `imp` per `isumtally = 2` merge or explicit inverse-variance weighting).
- Enforce fail-closed return-to-host tally ingestion requiring zero `lost_particles`, `geometry_recovering`, and `unrecovered_errors` in every worker `phits.out` before host `Sumtally` and `phits2dicom` RT Dose conversion (preserving `RELATIVE` defaults when uncalibrated).

## Impact

- Affected specs:
  - `colab-phits-parallel-execution` (new capability proposed in `specs/colab-phits-parallel-execution/spec.md`)
- Expected future code areas (not modified by this proposal change):
  - Portable bundle export / path rewriting helpers and chunk manifest metadata
  - Colab runner script template (`run_phits_colab.py` / `agy` bootstrap guide) stored outside tracked facility outputs
  - Host tally verification and `Sumtally` / `phits2dicom` return-ingestion validation adapters
- Public scope preserved:
  - Fixed-field 3D-CRT public scope, existing local Windows adapters (`run_segments.py`), built-in public 6 MV physics/geometry/calibration, existing `local_vsm_source` `unit_weight` / `RELATIVE` guardrails, and non-clinical education/research boundaries remain completely unchanged until implementation of each explicitly approved task.
  - No PHITS binaries, XS data, Google Drive URLs/IDs, passwords, facility parameters, patient DICOM, personal absolute paths, or real-tool outputs are added to the repository.
