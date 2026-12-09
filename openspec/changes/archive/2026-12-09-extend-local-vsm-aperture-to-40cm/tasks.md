## 0. Prerequisites and Pre-Implementation Human Decisions
- [x] 0.1 Confirm Change A (`add-local-6mv-vsm-source`) is implemented, promoted into `openspec/specs/`, and archived.
- [x] 0.2 Obtain explicit human approval for the two-tier `40 x 40 cm2` scope policy updates (`AI_AGENT_RULES.md`, `README.md`, `openspec/project.md`) and decide whether the 40 cm-capable local-VSM geometry contract retains or widens `leaf_depth_mm` (`200.0 mm`).

## 1. Compatibility Matrix and Unified Exact-Decimal Aperture Policy
- [x] 1.1 Define immutable `AperturePolicy` (`BUILT_IN_PUBLIC_20CM` and `LOCAL_VSM_40CM`) and a single code-verified resolver in `src/dicomxphits/public_aperture_guard.py`.
- [x] 1.2 Refactor `require_v1_effective_apertures` (`src/dicomxphits/public_aperture_guard.py`) and `_validate_public_v1_aperture` (`src/dicomxphits/rectangular_geometry.py`) to share `AperturePolicy` with default `BUILT_IN_PUBLIC_20CM` unchanged.
- [x] 1.3 Wire `src/dicomxphits/prepare_3dcrt_workspace.py` to resolve `LOCAL_VSM_40CM` only when all Change B compatibility-matrix conditions pass; reject any profile self-claim or flag attempting to widen built-in 6 MV beyond `20 x 20 cm2`.

## 2. 40 cm-Capable Geometry Contract and Provenance
- [x] 2.1 Assign a distinct 40 cm-capable local-VSM geometry contract identifier in `src/dicomxphits/gantry_geometry.py` (separate from built-in `v5`) and add preflight containment checks in `src/dicomxphits/rectangular_phits_renderer.py` / `src/dicomxphits/prepare_ct_calibration.py` verifying MLC/Y-diaphragm outer extents stay inside `13 cz 80.0` and `901 so 150.0` and downstream of the VSM emission plane.
- [x] 2.2 Record `validation_scope.unverified_boundaries` and `tally_coverage_advisory` in `phits_generation_summary.json` without mutating the default 3D dose tally.
- [x] 2.3 Verify `src/dicomxphits/prepare_ct_calibration.py` retains its `1..20 cm` public calibration field limit unchanged.

## 3. Policy and Public-Scope Documentation (Human-Approved)
- [x] 3.1 Update `AI_AGENT_RULES.md`, `README.md`, `openspec/project.md`, `docs/cli-reference.md`, and `docs/gui-user-guide.md` to document the two-tier aperture boundary and unverified `> 30 x 30 cm2` / `r > 5 cm` / non-Agility / non-clinical limits.

## 4. Synthetic Tests and Validation
- [x] 4.1 Add synthetic tests in `tests/test_local_vsm_aperture_40cm.py` for exact `40 x 40 cm2` acceptance, `+-200.001 mm` rejection across Control Points (zero tolerance/rounding/clipping/recentering), built-in 6 MV lock at `20 x 20 cm2`, self-claim rejection, 4-corner geometric containment, and tally-coverage advisory without mutating default tally.
- [x] 4.2 Run local public checks (`compileall`, `pytest -q -p no:cacheprovider`, `verify_public_tree.py`, `git diff --check`, `git status`), promote OpenSpec deltas into `openspec/specs/`, and archive this OpenSpec change.

## Post-Implementation External Gates (Outside Local Code Change)
- Commit, PR creation, remote CI checks, and `@codex` review occur after explicit user `yes` approval.
- Out-of-repo PHITS 3.37 `40 x 40 cm2` transport & leakage verification (`lost = 0`, `recovering = 0`), `10 x 10 cm2` `Gy/MU` calibration, and measured dose validation (`> 30 x 30 cm2`, `r > 5 cm`) remain deferred to a separate human-approved physical validation study.
