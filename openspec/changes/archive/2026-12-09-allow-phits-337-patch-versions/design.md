# Design: Allow PHITS 3.37 Patch-Series Versions (3.37x)

## Context

PR #111 standardized Windows runtime checks on PHITS 3.37
(`bin/phits_openmp_win.exe`, `phits-3.37-windows`) and required exact output
version strings from initial release 3.37:

- `phits.out`: `Version = 3.370`
- `[ T-Deposit ]` / Sumtally (`isumtally = 2`) `msdl:` header:
  `msdl: {\it calculated by \PHITS  3.37}`

JAEA subsequently published maintenance release `3.371` (2026-12-03). Because
`3.371` has not yet been executed locally on this machine, it is unknown whether
`3.371` writes `Version = 3.371` in `phits.out` and whether tally `msdl:` keeps
`3.37` or writes `3.371` (potentially with one space instead of two in a
fixed-width Fortran format field).

Completely disabling version checks would violate fail-closed positive output
identification (`bin/phits_openmp_win.exe` is versionless). Instead, accepting a
strictly bounded `3.37x` patch grammar preserves positive family verification
while avoiding false rejections on `3.371` and future single-digit `3.37x`
patch releases.

## Key Design Decisions

### 1. Bounded `3.37x` Token Grammar

- **`phits.out` banner (`parse_phits_out_version`, `parse_identity`)**:
  - Extract all `Version\s*=\s*(\S+)` matches; require exactly one match.
  - Accept any `3.37[0-9]` (`3.370` through `3.379`) as logical family
    `PHITS_VERSION_337 = "3.37"`, while retaining exact raw token `"3.37d"` for
    invocation-level cross-file consistency.
  - Legacy read-only `PHITS_VERSION_335` continues to accept only exact `"3.350"`.
  - Reject `"3.360"`, `"3.380"`, `"3.3710"`, `"3.37a"`, `"3.37"`, and multiple
    `Version =` lines.
- **Tally `msdl:` marker (`extract_msdl_phits_version` / raw token helper)**:
  - Require exactly one `_MSDL_PHITS_RE` (`msdl:\s*\{\\it calculated by \\PHITS\s+([^}]+)\}`)
    match per page.
  - For `PHITS_VERSION_337`, require exact literal framing
    `msdl: {\it calculated by \PHITS` + 1 or 2 ASCII spaces (` {1,2}`) +
    version token matching `3\.37[0-9]?` + `}`.
  - Allowing 1 or 2 spaces handles both two-space `3.37` (`\PHITS  3.37`) and
    fixed-width 5-character `3.371` (`\PHITS 3.371` or `\PHITS  3.371`).
  - Legacy read-only `PHITS_VERSION_335` continues to accept only exact
    `msdl: {\it calculated by \PHITS  3.35}`.

### 2. Strict Single-Patch Consistency Matrix

- **Within one tally file**: Every `iz` page MUST share the exact same raw
  `msdl:` token (e.g., all `"3.37"` or all `"3.371"`). A file mixing `"3.37"`
  and `"3.371"` across pages fails closed.
- **Across paired tallies** (`paired_tally_values`, `paired_sumtally_values*`,
  and retained depth tallies in `research_partial_tally.py`):
  - Dose and error files (plus any required additional depth tallies) MUST share
    the exact same raw `msdl:` token.
  - Mixing `"3.37"` with `"3.371"`, `"3.370"` with `"3.371"`, or `"3.35"` with
    any `"3.37x"` fails closed.
- **Across `phits.out` and tallies in the same invocation** (`phits_observation.py`
  and `research_partial_tally.py`):
  - `phits.out` provides raw token `3.37d` (`d` in `0..9`).
  - If a tally's raw `msdl:` token is 2-digit `"3.37"`, it is compatible with any
    `3.37[0-9]` `phits.out` token.
  - If a tally's raw `msdl:` token is 3-digit `"3.37d'"`, it MUST equal
    `phits.out`'s `"3.37d"` (`phits.out` `"3.370"` + `msdl:` `"3.371"` fails
    closed).

### 3. Stable Logical Family Identifiers & Unchanged Structural Guards

- Logical family constant `PHITS_VERSION_337 = "3.37"`, `LIVE_PARSER`,
  `PAIR_SEMANTICS_BY_PHITS_VERSION["3.37"]`, and `STANDARD_WINDOWS_LAYOUT_ID`
  (`"phits-3.37-windows"`) remain unchanged so receipts and contracts stay stable.
- All non-version structural checks (OpenMP worker startup/finalization lines,
  `batch.out` format, `[ T-Deposit ]` echoed fields, `# Information for Restart Calculation`
  block, `isumtally=2` sumfactor/weights) remain unchanged and fail closed if
  PHITS `3.371` alters any other output format.
- Real PHITS `3.371` output remains unverified empirically until an operator
  runs an approved synthetic phantom check locally on PHITS `3.371`.
