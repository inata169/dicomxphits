# guided-gui-workflow Delta Specification

## MODIFIED Requirements

### Requirement: Validated Local Tool Profile

The GUI SHALL provide a standard PHITS 3.37 Windows tool-profile mode in which
the user selects one PHITS installation folder. It SHALL resolve the PHITS
root, RT-PHITS root, `bin/phits_openmp_win.exe`, and
`utility/RTphits/bin/phits2dicom_win.exe` only from the documented bounded
relative paths below that explicitly selected folder. It MUST report a missing
role without guessing, MUST validate the required RT-PHITS batch and HU-table
markers, and MUST NOT launch any external tool during profile resolution or
setup validation. Linux and macOS phits2dicom executables distributed beside
the Windows executable MUST NOT make the standard Windows role ambiguous.

#### Scenario: Supported PHITS 3.37 Windows installation

- **WHEN** the selected installation folder contains the required markers,
  `bin/phits_openmp_win.exe`, and
  `utility/RTphits/bin/phits2dicom_win.exe`
- **THEN** the GUI selects the two Windows executables, displays the effective
  paths, and marks the local tool profile ready without executing a program

#### Scenario: OpenMP executable missing

- **WHEN** the standard profile lacks `bin/phits_openmp_win.exe` even if a
  serial PHITS executable (`bin/phits_win.exe`) or legacy versioned executable
  (`bin/phits335_win_openmp.exe`) is present
- **THEN** the GUI identifies the OpenMP executable as missing and does not
  silently fall back to serial or legacy execution

#### Scenario: Other-platform converter siblings

- **WHEN** Linux or macOS phits2dicom executables are present beside
  `phits2dicom_win.exe`
- **THEN** the GUI still resolves the exact Windows executable without an
  ambiguity error

#### Scenario: Search boundary

- **WHEN** the user selects an installation folder
- **THEN** the GUI checks only the documented relative paths below that folder
  and does not search drives, registries, environment variables, or unrelated
  directories
