from __future__ import annotations

import math
from typing import Any, Mapping, Sequence


GANTRY_GEOMETRY_CONTRACT_FIELD = "gantry_geometry_contract"
PREVIOUS_GANTRY_GEOMETRY_CONTRACT = (
    "dicomxphits_iec_gantry_mlcx_collimator_geometry_v4"
)
CURRENT_GANTRY_GEOMETRY_CONTRACT = (
    "dicomxphits_iec_gantry_mlcx_collimator_ct_accelerator_geometry_v5"
)
LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT = (
    "dicomxphits_local_vsm_iec_gantry_mlcx_collimator_ct_accelerator_geometry_v1"
)
LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT = (
    "dicomxphits_local_vsm_40cm_iec_gantry_mlcx_collimator_ct_accelerator_geometry_v1"
)
LOCAL_VSM_GANTRY_GEOMETRY_CONTRACTS = frozenset(
    {
        LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT,
        LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT,
    }
)
REUSABLE_GANTRY_GEOMETRY_CONTRACTS = frozenset(
    {
        CURRENT_GANTRY_GEOMETRY_CONTRACT,
        LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT,
        LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT,
    }
)


class GantryGeometryContractError(ValueError):
    """Raised when PHITS transport geometry cannot be tied to the IEC contract."""


def bind_current_gantry_geometry_contract(manifest: dict[str, Any]) -> None:
    existing = manifest.get(GANTRY_GEOMETRY_CONTRACT_FIELD)
    if existing not in {None, CURRENT_GANTRY_GEOMETRY_CONTRACT}:
        raise GantryGeometryContractError(
            "segment manifest has an unsupported gantry geometry contract; "
            "prepare a new workspace"
        )
    manifest[GANTRY_GEOMETRY_CONTRACT_FIELD] = CURRENT_GANTRY_GEOMETRY_CONTRACT


def bind_local_vsm_gantry_geometry_contract(
    manifest: dict[str, Any],
    *,
    contract: str = LOCAL_VSM_GANTRY_GEOMETRY_CONTRACT,
) -> None:
    if contract not in LOCAL_VSM_GANTRY_GEOMETRY_CONTRACTS:
        raise GantryGeometryContractError(
            f"unsupported local VSM gantry geometry contract: {contract!r}"
        )
    existing = manifest.get(GANTRY_GEOMETRY_CONTRACT_FIELD)
    if existing not in {None, contract}:
        raise GantryGeometryContractError(
            "segment manifest has an unsupported gantry geometry contract; "
            "prepare a new workspace"
        )
    manifest[GANTRY_GEOMETRY_CONTRACT_FIELD] = contract


def bind_local_vsm_40cm_gantry_geometry_contract(manifest: dict[str, Any]) -> None:
    bind_local_vsm_gantry_geometry_contract(
        manifest, contract=LOCAL_VSM_40CM_GANTRY_GEOMETRY_CONTRACT
    )


def require_reusable_gantry_geometry_contract(
    manifest: Mapping[str, Any],
) -> str:
    contract = manifest.get(GANTRY_GEOMETRY_CONTRACT_FIELD)
    if contract in REUSABLE_GANTRY_GEOMETRY_CONTRACTS:
        return str(contract)
    raise GantryGeometryContractError(
        "PHITS results do not identify the current v5 collimator and "
        "CT-accelerator topology contract; prepare a new workspace and rerun "
        "PHITS before Sumtally or RTDOSE"
    )


def _snap_zero(value: float) -> float:
    return 0.0 if abs(value) < 1.0e-12 else value


def _fmt_tr(value: float) -> str:
    return f"{_snap_zero(value):.12g}"


def gantry_rotation_tr_rows(
    gantry_deg: float,
) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    """Return the PHITS ``m = 1`` 3x3 matrix rows matching ``tr3`` for IEC gantry."""
    g_rad = math.radians(float(gantry_deg))
    cos_g = _snap_zero(math.cos(g_rad))
    sin_g = _snap_zero(math.sin(g_rad))
    return (
        (cos_g, 0.0, _snap_zero(-sin_g)),
        (0.0, 1.0, 0.0),
        (sin_g, 0.0, cos_g),
    )


def apply_iec_gantry_target_origin_transform(
    point_target_cm: Sequence[float],
    direction_target: Sequence[float],
    *,
    gantry_deg: float,
    sad_cm: float = 100.0,
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Map target-origin ``(r_target, u_target)`` via ``o + R_g r_target`` and ``R_g u_target``."""
    b_rows = gantry_rotation_tr_rows(gantry_deg)
    g_rad = math.radians(float(gantry_deg))
    sin_g = _snap_zero(math.sin(g_rad))
    cos_g = _snap_zero(math.cos(g_rad))
    o_vec = (
        _snap_zero(-float(sad_cm) * sin_g),
        0.0,
        _snap_zero(-float(sad_cm) * cos_g),
    )
    # PHITS m = 1 applies r' = o + B^T r (verified via PHITS 3.37 s-type=17 x trcl=4 smoke).
    r_mat = (
        (b_rows[0][0], b_rows[1][0], b_rows[2][0]),
        (b_rows[0][1], b_rows[1][1], b_rows[2][1]),
        (b_rows[0][2], b_rows[1][2], b_rows[2][2]),
    )
    x_t, y_t, z_t = (float(point_target_cm[0]), float(point_target_cm[1]), float(point_target_cm[2]))
    u_t, v_t, w_t = (float(direction_target[0]), float(direction_target[1]), float(direction_target[2]))
    point_global = tuple(
        _snap_zero(o_vec[i] + r_mat[i][0] * x_t + r_mat[i][1] * y_t + r_mat[i][2] * z_t)
        for i in range(3)
    )
    dir_global = tuple(
        _snap_zero(r_mat[i][0] * u_t + r_mat[i][1] * v_t + r_mat[i][2] * w_t)
        for i in range(3)
    )
    return (point_global[0], point_global[1], point_global[2]), (
        dir_global[0],
        dir_global[1],
        dir_global[2],
    )


def transform_collimator_aperture_to_tally_bounds_mm(
    x_min_mm: float,
    x_max_mm: float,
    y_min_mm: float,
    y_max_mm: float,
    *,
    gantry_deg: float,
    collimator_deg: float,
    couch_deg: float = 0.0,
) -> dict[str, float]:
    """Map collimator-local DICOM aperture corners into the unrotated PHITS 3D tally frame."""
    if not math.isclose(float(couch_deg), 0.0, abs_tol=1.0e-9):
        raise GantryGeometryContractError(
            "tally coverage transform supports couch angle 0 degrees only"
        )
    c_rad = math.radians(float(collimator_deg))
    cos_c = _snap_zero(math.cos(c_rad))
    sin_c = _snap_zero(math.sin(c_rad))
    # Gantry transform B_tr3^T using identical rows as _runtime_accelerator_transforms / tr3.
    b_rows = gantry_rotation_tr_rows(gantry_deg)
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    for xc in (float(x_min_mm), float(x_max_mm)):
        for yc in (float(y_min_mm), float(y_max_mm)):
            # Step 1: DICOM collimator +X maps to PHITS local -X before tr2.
            x1 = -xc
            y1 = yc
            # Step 2: PHITS m=1 tr2 applies B_tr2^T (c21 = 0, c31 = 0).
            x2 = cos_c * x1 + sin_c * y1
            y2 = -sin_c * x1 + cos_c * y1
            # z2 = 0.0
            # Step 3: PHITS m=1 tr3 applies B_tr3^T to map into patient/tally coordinates.
            xs.append(_snap_zero(b_rows[0][0] * x2 + b_rows[1][0] * y2))
            ys.append(_snap_zero(b_rows[0][1] * x2 + b_rows[1][1] * y2))
            zs.append(_snap_zero(b_rows[0][2] * x2 + b_rows[1][2] * y2))
    return {
        "x_min_mm": min(xs),
        "x_max_mm": max(xs),
        "y_min_mm": min(ys),
        "y_max_mm": max(ys),
        "z_min_mm": min(zs),
        "z_max_mm": max(zs),
    }


def render_vsm_source_transform_tr4(
    *,
    gantry_deg: float,
    couch_deg: float,
    sad_cm: float = 100.0,
) -> list[str]:
    """Render dedicated ``tr4`` mapping target-origin VSM dumps into isocenter-origin PHITS."""
    if not math.isclose(float(couch_deg), 0.0, abs_tol=1.0e-9):
        raise GantryGeometryContractError(
            "local VSM v1 runtime supports couch angle 0 degrees only"
        )
    g_rad = math.radians(float(gantry_deg))
    ox = _snap_zero(-float(sad_cm) * math.sin(g_rad))
    oy = 0.0
    oz = _snap_zero(-float(sad_cm) * math.cos(g_rad))
    rows = gantry_rotation_tr_rows(gantry_deg)
    return [
        f"tr4   {_fmt_tr(ox)} {_fmt_tr(oy)} {_fmt_tr(oz)}",
        f"      {_fmt_tr(rows[0][0])} {_fmt_tr(rows[0][1])} {_fmt_tr(rows[0][2])}",
        f"      {_fmt_tr(rows[1][0])} {_fmt_tr(rows[1][1])} {_fmt_tr(rows[1][2])}",
        f"      {_fmt_tr(rows[2][0])} {_fmt_tr(rows[2][1])} {_fmt_tr(rows[2][2])}",
        "      1",
    ]
