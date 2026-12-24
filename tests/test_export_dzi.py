"""Unit tests for pure-Pillow DZI WebP pyramid export."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

from macao_iso.db import init_db, upsert_quadrant_render
from macao_iso.export_dzi import (
    LANDMARKS_CORE,
    LANDMARKS_MACAU_FULL_LL,
    REGIONS_MACAU_LL,
    export_db_to_dzi,
    export_image_to_dzi,
)
from macao_iso.geo import image_to_png_bytes


def test_export_image_to_dzi_schema_levels_and_overlap(tmp_path: Path):
    w, h = 300, 200
    img = Image.new("RGB", (w, h), (40, 140, 160))
    info = export_image_to_dzi(
        img, tmp_path, "sample", tile_size=256, overlap=1, fmt="webp", lossless=True
    )

    dzi_path = tmp_path / "sample.dzi"
    assert dzi_path.exists()
    root = ET.parse(dzi_path).getroot()
    assert root.attrib["Format"] == "webp"
    assert root.attrib["Overlap"] == "1"
    assert root.attrib["TileSize"] == "256"

    ns = {"dz": "http://schemas.microsoft.com/deepzoom/2008"}
    size_el = root.find("dz:Size", ns)
    assert size_el is not None
    assert int(size_el.attrib["Width"]) == w
    assert int(size_el.attrib["Height"]) == h

    expected_max_level = math.ceil(math.log2(max(w, h)))  # 9
    assert info["max_level"] == expected_max_level

    # Verify top level has 2x1 tiles with 1px overlap along the seam
    t0 = tmp_path / "sample_files" / str(expected_max_level) / "0_0.webp"
    t1 = tmp_path / "sample_files" / str(expected_max_level) / "1_0.webp"
    assert t0.exists() and t1.exists()
    with Image.open(t0) as im0, Image.open(t1) as im1:
        assert im0.size == (257, 200)  # 256 + 1 right overlap
        assert im1.size == (45, 200)  # (300 - 256) + 1 left overlap

    # Verify level 0 single 1x1 pixel tile exists
    l0 = tmp_path / "sample_files" / "0" / "0_0.webp"
    assert l0.exists()
    with Image.open(l0) as im_root:
        assert im_root.size == (1, 1)


def test_export_db_to_dzi_matches_streaming_overlap(tmp_path: Path):
    cfg = {
        "name": "macao",
        "seed": {"lat": 22.1906, "lng": 113.5432},
        "camera_azimuth_degrees": -20,
        "camera_elevation_degrees": -45,
        "view_height_meters": 300,
        "height_px": 1024,
    }
    db_dir = tmp_path / "db"
    _, conn = init_db(db_dir, cfg)
    colors = {
        (0, 0): (220, 40, 40, 255),
        (1, 0): (40, 200, 60, 255),
        (2, 0): (40, 80, 220, 255),
        (0, 1): (220, 180, 40, 255),
        (1, 1): (180, 40, 200, 255),
        (2, 1): (40, 200, 200, 255),
        (0, 2): (120, 120, 120, 255),
        (1, 2): (200, 100, 40, 255),
        (2, 2): (80, 180, 120, 255),
    }
    for (qx, qy), rgba in colors.items():
        img = Image.new("RGBA", (512, 512), rgba)
        upsert_quadrant_render(conn, cfg, qx, qy, image_to_png_bytes(img))
    conn.commit()

    # 3x3 quadrants at scale=0.5 -> 768x768 -> 3x3 tiles of 256px (max_level=10)
    out_dir = tmp_path / "dzi"
    info = export_db_to_dzi(
        conn,
        out_dir,
        "streamed",
        bounds=(0, 0, 2, 2),
        layer="render",
        scale=0.5,
        tile_size=256,
        overlap=1,
        fmt="webp",
        lossless=True,
    )
    conn.close()

    assert info["width"] == 768
    assert info["height"] == 768
    assert info["max_level"] == 10
    assert (out_dir / "streamed.dzi").exists()

    # Every level 0..10 must exist
    for lv in range(info["max_level"] + 1):
        assert (out_dir / "streamed_files" / str(lv)).is_dir()

    # Verify center tile (1, 1) has exact 1px overlap on all 4 sides (258x258)
    center_tile = out_dir / "streamed_files" / "10" / "1_1.webp"
    with Image.open(center_tile) as im:
        assert im.size == (258, 258)
        # Overlap pixels must match neighboring quadrant colors
        top_px = im.getpixel((128, 0))
        mid_px = im.getpixel((128, 128))
        right_px = im.getpixel((257, 128))
        assert top_px[1] > 170 and top_px[0] < 80  # (1,0) green
        assert mid_px[0] > 150 and mid_px[2] > 170  # (1,1) magenta
        assert right_px[1] > 170 and right_px[2] > 170  # (2,1) cyan

    # Verify level 9 (384x384) center/corner overlap (257x257 for 0_0)
    l9_00 = out_dir / "streamed_files" / "9" / "0_0.webp"
    with Image.open(l9_00) as im9:
        assert im9.size == (257, 257)

    # Verify level 0 single 1x1 tile exists
    with Image.open(out_dir / "streamed_files" / "0" / "0_0.webp") as im0:
        assert im0.size == (1, 1)


def test_landmark_catalog_schema():
    valid_zones = {"peninsula", "bridges", "taipa_cotai", "coloane"}
    valid_cats = {"heritage", "landmark", "resort", "bridge", "transport", "nature"}
    assert len(LANDMARKS_MACAU_FULL_LL) >= 25
    assert len(REGIONS_MACAU_LL) == 4
    seen_ids = set()
    for lm in LANDMARKS_MACAU_FULL_LL + LANDMARKS_CORE:
        for key in ("id", "label", "sub", "zone", "tier", "category", "desc", "zoom"):
            assert key in lm and lm[key] not in (None, "")
        assert lm["zone"] in valid_zones
        assert lm["category"] in valid_cats
        assert lm["tier"] in (1, 2, 3)
        assert lm["zoom"] > 0
    for lm in LANDMARKS_MACAU_FULL_LL:
        assert lm["id"] not in seen_ids
        seen_ids.add(lm["id"])
