## 0. Proposal Approval
- [x] 0.1 Obtain human approval for `allow-phits-337-patch-versions` before changing runtime code.

## 1. Bounded 3.37x Parser and Consistency Enforcement
- [x] 1.1 Update `src/dicomxphits/phits_observation_format.py` to accept bounded PHITS `3.37x` versions (`Version = 3.37[0-9]` in `phits.out` and `msdl: {\it calculated by \PHITS {1,2}3.37[0-9]?}` in tallies), enforce exact raw `msdl:` token equality across `iz` pages and dose/error pairs, and enforce `phits.out` vs 3-digit `msdl:` patch consistency.
- [x] 1.2 Propagate `phits.out` vs tally patch consistency checks through `src/dicomxphits/phits_observation.py`, `src/dicomxphits/phits_terminal_evidence.py`, `src/dicomxphits/research_partial_tally.py`, `src/dicomxphits/structure_relative_error.py`, and `tools/phits_roi_stats.py`.

## 2. Synthetic Tests and Documentation
- [x] 2.1 Add synthetic tests covering `3.370` and `3.371` (both 2-digit `3.37` and 3-digit `3.371` `msdl:` markers with 1-space and 2-space formatting), mixed-patch rejection (`3.37` vs `3.371`, `3.370` vs `3.371`, `phits.out` `3.370` vs `msdl:` `3.371`), and out-of-range rejection (`3.36`, `3.38`, `3.3710`, `3.37a`) across live observation, terminal evidence, research partial-tally export, Structure `r.err`, and standalone ROI statistics (never monkeypatching `os.name` directly).
- [x] 2.2 Update user and developer documentation to reflect bounded PHITS `3.37x` patch-series acceptance and explicitly note that real PHITS `3.371` output has not yet been empirically verified.

## 3. Validation and OpenSpec Archive
- [x] 3.1 Run focused pytest, full public checks (`compileall`, `pytest -q -p no:cacheprovider`, `tools/verify_public_tree.py`, `git diff --check`, `git status --short`), promote accepted deltas into `openspec/specs/`, archive this change, and validate with `openspec.cmd validate --strict`.

## Deferred / Unverified Verification
- Empirical verification against real PHITS `3.371` execution outputs is explicitly deferred (PHITS `3.371` is not installed on this PC); all automated checks use synthetic PHITS `3.37x` fixtures.
