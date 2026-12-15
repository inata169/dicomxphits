# Change: Add Opt-In Remote Linux Parallel PHITS 3.37 Execution Workflow

## Why

Achieving sub-percent per-voxel statistical precision (`r.err < 1.0%` at `0.027 cc` voxel resolution) for 3D-CRT Monte Carlo dose evaluation across small through large fields (`3 x 3` to `40 x 40 cm2`) can require tens to hundreds of CPU hours on a single workstation. While uniform-CT `[Importance]` variance reduction provides substantial figure-of-merit speedups for small and medium fields, large fields already transmit a high fraction of source photons into the CT volume and saturate CT-splitting speedups at roughly `2x`. Distributing independent random-number chunks across multiple user-managed Linux workstations or region-pinned private cloud VMs (for example, domestic-region AWS EC2 or GCP Compute Engine instances accessed exclusively via SSH keys) provides linear wall-clock scaling for both the built-in public 6 MV model and opt-in local VSM studies without altering PHITS physics, DICOM coordinate contracts, or local Windows single-workstation defaults.

Manual ad-hoc parallelization across multiple hosts frequently introduces silent scientific and operational defects: duplicated transport random seeds (`rseed`) that underestimate statistical uncertainty, overlapping output directories, slow I/O over network-mounted storage, mixing of incompatible `[Importance]` variances, or unverified geometry errors. Providing a platform-neutral, fail-closed workflow inside `dicomxphits` eliminates these failure modes for any education or research user running on self-managed Linux compute nodes.

This change supersedes the unimplemented `add-colab-phits-parallel-workflow` proposal so `dicomxphits` remains platform-neutral and aligns cleanly with PHITS licensing, third-party access control, and regional/export-control residency boundaries: unmanaged consumer cloud notebooks or drives that cannot guarantee physical region residency or third-party isolation are outside the recommended deployment model, and licensing/region compliance remains explicitly the operator's responsibility.

## What Changes

- Propose a new opt-in capability (`remote-linux-parallel-phits-execution`) defining portable bundle export, user-managed Linux runtime verification, multi-worker chunk isolation, uniform-CT `[Importance]` variance metadata, and fail-closed return-to-host ingestion contracts for PHITS 3.37x.
- Define a portable Linux execution bundle export contract using normalized relative `infl:{...}` paths, relative tally references, and POSIX LF line endings while rejecting Windows absolute paths, personal paths, credentials, PHITS executables, cross-section (`XS`) libraries, and facility-specific data.
- Standardize user-managed Linux runtime staging and local-disk execution checks: consume only user-supplied PHITS 3.37x Linux binaries or an optional user-private slim Ubuntu/Linux `.tar.gz` archive verified by SHA-256, verify executable permissions (`chmod +x`), shared library dependencies (`ldd`), and runtime environment variables (`PHITSPATH`, `PATH`, `OMP_NUM_THREADS`), execute strictly on local worker disk rather than network-mounted filesystems, and never persist passwords, SSH keys, or cloud URLs in generated artifacts.
- Enforce multi-worker independent chunking hygiene: strictly distinct positive transport `rseed` values per chunk (distinct from `sampling.dump_seed` for `s-type = 17`), isolated output subdirectories (`run_01/`, `run_02/`, ...), non-recycling source bounds (`maxcas * maxbch <= sampling.histories`), and optional local-disk `.dmp` staging or a generic user-supplied local pre-hook verified by byte size, record count, and SHA-256 without coupling to private external repositories.
- Require explicit recording of uniform-CT `[Importance]` metadata (`imp`) per chunk and fail closed against naive history-count `Sumtally (isumtally = 2)` mixing when same-beam chunks have mismatched `imp` values.
- Enforce fail-closed return-to-host tally ingestion requiring matching plan provenance, zero `lost_particles`, `geometry_recovering`, and `unrecovered_errors` in every worker `phits.out`, and preserved `RELATIVE` / `GY` calibration boundaries before host `Sumtally` and `phits2dicom` RT Dose export.

## Impact

- Affected specs:
  - `remote-linux-parallel-phits-execution` (new capability proposed in `specs/remote-linux-parallel-phits-execution/spec.md`)
- Expected future code and documentation areas (not modified by this proposal change):
  - Dedicated opt-in module `src/dicomxphits/remote_linux_parallel.py` and two opt-in CLIs (`dicomxphits-prepare-linux-bundle` and `dicomxphits-ingest-linux-chunks`) in `pyproject.toml`, leaving existing CLIs unchanged
  - Reusable local-disk Linux chunk runner template (`run_phits_linux_chunk.py`) emitted with exported bundles
  - `README.md` Supported Environment alignment (preserving the Windows-only guided GUI contract while documenting opt-in Linux parallel chunk preparation/ingestion) and `docs/cli-reference.md`
- Public scope preserved:
  - Fixed-field 3D-CRT public scope, existing local Windows adapters (`run_segments.py`), built-in public 6 MV physics/geometry/calibration, existing `local_vsm_source` `unit_weight` / `RELATIVE` guardrails, and non-clinical education/research boundaries remain completely unchanged until implementation of each explicitly approved task.
  - No PHITS binaries, XS data, cloud URLs/IDs, passwords, SSH keys, facility parameters, patient DICOM, personal absolute paths, or real-tool outputs are added to the repository.
