## ADDED Requirements

### Requirement: Fail-Closed Calibration Gate for Absolute-Dose RTDOSE

Sumtally generation and RTDOSE preparation SHALL verify the workspace's
absolute-dose calibration provenance before emitting or accepting `GY`
conversion semantics. When a workspace records `absolute_dose_calibrated = false`
(including any uncalibrated local VSM workspace), Sumtally Generate MUST NOT
record `input_dose_unit = "GY"`, and RTDOSE Prepare MUST fail closed before
launching `phits2dicom` if absolute-dose (`GY`) conversion is requested.

#### Scenario: Uncalibrated local VSM workspace attempts absolute RTDOSE Prepare

- **WHEN** Sumtally outputs exist for an uncalibrated local VSM workspace and
  RTDOSE Prepare is invoked with `GY` input or output units
- **THEN** RTDOSE Prepare fails closed without invoking `phits2dicom` or
  labeling any DICOM output as `DoseUnits = GY`
