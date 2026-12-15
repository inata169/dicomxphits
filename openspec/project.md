# Project Context

## Purpose

`dicomxphits` is education and research software that prepares the documented
fixed-field 3D-CRT workflow from DICOM inputs through explicit PHITS-related
handoff stages. It is not clinical commissioning, patient QA, or vendor
certification software.

## Current Public Release

- The current public release is `v1.1.3` (2026-10-27), an experimental
  education-and-research source release. It adds the accepted research
  geometry recovery workflow from PR #102 and retains the CT clipping,
  bounded CT previews and independent ROI statistics GUI from v1.1.2. See the
  [release notes](../docs/release-notes-v1.1.3.md).
- The published tag points to `039666d85926707a8476ec142e417bbac84510e4`.
  Release preparation was merged in PR #103. The full Windows/Python 3.12
  synthetic suite passed with 1654 tests and 16 skips; Windows and Ubuntu
  PR CI passed, and Codex review reported no findings. Real-tool end-to-end
  operation, dose accuracy, convergence and clinical suitability remain
  unverified for this release.
- No custom Windows offline asset is published for v1.1.3. The v1.0.2 custom
  offline asset was withdrawn and removed; its historical identity remains
  documented in `docs/release-notes-v1.0.2.md`.
- Publication does not expand the normative public scope below. Accepted
  contracts remain under `openspec/specs/`. Historical real-tool evidence is
  not v1.1.3 end-to-end validation. This release-status alignment changes
  documentation only and adds no capability, normative specification or
  physical-validation claim.

## Technology

- Python 3.12 only for the v1 supported environment; Python 3.11 and earlier
  and Python 3.13 and later are outside the v1 support range
- `pydicom` and `numpy`
- `pytest` with synthetic DICOM and fake or mock external-tool runners
- Windows adapters for explicitly authorized local external-tool execution
- Platform-neutral, opt-in remote Linux parallel PHITS bundle export,
  standalone chunk runner (`run_phits_linux_chunk.py`), and fail-closed
  ingestion (`dicomxphits-prepare-linux-bundle`,
  `dicomxphits-ingest-linux-chunks`)
- Git feature branches and reviewable pull requests

## Public Scope and Safety

- The public v1 workflow is fixed-field 3D-CRT under an exact-decimal two-tier
  aperture boundary: the built-in public 6 MV model (`s-type = 5`, `v5`) stays
  strictly locked at `20 x 20 cm2` (`[-100.000, +100.000] mm`), while an
  opt-in, code-verified local 6 MV FF VSM (`vsm_source_handoff_v1` >= `40.0 cm`)
  plus 40 cm local-VSM geometry and VSM transport constraints authorizes up to
  `40 x 40 cm2` (`[-200.000, +200.000] mm`) in `RELATIVE` mode (`GY` RTDOSE
  blocked until separate model calibration).
- New public capabilities must explicitly state their general
  education-and-research value, keep external compute platform-neutral and
  opt-in, and remain decoupled from private external repositories (any optional
  `s-type = 17` `.dmp` local pre-hook stays a generic user-configured command
  with mandatory byte-size, `80`-byte record-count, and SHA-256 checks).
- Remote Linux parallel PHITS execution enforces fail-closed invariants across
  export, execution, and ingestion: reusable `gantry_geometry_contract`
  validation at both bundle export and ingestion (rejecting missing or `v4`
  contracts), pre-write validation of chunk IDs, relative paths, seeds, and
  `no_recycling` bounds, mandatory 64-hex `expected_sha256` on user-private
  `.tar.gz` runtime archives, fresh empty chunk working/output directories
  (rejecting non-empty directories and symlinks), rejection of network or FUSE
  scratch mounts, and v1 uniform `[Importance]` (`imp`) within each beam under
  `Sumtally` (`isumtally = 2`)—allowing independent per-beam uniform `imp`
  while deferring voxel-wise inverse-variance weighting out of v1.
- Existing DICOM coordinate, geometry, unit, dose, MU, normalization, and
  physics contracts must not be changed by inference.
- Real patient DICOM, official PHITS or RT-PHITS distributions, facility data,
  credentials, archive passwords, SSH private keys, cloud project/bucket/Drive
  URLs or IDs, personal compliance memos, private email correspondence, private
  chat transcripts, personal paths, and real calculation outputs are not
  tracked.
- Ordinary development and CI use only synthetic inputs and mock runners.
- Installing PHITS or RT-PHITS is outside this repository's scope, and original
  files shipped inside an installed PHITS or RT-PHITS directory must never be
  modified, patched, overwritten, or deleted.
- Real external tools run only for an exact execution explicitly requested by
  a human and outside the repository; active human-launched PHITS runs must
  never be stopped, overwritten, or disturbed during repository work.
- Unmanaged consumer cloud notebooks or drives that cannot pin physical region
  residency or third-party access isolation are not recommended targets;
  compliance with PHITS licensing, third-party access control, and regional
  residency remains solely the operator's responsibility.

## Development Conventions

- Keep changes small, focused, typed where practical, and compatible with the
  existing package architecture.
- Preserve fail-closed behavior and existing public safety guards.
- Use an inner implementation loop only for safe failures introduced by the
  current diff, within the bounds in `AI_AGENT_RULES.md`.
- Stop for human decisions involving specifications, physics, clinical meaning,
  real data, real tools, destructive actions, or scope expansion.
- Run focused checks before the full compilation, pytest, public-tree, and Git
  diff/status checks required by `AGENTS.md`.

## OpenSpec Workflow

- Current accepted contracts live under `openspec/specs/` after promotion.
- Proposed or unmerged work lives under `openspec/changes/<change-id>/`.
- New capabilities and behavioral or public-contract changes require a proposal,
  task checklist, requirement deltas, validation, and human approval before
  implementation unless the human explicitly waives or defers that sequence.
- Active changes remain under `openspec/changes/` only while implementation,
  required validation, or a required human decision remains.
- Task completion includes promoting accepted deltas into `openspec/specs/` and
  moving the change to
  `openspec/changes/archive/YYYY-MM-DD-<change-id>/` before handoff.
- Incomplete or blocked changes remain active with their unresolved condition
  reported; they are not archived merely for directory cleanup.
- OpenSpec documents are written in English and contain no machine-specific
  absolute paths or protected evidence.

## External Contracts

PHITS, RT-PHITS, Sumtally, phits2dicom, and GPR-comparing remain external, and
installing or modifying an existing PHITS or RT-PHITS installation is outside
this repository's scope. This repository may validate inputs, prepare
workspaces or platform-neutral Linux execution bundles, invoke explicitly
approved adapters without altering original installed PHITS/RT-PHITS files,
verify chunk provenance and digests on ingestion, and record execution
metadata, but it does not install or redistribute those tools or claim clinical
validation. When operators run PHITS on user-managed Linux hosts or
region-pinned private VMs, SSH key-only access control, runtime licensing
compliance, and regional data residency remain outside the repository and
solely under operator responsibility.
