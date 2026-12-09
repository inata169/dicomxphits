# Change: Add Opt-In Local 6 MV FF VSM Source Handoff Support

## Why

The built-in public 6 MV research model (`s-type = 5`, bundled 59-bin photon
spectrum, `0.7 MeV` electron/positron transport cutoffs, `v5` rectangular
geometry, `totfact_per_MU = 8.7608E+11`) must remain completely unchanged as the
reproducible public default. However, researchers also generate local 6 MV
flattening-filter (FF) virtual source model (VSM) particle dumps outside this
repository using the `vsm_source_handoff_v1` contract (PHITS 3.37 `s-type = 17`,
`dump = 9`, unit-weight photon/electron/positron records, paired with a
self-hashed JSON manifest).

Today, `dicomxphits` cannot safely ingest a `vsm_source_handoff_v1` directory:
workspace preparation only renders the built-in `s-type = 5` source,
`run_segments.py` misclassifies any `file = ...` line as a declared tally
output, `segment_retry.py` and `segment_stop.py` reject `s-type = 17`,
`generate_sum_inp` preserves `[Source]` verbatim (causing PHITS `icntl = 13`
`dump error 17` with exit code 0 when a dump is absent), and Sumtally/RTDOSE
assume the calibrated built-in `GY` contract without checking model calibration.

## What Changes

- Add an explicit, opt-in local VSM source ingestion path for
  `vsm_source_handoff_v1` (strictly keeping the built-in public 6 MV model as
  the unchanged default and keeping the centered `20 x 20 cm2` effective
  aperture boundary unchanged in this change).
- Implement fail-closed validation of `vsm_source_handoff_manifest.json` and its
  paired Fortran unformatted little-endian `.dmp` file (canonical self-hash,
  dump SHA-256, byte size, record count, basename-only filenames, no
  `NaN`/`Infinity`, PHITS 3.37 target, `6MV_FF`, `unit_weight`,
  `importance_sampling = false`, `include_charged = true`,
  `subtract_charged_rest_mass = true`, `pre_rotated = false`,
  `gantry_angle_deg = 0.0`, and zero audit error counts).
- Render PHITS `[Source]` with `s-type = 17`, `dump = 9`, single-owner IEC
  gantry transformation aligned to isocenter-origin geometry without double
  rotation, `totfact = normalization.phits_totfact` (relative source-yield
  normalization only), VSM-recommended transport cutoffs (`emin(2)=0.01`,
  `emin(12)=0.189`, `emin(13)=0.189`, `emin(14)=0.01` MeV), `no_recycling`
  history enforcement (`maxcas * maxbch <= sampling.histories`), and
  `rseed != sampling.dump_seed`.
- Make segment staging, execution binding, cooperative STOP, selective retry,
  and portable workspace recovery aware of read-only external VSM handoff files
  without copying multi-GB `.dmp` files per segment, without mutating or
  deleting user files, and without basename auto-search after relocation.
- Replace `[Source]` with a harmless dummy `s-type = 1` block when generating
  `icntl = 13` Sumtally wrappers so Sumtally never reads the binary dump.
- Enforce fail-closed dose calibration gating end-to-end: reject the built-in
  public `totfact_per_MU` (`8.7608E+11`) for local VSM workspaces, record
  `absolute_dose_calibrated = false`, prevent Sumtally from emitting a `GY`
  conversion hint, and block absolute-dose (`GY`) RTDOSE conversion unless a
  separate model-specific calibration is approved.

## Impact

- Affected specs:
  - `local-vsm-source` (new capability)
  - `fixed-6mv-beam-model-safety` (modified: opt-in source coexistence and stale
    public factor separation)
  - `iec-gantry-geometry` (modified: single-owner target-origin VSM source
    transform sharing the central axis with `tr3`)
  - `phits-segment-runtime` (modified: section-aware staging and external VSM
    read-only binding)
  - `phits-segment-retry` (modified: validated `vsm_source_handoff_v1`
    `s-type = 17` binding for STOP and retry)
  - `portable-workspace-recovery` (modified: external VSM path non-rebind and
    Sumtally dump independence)
  - `rtdose-dicom-semantics` (modified: fail-closed blocking of `GY` RTDOSE when
    `absolute_dose_calibrated = false`)
- Affected code:
  - `src/dicomxphits/local_vsm_source.py` (new)
  - `src/dicomxphits/prepare_3dcrt_workspace.py`
  - `src/dicomxphits/prepare_ct_calibration.py`
  - `src/dicomxphits/gantry_geometry.py`
  - `src/dicomxphits/run_segments.py`
  - `src/dicomxphits/segment_retry.py`
  - `src/dicomxphits/segment_stop.py`
  - `src/dicomxphits/workspace_recovery.py`
  - `src/dicomxphits/sumtally_inputs.py`
  - `src/dicomxphits/prepare_sumtally.py`
  - `src/dicomxphits/prepare_rtdose.py`
  - `src/dicomxphits/dose_semantics.py`
  - `src/dicomxphits/gui.py` (read-only status/model display)
- Public scope preserved:
  - Fixed-field 3D-CRT, HFS, couch zero, centered `20 x 20 cm2` effective
    aperture boundary, built-in 6 MV model bytes/physics/calibration, and
    non-patient research-only boundaries remain unchanged.
  - No facility-specific weights, hashes, personal paths, IAEA phase-space
    files, or real-tool outputs are added to the repository.
