## ADDED Requirements

### Requirement: 40 cm-Capable Local VSM Accelerator Containment and Provenance

The 40 cm-capable local VSM rectangular geometry SHALL use an explicit geometry
contract identifier distinct from built-in `v5` so transport evidence cannot be
interchanged across contracts. Preparation SHALL verify before writing PHITS
inputs that all rendered MLC and Y-diaphragm shielding blocks for apertures up
to `40 x 40 cm2` remain strictly enclosed inside the accelerator container
surfaces (`13 cz 80.0`, `901 so 150.0`) and disjoint from the upstream VSM
emission plane.

#### Scenario: Full 40 x 40 cm2 aperture stays enclosed in accelerator container

- **WHEN** a `40 x 40 cm2` segment is rendered under the approved local VSM
  40 cm geometry contract
- **THEN** every MLC leaf block and Y-diaphragm surface remains strictly within
  the accelerator cylinder (`r < 80.0 cm`) and sphere (`r < 150.0 cm`) and
  strictly downstream of the VSM emission plane
