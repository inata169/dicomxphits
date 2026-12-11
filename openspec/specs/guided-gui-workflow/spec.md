# Guided GUI Workflow Specification

## Purpose

Define the safe, usable desktop workflow that invokes the accepted CT2PHITS
frontend, validates a local tool profile without executing it, preserves the
frozen handoff, remembers stable local settings without persisting case or
safety state, and keeps later fixed-field 3D-CRT stages separately gated.

## Requirements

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

### Requirement: Explicit Custom Tool Layout

The GUI SHALL provide a visually subordinate custom-layout mode that must be
explicitly selected before individual tool paths are used. Custom paths SHALL
remain visible and editable and MUST pass the same role, file-type, RT-PHITS
batch, and HU-table validation as a standard profile before dependent external
stages are enabled.

#### Scenario: Valid nonstandard installation

- **WHEN** the user explicitly selects custom-layout mode and supplies every
  required valid path
- **THEN** the GUI accepts the profile and displays its effective paths

#### Scenario: Incomplete custom installation

- **WHEN** a custom path is missing, has the wrong file type, or lacks a
  required RT-PHITS marker
- **THEN** the GUI identifies the invalid role and keeps dependent external
  stages disabled

### Requirement: Automatic CT2PHITS Case Workspace

In standard tool-profile mode the GUI SHALL derive a visible per-case
CT2PHITS workspace below the effective RT-PHITS root from the sanitized source
RT Plan filename. It SHALL treat this path as derived state rather than a
stable tool setting and SHALL recompute it whenever the source RT Plan or
effective RT-PHITS root changes. The normal workflow MUST NOT require manual
workspace entry and MUST continue to reject an existing workspace, the
RT-PHITS root itself, a path outside the accepted RT-PHITS boundary, or a path
inside the dicomxphits repository.

#### Scenario: Standard case setup

- **WHEN** a ready standard tool profile and source RT Plan are selected
- **THEN** the GUI displays a new case workspace derived below the RT-PHITS
  `work` directory without requiring a separate workspace selection

#### Scenario: Source input changes

- **WHEN** the source RT Plan or effective RT-PHITS root changes after a
  workspace was derived
- **THEN** the GUI replaces the stale derived path with the value for the
  current inputs even though the prior field was non-empty

#### Scenario: Derived output already exists

- **WHEN** the derived workspace already exists
- **THEN** the GUI reports that a new output path is required and does not
  overwrite or reuse the directory

### Requirement: Safe Path Suggestions

The GUI SHALL keep every effective external input and workspace path visible.
Standard-profile tool paths and the normal CT2PHITS workspace MAY be read-only
derived values in the primary workflow, while an explicitly selected advanced
custom-layout mode SHALL keep its supported overrides visible and editable.
After explicit RT Plan selection the GUI MAY suggest the selected file's parent
as the CT DICOM root and MAY derive new workspace names from a sanitized
filesystem filename stem and user-configured roots. It MUST NOT recursively
discover DICOM datasets, search for external installations outside an
explicitly selected installation folder, or inspect private tools beyond the
bounded supported path candidates required to validate the local tool profile.

#### Scenario: Empty related case field

- **WHEN** a user selects an RT Plan and the CT DICOM field is empty
- **THEN** the GUI suggests only a path derived from that selection without
  scanning unrelated filesystem content

#### Scenario: Derived workspace state

- **WHEN** standard tool-profile mode is active and the RT Plan or effective
  RT-PHITS root changes
- **THEN** the GUI recomputes its owned CT2PHITS workspace while preserving
  unrelated explicit user values

#### Scenario: Explicit custom value

- **WHEN** advanced custom-layout mode is active and a supported override
  contains an explicit user value
- **THEN** the GUI preserves that value instead of silently replacing it with a
  standard-layout candidate

### Requirement: Frozen CT2PHITS Handoff

After the CT2PHITS execution summary reports completion, the GUI SHALL set the
downstream preparation inputs to the documented frozen RT Plan, CT reference,
and DATfiles paths inside that CT2PHITS workspace. It SHALL keep the existing
manual validated-DATfiles handoff available as an advanced compatibility path.

#### Scenario: Completed frontend handoff

- **WHEN** the accepted CT2PHITS stage completes successfully
- **THEN** downstream preparation uses `<ct2phits-workspace>/RTPLAN.dcm`,
  `<ct2phits-workspace>/CT/CT000001.dcm`, and
  `<ct2phits-workspace>/DATfiles`

#### Scenario: Failed or incomplete frontend

- **WHEN** CT2PHITS execution fails or lacks a completed summary
- **THEN** the GUI does not claim or automatically apply a successful frozen
  handoff

### Requirement: Explicit Segment Runtime Controls

The GUI SHALL expose decimal positive-integer controls for segment `maxcas`,
`maxbch`, and OpenMP thread count on the workspace-preparation stage. It SHALL
default them to `1000000`, `10`, and `8`, pass the effective values through the
accepted workspace-preparation CLI, and reject invalid values before starting
a subprocess. It SHALL explain that these values apply to newly prepared
segment inputs and do not rewrite existing workspaces or control Sumtally.

#### Scenario: Default runtime preparation

- **WHEN** a user keeps the initial runtime controls and prepares a new
  workspace
- **THEN** the GUI requests segment inputs with `maxcas = 1000000`,
  `maxbch = 10`, and `$OMP = 8`

#### Scenario: Explicit runtime preparation

- **WHEN** a user enters three valid positive integers and prepares a new
  workspace
- **THEN** the GUI passes those exact values to workspace preparation and the
  resulting evidence presents them as the effective segment runtime settings

#### Scenario: Invalid runtime value

- **WHEN** any runtime control is empty, zero, negative, fractional, or
  non-decimal text
- **THEN** the GUI identifies the invalid field and starts no subprocess

#### Scenario: Existing prepared workspace

- **WHEN** runtime controls change after a workspace has already been prepared
- **THEN** the GUI does not rewrite that workspace and requires the existing
  new-workspace preparation contract for the new values to take effect

### Requirement: Local GUI Settings and Independent Browse History

The GUI SHALL load and save backward-compatible local settings from the ignored
GUI settings path. It SHALL persist the selected installation folder, profile
mode, stable custom tool paths, valid segment `maxcas`, `maxbch`, and OpenMP
thread preferences, and a separate last Browse directory for each path field.
It SHALL revalidate restored tool and runtime settings on launch. It MUST NOT
persist per-case CT or RT Plan inputs, a derived CT2PHITS workspace,
non-patient confirmation, or overwrite permission, and MUST fall back safely
when the local settings file is missing, invalid, or unreadable.

#### Scenario: Repeated standard configuration

- **WHEN** a user validates and saves a standard local tool profile and later
  reopens the GUI
- **THEN** the GUI restores the selected installation folder, revalidates its
  derived roles, and reports current readiness

#### Scenario: Legacy flat settings

- **WHEN** an existing settings file contains the previously supported flat
  tool-path keys
- **THEN** the GUI preserves them, selects standard mode only when they match a
  supported standard layout, and otherwise retains them as an explicit custom
  layout

#### Scenario: Repeated runtime preferences

- **WHEN** a user saves valid segment runtime values and later reopens the GUI
- **THEN** the GUI restores those values as local performance preferences

#### Scenario: Invalid or legacy runtime preferences

- **WHEN** the local settings file omits a runtime field or contains an invalid
  runtime value
- **THEN** the GUI uses the corresponding documented default without restoring
  unsafe or malformed state

#### Scenario: Independent Browse fields

- **WHEN** a user browses in two different path fields
- **THEN** reopening either dialog starts from that field's own most recently
  accepted directory

#### Scenario: Safety state restart

- **WHEN** the GUI starts with saved local settings
- **THEN** non-patient confirmation and overwrite permission are both false

### Requirement: Guided RTDOSE State and Reprepare Recovery

The GUI SHALL derive the guided RTDOSE state from readable, successful RTDOSE
Prepare and Run summaries whose required current-workspace artifacts and
portable bindings also validate. It SHALL present `Not run` when neither
summary proves success, `Prepared` when only Prepare proves current success,
`Completed` when Run proves current success, and a distinct recovery-needed
state when copied historical success cannot prove the current artifact. In
`Prepared`, it SHALL disable Prepare and enable Run by default. It SHALL NOT
claim success from an unreadable or unsuccessful summary, a missing current
output, an unsafe path binding, or failed current evidence. When the user
explicitly enables the non-persistent downstream-summary overwrite permission
while preparation must be regenerated, the GUI SHALL enable the safe recovery
action while leaving the RTDOSE adapter's validation gates authoritative.

#### Scenario: Successful preparation

- **WHEN** RTDOSE Prepare has a readable successful summary and all required
  preparation artifacts validate in the current workspace, while RTDOSE Run
  does not prove current success
- **THEN** the GUI shows `Prepared`, disables Prepare by default, enables Run,
  and guides the user to Run rather than repeating Prepare

#### Scenario: Successful conversion

- **WHEN** RTDOSE Run has a readable successful summary and its documented
  coordinate-corrected output exists at the accepted current path and passes
  the recorded binding and semantic evidence
- **THEN** the GUI shows `Completed` and disables both RTDOSE actions

#### Scenario: Historical success with missing current output

- **WHEN** a copied RTDOSE Run summary reports success but the accepted current
  coordinate-corrected output is missing or cannot be safely rebound
- **THEN** the GUI does not show `Completed`, displays that recovery is needed,
  and keeps unsafe dependent actions disabled

#### Scenario: Unreadable or unsuccessful evidence

- **WHEN** an RTDOSE summary is missing, unreadable, malformed, does not report
  success, or fails current-workspace evidence validation
- **THEN** that summary does not establish a successful guided state or unlock
  its dependent action

#### Scenario: Explicit reprepare recovery

- **WHEN** RTDOSE preparation is historical or invalidated by regenerated
  upstream evidence and the user enables downstream replacement permission
- **THEN** the GUI enables the applicable preparation recovery and leaves the
  RTDOSE adapter responsible for accepting or rejecting the new evidence

#### Scenario: Non-persistent recovery permission

- **WHEN** the GUI is restarted after replacement permission was selected
- **THEN** replacement permission returns to false and recovery actions again
  require explicit permission

### Requirement: Guided Visual Hierarchy and Accessibility

The GUI SHALL group source inputs, local tool settings, derived handoff,
downstream stages, and execution evidence in workflow order. It SHALL provide
visible keyboard focus, readable text and controls, and status information that
does not rely on color alone. Advanced fields SHALL be visually subordinate to
the primary workflow.

#### Scenario: Initial guided screen

- **WHEN** the GUI opens
- **THEN** the CT2PHITS source inputs and first safe action are visually primary,
  advanced fields are not mixed into the primary form, and the supported public
  scope remains visible

#### Scenario: Stage result

- **WHEN** a stage completes or fails validation
- **THEN** the GUI identifies the stage, status text, relevant summary path or
  controlled error, and the next available action without relying only on color

### Requirement: Exclusive Responsive Stage Execution

The GUI SHALL keep the Tk event loop responsive while an external stage runs
and SHALL prevent another external stage from starting concurrently. It SHALL
continue to use each accepted adapter's existing timeout and failure evidence
rather than adding a bypassing process-cancellation path. The explicit owned
PHITS stop-after-current request SHALL request a verified boundary, not child
termination or another stage launch. The distinct owned Cancel preparation
action MAY cancel preflight only under the `phits-preflight-control` contract
before any PHITS child commitment; it MUST NOT cancel a committed child.

#### Scenario: Stage in progress

- **WHEN** one external stage is running
- **THEN** other stage actions remain disabled until a controlled result, with only the applicable owned preflight or segment-boundary control available

### Requirement: Synthetic GUI Validation Boundary

Automated GUI tests SHALL use temporary synthetic files and fake or mock runners.
They MUST NOT run real RT-PHITS, PHITS, Sumtally, phits2dicom, GPR-comparing, or
real DICOM workflows.

#### Scenario: Automated integrated-flow test

- **WHEN** the CT2PHITS-to-workspace GUI handoff is tested automatically
- **THEN** fake stage evidence and temporary placeholder paths are used without
  executing an external licensed tool

### Requirement: Guided Existing-Workspace Recovery

The GUI SHALL provide an explicit existing-workspace selection path that is
distinct from Browse controls that construct a proposed new workspace. It
SHALL inspect portable evidence without external execution, display the highest
current verified stage and the first stage requiring recovery, and provide one
safe next action. It MUST NOT require the user to infer relocation recovery by
repeatedly invoking stages and interpreting existing-output errors.

#### Scenario: Existing relocated workspace selected

- **WHEN** a user explicitly selects a workspace whose recorded root differs
  from its current root
- **THEN** the GUI performs bounded read-only inspection and displays current,
  historical-recoverable, or invalid evidence without running an external tool

#### Scenario: Existing same-computer workspace selected after restart

- **WHEN** the GUI is restarted and the user explicitly selects an existing
  3D-CRT workspace
- **THEN** the GUI reconstructs the current verified stage from workspace
  evidence without requiring CT2PHITS, Workspace Prepare, or PHITS to be
  invoked as probes

#### Scenario: Standard frozen handoff is available

- **WHEN** the selected workspace name ends in `-3dcrt` and the corresponding
  `-ct2phits` directory below the validated standard RT-PHITS work root has a
  completed summary and all three documented handoff artifacts
- **THEN** the GUI restores the frozen RT Plan, CT reference, and DATfiles from
  that one validated bounded candidate without scanning other directories

#### Scenario: Standard frozen handoff is unavailable

- **WHEN** the deterministic CT2PHITS handoff candidate is absent or invalid
- **THEN** the GUI requests one existing CT2PHITS workspace selection and does
  not require three independent path selections or guess a replacement

#### Scenario: Verified PHITS with historical downstream summaries

- **WHEN** PHITS segment evidence is current and verified but copied Sumtally
  or RTDOSE evidence requires regeneration
- **THEN** the GUI identifies Sumtally Generate as the first recovery action
  and does not instruct the user to rerun CT2PHITS, Workspace Prepare, or PHITS

#### Scenario: Recovery requires replacement permission

- **WHEN** historical downstream summaries or outputs conflict with fresh
  recovery evidence
- **THEN** the GUI explains that the conflicting Sumtally and RTDOSE material
  will move into a new workspace-local recovery history, confirms that PHITS
  segment outputs remain unchanged, and requires explicit non-persistent
  permission before enabling the recovery action

#### Scenario: Missing Sumtally generation summary after verified PHITS

- **WHEN** the generation summary is missing but another accepted downstream
  summary records matching manifest and active-segment output digests
- **THEN** the GUI reports that PHITS results remain reusable and offers
  Sumtally Generate as the first recovery action instead of exposing a raw file
  error

#### Scenario: One primary RT Dose action

- **WHEN** verified PHITS evidence permits downstream recovery and the user
  confirms workspace-local preservation of conflicting downstream artifacts
- **THEN** one Create DICOM RT Dose action runs only the required suffix of
  Sumtally Generate, Sumtally Run, RTDOSE Prepare, and RTDOSE Run, stopping on
  the first failed accepted adapter

#### Scenario: Existing case protects expensive upstream stages

- **WHEN** a verified existing workspace is open for downstream recovery
- **THEN** new-case Workspace Prepare and PHITS execution actions are disabled
  and the GUI states that the existing PHITS outputs will remain unchanged

#### Scenario: Recovery completes

- **WHEN** the accepted RTDOSE Run summary and its current corrected artifact
  validate
- **THEN** the GUI displays the `.fixed.dcm` path as the standard DICOM patient-
  coordinate output and provides a direct way to open its folder

#### Scenario: Recovery cannot continue

- **WHEN** a required summary or artifact is missing or invalid
- **THEN** the GUI explains the user-visible problem, whether verified PHITS
  results remain reusable, and the next safe action without using a raw
  exception or internal JSON pathname as the only dialog text

#### Scenario: Relocation evidence is invalid

- **WHEN** a required artifact is missing, changed, external, or ambiguously
  mapped
- **THEN** the GUI keeps dependent actions disabled and identifies the failed
  evidence and required safe resolution without relying only on red text

### Requirement: Shared Fixed 6 MV Model Presentation

The GUI SHALL show `Beam model: Elekta Precise 6 MV public research model` and
`Nominal energy: 6 MV (fixed)` in a shared read-only area visible from the
CT2PHITS, Workspace, PHITS, Sumtally, and RTDOSE pages. It MUST NOT add an
energy selector or present 10 MV or another energy as supported.

#### Scenario: User changes workflow page

- **WHEN** the user navigates among any of the five workflow pages
- **THEN** the same fixed 6 MV public research-model identity remains visible

#### Scenario: User reviews available controls

- **WHEN** the GUI is constructed
- **THEN** no editable nominal-energy or beam-model selector exists

### Requirement: Explicit Help Project Identity and Version

The GUI SHALL provide a `Help` menu containing `Web site` and `About` actions.
Only an explicit user selection of `Web site` MAY request the operating
system's default browser for
`https://github.com/inata169/dicomxphits`. `About` SHALL display the current
package version and author `Hiroki Inata (inata169)` using package-owned
identity. GUI startup, page navigation, and opening About MUST NOT open a
browser, perform a network request, or run an update check.

#### Scenario: User explicitly selects Web site

- **WHEN** the user selects `Help` then `Web site`
- **THEN** the GUI requests the default browser for exactly the public
  repository HTTPS URL and does not change workflow or stage state

#### Scenario: Browser request fails

- **WHEN** the operating system cannot accept the explicit repository browser
  request
- **THEN** the GUI reports a controlled local error and leaves workflow and
  stage state unchanged

#### Scenario: User opens About

- **WHEN** the user selects `Help` then `About`
- **THEN** a local dialog displays the current package version and
  `Hiroki Inata (inata169)` without external communication

#### Scenario: Offline GUI startup

- **WHEN** the GUI starts without network access
- **THEN** the Help menu and local About information remain available without
  starting a browser, update check, or network request

### Requirement: Minimum Shared Activity Log Visibility

The common Activity log text area SHALL keep at least two complete log lines
visible at the documented `1360 x 820` normal window and `1120 x 720` minimum
window while retaining its vertical scrolling and automatic scrolling to the
latest appended entry. The bounded sizing adjustment MUST apply to the common
log used by every workflow page.

#### Scenario: Normal Windows layout

- **WHEN** the GUI is displayed at `1360 x 820`
- **THEN** at least two complete Activity log entries are simultaneously
  visible and the latest appended entry scrolls into view

#### Scenario: Minimum Windows layout

- **WHEN** the GUI is displayed at `1120 x 720`
- **THEN** at least two complete Activity log entries remain visible

#### Scenario: Log exceeds the visible area

- **WHEN** more Activity log entries exist than fit in the text area
- **THEN** the existing vertical scrolling remains available and appending an
  entry scrolls to the newest line

### Requirement: Minimum-Window Workflow Action Reachability

The GUI SHALL place only the current workflow page-content region in a common
vertically scrollable viewport and SHALL keep the shared Activity log outside
that viewport. At the documented `1120 x 720` minimum window, the user MUST be
able to reach the primary action area on CT2PHITS, Workspace, PHITS, Sumtally,
and RTDOSE by scrolling or normal keyboard traversal. Selecting a different
workflow page SHALL return its shared viewport to the top.

Making an action reachable MUST NOT bypass or change its current busy-state,
tool-readiness, overwrite, RTDOSE evidence, existing-case, recovery, or
upstream-protection gate. A reachable action that is not currently authorized
MUST remain disabled.

#### Scenario: User visits all five pages at minimum size

- **WHEN** the GUI is displayed at `1120 x 720` and the user visits each
  workflow page
- **THEN** vertical scrolling or keyboard traversal reaches that page's
  primary action area without moving the shared Activity log out of its common
  region

#### Scenario: User changes page after scrolling

- **WHEN** the user scrolls one page and then selects another workflow page
- **THEN** the newly selected page begins at the top and its lower controls
  remain reachable through the same viewport

#### Scenario: Reachable action remains gated

- **WHEN** a primary action is visible or keyboard-reachable but its current
  safety or provenance prerequisites are not satisfied
- **THEN** the action remains disabled under the existing stage-gating logic

#### Scenario: Existing-case recovery protects upstream work

- **WHEN** an existing verified case is open and its downstream recovery action
  is reachable
- **THEN** the applicable upstream CT2PHITS, Workspace Prepare, and PHITS
  actions remain disabled and the recovery action runs only the already
  accepted downstream suffix when all current gates pass

### Requirement: Minimal Calculation Configuration Handoff

The GUI Workspace page SHALL provide one optional Calculation config file path
and Browse action adjacent to workspace-preparation settings. An empty path
SHALL omit the calculation-config CLI option and preserve the legacy 3D dose
tally default. A non-empty path SHALL be validated as an existing regular file
and passed as one argument to the accepted workspace-preparation command; the
canonical loader SHALL perform semantic validation before workspace mutation.

The GUI MUST NOT expose PHITS bin edges, arbitrary tally text, a device preset,
or per-segment mesh controls. The first version SHALL NOT persist the selected
calculation-config path in local GUI settings and SHALL NOT pass it to PHITS,
Sumtally, or RTDOSE stage commands after workspace preparation.

#### Scenario: Calculation configuration is omitted in the GUI

- **WHEN** the Workspace page Calculation config field is blank
- **THEN** workspace preparation omits the calculation-config option and uses
  the existing legacy 3D tally geometry

#### Scenario: Valid calculation configuration is selected

- **WHEN** the user selects an existing regular calculation-config file and
  starts preparation
- **THEN** the GUI passes its resolved path as one workspace-preparation CLI
  argument and leaves canonical content validation to the preparation boundary

#### Scenario: Calculation configuration path is not a file

- **WHEN** the non-empty field names a missing path or directory
- **THEN** the GUI reports the field error and starts no preparation subprocess

#### Scenario: Downstream stage command is built

- **WHEN** PHITS, Sumtally, or RTDOSE actions are constructed for a prepared
  workspace
- **THEN** the calculation-config path is not forwarded because downstream
  stages consume bound workspace evidence and actual tally outputs

### Requirement: Guided PHITS Segment Progress Presentation

While the GUI owns an active direct PHITS segment invocation, it SHALL display
the validated completed and total active-segment counts, the current segment's
manifest ordinal and safe identifier, elapsed time, available approximate
remaining time, available approximate finish time, and running or terminal
state. It SHALL obtain authoritative segment progress only from the documented
summary path inside the selected workspace, bind displayed updates to the
invocation started by that GUI action, and keep the Tk event loop responsive.

Before one active segment completes successfully, the GUI SHALL state that the
estimate is unavailable pending initial evidence. Every displayed remaining
time and finish time MUST be labelled approximate. Optional batch and
Isocenter-voxel relative-error detail SHALL come only from the invocation-bound
observation sidecar under the `phits-live-observation` contract, in a separately
labelled provisional detail area. The relative-error label MUST identify a
single reference voxel and MUST NOT imply whole-volume, ROI, combined-dose or
clinical uncertainty. The live progress presentation MUST NOT display
PDD-derived, full-mesh aggregate or RT Structure relative-error statistics.
RT Structure relative-error statistics SHALL appear only in a distinct
`Post-completion Structure r.err` section on the Sumtally page after verified
all-active-segment Sumtally success and an explicit user action. They MUST NOT
replace or augment the live Isocenter-voxel detail. Observation MUST NOT claim statistical
convergence, a verified PHITS result still being written, or replace the
segment-based ETA calculation.

A persisted running record whose invocation is not owned by an active GUI
process SHALL be presented as interrupted and incomplete rather than currently
running. A stale-invocation, malformed, path-escaping, or unknown-version record
MUST NOT replace current progress or unlock a dependent action. Only the
existing terminal-success evidence contract may display PHITS as completed.
Ordinary Sumtally availability SHALL require terminal success. A fully
revalidated receipt under `research-geometry-recovery-acceptance` MAY
authorize the existing downstream actions while PHITS remains failed.
The independently confirmed action under `research-partial-tally-rtdose`
MAY export a separate research RT Dose while PHITS remains failed and
MUST NOT enable the existing downstream actions.

#### Scenario: First segment is running

- **WHEN** the GUI-owned invocation has started its first active segment and no
  active segment has completed successfully
- **THEN** the GUI shows the current segment, zero completed out of the active
  total, elapsed time, and that time estimation awaits the first completion

#### Scenario: Later segment is running

- **WHEN** one or more active segments completed successfully and another is
  running
- **THEN** the GUI shows the validated completed count and clearly labels the
  calculated remaining time and finish time as approximate

#### Scenario: Invocation completes

- **WHEN** the GUI-owned subprocess ends and the accepted terminal summary
  proves all active segments successful
- **THEN** the GUI shows completion with the final counts and existing summary
  path and may enable the accepted Sumtally action

#### Scenario: Invocation is interrupted or fails

- **WHEN** the process ends without accepted terminal success or a prior
  running record is found without its owning process
- **THEN** the GUI identifies the run as failed or interrupted, shows only
  durable validated completion counts, and keeps Sumtally disabled unless the
  separate research receipt fully revalidates under its own eligibility checks;
  a research exception never changes the PHITS failure presentation

#### Scenario: Progress record is stale or invalid

- **WHEN** the expected summary is from another invocation, malformed, escapes
  the selected workspace, or declares an unknown schema version
- **THEN** the GUI does not present it as current progress and does not unlock a
  dependent action

#### Scenario: Optional detail is available

- **WHEN** the current owned segment has supported provisional batch or a
  unique Isocenter-containing-voxel observation
- **THEN** the GUI shows the available remaining-batch and single-voxel `r.err`
  facts with independent sample ages, separately from authoritative completion

#### Scenario: Optional detail is unavailable

- **WHEN** observation is stale, unsupported, malformed, absent, or isocenter
  is outside the mesh or on a bin boundary
- **THEN** the GUI labels that limitation without interpolation or another-
  source fallback while preserving normal progress and stop/retry controls

#### Scenario: Post-completion Structure statistics are available

- **WHEN** an explicitly requested post-completion evaluation reports RT
  Structure relative-error statistics from verified Sumtally success
- **THEN** the GUI presents them only in the distinct Sumtally-page section,
  outside live PHITS progress, and does not use them as convergence, stopping,
  completion, or downstream evidence

#### Scenario: A partial tally export is available

- **WHEN** the selected failed workspace is eligible for a research-only
  partial-tally export
- **THEN** the GUI keeps PHITS failed and offers only the distinct
  research export action for that evidence

### Requirement: Guided Incomplete Segment Execution

The GUI SHALL provide a distinct Run incomplete segments action only for a
retry-capable workspace whose read-only plan validates. Before launch it SHALL
show the selected workspace, retained successes, scheduled segments, and that
incomplete segments restart from the beginning, and require explicit confirmation.
The backend MUST revalidate after confirmation. A rejected plan SHALL explain
why a newly prepared workspace is needed without offering inferred legacy reuse.
The normal protection of fully verified existing cases SHALL remain in effect.

#### Scenario: User confirms a valid partial-run plan

- **WHEN** the previewed workspace and evidence still match at launch
- **THEN** the GUI launches only the selective execution action and keeps the event loop responsive

#### Scenario: Preview becomes stale

- **WHEN** selection or evidence changes between preview and confirmation
- **THEN** no execution starts and the GUI requires a new preview

### Requirement: Workspace-Bound Retry Progress

The GUI SHALL bind preview, execution, polling, and terminal callbacks to the
currently selected resolved workspace and invocation. Relevant workspace
selection controls SHALL be locked during ordinary or selective PHITS execution;
an unexpected programmatic selection change MUST invalidate old presentation
updates. Other stage actions and repeated launch requests MUST remain disabled.
Retry progress SHALL distinguish retained successes from newly completed results.
Elapsed time and estimates SHALL describe the new invocation; retained durations
MUST NOT supply its ETA. Sumtally SHALL remain disabled until fresh all-active
terminal-success evidence validates, unless the separate research-recovery
receipt fully revalidates through the shared downstream gate. That exception
MUST NOT bypass current workspace or invocation checks or display PHITS as
successful.

#### Scenario: Selection changes while an invocation is active

- **WHEN** the selected root no longer matches the invocation workspace
- **THEN** polling and terminal callbacks cannot display the old workspace as current or unlock downstream actions

#### Scenario: Retry begins with retained successes

- **WHEN** retained results exist but no segment has completed in the new invocation
- **THEN** the GUI shows the retained count separately and states that ETA awaits a new completion

### Requirement: Guided Safe Segment Stop Presentation

The GUI SHALL offer Stop after current segment only for its owned active stop-capable PHITS invocation with retry-capable evidence, including selective execution.
It SHALL distinguish request sent from durably acknowledged Stop pending and
from validated terminal User stopped. Stop-pending MUST NOT enable other stage
actions, workspace selection, or Sumtally. Requests and callbacks MUST remain
bound to current workspace and invocation. After verified stopping the GUI
SHALL show retained/completed and remaining counts and the explicit incomplete
segment action. Full-run ETA MUST NOT be presented as a guaranteed stop time.

#### Scenario: User requests stopping

- **WHEN** the user clicks Stop after current segment
- **THEN** the GUI stays responsive and shows request sent until matching acknowledgement, then Stop pending without suggesting PHITS has already stopped

#### Scenario: Verified stop finishes

- **WHEN** the controller exits with matching valid stopped evidence
- **THEN** the GUI displays User stopped rather than completed/failed, keeps downstream disabled, and offers explicit incomplete-segment preview

#### Scenario: Selection changes or control delivery fails

- **WHEN** run/workspace identity no longer matches or the control channel fails
- **THEN** old callbacks or a sent request cannot claim safe stopping or unlock downstream actions

#### Scenario: Stop is unsupported

- **WHEN** a workspace lacks current owned stop-capable and retry-capable evidence
- **THEN** the GUI explains that boundary stopping is unavailable and does not infer eligibility or offer process killing

### Requirement: Distinct Preparation and Verification Presentation

The GUI SHALL display owned preparation/verification phases, elapsed time and
bounded workspace/executable file and byte counts separately from segment and
provisional batch progress. It MUST NOT describe those counts as installation-
wide scanning. The GUI SHALL treat `batch.out` detail as mutable, provisional
observation rather than immutable completion evidence.
It SHALL distinguish Cancel preparation from Stop after current segment, and
request sent from durable acknowledgement and terminal cancellation/stopping.
It MUST NOT describe an active segment when none is committed, invent ETA or
claim retry eligibility from a preflight receipt. Terminal preflight cancellation
SHALL keep Sumtally disabled and offer only fresh explicitly confirmed preflight.

#### Scenario: User cancels before PHITS starts

- **WHEN** the controller exits 5 with a matching validated cancellation receipt
- **THEN** the GUI shows preparation cancelled with no PHITS launched, not completed or v5 user-stopped

#### Scenario: Verification continues after stop acknowledgement

- **WHEN** no child is running but required result validation remains
- **THEN** the GUI says verification is pending and does not claim a current segment is still calculating

#### Scenario: Mutable batch detail changes

- **WHEN** an owned invocation's observed `batch.out` remaining-batch value is
  edited from `0` to `-1`
- **THEN** the GUI may mark provisional batch detail unavailable but does not
  report artifact mutation, normal completion or verified stopping from that
  value alone

### Requirement: Linked Orthogonal CT Clipping Preview

The GUI SHALL provide Axial, Coronal, and Sagittal previews of the explicitly
selected validated axial HFS source series after non-patient confirmation.
It SHALL provide plane navigation, contrast, direction labels, source-index
pointer readout, and synchronized overlays for one shared box. Display SHALL
preserve physical aspect ratio and map clicks independently of scaling,
letterboxing, and display-axis reversal. It MUST NOT rewrite source DICOM,
display demographics, or launch an external tool from preview actions.
The GUI SHALL let the human visually choose any valid axis-aligned source box,
independently of whether excluded content is a couch or other material. It
MUST NOT infer an automatic material or anatomy boundary. Browse mode SHALL
leave bounds unchanged; explicit corner-selection mode SHALL change only the
selected view's two axes. Plane enlargement and one-index stepping SHALL
preserve the shared bounds and pointer mapping.

#### Scenario: Edit two axes in one view

- **WHEN** two opposite corners are selected within one view in either order
- **THEN** Axial updates X/Y, Coronal updates X/Z, or Sagittal updates Y/Z,
  preserves the third pair, and synchronizes all six fields and all views

#### Scenario: Numeric editing

- **WHEN** valid pixel/slice bounds are entered numerically
- **THEN** the shared box and all three overlays reflect those bounds

#### Scenario: Independent navigation

- **WHEN** viewing position, crosshairs, or contrast changes
- **THEN** clipping bounds remain unchanged and a plane outside the selected
  volume is identified as outside

#### Scenario: Human reviews an unwanted object

- **WHEN** the user inspects planes, enlarges one view, and manually adjusts
  bounds to place unwanted material outside the chosen box
- **THEN** the GUI shows retained and excluded source regions without claiming
  to classify the material or removing any voxel inside the box

#### Scenario: Outside click or interrupted pair

- **WHEN** a click is outside the image or the user changes views mid-pair
- **THEN** the GUI does not construct a crop from outside coordinates or points
  belonging to different planes

### Requirement: Bounded Read-Only Preview Loading

The GUI SHALL load preview pixels responsively within a documented memory
bound, validate decoded dimensions and supported representation, and apply
rescale/contrast for display only. It MUST discard stale load results after
case changes or dialog closure and MUST NOT install codecs or persist pixels
automatically. Unsupported preview MUST NOT disable the existing unpreviewed
full-volume workflow.

#### Scenario: Failed or oversize load

- **WHEN** decoding fails or the preview exceeds its memory bound
- **THEN** the GUI reports the condition without claiming a valid visual crop

#### Scenario: Single source slice

- **WHEN** adjacent Z spacing cannot be established for a single-slice source
- **THEN** Axial and numeric controls remain usable and Coronal/Sagittal are
  identified as unavailable without inventing physical thickness

### Requirement: Case-Bound Clipping Apply and Invalidation

The GUI SHALL distinguish draft and applied bounds, provide Apply, Cancel,
and Reset to full volume, and display applied bounds before conversion.
It SHALL show three numeric coarse-graining fields for X, Y, and Z with
defaults `8 8 2`, validate equal positive X/Y factors and Z from `1` through
`4`, and treat them as case-local settings rather than global preferences.
Apply MUST reject invalid or incomplete selection. Applied bounds SHALL use
the accepted shell-free CLI and frontend revalidation. They MUST NOT persist
as global preferences, carry silently into another series, or mutate an
active execution's request.

#### Scenario: Cancel or reset

- **WHEN** draft edits are canceled
- **THEN** prior applied bounds remain unchanged
- **AND WHEN** Reset to full volume is applied
- **THEN** all six bounds cover the original complete volume

#### Scenario: Changed source

- **WHEN** directory, selected series, or inspected source identity changes
- **THEN** stale bounds cannot authorize conversion and the current source
  must be revalidated before a new selection is applied

#### Scenario: Confirmed execution

- **WHEN** valid applied bounds and all existing plus clipping-specific gates pass
- **THEN** the GUI passes exactly those pixel/slice ranges to the existing
  frontend with the effective X/Y/Z coarse-graining factors, without
  duplicating tool invocation

#### Scenario: Numeric coarse-graining edit

- **WHEN** the user enters equal positive X/Y factors and a Z factor from
  `1` through `4`
- **THEN** the GUI passes those factors through the existing CLI path only
  when the supported-tool geometry contract permits conversion

#### Scenario: Clipped default coarse conversion with remainders

- **WHEN** a valid selected box under positive factors has incomplete high-end groups
- **THEN** the GUI shows the lost source counts and retained source bounds as a
  warning in a child window using the main GUI palette before starting the
  frontend; Continue proceeds with the requested box and Cancel leaves it idle

#### Scenario: Visible actions and consistent child windows

- **WHEN** the CT preview opens at its initial size or is resized within its minimum
- **THEN** Apply, Cancel, and Reset remain visible while the image row resizes
- **AND** application message and confirmation windows use the main GUI palette,
  with closure and Escape returning the negative confirmation result

### Requirement: Research Geometry Exception Presentation

The GUI SHALL enforce the research-exception presentation contract below when a fully revalidated receipt authorizes downstream work. It MUST retain failed PHITS status, show the accepted segment and research-only notice, and create receipts only through the explicit confirmed acceptance requirement.

#### Scenario: Complete research presentation is shown

- **WHEN** the GUI displays a selected synthetic workspace with a research receipt
- **THEN** the following complete contract SHALL hold:

When downstream authority comes from a fully revalidated research
geometry-recovery receipt, the GUI SHALL present the PHITS stage as failed
with an accepted research exception, never as success. It SHALL show the
accepted segment identity. It SHALL also show a persistent research-only notice
on the PHITS, Sumtally, and RTDOSE stages, stating that the result is not for
clinical use, commissioning, patient QA, or vendor certification. When the
receipt is absent or invalid, the GUI SHALL keep the existing failed
presentation and the existing disabled downstream actions.

The GUI MUST NOT create a receipt without the explicit confirmation and
full revalidation required by Confirmed GUI Research Geometry Acceptance.

#### Scenario: Valid receipt displayed

- **WHEN** a selected synthetic workspace has a fully revalidating receipt
- **THEN** the GUI shows the research-exception state and notice and enables
  only the downstream actions that the shared gate authorizes

#### Scenario: Invalid receipt displayed

- **WHEN** the receipt is missing, malformed, or stale
- **THEN** the GUI presents the ordinary failed state and keeps downstream
  actions disabled

### Requirement: Explicit Workspace Evidence Re-read

The GUI SHALL provide an explicit action that re-reads the selected workspace's
evidence and recomputes stage availability without running an external tool.
Users MUST NOT need to toggle an unrelated option to refresh stage state.

#### Scenario: Evidence changed outside the GUI

- **WHEN** a receipt is created through the CLI while the GUI is open and the
  user invokes the re-read action
- **THEN** the GUI recomputes stage availability from current evidence

### Requirement: Confirmed GUI Research Geometry Acceptance

The GUI SHALL offer explicit research acceptance through the same read-only
preview and digest-bound apply backend as the CLI. It SHALL show counts and
all region pairs, require a reason and affirmative confirmation, and preserve
failed PHITS status. Acceptance MUST NOT launch an external tool or recalculate
PHITS. It MAY unlock only separately invoked downstream actions authorized by
the shared gate. The GUI MUST remain responsive during validation.

#### Scenario: Operator reviews and confirms existing results

- **WHEN** one explicitly selected retained staging directory validates for
  the currently selected workspace under the research eligibility policy
- **THEN** the GUI shows the workspace and segment identity, all diagnostic
  totals, every region pair and count, final-batch completion evidence, and
  the persistent research-only notice
- **AND** it requests a non-empty reason and asks whether to continue for
  research use with affirmative and negative choices, stating that the saved
  calculation is not rerun
- **AND** only an affirmative answer supplies the explicit acknowledgement to
  apply with that exact preview digest and reason
- **AND** apply rechecks all evidence, publishes the validated existing tally
  set new-only with the receipt last, and preserves every original record
- **AND** no PHITS, Sumtally, or phits2dicom process starts during acceptance

#### Scenario: Operator declines or closes the confirmation

- **WHEN** the operator declines, closes or escapes the dialog, or omits the
  reason
- **THEN** no acknowledgement is supplied, no receipt or output is published,
  and no downstream action is unlocked by that interaction

#### Scenario: Evidence changes after the displayed preview

- **WHEN** the workspace selection, invocation binding, diagnostic counts,
  pair distribution, source digests, or destination state changes before apply
- **THEN** confirmation cannot authorize mutation using the old preview and
  the GUI requires a new validated preview

#### Scenario: Nonzero loss or incomplete calculation

- **WHEN** saved evidence reports lost or unrecovered particles, unfinished
  final batches, unsupported parsing, or another failure reason
- **THEN** the GUI explains the failed precondition and does not offer an
  affirmative continuation that bypasses it

#### Scenario: Historical evidence cannot prove the invocation

- **WHEN** the selected saved result lacks the required authoritative staging
  and invocation binding
- **THEN** the GUI explains why acceptance is unavailable and creates no
  receipt, without triggering PHITS recalculation or automatic retry

#### Scenario: Research acceptance completes

- **WHEN** GUI acceptance publishes and independently revalidates its receipt
- **THEN** the GUI retains failed PHITS status with the research-exception
  indication and refreshes the availability of Sumtally and RTDOSE actions
- **AND** those separately invoked actions each revalidate current receipt
  authority at their existing boundaries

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
