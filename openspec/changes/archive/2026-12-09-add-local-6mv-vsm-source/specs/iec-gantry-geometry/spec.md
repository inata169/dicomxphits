## ADDED Requirements

### Requirement: Single-Owner Target-Origin VSM Source Transform

For a `vsm_source_handoff_v1` source (`pre_rotated = false`,
`gantry_angle_deg = 0.0`, `sad_cm = 100.0`), `dicomxphits` SHALL apply IEC
gantry rotation exclusively via one source transform sharing the exact `tr3`
rotation matrix from `gantry_geometry.py`, mapping `(r_target, u_target)` to
`((-S sin g, 0, -S cos g) + R_g r_target, R_g u_target)` while keeping `tr2`
restricted to the accelerator universe.

#### Scenario: Cardinal and oblique gantry angles with local VSM source

- **WHEN** a local VSM segment is rendered at gantry 0, 45, 90, 180, 270, and
  315 degrees with couch 0 degrees
- **THEN** the source transform maps the target-origin emission-plane center
  `(0, 0, emission_plane_z_cm)` and `+Z` axis onto the same central axis as
  accelerator `tr3`, without double rotation or collimator-transform coupling

### Requirement: VSM Source Upstream Clearance and Geometry Provenance

Preparation SHALL verify that the unrotated emission plane
`z_iso = emission_plane_z_cm - sad_cm` lies strictly upstream of the
accelerator upstream boundary, SHALL reject nonzero couch angles and
pre-rotated or nonzero-gantry VSM dumps, and SHALL bind local VSM workspaces
with a transport-geometry contract identifier distinct from built-in `v5`.

#### Scenario: Pre-rotated VSM dump or overlapping emission plane

- **WHEN** a VSM manifest declares `pre_rotated = true`,
  `gantry_angle_deg != 0.0`, nonzero couch angle, or an `emission_plane_z_cm`
  that places the source plane inside or downstream of the accelerator region
- **THEN** workspace preparation fails closed before writing PHITS inputs
