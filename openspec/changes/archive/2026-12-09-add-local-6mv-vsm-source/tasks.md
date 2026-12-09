## 0. Pre-Implementation Human Decisions & Real-Tool Smoke
- [x] 0.1 Approve OpenSpec change `add-local-6mv-vsm-source` and confirm open design decisions (uncalibrated Sumtally `RELATIVE` behavior, GUI read-only vs picker split, accepting `"dicomxphits_source_trcl3"` owner string).
- [x] 0.2 Execute a separately approved PHITS 3.37 smoke test outside the repository to verify `[Source] s-type = 17` + `[Transform] tr4` (`o = (-S sin g, 0, -S cos g)`, `R = R_g`, `m = 1`) across `g = 0, 45, 90, 180, 270 deg` produces `lost = 0` and exact emission-plane / dose-centroid alignment.

## 1. Local VSM Handoff Validator (`vsm_source_handoff_v1`)
- [x] 1.1 Add `src/dicomxphits/local_vsm_source.py` implementing strict JSON loading (`allow_nan=False`, duplicate-key rejection, exact 10 top-level sections) and canonical `integrity.manifest_sha256` verification.
- [x] 1.2 Enforce all `vsm_source_handoff_v1` contract invariants (`target_phits_version == "3.37"`, `6MV_FF`, `unit_weight`, `importance_sampling is False`, `include_charged is True`, `subtract_charged_rest_mass is True`, `pre_rotated is False`, `gantry_angle_deg == 0.0`, `no_recycling`, basename-only filenames, no symlinks/reparse points, zero audit errors, dump size/record count/SHA-256).
- [x] 1.3 Enforce source-plane upstream clearance (`emission_plane_z_cm - sad_cm < accelerator_upstream_z_cm`) and non-recycling/RNG constraints (`maxcas * maxbch <= sampling.histories`, `rseed != sampling.dump_seed`).

## 2. Coordinate Transform and PHITS Input Rendering
- [x] 2.1 Add single-owner target-origin VSM source transform (`tr4`) helper in `src/dicomxphits/gantry_geometry.py` sharing exact rotation math with `tr3`, plus distinct local-VSM transport-geometry contract provenance.
- [x] 2.2 Extend `src/dicomxphits/prepare_ct_calibration.py` (`render_ct_runtime_input`) to render `[Source] s-type = 17` (`dump = 9`, `trcl = 4`, `totfact = phits_totfact`, no `dom` cone, no built-in spectrum include), VSM transport cutoffs (`0.01/0.189/0.189/0.01 MeV`), and `rseed` while leaving the built-in `s-type = 5` output byte-for-byte unchanged.
- [x] 2.3 Extend `src/dicomxphits/prepare_3dcrt_workspace.py` with explicit opt-in `--vsm-source-dir` (and optional `--vsm-manifest-name`), snapshot manifest evidence into `analysis/`, reject built-in `8.7608E+11` calibration on local VSM, and record uncalibrated dose provenance while preserving the centered `20 x 20 cm2` aperture guard unchanged.

## 3. Section-Aware Staging, STOP, Retry, and Relocation
- [x] 3.1 Make `phits_staging_contract()` in `src/dicomxphits/run_segments.py` section-aware so `[Source] file = ...` is treated as a read-only external source dependency rather than a declared tally output, never copied per-segment or unlinked.
- [x] 3.2 Add pre-launch external VSM verification (size + streaming SHA-256 with `segment_preflight.checkpoint()`) before committing each PHITS child process.
- [x] 3.3 Extend `execution_binding` in `src/dicomxphits/segment_retry.py` and `src/dicomxphits/segment_stop.py` with `external_source_binding` so validated `vsm_source_handoff_v1` `s-type = 17` supports cooperative STOP, selective retry, and compact failed-staging retention while all other `s-type = 17/18` forms stay rejected.
- [x] 3.4 Update `src/dicomxphits/workspace_recovery.py` to recognize local-VSM geometry provenance and never auto-search/rebind external `.dmp` paths after relocation.

## 4. Sumtally Dump Independence and Fail-Closed RTDOSE Gating
- [x] 4.1 Update `generate_sum_inp()` in `src/dicomxphits/sumtally_inputs.py` to replace `[Source]` with a harmless dummy `s-type = 1` block for `icntl = 13` wrappers when the base input uses `s-type = 17` / `dump =`.
- [x] 4.2 Update `src/dicomxphits/prepare_sumtally.py`, `src/dicomxphits/prepare_rtdose.py`, and `src/dicomxphits/dose_semantics.py` so uncalibrated local VSM workspaces never emit `GY` hints and fail closed before `phits2dicom` if absolute-dose (`GY`) RTDOSE is requested.
- [x] 4.3 Update read-only workspace status display in `src/dicomxphits/gui.py` so local VSM workspaces display their actual model variant and uncalibrated status rather than the built-in public 6 MV label.

## 5. Synthetic Tests and Validation
- [x] 5.1 Add comprehensive synthetic unit and workflow tests in `tests/test_local_vsm_source.py` (manifest/dump tamper checks, built-in 6 MV byte-immutability, coordinate transforms, `no_recycling`/`rseed`, staging/STOP/retry/relocation, Sumtally dummy source, stale `8.7608E+11` rejection, uncalibrated `GY` RTDOSE block; no `os.name` monkeypatching).
- [x] 5.2 Run local public checks (`compileall`, `pytest -q -p no:cacheprovider`, `verify_public_tree.py`, `git diff --check`, `git status`), promote OpenSpec deltas into `openspec/specs/`, and archive this OpenSpec change.

## Post-Implementation External Gates (Outside Local Code Change)
- Commit, PR creation, remote CI checks, and `@codex` review happen after explicit user `yes` approval.
- Absolute dose (`Gy/MU`) calibration for local VSM `baseline` / `optimized` (including `10 x 10 cm2` water-phantom validation) remains blocked until a separately reviewed calibration change is approved.
