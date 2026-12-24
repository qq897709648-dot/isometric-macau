"""Unit tests for Macau geo projection, Omni-Infill templates, SQLite DB, and stitching."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from macao_iso.db import (
    get_bounds,
    get_quadrant,
    get_stats,
    has_quadrant_render,
    init_db,
    list_quadrants_summary,
    upsert_quadrant_generation,
    upsert_quadrant_render,
)
from macao_iso.geo import (
    MACAU_POLYGONS,
    PRESETS,
    QUADRANT_SIZE,
    TILE_SIZE,
    build_infill_template,
    calculate_offset,
    image_to_png_bytes,
    latlon_to_quadrant,
    plan_masked_serpentine_tiles,
    plan_serpentine_tiles,
    point_in_polygon,
    quadrant_to_tile_center,
    split_tile_into_quadrants,
)
from macao_iso.stitch_preview import stitch_region

SAMPLE_CONFIG = {
    "name": "macao",
    "seed": {"lat": 22.1906, "lng": 113.5432},
    "n_tiles_x": 2,
    "n_tiles_y": 2,
    "camera_azimuth_degrees": -20,
    "camera_elevation_degrees": -45,
    "target_height_meters": 0,
    "width_px": 1024,
    "height_px": 1024,
    "view_height_meters": 300,
    "tile_step": 0.5,
}


def _solid_png(color: tuple[int, int, int, int], size: int = QUADRANT_SIZE) -> bytes:
    return image_to_png_bytes(Image.new("RGBA", (size, size), color))


def test_calculate_offset_sign_and_symmetry():
    lat0, lon0 = 22.1906, 113.5432
    # At azimuth=0, +shift_x goes East (+lon), -shift_y goes South (-lat)
    lat_r, lon_r = calculate_offset(lat0, lon0, 512, 0, 300, 1024, 0, -45)
    lat_l, lon_l = calculate_offset(lat0, lon0, -512, 0, 300, 1024, 0, -45)
    assert lon_r > lon0 > lon_l
    assert abs((lon_r - lon0) - (lon0 - lon_l)) < 1e-10
    assert abs(lat_r - lat0) < 1e-10

    lat_d, lon_d = calculate_offset(lat0, lon0, 0, -512, 300, 1024, 0, -45)
    lat_u, lon_u = calculate_offset(lat0, lon0, 0, 512, 300, 1024, 0, -45)
    assert lat_u > lat0 > lat_d
    assert abs((lat_u - lat0) - (lat0 - lat_d)) < 1e-10
    assert abs(lon_d - lon0) < 1e-10

    assert quadrant_to_tile_center(SAMPLE_CONFIG, 0, 0) == (lat0, lon0)


def test_plan_serpentine_tiles():
    origins = plan_serpentine_tiles(-2, -2, 1, 1)
    assert origins == [(-2, -2), (0, -2), (0, 0), (-2, 0)]


def test_split_tile_into_quadrants_roundtrip():
    colors = {
        (0, 0): (20, 40, 200, 255),
        (1, 0): (20, 200, 40, 255),
        (0, 1): (220, 180, 30, 255),
        (1, 1): (180, 30, 220, 255),
    }
    tile = Image.new("RGBA", (TILE_SIZE, TILE_SIZE))
    for (dx, dy), color in colors.items():
        tile.paste(
            Image.new("RGBA", (QUADRANT_SIZE, QUADRANT_SIZE), color),
            (dx * QUADRANT_SIZE, dy * QUADRANT_SIZE),
        )

    quads = split_tile_into_quadrants(tile)
    assert set(quads.keys()) == set(colors.keys())
    for offset, expected_color in colors.items():
        assert quads[offset].size == (QUADRANT_SIZE, QUADRANT_SIZE)
        assert quads[offset].getpixel((10, 10)) == expected_color
        assert quads[offset].getpixel((QUADRANT_SIZE - 1, QUADRANT_SIZE - 1)) == expected_color


def test_build_infill_template_places_layers_and_red_border():
    render_color = (100, 100, 100, 255)
    gen_color = (10, 180, 90, 255)
    red = (255, 0, 0, 255)

    qmap = {
        (0, 0): (_solid_png(render_color), _solid_png(gen_color)),
        (1, 0): (_solid_png(render_color), _solid_png(gen_color)),
        (0, 1): (_solid_png(render_color), None),
        (1, 1): (_solid_png(render_color), None),
    }

    # Right half target: (1,0) and (1,1) -> one outer red border on right half, no inner horizontal red line
    img = build_infill_template(qmap, target_offsets=[(1, 0), (1, 1)], border_px=2)
    assert img.size == (TILE_SIZE, TILE_SIZE)

    # Context quadrants: (0,0) has generation, (0,1) falls back to render
    assert img.getpixel((100, 100)) == gen_color
    assert img.getpixel((QUADRANT_SIZE - 1, 100)) == gen_color  # No red spilled into context!
    assert img.getpixel((100, 700)) == render_color

    # Target interior uses render
    assert img.getpixel((750, 250)) == render_color
    assert img.getpixel((750, 750)) == render_color

    # Outer border of target region is red
    assert img.getpixel((QUADRANT_SIZE, 250)) == red  # Left edge of target
    assert img.getpixel((TILE_SIZE - 1, 250)) == red  # Right edge
    assert img.getpixel((750, 0)) == red  # Top edge
    assert img.getpixel((750, TILE_SIZE - 1)) == red  # Bottom edge

    # Shared internal seam between (1,0) and (1,1) must NOT be red
    assert img.getpixel((750, QUADRANT_SIZE - 1)) == render_color
    assert img.getpixel((750, QUADRANT_SIZE)) == render_color


def test_db_roundtrip_and_stitch(tmp_path: Path):
    db_path, conn = init_db(tmp_path, SAMPLE_CONFIG)
    assert db_path.exists()

    c_render = (80, 90, 110, 255)
    c_gen = (240, 190, 40, 255)

    for qx in (-1, 0):
        for qy in (-1, 0):
            upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, _solid_png(c_render))
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 0, 0, _solid_png(c_gen))
    conn.commit()

    assert has_quadrant_render(conn, -1, -1) is True
    assert has_quadrant_render(conn, 9, 9) is False

    # Existing render preserved after generation upsert
    r_blob, g_blob = get_quadrant(conn, 0, 0)
    assert r_blob is not None and g_blob is not None

    stats = get_stats(conn)
    assert stats == {"total": 4, "rendered": 4, "generated": 1}

    bounds = get_bounds(conn)
    assert bounds == {
        "x_min": -1,
        "y_min": -1,
        "x_max": 0,
        "y_max": 0,
        "width_q": 2,
        "height_q": 2,
    }
    assert len(list_quadrants_summary(conn)) == 4

    hybrid = stitch_region(conn, layer="hybrid", scale=0.5)
    assert hybrid.size == (512, 512)
    assert hybrid.getpixel((64, 64)) == c_render
    assert hybrid.getpixel((384, 384)) == c_gen

    gen_only = stitch_region(conn, layer="generation", scale=0.5)
    assert gen_only.getpixel((64, 64)) == (15, 17, 21, 255)
    assert gen_only.getpixel((384, 384)) == c_gen

    conn.close()


def test_latlon_to_quadrant_roundtrip():
    for qx, qy in [(0, 0), (-4, -5), (12, 24), (-14, 41)]:
        lat, lon = quadrant_to_tile_center(SAMPLE_CONFIG, qx, qy)
        fx, fy = latlon_to_quadrant(SAMPLE_CONFIG, lat, lon)
        assert abs(fx - (qx + 1.0)) < 1e-6
        assert abs(fy - (qy + 1.0)) < 1e-6


def test_macau_full_masked_tiles_parity_and_landmarks():
    preset = PRESETS["macau_full"]
    x_min, y_min, x_max, y_max = preset["bounds"]
    origins = plan_masked_serpentine_tiles(
        SAMPLE_CONFIG, x_min, y_min, x_max, y_max, preset["polygons"]
    )
    assert 450 <= len(origins) <= 520
    # Every origin must match core parity (even qx, odd qy)
    assert all(qx % 2 == 0 and qy % 2 == 1 for qx, qy in origins)
    # Key landmarks across Peninsula, Bridges, Taipa, Cotai, Airport, and Coloane
    landmarks = [
        (22.2155, 113.5495),  # Portas do Cerco
        (22.1906, 113.5432),  # Grand Lisboa
        (22.1797, 113.5367),  # Macau Tower
        (22.1710, 113.5400),  # Sai Van Bridge
        (22.1536, 113.5565),  # Taipa Village
        (22.1465, 113.5608),  # Cotai Strip
        (22.1495, 113.5915),  # Macau Airport
        (22.1335, 113.5915),  # Airport South Runway
        (22.1173, 113.5515),  # Coloane Village
        (22.1205, 113.5735),  # Hac Sa Beach
        (22.1065, 113.5610),  # Coloane South Tip
    ]
    for lat, lon in landmarks:
        assert any(point_in_polygon(lat, lon, poly) for poly in MACAU_POLYGONS.values())
