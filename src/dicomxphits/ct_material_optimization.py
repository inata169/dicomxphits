"""Opt-in pruning and Sternheimer density-band material merging for CT2PHITS assets."""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any, Sequence


CT_MATERIAL_OPTIMIZATION_NONE = "none"
CT_MATERIAL_OPTIMIZATION_PRUNE_ONLY = "prune_only"
CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE = "prune_and_merge"
CT_MATERIAL_OPTIMIZATION_MODES = (
    CT_MATERIAL_OPTIMIZATION_NONE,
    CT_MATERIAL_OPTIMIZATION_PRUNE_ONLY,
    CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE,
)

MAX_PREPARED_CT_MATERIALS = 64
GAS_DENSITY_THRESHOLD_G_CM3 = 0.05
MAX_STERNHEIMER_DENSITY_RATIO = 1.50
MAX_STERNHEIMER_DENSITY_SPAN_G_CM3 = 0.20

_MAT_HEADER_PATTERN = re.compile(r"^\s*MAT\[\s*(\d+)\s*\]", re.IGNORECASE)
_UNIVERSE_LINE_PATTERN = re.compile(
    r"^(?P<prefix>\s*(?P<cell_id>\d+)\s+)"
    r"(?P<mat_id>\d+)"
    r"(?P<rest>\s+-(?P<density>[0-9]+(?:\.[0-9]+)?(?:[EeDd][+-]?[0-9]+)?)\s+.*?\bu\s*=\s*(?P<uid>\d+)(?:\b.*|\s*))$",
    re.IGNORECASE,
)
_REPEAT_R_PATTERN = re.compile(r"^([0-9]+)[Rr]$")


class CtMaterialOptimizationError(ValueError):
    """Raised when CT material assets cannot be validated or optimized safely."""


@dataclass(frozen=True)
class CtUniverseEntry:
    cell_id: int
    mat_id: int
    density_g_cm3: float
    universe_id: int
    prefix: str
    rest: str
    raw_line: str


@dataclass(frozen=True)
class CtMaterialBlock:
    mat_id: int
    raw_text: str
    composition_key: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class CtMaterialOptimizationResult:
    mode: str
    material_text: str | None
    universe_text: str | None
    report: dict[str, Any]


def validate_ct_material_optimization_mode(value: str | None) -> str:
    if value is None:
        return CT_MATERIAL_OPTIMIZATION_NONE
    if not isinstance(value, str):
        raise CtMaterialOptimizationError(
            "ct_material_optimization must be one of: none, prune_only, prune_and_merge"
        )
    normalized = value.strip()
    if normalized not in CT_MATERIAL_OPTIMIZATION_MODES:
        raise CtMaterialOptimizationError(
            f"unsupported ct_material_optimization mode {value!r}; "
            f"expected one of {', '.join(CT_MATERIAL_OPTIMIZATION_MODES)}"
        )
    return normalized


def _parse_fortran_float(token: str, *, label: str) -> float:
    try:
        value = float(token.replace("D", "E").replace("d", "e"))
    except ValueError as exc:
        raise CtMaterialOptimizationError(f"invalid numeric {label}: {token!r}") from exc
    if not math.isfinite(value):
        raise CtMaterialOptimizationError(f"non-finite {label}: {token!r}")
    return value


def _is_comment_or_blank(line: str) -> bool:
    stripped = line.lstrip()
    if not stripped:
        return True
    if stripped.startswith("$"):
        return True
    return len(stripped) >= 2 and stripped[0].lower() == "c" and stripped[1].isspace()


def count_ct_material_blocks(text: str) -> int:
    seen: set[int] = set()
    for line in text.splitlines():
        match = _MAT_HEADER_PATTERN.match(line)
        if match is None:
            continue
        mat_id = int(match.group(1))
        if mat_id in seen:
            raise CtMaterialOptimizationError(f"duplicate CT material block MAT[{mat_id}]")
        seen.add(mat_id)
    return len(seen)


def parse_active_voxel_universes(voxel_text: str) -> tuple[int, ...]:
    active: set[int] = set()
    previous: int | None = None
    for line in voxel_text.splitlines():
        body = line.split("$", 1)[0].strip()
        if not body:
            continue
        if len(body) >= 2 and body[0].lower() == "c" and body[1].isspace():
            continue
        for token in body.split():
            repeat_match = _REPEAT_R_PATTERN.fullmatch(token)
            if repeat_match is not None:
                repeat_count = int(repeat_match.group(1))
                if repeat_count <= 0 or previous is None:
                    raise CtMaterialOptimizationError(
                        f"invalid repeat token in CTvoxel lattice: {token!r}"
                    )
                if previous > 0:
                    active.add(previous)
                continue
            if re.fullmatch(r"[+-]?[0-9]+", token) is None:
                raise CtMaterialOptimizationError(
                    f"invalid non-integer token in CTvoxel lattice: {token!r}"
                )
            value = int(token)
            if value > 0:
                previous = value
                active.add(value)
            elif value == 0:
                previous = 0
            else:
                if previous is None:
                    raise CtMaterialOptimizationError(
                        f"negative repeat token has no preceding universe ID: {token!r}"
                    )
                if previous > 0:
                    active.add(previous)
    if not active:
        raise CtMaterialOptimizationError("CTvoxel lattice contains no active universe IDs")
    return tuple(sorted(active))


def parse_ct_universe_entries(universe_text: str) -> dict[int, CtUniverseEntry]:
    entries: dict[int, CtUniverseEntry] = {}
    for line in universe_text.splitlines():
        if _is_comment_or_blank(line):
            continue
        match = _UNIVERSE_LINE_PATTERN.match(line)
        if match is None:
            raise CtMaterialOptimizationError(
                f"unparseable CTuniverse entry: {line.strip()!r}"
            )
        cell_id = int(match.group("cell_id"))
        mat_id = int(match.group("mat_id"))
        density = _parse_fortran_float(match.group("density"), label="CT cell density")
        if density <= 0.0:
            raise CtMaterialOptimizationError(
                f"CT universe {match.group('uid')} density must be positive"
            )
        universe_id = int(match.group("uid"))
        if universe_id in entries:
            raise CtMaterialOptimizationError(
                f"duplicate CTuniverse definition for u={universe_id}"
            )
        entries[universe_id] = CtUniverseEntry(
            cell_id=cell_id,
            mat_id=mat_id,
            density_g_cm3=density,
            universe_id=universe_id,
            prefix=match.group("prefix"),
            rest=match.group("rest"),
            raw_line=line.rstrip("\r\n"),
        )
    if not entries:
        raise CtMaterialOptimizationError("CTuniverse input defines no universe cells")
    return entries


def _canonical_composition_key(body_lines: Sequence[str], *, mat_id: int) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = []
    for line in body_lines:
        if _is_comment_or_blank(line):
            continue
        code = line.split("$", 1)[0].strip()
        if not code:
            continue
        tokens = code.split()
        if len(tokens) % 2 != 0:
            raise CtMaterialOptimizationError(
                f"MAT[{mat_id}] composition line must contain nuclide/fraction pairs: {code!r}"
            )
        for index in range(0, len(tokens), 2):
            nuclide = tokens[index].upper()
            fraction = _parse_fortran_float(tokens[index + 1], label=f"MAT[{mat_id}] fraction")
            pairs.append((nuclide, f"{fraction:.10g}"))
    if not pairs:
        raise CtMaterialOptimizationError(f"MAT[{mat_id}] contains no elemental composition entries")
    return tuple(sorted(pairs))


def parse_ct_material_blocks(material_text: str) -> dict[int, CtMaterialBlock]:
    blocks: dict[int, CtMaterialBlock] = {}
    current_id: int | None = None
    current_lines: list[str] = []

    def flush() -> None:
        if current_id is None:
            return
        if current_id in blocks:
            raise CtMaterialOptimizationError(f"duplicate CT material block MAT[{current_id}]")
        blocks[current_id] = CtMaterialBlock(
            mat_id=current_id,
            raw_text="\n".join(current_lines).rstrip() + "\n",
            composition_key=_canonical_composition_key(current_lines[1:], mat_id=current_id),
        )

    for line in material_text.splitlines():
        match = _MAT_HEADER_PATTERN.match(line)
        if match is not None:
            flush()
            current_id = int(match.group(1))
            current_lines = [line.rstrip("\r\n")]
            continue
        if current_id is not None:
            current_lines.append(line.rstrip("\r\n"))
            continue
        if not _is_comment_or_blank(line):
            raise CtMaterialOptimizationError(
                f"unexpected content before first MAT[...] header: {line.strip()!r}"
            )
    flush()
    if not blocks:
        raise CtMaterialOptimizationError("CTmaterial input defines no MAT[...] blocks")
    return blocks


def _partition_density_bands(entries: Sequence[CtUniverseEntry]) -> list[list[CtUniverseEntry]]:
    ordered = sorted(entries, key=lambda item: (item.density_g_cm3, item.universe_id))
    gas = [item for item in ordered if item.density_g_cm3 < GAS_DENSITY_THRESHOLD_G_CM3]
    condensed = [item for item in ordered if item.density_g_cm3 >= GAS_DENSITY_THRESHOLD_G_CM3]

    bands: list[list[CtUniverseEntry]] = []
    if gas:
        bands.append(gas)
    if condensed:
        current: list[CtUniverseEntry] = [condensed[0]]
        band_min = condensed[0].density_g_cm3
        for item in condensed[1:]:
            if (
                item.density_g_cm3 / band_min > MAX_STERNHEIMER_DENSITY_RATIO
                or item.density_g_cm3 - band_min > MAX_STERNHEIMER_DENSITY_SPAN_G_CM3
            ):
                bands.append(current)
                current = [item]
                band_min = item.density_g_cm3
            else:
                current.append(item)
        bands.append(current)
    return bands


def _choose_band_representative(band: Sequence[CtUniverseEntry]) -> CtUniverseEntry:
    median_density = statistics.median(item.density_g_cm3 for item in band)
    return min(
        band,
        key=lambda item: (
            abs(item.density_g_cm3 - median_density),
            item.mat_id,
            item.universe_id,
        ),
    )


def _check_material_limit(*, count: int, limit: int, mode: str) -> None:
    if count <= limit:
        return
    hint = (
        ""
        if mode == CT_MATERIAL_OPTIMIZATION_PRUNE_AND_MERGE
        else " Re-run with --ct-material-optimization prune_and_merge to prune unused universes and merge density bands."
    )
    raise CtMaterialOptimizationError(
        f"prepared CTmaterial.dat contains {count} distinct MAT[...] blocks, "
        f"exceeding the PEGS5 safety limit of {limit}.{hint}"
    )


def _best_effort_universe_count(universe_text: str) -> int:
    return sum(1 for line in universe_text.splitlines() if not _is_comment_or_blank(line))


def optimize_ct_materials(
    *,
    material_text: str,
    universe_text: str,
    voxel_text: str,
    mode: str = CT_MATERIAL_OPTIMIZATION_NONE,
    max_materials: int = MAX_PREPARED_CT_MATERIALS,
) -> CtMaterialOptimizationResult:
    normalized_mode = validate_ct_material_optimization_mode(mode)
    if max_materials <= 0:
        raise CtMaterialOptimizationError("max_materials must be a positive integer")

    if normalized_mode == CT_MATERIAL_OPTIMIZATION_NONE:
        raw_material_count = count_ct_material_blocks(material_text)
        _check_material_limit(
            count=raw_material_count,
            limit=max_materials,
            mode=normalized_mode,
        )
        raw_universe_count = _best_effort_universe_count(universe_text)
        return CtMaterialOptimizationResult(
            mode=normalized_mode,
            material_text=None,
            universe_text=None,
            report={
                "mode": normalized_mode,
                "raw_universe_count": raw_universe_count,
                "active_universe_count": raw_universe_count,
                "pruned_universe_count": 0,
                "raw_material_count": raw_material_count,
                "prepared_material_count": raw_material_count,
                "pegs5_material_limit": max_materials,
                "density_band_policy": None,
                "merged_density_scaling_active": False,
                "use_gs_forbidden": False,
                "bands": [],
                "universe_to_material_map": {},
            },
        )

    active_universes = parse_active_voxel_universes(voxel_text)
    universe_entries = parse_ct_universe_entries(universe_text)
    material_blocks = parse_ct_material_blocks(material_text)

    missing_universes = [uid for uid in active_universes if uid not in universe_entries]
    if missing_universes:
        raise CtMaterialOptimizationError(
            "CTvoxel references undefined CTuniverse ID(s): "
            + ", ".join(str(uid) for uid in missing_universes[:10])
        )
    active_entries = [universe_entries[uid] for uid in active_universes]
    missing_materials = sorted(
        {entry.mat_id for entry in active_entries if entry.mat_id not in material_blocks}
    )
    if missing_materials:
        raise CtMaterialOptimizationError(
            "active CTuniverse references missing MAT block(s): "
            + ", ".join(str(mid) for mid in missing_materials[:10])
        )

    raw_universe_count = len(universe_entries)
    active_universe_count = len(active_entries)
    pruned_universe_count = raw_universe_count - active_universe_count
    raw_material_count = len(material_blocks)

    if normalized_mode == CT_MATERIAL_OPTIMIZATION_PRUNE_ONLY:
        kept_mat_ids = sorted({entry.mat_id for entry in active_entries})
        _check_material_limit(
            count=len(kept_mat_ids),
            limit=max_materials,
            mode=normalized_mode,
        )
        densities_by_mat: dict[int, set[float]] = {}
        for entry in active_entries:
            densities_by_mat.setdefault(entry.mat_id, set()).add(entry.density_g_cm3)
        merged_active = any(len(values) > 1 for values in densities_by_mat.values())
        universe_map = {str(entry.universe_id): entry.mat_id for entry in active_entries}
        prepared_material_text = "".join(material_blocks[mid].raw_text for mid in kept_mat_ids)
        prepared_universe_text = "".join(entry.raw_line + "\n" for entry in active_entries)
        return CtMaterialOptimizationResult(
            mode=normalized_mode,
            material_text=prepared_material_text,
            universe_text=prepared_universe_text,
            report={
                "mode": normalized_mode,
                "raw_universe_count": raw_universe_count,
                "active_universe_count": active_universe_count,
                "pruned_universe_count": pruned_universe_count,
                "raw_material_count": raw_material_count,
                "prepared_material_count": len(kept_mat_ids),
                "pegs5_material_limit": max_materials,
                "density_band_policy": None,
                "merged_density_scaling_active": merged_active,
                "use_gs_forbidden": merged_active,
                "bands": [],
                "universe_to_material_map": universe_map,
            },
        )

    # prune_and_merge: group by canonical elemental composition, then Sternheimer density bands
    groups: dict[tuple[tuple[str, str], ...], list[CtUniverseEntry]] = {}
    for entry in active_entries:
        comp_key = material_blocks[entry.mat_id].composition_key
        groups.setdefault(comp_key, []).append(entry)

    ordered_groups = sorted(
        groups.values(),
        key=lambda items: min(item.universe_id for item in items),
    )

    rep_map: dict[int, int] = {}
    band_records: list[dict[str, Any]] = []
    merged_density_scaling_active = False

    for group_entries in ordered_groups:
        for band in _partition_density_bands(group_entries):
            representative = _choose_band_representative(band)
            rep_mat_id = representative.mat_id
            for member in band:
                rep_map[member.universe_id] = rep_mat_id
            distinct_densities = {member.density_g_cm3 for member in band}
            if len(distinct_densities) > 1:
                merged_density_scaling_active = True
            band_records.append(
                {
                    "representative_mat_id": rep_mat_id,
                    "representative_density_g_cm3": representative.density_g_cm3,
                    "min_density_g_cm3": min(distinct_densities),
                    "max_density_g_cm3": max(distinct_densities),
                    "member_count": len(band),
                    "universe_ids": [member.universe_id for member in band],
                }
            )

    kept_rep_ids = sorted({rep_id for rep_id in rep_map.values()})
    _check_material_limit(
        count=len(kept_rep_ids),
        limit=max_materials,
        mode=normalized_mode,
    )
    band_records.sort(
        key=lambda record: (
            record["representative_mat_id"],
            record["min_density_g_cm3"],
        )
    )

    prepared_material_text = "".join(material_blocks[mid].raw_text for mid in kept_rep_ids)
    prepared_universe_lines = [
        f"{entry.prefix}{rep_map[entry.universe_id]}{entry.rest}\n"
        for entry in active_entries
    ]
    prepared_universe_text = "".join(prepared_universe_lines)
    universe_map = {str(entry.universe_id): rep_map[entry.universe_id] for entry in active_entries}

    return CtMaterialOptimizationResult(
        mode=normalized_mode,
        material_text=prepared_material_text,
        universe_text=prepared_universe_text,
        report={
            "mode": normalized_mode,
            "raw_universe_count": raw_universe_count,
            "active_universe_count": active_universe_count,
            "pruned_universe_count": pruned_universe_count,
            "raw_material_count": raw_material_count,
            "prepared_material_count": len(kept_rep_ids),
            "pegs5_material_limit": max_materials,
            "density_band_policy": {
                "gas_threshold_g_cm3": GAS_DENSITY_THRESHOLD_G_CM3,
                "max_density_ratio": MAX_STERNHEIMER_DENSITY_RATIO,
                "max_density_span_g_cm3": MAX_STERNHEIMER_DENSITY_SPAN_G_CM3,
            },
            "merged_density_scaling_active": merged_density_scaling_active,
            "use_gs_forbidden": merged_density_scaling_active,
            "bands": band_records,
            "universe_to_material_map": universe_map,
        },
    )
