# Change: Allow PHITS 3.37 Patch-Series Versions (3.37x)

## Why

JAEA released maintenance update PHITS `3.371` on 2026-12-03. PR #111
(`Update runtime support to PHITS 3.37`) currently enforces exact initial-release
output strings (`Version = 3.370` in `phits.out` and
`msdl: {\it calculated by \PHITS  3.37}` in `[ T-Deposit ]` / Sumtally tallies).

Real PHITS `3.371` outputs have not yet been inspected on this machine, so it is
not yet verified whether `3.371` prints `Version = 3.371` in `phits.out` or keeps
`3.37` vs prints `3.371` (with 1 or 2 preceding spaces) in `msdl:`. Without a
bounded patch-series update, switching to `3.371` (or subsequent single-digit
`3.37x` maintenance patches) can fail version checks even when the executable
layout (`bin/phits_openmp_win.exe`) and output structure are unchanged.

Rather than removing version verification completely, `dicomxphits` should
accept the bounded PHITS `3.37x` patch series (`3.370`–`3.379` in `phits.out`
and `3.37` or `3.37[0-9]` in tally `msdl:` markers) while preserving strict
single-patch consistency and all structural fail-closed guards.

## What Changes

- Accept bounded PHITS `3.37x` version banners (`Version = 3.37[0-9]`, i.e.,
  `3.370` through `3.379`) in `phits.out` across live observation, post-batch
  terminal evidence, and research partial-tally RT Dose export.
- Accept bounded PHITS `3.37x` `msdl:` markers in `[ T-Deposit ]` and Sumtally
  (`isumtally=2`) tallies matching `msdl: {\it calculated by \PHITS` followed by
  1 or 2 ASCII spaces and `3.37` or `3.37[0-9]`, normalizing them to the
  `"3.37"` family so existing parser and semantics identifiers
  (`phits-3.37-windows-openmp-xyz-xy-variance-v2`,
  `phits_3_37_sumtally_isumtally_2_relative_error_v1`) remain stable.
- Enforce strict single-patch consistency fail-closed:
  - All `iz` pages within one tally file MUST carry the exact same raw `msdl:`
    token.
  - Paired dose and error tallies (and additional retained depth tallies in
    research partial-tally export) MUST carry the exact same raw `msdl:` token;
    mixed-patch pairs (such as `3.37` vs `3.371` or `3.370` vs `3.371`) MUST
    fail closed.
  - When `phits.out` and tally files are verified together for an invocation
    (live observation and research partial-tally export), any 3-digit `msdl:`
    token (`3.37d'`) MUST equal the `phits.out` version token (`3.37d`), whereas
    a 2-digit `msdl:` token (`3.37`) is compatible with any `3.37[0-9]`
    `phits.out` banner.
- Keep out-of-range versions (`3.35`, `3.36`, `3.38`, `3.3710`, `3.37a`),
  duplicated or malformed markers, and mixed `3.35`/`3.37x` pairs rejected for
  new PHITS 3.37 runs while preserving legacy read-only PHITS `3.35` support.
- Keep all physics, geometry, `20 x 20 cm2` effective-aperture guard,
  `totfact_per_MU` (`8.7608E+11`), and structural OpenMP/tally/restart checks
  unchanged, and explicitly document that real PHITS `3.371` outputs remain
  empirically unverified until an approved local smoke check is run.

## Impact

- Affected specs:
  - `phits-live-observation`
  - `post-completion-structure-relative-error`
  - `research-partial-tally-rtdose`
  - `standalone-phits-roi-statistics`
- Affected code (deferred until proposal approval):
  - `src/dicomxphits/phits_observation_format.py`
  - `src/dicomxphits/phits_observation.py`
  - `src/dicomxphits/phits_terminal_evidence.py`
  - `src/dicomxphits/research_partial_tally.py`
  - `src/dicomxphits/structure_relative_error.py`
  - `tools/phits_roi_stats.py`
  - Synthetic tests and user/developer documentation
- Non-goals:
  - Does not add local VSM source support (kept on `add-local-6mv-vsm-source`).
  - Does not widen the `20 x 20 cm2` aperture guard (kept on
    `extend-local-vsm-aperture-to-40cm`).
  - Does not weaken structural, OpenMP, restart, or dose/calibration guards.
  - Does not run real PHITS executables in repository CI or automated tests.
