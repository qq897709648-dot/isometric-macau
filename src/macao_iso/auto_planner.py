"""Tiered Omni-Infill expansion planner: curated W4-W13 -> precision 2-quad -> fast 3-quad L-infill."""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
from pathlib import Path
from typing import Any

from macao_iso.db import get_detailed_stats, get_stored_config, open_db
from macao_iso.export_dzi import LANDMARKS_MACAU_FULL_LL
from macao_iso.geo import (
    MACAU_POLYGONS,
    QUADRANT_OFFSETS,
    QUADRANT_SIZE,
    build_infill_template,
    image_to_png_bytes,
    latlon_to_quadrant,
    load_config,
    png_bytes_to_image,
    point_in_polygon,
    quadrant_to_tile_center,
)
from macao_iso.water_fill import PROCEDURAL_WATER_NOTE, harmonize_water_quadrant

# Curated westward corridor preserving Macau Tower inside ONE continuous vertical red box (W8)
CURATED_W4_W13: list[tuple[int, int, list[int], str]] = [
    (-5, 1, [0, 2], "W4: Penha Hill east slope & Sai Van Lake NE shore"),
    (-5, 2, [2, 3], "W5: Sai Van Lake east peninsula & waterfront avenue"),
    (-5, 3, [2, 3], "W6: Sai Van Lake Plaza garden & Macau Tower east roundabout"),
    (-5, 4, [2, 3], "W7: Macau Tower Convention Center east wing & south coastline"),
    (-6, 4, [0, 2], "W8 HERO: ENTIRE Macau Tower in ONE continuous vertical red box (DO NOT split)"),
    (-6, 3, [0], "W9: Sai Van Lake water & Macau Tower antenna tip (3-side anchored)"),
    (-7, 4, [0, 2], "W10: Sai Van Bridge northern ramps & west waterfront next to Macau Tower"),
    (-6, 1, [0, 2], "W11: Penha Hill Chapel (主教山小堂), hillside trees & Sai Van Lake NW"),
    (-7, 1, [0, 2], "W12: Barra / Penha west slope (enforce bright unified daylight palette)"),
    (-8, 1, [0, 2], "W13: A-Ma Temple (妈阁庙) & Barra waterfront (enforce bright unified daylight palette)"),
]

# Curated Macau Bridge (澳门大桥) southern span repair queued at the start of the `bridges` phase (Option B)
CURATED_MACAU_BRIDGE_REPAIR: list[tuple[int, int, list[int], str]] = [
    (
        16,
        11,
        [1, 3],
        "B1 Macau Bridge (澳门大桥): stylize northern main truss span (17,11)-(17,12) and restore the faded deck cleanly to the left edge of (17,12) over RGB(42,113,125) sea",
    ),
    (
        16,
        12,
        [0, 2],
        "B2 Macau Bridge (澳门大桥) missing south span: continue the 8-lane highway viaduct straight diagonally SW from stylized (17,12) across (16,12)-(16,13) with crisp concrete piers & shadow over RGB(42,113,125) sea",
    ),
    (
        15,
        13,
        [2, 3],
        "B3 Macau Bridge (澳门大桥) missing south span: continue the 8-lane highway viaduct straight diagonally SW from stylized (16,13) across (16,14)-(15,14) over RGB(42,113,125) sea",
    ),
    (
        15,
        14,
        [2, 3],
        "B4 Macau Bridge (澳门大桥) south approach: continue the 8-lane highway viaduct straight diagonally SW from stylized (15,14)-(16,14) across (15,15)-(16,15) toward the Zone E1 / Pac On headland over RGB(42,113,125) sea",
    ),
    (
        15,
        15,
        [2, 3],
        "B5 Macau Bridge (澳门大桥) Pac On landing: connect the viaduct smoothly from stylized (15,15) onto the Zone E1 / Pac On green headland & approach road in (15,16)-(16,16) over RGB(42,113,125) sea",
    ),
]

# Curated New Urban Zone C (新城 C 区) 32 ha reclamation north of Ocean Gardens, queued at the start of `taipa_cotai`
CURATED_ZONE_C_RECLAMATION: list[tuple[int, int, list[int], str]] = [
    (
        -3,
        13,
        [0, 2],
        "C1 New Urban Zone C (新城C区东端): draw the eastern tapered rocky seawall, coastal promenade & sunlit graded reclaimed landmass of Zone C in (-3,13) immediately north of Taipa shoreline (-3,14) and west of Old Bridge (-2,13), surrounded by uniform RGB(42,113,125) sea",
    ),
    (
        -4,
        13,
        [0, 2],
        "C2 New Urban Zone C (新城C区中东段): seamlessly continue the 32ha reclaimed landmass, neat perimeter rocky seawall, coastal greenway & internal roads in (-4,13) fronting Ocean Gardens shoreline (-4,14), with uniform RGB(42,113,125) sea along the north",
    ),
    (
        -5,
        13,
        [0, 2],
        "C3 New Urban Zone C (新城C区中段): seamlessly continue Zone C reclaimed land, coastal promenade, green park strip & seawall in (-5,13) fronting Ocean Gardens (-5,14), with uniform RGB(42,113,125) sea along the north",
    ),
    (
        -6,
        13,
        [0, 2],
        "C4 New Urban Zone C (新城C区中西段): seamlessly continue Zone C reclaimed land, neat seawall & waterfront greenway in (-6,13) fronting Ocean Gardens towers (-6,14), with uniform RGB(42,113,125) sea along the north",
    ),
    (
        -7,
        13,
        [0, 2],
        "C5 New Urban Zone C (新城C区西端): finish the rounded western seawall tip of Zone C in (-7,13) neatly east of Sai Van Bridge (-8,13), fronting Ocean Gardens west (-7,14), with uniform RGB(42,113,125) sea along the north",
    ),
]

_OUTDOOR_VENUE_HINT = (
    "MODERN 2025-2026 UPDATE — Macau Outdoor Performance Venue (澳门户外表演区, 94,000 m²): "
    "replace the 2020 construction mud lot with the finished wide polygonal paved concert plaza south of Rua de Ténis, "
    "featuring a grand outdoor stage canopy & backstage container block on the north side, flat open audience plaza with "
    "flanking stands, western queue lanes, and landscaped perimeter trees"
)
_GLP_HINT = (
    "MODERN 2025-2026 UPDATE — Grand Lisboa Palace (上葡京综合度假村): "
    "render the finished ornate ivory-and-gold European neoclassical palace wings and manicured central Baroque courtyard "
    "garden (REMOVE all 2020 green construction scaffolding nets)"
)
_LISBOETA_HINT = (
    "MODERN 2025-2026 UPDATE — Lisboeta Macau (葡京人综合度假村): "
    "render the finished retro-Macau resort & H853 Fun Factory plaza cleanly west of the Outdoor Performance Venue and "
    "east of the East Asian Games Dome (replace 2020 construction site)"
)

MODERN_COTAI_HINTS: dict[tuple[int, int], str] = {
    (8, 30): _OUTDOOR_VENUE_HINT,
    (9, 30): _OUTDOOR_VENUE_HINT,
    (10, 30): _OUTDOOR_VENUE_HINT,
    (8, 28): _GLP_HINT,
    (9, 28): _GLP_HINT,
    (8, 29): _GLP_HINT,
    (9, 29): _GLP_HINT,
    (7, 29): _LISBOETA_HINT,
    (7, 30): _LISBOETA_HINT,
}

# Classification priority vs expansion phase order
CLASSIFY_ORDER: tuple[str, ...] = ("peninsula", "taipa_cotai", "coloane", "bridges")
PHASE_ORDER: tuple[str, ...] = ("peninsula", "bridges", "taipa_cotai", "coloane", "other")

# Connected pairs inside a 2x2 tile (0=TL, 1=TR, 2=BL, 3=BR)
CONNECTED_PAIRS: tuple[tuple[int, int], ...] = ((0, 1), (2, 3), (0, 2), (1, 3))


def classify_quadrant_phase(config: dict[str, Any], qx: int, qy: int) -> str:
    """Map quadrant (qx, qy) into peninsula / bridges / taipa_cotai / coloane / other."""
    lat, lon = quadrant_to_tile_center(config, qx - 0.5, qy - 0.5)
    for name in CLASSIFY_ORDER:
        if point_in_polygon(lat, lon, MACAU_POLYGONS[name]):
            return name
    return "other"


def _landmark_quadrant_centers(config: dict[str, Any]) -> list[tuple[float, float, str]]:
    """Return continuous quadrant coords for Tier 1 and Tier 2 curated landmarks."""
    pts: list[tuple[float, float, str]] = []
    for lm in LANDMARKS_MACAU_FULL_LL:
        if int(lm.get("tier", 3)) <= 2:
            fx, fy = latlon_to_quadrant(config, float(lm["lat"]), float(lm["lon"]))
            pts.append((fx, fy, str(lm["label"])))
    return pts


def is_precision_quadrant(
    config: dict[str, Any],
    qx: int,
    qy: int,
    landmark_pts: list[tuple[float, float, str]] | None = None,
) -> bool:
    """True for downtown/historic core, modern Cotai update zones, or within 2.5 quadrants of any Tier 1/2 landmark."""
    if -8 <= qx <= 6 and -6 <= qy <= 6:
        return True
    if (qx, qy) in MODERN_COTAI_HINTS:
        return True
    pts = landmark_pts if landmark_pts is not None else _landmark_quadrant_centers(config)
    cx = qx + 0.5
    cy = qy + 0.5
    return any(math.hypot(cx - fx, cy - fy) <= 2.5 for fx, fy, _ in pts)


def _nearest_landmark_label(
    qx: int, qy: int, landmark_pts: list[tuple[float, float, str]]
) -> str | None:
    cx = qx + 0.5
    cy = qy + 0.5
    best: tuple[float, str] | None = None
    for fx, fy, label in landmark_pts:
        d = math.hypot(cx - fx, cy - fy)
        if best is None or d < best[0]:
            best = (d, label)
    if best is not None and best[0] <= 3.0:
        return best[1]
    return None


def _undone_curated_coords(
    curated: list[tuple[int, int, list[int], str]],
    existing: set[tuple[int, int]],
    ai_generated: set[tuple[int, int]],
) -> set[tuple[int, int]]:
    """Return curated repair/reclamation coords present in DB but not yet AI-generated."""
    coords: set[tuple[int, int]] = set()
    for ox, oy, idx_list, _ in curated:
        for i in idx_list:
            c = (ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1])
            if c in existing and c not in ai_generated:
                coords.add(c)
    return coords


def _next_curated_step(
    curated: list[tuple[int, int, list[int], str]],
    phase: str,
    existing: set[tuple[int, int]],
    ai_generated: set[tuple[int, int]],
    stats: dict[str, int],
) -> dict[str, Any] | None:
    for ox, oy, idx_list, hint in curated:
        undone = [
            i
            for i in idx_list
            if (ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]) in existing
            and (ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]) not in ai_generated
        ]
        if undone:
            tcoords = [
                [ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]]
                for i in undone
            ]
            mode = "curated-1quad" if len(undone) == 1 else "curated-2quad"
            return {
                "done": False,
                "qx": ox,
                "qy": oy,
                "targets": ",".join(str(i) for i in undone),
                "target_indices": undone,
                "target_coords": tcoords,
                "phase": phase,
                "infill_mode": mode,
                "zone_hint": hint,
                "stats": stats,
            }
    return None


def _load_db_state(
    conn: sqlite3.Connection,
) -> tuple[set[tuple[int, int]], set[tuple[int, int]], set[tuple[int, int]]]:
    rows = conn.execute(
        """
        SELECT quadrant_x, quadrant_y, render IS NOT NULL, generation IS NOT NULL, COALESCE(notes, '')
        FROM quadrants
        """
    ).fetchall()
    existing: set[tuple[int, int]] = set()
    generated: set[tuple[int, int]] = set()
    ai_generated: set[tuple[int, int]] = set()
    for r in rows:
        coord = (int(r[0]), int(r[1]))
        if r[2]:
            existing.add(coord)
        if r[3]:
            generated.add(coord)
            if r[4] != PROCEDURAL_WATER_NOTE:
                ai_generated.add(coord)
    return existing, generated, ai_generated


def _ortho_neighbor_count(
    coords: list[tuple[int, int]],
    anchor_set: set[tuple[int, int]],
) -> int:
    seen: set[tuple[int, int]] = set()
    cset = set(coords)
    for x, y in coords:
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if (nx, ny) not in cset and (nx, ny) in anchor_set:
                seen.add((nx, ny))
    return len(seen)


def _blind_ai_edges(
    tcoords: list[tuple[int, int]],
    tile_cell_set: set[tuple[int, int]],
    ai_generated: set[tuple[int, int]],
) -> int:
    """Count target edges touching an AI-generated quadrant outside the 2x2 template."""
    count = 0
    for x, y in tcoords:
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if (nx, ny) not in tile_cell_set and (nx, ny) in ai_generated:
                count += 1
    return count


def _has_dual_axis_ai_anchor(
    coord: tuple[int, int],
    tile_cell_set: set[tuple[int, int]],
    ai_generated: set[tuple[int, int]],
) -> bool:
    """True when `coord` touches both a horizontal and a vertical AI neighbor inside the tile."""
    x, y = coord
    has_horiz = any(
        n in tile_cell_set and n in ai_generated for n in ((x - 1, y), (x + 1, y))
    )
    has_vert = any(
        n in tile_cell_set and n in ai_generated for n in ((x, y - 1), (x, y + 1))
    )
    return has_horiz and has_vert


def _min_manhattan_dist(
    coords: list[tuple[int, int]],
    targets: set[tuple[int, int]],
) -> int:
    if not targets:
        return min(abs(x) + abs(y) for x, y in coords)
    return min(abs(x - tx) + abs(y - ty) for x, y in coords for tx, ty in targets)


def _enumerate_target_subsets(
    cells: list[tuple[int, int]],
    in_db_rem: list[int],
    in_db_gen: list[int],
    phase_rem: set[tuple[int, int]],
    config: dict[str, Any],
    landmark_pts: list[tuple[float, float, str]],
    ai_generated: set[tuple[int, int]],
) -> list[tuple[list[int], str]]:
    """Enumerate valid contiguous target subsets inside a 2x2 tile, incl. L-corner zippers."""
    if not in_db_rem:
        return []
    rem_set = set(in_db_rem)
    tile_cell_set = set(cells)
    any_precision = any(
        is_precision_quadrant(config, cells[i][0], cells[i][1], landmark_pts)
        for i in in_db_rem
    )
    subsets: list[tuple[list[int], str]] = []
    seen_keys: set[tuple[int, ...]] = set()

    def _add(indices: list[int], mode: str) -> None:
        key = tuple(sorted(indices))
        if key not in seen_keys:
            seen_keys.add(key)
            subsets.append((list(key), mode))

    # (a) L-corner 1-quad zipper: dual-axis AI neighbors both visible inside this 2x2 tile
    for i in in_db_rem:
        c = cells[i]
        if c in phase_rem and _has_dual_axis_ai_anchor(c, tile_cell_set, ai_generated):
            _add([i], "lcorner-1quad")

    # (b) Fast 3-quad L-infill in non-precision open areas with 1 anchor inside the 2x2 box
    if not any_precision and len(in_db_rem) == 3 and len(in_db_gen) == 1:
        tcoords = [cells[i] for i in in_db_rem]
        if any(c in phase_rem for c in tcoords):
            _add(in_db_rem, "fast-3quad-L")

    # (c) Single undone cell cleanup
    if len(in_db_rem) == 1 and cells[in_db_rem[0]] in phase_rem:
        _add([in_db_rem[0]], "cleanup-1quad")

    # (d) Connected 2-quad pairs
    for p0, p1 in CONNECTED_PAIRS:
        if p0 in rem_set and p1 in rem_set:
            tcoords = [cells[p0], cells[p1]]
            if not any(c in phase_rem for c in tcoords):
                continue
            pair_prec = any(
                is_precision_quadrant(config, c[0], c[1], landmark_pts) for c in tcoords
            )
            _add([p0, p1], "precision-2quad" if pair_prec else "fast-2quad")

    # (e) Fallback single cells (e.g., diagonal remaining cells)
    if not subsets:
        for i in in_db_rem:
            if cells[i] in phase_rem:
                _add([i], "cleanup-1quad")

    return subsets


def _choose_target_subset(
    cells: list[tuple[int, int]],
    in_db_rem: list[int],
    in_db_ai: list[int],
    in_db_gen: list[int],
    phase_rem: set[tuple[int, int]],
    config: dict[str, Any],
    landmark_pts: list[tuple[float, float, str]],
    ai_generated: set[tuple[int, int]],
    generated: set[tuple[int, int]],
) -> tuple[list[int], str] | None:
    """Thin wrapper returning the top enumerated subset (preferring zero blind AI edges)."""
    subsets = _enumerate_target_subsets(
        cells=cells,
        in_db_rem=in_db_rem,
        in_db_gen=in_db_gen,
        phase_rem=phase_rem,
        config=config,
        landmark_pts=landmark_pts,
        ai_generated=ai_generated,
    )
    if not subsets:
        return None
    tile_cell_set = set(cells)
    subsets.sort(
        key=lambda item: (
            -_blind_ai_edges([cells[i] for i in item[0]], tile_cell_set, ai_generated),
            1 if item[1] == "lcorner-1quad" else 0,
            len(item[0]),
            _ortho_neighbor_count([cells[i] for i in item[0]], ai_generated),
            _ortho_neighbor_count([cells[i] for i in item[0]], generated),
        ),
        reverse=True,
    )
    return subsets[0]


def load_priority_queue(path: Path | None) -> list[tuple[int, int, list[int], str]]:
    """Load optional user-prioritized tile queue from JSON."""
    if path is None or not path.exists():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    items: list[tuple[int, int, list[int], str]] = []
    for entry in raw:
        ox = int(entry["qx"])
        oy = int(entry["qy"])
        indices = [int(i) for i in entry["target_indices"]]
        hint = str(entry.get("hint", "User-prioritized region"))
        items.append((ox, oy, indices, hint))
    return items


def plan_next_tile(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    priority_queue: list[tuple[int, int, list[int], str]] | None = None,
) -> dict[str, Any]:
    """Select the next optimal 2x2 Omni-Infill tile following tiered expansion rules."""
    existing, generated, ai_generated = _load_db_state(conn)
    remaining = existing - generated
    stats = get_detailed_stats(conn)
    landmark_pts = _landmark_quadrant_centers(config)

    # Phase -1: Optional user-selected priority queue (e.g., work/priority_queue.json)
    if priority_queue:
        for ox, oy, idx_list, hint in priority_queue:
            undone = [
                i
                for i in idx_list
                if (ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]) in existing
                and (ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]) not in ai_generated
            ]
            if undone:
                tcoords = [
                    [ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]]
                    for i in undone
                ]
                if len(undone) == 1:
                    mode = "priority-1quad"
                elif len(undone) == 2:
                    mode = "priority-2quad"
                else:
                    mode = f"priority-{len(undone)}quad"
                return {
                    "done": False,
                    "qx": ox,
                    "qy": oy,
                    "targets": ",".join(str(i) for i in undone),
                    "target_indices": undone,
                    "target_coords": tcoords,
                    "phase": classify_quadrant_phase(config, tcoords[0][0], tcoords[0][1]),
                    "infill_mode": mode,
                    "zone_hint": hint,
                    "stats": stats,
                }

    # Phase 0: Curated W4-W13 corridor (checked against ai_generated so landmarks stay protected)
    for ox, oy, idx_list, hint in CURATED_W4_W13:
        undone = [
            i
            for i in idx_list
            if (ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]) in existing
            and (ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]) not in ai_generated
        ]
        if undone:
            tcoords = [
                [ox + QUADRANT_OFFSETS[i][0], oy + QUADRANT_OFFSETS[i][1]]
                for i in undone
            ]
            mode = (
                "curated-1quad"
                if len(undone) == 1
                else "curated-2quad"
            )
            return {
                "done": False,
                "qx": ox,
                "qy": oy,
                "targets": ",".join(str(i) for i in undone),
                "target_indices": undone,
                "target_coords": tcoords,
                "phase": classify_quadrant_phase(config, tcoords[0][0], tcoords[0][1]),
                "infill_mode": mode,
                "zone_hint": hint,
                "stats": stats,
            }

    bridge_repair_undone = _undone_curated_coords(
        CURATED_MACAU_BRIDGE_REPAIR, existing, ai_generated
    )
    zone_c_undone = _undone_curated_coords(
        CURATED_ZONE_C_RECLAMATION, existing, ai_generated
    )
    effective_remaining = remaining | bridge_repair_undone | zone_c_undone
    if not effective_remaining:
        return {
            "done": True,
            "stats": stats,
        }

    phase_of: dict[tuple[int, int], str] = {
        q: classify_quadrant_phase(config, q[0], q[1]) for q in remaining
    }

    for phase in PHASE_ORDER:
        if phase == "bridges":
            step = _next_curated_step(
                CURATED_MACAU_BRIDGE_REPAIR, "bridges", existing, ai_generated, stats
            )
            if step is not None:
                return step
        elif phase == "taipa_cotai":
            step = _next_curated_step(
                CURATED_ZONE_C_RECLAMATION, "taipa_cotai", existing, ai_generated, stats
            )
            if step is not None:
                return step

        phase_rem = {q for q in remaining if phase_of[q] == phase}
        if not phase_rem:
            continue

        candidate_origins: set[tuple[int, int]] = set()
        for rx, ry in phase_rem:
            for dx, dy in QUADRANT_OFFSETS:
                candidate_origins.add((rx - dx, ry - dy))

        scored: list[tuple[tuple[int, ...], dict[str, Any]]] = []
        for ox, oy in candidate_origins:
            cells = [(ox + dx, oy + dy) for dx, dy in QUADRANT_OFFSETS]
            tile_cell_set = set(cells)
            in_db_rem = [i for i, c in enumerate(cells) if c in remaining]
            in_db_ai = [i for i, c in enumerate(cells) if c in ai_generated]
            in_db_gen = [i for i, c in enumerate(cells) if c in generated]

            subsets = _enumerate_target_subsets(
                cells=cells,
                in_db_rem=in_db_rem,
                in_db_gen=in_db_gen,
                phase_rem=phase_rem,
                config=config,
                landmark_pts=landmark_pts,
                ai_generated=ai_generated,
            )
            if not subsets:
                continue

            has_ai_anchor = 1 if len(in_db_ai) >= 1 else 0
            has_gen_anchor = 1 if len(in_db_gen) >= 1 else 0
            anchor_tier = 2 if has_ai_anchor else (1 if has_gen_anchor else 0)

            for target_indices, mode in subsets:
                tcoords_t = [cells[i] for i in target_indices]
                blind_edges = _blind_ai_edges(tcoords_t, tile_cell_set, ai_generated)
                is_lcorner_zipper = 1 if mode == "lcorner-1quad" else 0
                adj_ai = _ortho_neighbor_count(tcoords_t, ai_generated)
                adj_gen = _ortho_neighbor_count(tcoords_t, generated)
                in_phase_count = sum(1 for c in tcoords_t if c in phase_rem)
                any_precision = any(
                    is_precision_quadrant(config, c[0], c[1], landmark_pts)
                    for c in tcoords_t
                )
                desired_match = 1 if (
                    (not any_precision and len(target_indices) == 3)
                    or (any_precision and len(target_indices) == 2)
                ) else 0
                neg_dist_ai = -_min_manhattan_dist(tcoords_t, ai_generated)
                neg_dist_origin = -min(abs(c[0]) + abs(c[1]) for c in tcoords_t)

                # Prefer intra-tile AI anchor, ZERO blind AI edges, and L-corner zipper closure
                score = (
                    anchor_tier,
                    -blind_edges,
                    is_lcorner_zipper,
                    1 if (len(in_db_ai) > 0 or adj_ai > 0) else 0,
                    desired_match,
                    len(target_indices),
                    len(in_db_gen) + adj_ai,
                    adj_gen,
                    in_phase_count,
                    neg_dist_ai if anchor_tier == 0 else 0,
                    neg_dist_origin,
                    -oy,
                    -ox,
                )

                near_lm = _nearest_landmark_label(tcoords_t[0][0], tcoords_t[0][1], landmark_pts)
                hint = f"Phase={phase}, mode={mode}"
                if near_lm:
                    hint += f", near {near_lm}"
                modern_notes: list[str] = []
                for c in tcoords_t:
                    note = MODERN_COTAI_HINTS.get(c)
                    if note and note not in modern_notes:
                        modern_notes.append(note)
                if modern_notes:
                    hint += " | " + " | ".join(modern_notes)
                hint += " (enforce bright unified daylight palette matching generated core & RGB(42,113,125) sea)"

                scored.append(
                    (
                        score,
                        {
                            "done": False,
                            "qx": ox,
                            "qy": oy,
                            "targets": ",".join(str(i) for i in target_indices),
                            "target_indices": target_indices,
                            "target_coords": [[c[0], c[1]] for c in tcoords_t],
                            "phase": phase,
                            "infill_mode": mode,
                            "zone_hint": hint,
                            "stats": stats,
                        },
                    )
                )

        if scored:
            scored.sort(key=lambda item: item[0], reverse=True)
            return scored[0][1]

    return {"done": True, "stats": stats}


def get_status_summary(
    conn: sqlite3.Connection,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Return detailed DB counts plus remaining quadrants grouped by expansion phase."""
    existing, generated, ai_generated = _load_db_state(conn)
    bridge_repair_undone = _undone_curated_coords(
        CURATED_MACAU_BRIDGE_REPAIR, existing, ai_generated
    )
    zone_c_undone = _undone_curated_coords(
        CURATED_ZONE_C_RECLAMATION, existing, ai_generated
    )
    remaining = (existing - generated) | bridge_repair_undone | zone_c_undone
    by_phase = {p: 0 for p in PHASE_ORDER}
    for qx, qy in remaining:
        if (qx, qy) in bridge_repair_undone:
            phase = "bridges"
        elif (qx, qy) in zone_c_undone:
            phase = "taipa_cotai"
        else:
            phase = classify_quadrant_phase(config, qx, qy)
        by_phase[phase] += 1

    return {
        **get_detailed_stats(conn),
        "remaining": len(remaining),
        "remaining_by_phase": by_phase,
    }


def export_next_template(
    conn: sqlite3.Connection,
    plan: dict[str, Any],
    out_path: Path,
    border_px: int = 2,
) -> None:
    """Export the 1024x1024 red-box Omni-Infill template for a planned tile."""
    ox = int(plan["qx"])
    oy = int(plan["qy"])
    target_offsets = [QUADRANT_OFFSETS[i] for i in plan["target_indices"]]
    target_set = set(target_offsets)

    qmap: dict[tuple[int, int], tuple[bytes | None, bytes | None]] = {}
    for dx, dy in QUADRANT_OFFSETS:
        row = conn.execute(
            "SELECT render, generation FROM quadrants WHERE quadrant_x = ? AND quadrant_y = ?",
            (ox + dx, oy + dy),
        ).fetchone()
        if not row:
            qmap[(dx, dy)] = (None, None)
            continue
        render_bytes, gen_bytes = row["render"], row["generation"]
        # Harmonize non-target anchor water on export so Gemini never echoes old cross-tile drift
        if (dx, dy) not in target_set and gen_bytes is not None:
            gen_bytes = image_to_png_bytes(
                harmonize_water_quadrant(png_bytes_to_image(gen_bytes))
            )
        qmap[(dx, dy)] = (render_bytes, gen_bytes)

    img = build_infill_template(
        qmap,
        target_offsets=target_offsets,
        border_px=border_px,
        quadrant_size=QUADRANT_SIZE,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")


def main() -> None:
    parser = argparse.ArgumentParser(description="分级扩图调度器（W4-W13 精画 -> 精画 2 格 -> 提速 3 格 L 型）。")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="查看当前进度及各区域剩余象限")
    p_status.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    p_status.add_argument("--config", type=Path, default=Path("macao_config.json"))

    p_next = sub.add_parser("next", help="选择下一个最优待画 2×2 区块，并可选导出红框模板")
    p_next.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    p_next.add_argument("--config", type=Path, default=Path("macao_config.json"))
    p_next.add_argument("--export-out", type=Path, default=None)
    p_next.add_argument("--border-px", type=int, default=2)

    args = parser.parse_args()
    conn = open_db(args.gen_dir)
    try:
        config = get_stored_config(conn) or load_config(args.config)
        if args.command == "status":
            print(json.dumps(get_status_summary(conn, config), ensure_ascii=False, indent=2))
        else:
            pq_path = args.gen_dir / "work" / "priority_queue.json"
            priority_queue = load_priority_queue(pq_path)
            plan = plan_next_tile(conn, config, priority_queue=priority_queue)
            if not plan["done"] and args.export_out is not None:
                export_next_template(conn, plan, args.export_out, border_px=args.border_px)
                plan["template_path"] = str(args.export_out.resolve())
            print(json.dumps(plan, ensure_ascii=False, indent=2))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
