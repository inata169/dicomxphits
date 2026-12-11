## MODIFIED Requirements

### Requirement: Integrated CT2PHITS GUI Stage

The GUI SHALL expose the Windows CT2PHITS frontend as its first stage and
invoke `dicomxphits-run-ct2phits` without a shell. It MUST pass CT DICOM root,
RT Plan, RT-PHITS root, new CT2PHITS workspace, optional CT series UID,
selected HU table, CT material optimization mode (also forwarded to 3D-CRT
preparation), timeout, and phantom confirmation without invoking
`ct2phits_win.exe` directly or duplicating frontend validation.

#### Scenario: Confirmed guided execution

- **WHEN** a Windows user supplies required paths, selects a new workspace,
  chooses the HU conversion table and CT material optimization mode, and
  explicitly confirms non-patient phantom data
- **THEN** the GUI invokes `dicomxphits-run-ct2phits` without a shell with the
  selected `--hu-table` and `--ct-material-optimization` arguments and forwards
  `--ct-material-optimization` to downstream 3D-CRT workspace preparation

#### Scenario: Missing explicit confirmation

- **WHEN** the non-patient phantom confirmation is not selected
- **THEN** the GUI rejects CT2PHITS execution before starting a subprocess

## ADDED Requirements

### Requirement: Non-Recursive Candidate HU Table Discovery

While still requiring `data/HumanVoxelTable.data` as the baseline RT-PHITS
marker, tool-profile inspection SHALL non-recursively list regular
non-symlink `*.data` files directly inside `<rtphits-root>/data/` and MUST NOT
traverse subdirectories or launch external programs.

#### Scenario: Non-recursive candidate HU table boundary

- **WHEN** `<rtphits-root>/data/` contains `HumanVoxelTable.data`, another
  regular `.data` file, a nested subdirectory containing `.data` files, a
  symbolic link `.data` file, and a non-`.data` file
- **THEN** candidate enumeration returns only regular non-symlink `*.data`
  relative paths located directly inside `<rtphits-root>/data/`

### Requirement: GUI Opt-In HU Table and Optimization Controls

The GUI SHALL default the HU conversion table selector to
`data/HumanVoxelTable.data` and CT material optimization to `none`. Selecting an
alternate `.data` table in the GUI MUST NOT rename, copy over, or modify files
inside `<rtphits-root>/data/`.

#### Scenario: Default CT2PHITS controls remain unmodified

- **WHEN** the GUI starts with no saved CT2PHITS table or optimization
  preference
- **THEN** the HU conversion table defaults to `data/HumanVoxelTable.data` and
  CT material optimization defaults to `none`

#### Scenario: Selecting an alternate table and `prune_and_merge`

- **WHEN** the user chooses an alternate regular `data/<table-name>.data` entry
  and `prune_and_merge` in the GUI
- **THEN** the GUI leaves `<rtphits-root>/data/` files unmodified and passes
  `--hu-table data/<table-name>.data` and
  `--ct-material-optimization prune_and_merge` to the CT2PHITS CLI

### Requirement: Persisted HU Table and Optimization Preferences

Local GUI settings SHALL persist the preferred HU table relative path and CT
material optimization mode across launches in a backward-compatible format,
revalidate both against the active profile on startup, and fall back safely to
`data/HumanVoxelTable.data` and `none` when missing or invalid.

#### Scenario: Repeated HU table and optimization preferences

- **WHEN** a user saves a valid `data/<table-name>.data` and `prune_and_merge`
  preference and reopens the GUI while that table still exists
- **THEN** the GUI restores both preferences as the active defaults

#### Scenario: Missing or invalid saved HU table fallback

- **WHEN** a saved alternate `data/<table-name>.data` file is missing,
  symlinked, or invalid on launch (or optimization mode is unrecognized)
- **THEN** the GUI falls back cleanly to `data/HumanVoxelTable.data` and `none`
  without crashing or retaining unsafe state
