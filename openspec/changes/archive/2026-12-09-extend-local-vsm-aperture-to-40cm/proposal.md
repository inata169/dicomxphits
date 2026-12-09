# Change: Extend Local VSM Approved Fixed-Field Aperture Boundary to 40 x 40 cm2

## Why

Change A (`add-local-6mv-vsm-source`) introduces opt-in ingestion of locally
generated 6 MV FF VSM particle sources (`vsm_source_handoff_v1`) while keeping
the centered `20 x 20 cm2` effective-aperture boundary unchanged. The VSM
contract supports input generation up to `40 x 40 cm2` at SAD `100 cm`, and
`dicomxphits`'s rectangular MLC configuration already models 80 leaf pairs at
`5.0 mm` width (`400.0 mm` full span at isocenter).

However, the `20 x 20 cm2` (`[-100.000, +100.000] mm`) guard is currently
hard-coded in both `src/dicomxphits/public_aperture_guard.py` and
`src/dicomxphits/rectangular_geometry.py`, and repository scope documents
(`AI_AGENT_RULES.md`, `README.md`, `openspec/project.md`) currently limit all
public workflows to `20 x 20 cm2`. Widening the boundary globally would be
unsafe because the built-in public 6 MV model (`s-type = 5` with a `20 x 20 cm2`
source cone, `0.7 MeV` cutoffs, and `totfact_per_MU = 8.7608E+11`) is only
defined and calibrated within `20 x 20 cm2`.

## What Changes

- Introduce a code-verified aperture-authorization matrix (never trusting a
  profile self-claim or CLI override alone) that issues an immutable
  `40 x 40 cm2` exact-decimal aperture policy (`[-200.000, +200.000] mm` on X
  and Y, maximum axis width `400.000 mm`, zero tolerance, zero rounding, zero
  clipping, zero recentering) **only** when all of the following hold
  simultaneously:
  1. Validated `vsm_source_handoff_v1` source (`6MV_FF`, `unit_weight`,
     `pre_rotated = false`, `input_generation_supported_max_field_cm >= 40.0`).
  2. Approved 40 cm-capable `rectangular_3dcrt` geometry contract (distinct
     from built-in `v5`) with verified accelerator containment and clearance.
  3. VSM transport conditions (`0.01/0.189/0.189/0.01 MeV`, `no_recycling`,
     `rseed != dump_seed`), HFS, coplanar (`couch = 0 deg`), static 3D-CRT.
- Unify the duplicated `20 x 20 cm2` guards in `public_aperture_guard.py` and
  `rectangular_geometry.py` around this explicit policy while keeping the
  built-in public 6 MV model strictly locked to `[-100.000, +100.000] mm`
  (`20 x 20 cm2`).
- Record explicit tally-coverage advisory metadata (without auto-mutating the
  default `30.3 x 30.3 cm2` 3D dose tally) when an approved aperture exceeds
  the configured 3D tally transverse footprint, directing users to
  `calculation_config` when full-field tallying is needed.
- Surface explicit unverified-boundary provenance from `validation_scope`
  (measured dose above `30 x 30 cm2` unverified, off-axis `r > 5 cm`
  unoptimized, real Agility MLC not modeled, clinical use unauthorized).
- Update scope/policy documentation (`AI_AGENT_RULES.md`, `README.md`,
  `openspec/project.md`, `docs/cli-reference.md`, `docs/gui-user-guide.md`)
  with human approval to document the two-tier aperture contract.

## Impact

- Depends on: `add-local-6mv-vsm-source` (Change A must be promoted and
  archived first).
- Affected specs:
  - `fixed-6mv-beam-model-safety` (modified: two-tier exact-decimal aperture
    policy preserving built-in 6 MV at `20 x 20 cm2`)
  - `local-vsm-source` (modified: 40 cm authorization matrix, unverified
    boundary provenance, and tally-coverage advisory)
  - `ct-accelerator-geometry-safety` (modified: 40 cm-capable accelerator
    containment, clearance, and distinct geometry provenance)
- Affected code & docs:
  - `src/dicomxphits/public_aperture_guard.py`
  - `src/dicomxphits/rectangular_geometry.py`
  - `src/dicomxphits/rectangular_phits_renderer.py`
  - `src/dicomxphits/prepare_3dcrt_workspace.py`
  - `src/dicomxphits/prepare_ct_calibration.py`
  - `src/dicomxphits/gantry_geometry.py`
  - `AI_AGENT_RULES.md`, `README.md`, `openspec/project.md`,
    `docs/cli-reference.md`, `docs/gui-user-guide.md` (`AGENTS.md` requires no
    change because it delegates numerical scope to the public specifications)
- Non-regression:
  - Built-in public 6 MV model (`20 x 20 cm2`, `v5`, `8.7608E+11`,
    `prepare_ct_calibration.py` `1..20 cm`) remains completely unchanged.
