"""Exact-decimal aperture policies for built-in 20 x 20 cm2 and opt-in local VSM 40 x 40 cm2."""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable, Mapping

from dicomxphits.gantry_geometry import (
    CURRENT_GANTRY_GEOMETRY_CONTRACT,
    LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT,
)


PUBLIC_APERTURE_DECISION_FIELD = "public_effective_aperture_decision"
PUBLIC_APERTURE_LIMIT_MM = Decimal("100.000")
PUBLIC_APERTURE_MAX_WIDTH_MM = Decimal("200.000")
LOCAL_VSM_40CM_LIMIT_MM = Decimal("200.000")
LOCAL_VSM_40CM_MAX_WIDTH_MM = Decimal("400.000")


@dataclass(frozen=True)
class AperturePolicy:
    """Immutable exact-decimal effective-aperture policy resolved in code."""

    policy_id: str
    half_limit_mm: Decimal
    max_width_mm: Decimal
    source_model_class: str
    geometry_contract: str

    def support_box_mm(self) -> dict[str, str]:
        limit_str = format(self.half_limit_mm, "f")
        neg_limit_str = format(-self.half_limit_mm, "f")
        return {
            "x_min": neg_limit_str,
            "x_max": limit_str,
            "y_min": neg_limit_str,
            "y_max": limit_str,
        }

    def as_metadata(self, *, unverified_boundaries: Iterable[str] = ()) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "policy_id": self.policy_id,
            "source_model_class": self.source_model_class,
            "geometry_contract": self.geometry_contract,
            "support_box_mm": self.support_box_mm(),
            "max_axis_width_mm": format(self.max_width_mm, "f"),
        }
        items = [str(item) for item in unverified_boundaries if str(item)]
        if items:
            payload["unverified_boundaries"] = items
        return payload


BUILT_IN_PUBLIC_20CM = AperturePolicy(
    policy_id="built_in_public_20cm",
    half_limit_mm=PUBLIC_APERTURE_LIMIT_MM,
    max_width_mm=PUBLIC_APERTURE_MAX_WIDTH_MM,
    source_model_class="built_in_public_6mv",
    geometry_contract=CURRENT_GANTRY_GEOMETRY_CONTRACT,
)
LOCAL_VSM_40CM = AperturePolicy(
    policy_id="local_vsm_40cm",
    half_limit_mm=LOCAL_VSM_40CM_LIMIT_MM,
    max_width_mm=LOCAL_VSM_40CM_MAX_WIDTH_MM,
    source_model_class="local_vsm_6mv_ff",
    geometry_contract=LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT,
)


def resolve_effective_aperture_policy(
    *,
    geometry_mode: str = "rectangular_3dcrt",
    vsm_handoff: Any = None,
    machine_config: Mapping[str, Any] | None = None,
) -> AperturePolicy:
    """Resolve the authoritative aperture policy without honoring self-claims."""
    if vsm_handoff is None:
        return BUILT_IN_PUBLIC_20CM

    from dicomxphits.local_vsm_source import ValidatedLocalVsmHandoff

    if not isinstance(vsm_handoff, ValidatedLocalVsmHandoff):
        raise ValueError(
            "vsm_handoff must be a code-validated ValidatedLocalVsmHandoff instance"
        )
    if geometry_mode != "rectangular_3dcrt":
        return BUILT_IN_PUBLIC_20CM
    if machine_config is not None:
        sad_mm = machine_config.get("sad_mm")
        coord = machine_config.get("coordinate_system")
        if (
            isinstance(sad_mm, bool)
            or not isinstance(sad_mm, (int, float))
            or not math.isclose(float(sad_mm), 1000.0, rel_tol=0.0, abs_tol=1.0e-6)
            or not isinstance(coord, Mapping)
            or coord.get("origin") != "isocenter"
            or coord.get("z_axis") != "beam"
            or coord.get("z_positive") != "downstream"
        ):
            return BUILT_IN_PUBLIC_20CM
    if vsm_handoff.supports_40cm_aperture:
        return LOCAL_VSM_40CM
    return BUILT_IN_PUBLIC_20CM


def validate_effective_aperture_bounds(
    bounds: tuple[Decimal, Decimal, Decimal, Decimal],
    *,
    policy: AperturePolicy = BUILT_IN_PUBLIC_20CM,
    axis_labels: tuple[str, str] = ("X", "Y"),
    error_prefix: str = "",
    error_type: type[Exception] = ValueError,
) -> None:
    """Enforce exact-decimal effective aperture bounds without tolerance or clipping."""
    neg_limit_str = format(-policy.half_limit_mm, "f")
    pos_limit_str = format(policy.half_limit_mm, "f")
    max_width_str = format(policy.max_width_mm, "f")
    pairs = (
        (axis_labels[0], bounds[0], bounds[1]),
        (axis_labels[1], bounds[2], bounds[3]),
    )
    for axis, low, high in pairs:
        if low < -policy.half_limit_mm:
            raise error_type(
                f"{error_prefix}{axis} minimum {low} mm is below {neg_limit_str} mm"
            )
        if high > policy.half_limit_mm:
            raise error_type(
                f"{error_prefix}{axis} maximum {high} mm exceeds +{pos_limit_str} mm"
            )
        width = high - low
        if width > policy.max_width_mm:
            raise error_type(
                f"{error_prefix}{axis} width {width} mm exceeds {max_width_str} mm"
            )


def _decimal(value: Any, *, label: str) -> Decimal:
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} is missing or is not an exact decimal value")
    if isinstance(value, float):
        raise ValueError(f"{label} was already converted through binary floating point")
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label} is not a valid decimal value") from exc
    if not number.is_finite():
        raise ValueError(f"{label} must be finite")
    return number


def _decimal_pair(values: Any, *, label: str) -> tuple[Decimal, Decimal]:
    if not isinstance(values, (list, tuple)) or len(values) != 2:
        raise ValueError(f"{label} requires exactly two positions")
    low = _decimal(values[0], label=f"{label}[0]")
    high = _decimal(values[1], label=f"{label}[1]")
    if low >= high:
        raise ValueError(f"{label} positions must be strictly ordered")
    return low, high


def _decimal_list(values: Any, *, label: str) -> list[Decimal]:
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{label} is missing")
    return [_decimal(value, label=f"{label}[{index}]") for index, value in enumerate(values)]


def _only_axis_jaw(
    positions: dict[str, Any],
    definition_counts: dict[str, Any],
    device_types: tuple[str, ...],
    *,
    axis: str,
) -> tuple[str, tuple[Decimal, Decimal]]:
    declared = [dtype for dtype in device_types if definition_counts.get(dtype)]
    if len(declared) != 1:
        raise ValueError(f"{axis} jaw state is missing or ambiguous")
    dtype = declared[0]
    if definition_counts.get(dtype) != 1 or dtype not in positions:
        raise ValueError(f"{axis} jaw state is missing or ambiguous")
    return dtype, _decimal_pair(positions[dtype], label=f"{dtype} jaw")


def _optional_axis_jaw(
    positions: dict[str, Any],
    definition_counts: dict[str, Any],
    device_types: tuple[str, ...],
    *,
    axis: str,
) -> tuple[str | None, tuple[Decimal, Decimal] | None]:
    declared = [dtype for dtype in device_types if definition_counts.get(dtype)]
    positioned = [dtype for dtype in device_types if dtype in positions]
    if not declared and not positioned:
        return None, None
    if len(declared) != 1:
        raise ValueError(f"{axis} jaw state is missing or ambiguous")
    dtype = declared[0]
    if definition_counts.get(dtype) != 1 or positioned != [dtype]:
        raise ValueError(f"{axis} jaw state is missing or ambiguous")
    return dtype, _decimal_pair(positions[dtype], label=f"{dtype} jaw")


def _effective_bounds(state: dict[str, Any]) -> dict[str, Decimal]:
    issues = state.get("public_aperture_resolution_issues")
    if not isinstance(issues, list):
        raise ValueError("public aperture resolution evidence is missing")
    if issues:
        raise ValueError("; ".join(str(issue) for issue in issues))
    definition_counts = state.get("beam_device_definition_counts")
    jaw_positions = state.get("jaw_positions_decimal_mm")
    if not isinstance(definition_counts, dict) or not isinstance(jaw_positions, dict):
        raise ValueError("exact-decimal jaw evidence is missing")
    _x_type, x_jaw = _optional_axis_jaw(
        jaw_positions, definition_counts, ("ASYMX", "X"), axis="X"
    )
    _y_type, (jaw_y_min, jaw_y_max) = _only_axis_jaw(
        jaw_positions, definition_counts, ("ASYMY", "Y"), axis="Y"
    )

    mlc_positions = state.get("mlc_positions_decimal_mm")
    if not isinstance(mlc_positions, dict):
        raise ValueError("exact-decimal MLC state is missing")
    declared_mlc = sorted(
        dtype for dtype, count in definition_counts.items()
        if str(dtype).startswith("MLC") and count
    )
    if not declared_mlc:
        if x_jaw is None:
            raise ValueError("X jaw state is missing or ambiguous")
        jaw_x_min, jaw_x_max = x_jaw
        return {
            "x_min": jaw_x_min,
            "x_max": jaw_x_max,
            "y_min": jaw_y_min,
            "y_max": jaw_y_max,
        }
    if declared_mlc != ["MLCX"] or definition_counts.get("MLCX") != 1:
        raise ValueError("MLC device definition must contain exactly one MLCX device")
    banks = mlc_positions.get("MLCX")
    if not isinstance(banks, dict):
        raise ValueError("MLCX position state is missing after Control Point inheritance")
    bank_1 = _decimal_list(banks.get("bank_1"), label="MLCX bank_1")
    bank_2 = _decimal_list(banks.get("bank_2"), label="MLCX bank_2")
    pair_count = state.get("mlc_pair_counts", {}).get("MLCX")
    if isinstance(pair_count, bool) or not isinstance(pair_count, int) or pair_count <= 0:
        raise ValueError("MLCX leaf-pair count is missing or invalid")
    if len(bank_1) != pair_count or len(bank_2) != pair_count:
        raise ValueError("MLCX bank lengths do not match the declared leaf-pair count")
    boundaries = _decimal_list(
        state.get("mlc_leaf_boundaries_decimal_mm", {}).get("MLCX"),
        label="MLCX leaf boundaries",
    )
    if len(boundaries) != pair_count + 1:
        raise ValueError("MLCX leaf boundaries do not match the declared leaf-pair count")
    if any(left >= right for left, right in zip(boundaries, boundaries[1:])):
        raise ValueError("MLCX leaf boundaries must be strictly ordered")

    rectangles: list[tuple[Decimal, Decimal, Decimal, Decimal]] = []
    for index, (leaf_left, leaf_right) in enumerate(zip(bank_1, bank_2)):
        if leaf_left > leaf_right:
            raise ValueError(f"MLCX leaf pair {index} positions are unordered")
        x_min = leaf_left if x_jaw is None else max(x_jaw[0], leaf_left)
        x_max = leaf_right if x_jaw is None else min(x_jaw[1], leaf_right)
        y_min = max(jaw_y_min, boundaries[index])
        y_max = min(jaw_y_max, boundaries[index + 1])
        if x_min < x_max and y_min < y_max:
            rectangles.append((x_min, x_max, y_min, y_max))
    if not rectangles:
        raise ValueError("resolved jaw-MLC common aperture is empty")
    return {
        "x_min": min(row[0] for row in rectangles),
        "x_max": max(row[1] for row in rectangles),
        "y_min": min(row[2] for row in rectangles),
        "y_max": max(row[3] for row in rectangles),
    }


def require_v1_effective_apertures(
    beam_states: Iterable[tuple[int | None, list[dict[str, Any]]]],
    *,
    policy: AperturePolicy = BUILT_IN_PUBLIC_20CM,
    unverified_boundaries: Iterable[str] | None = None,
) -> dict[str, Any]:
    control_points: list[dict[str, Any]] = []
    for beam_number, states in beam_states:
        if not states:
            raise ValueError(f"beam={beam_number} has no resolved Control Points")
        for ordinal, state in enumerate(states):
            cp_index = state.get("control_point_index")
            cp_label = cp_index if isinstance(cp_index, int) and not isinstance(cp_index, bool) else ordinal
            try:
                bounds = _effective_bounds(state)
            except ValueError as exc:
                raise ValueError(f"beam={beam_number} control_point={cp_label}: {exc}") from exc
            validate_effective_aperture_bounds(
                (bounds["x_min"], bounds["x_max"], bounds["y_min"], bounds["y_max"]),
                policy=policy,
                error_prefix=f"beam={beam_number} control_point={cp_label}: ",
                error_type=ValueError,
            )
            control_points.append(
                {
                    "beam_number": beam_number,
                    "control_point_index": cp_label,
                    "x_min_mm": format(bounds["x_min"], "f"),
                    "x_max_mm": format(bounds["x_max"], "f"),
                    "y_min_mm": format(bounds["y_min"], "f"),
                    "y_max_mm": format(bounds["y_max"], "f"),
                }
            )
    if not control_points:
        raise ValueError("public effective-aperture evaluation requires at least one Control Point")
    decision: dict[str, Any] = {
        "status": "accepted",
        "policy_id": policy.policy_id,
        "geometry_contract": policy.geometry_contract,
        "comparison_semantics": "exact-decimal-no-tolerance-no-rounding",
        "support_box_mm": policy.support_box_mm(),
        "max_axis_width_mm": format(policy.max_width_mm, "f"),
        "control_points": control_points,
    }
    if unverified_boundaries is not None:
        decision["unverified_boundaries"] = [str(item) for item in unverified_boundaries if str(item)]
    return decision
