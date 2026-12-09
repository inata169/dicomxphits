## ADDED Requirements

### Requirement: Relocated Local VSM External Source Boundary

After bounded workspace relocation, inspection and recovery MUST NOT search for
or automatically rebind a recorded external VSM `.dmp` or manifest path by
basename. Previously completed, digest-verified, geometry-clean local VSM PHITS
segment outputs MAY proceed to Sumtally recovery without re-reading the
external `.dmp` because Sumtally wrappers use a dummy `s-type = 1` source,
while preserving uncalibrated dose-semantics gates.

#### Scenario: Relocated completed local VSM workspace recovers Sumtally

- **WHEN** a completed local VSM workspace is moved to another directory where
  the former external `.dmp` path does not exist, while all in-workspace
  segment outputs and digests validate
- **THEN** recovery does not search for `.dmp` and may regenerate and run
  Sumtally using the dummy `s-type = 1` wrapper while keeping `GY` RTDOSE
  blocked
