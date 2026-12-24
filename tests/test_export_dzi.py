"""Unit tests for pure-Pillow DZI WebP pyramid export."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image

from macao_iso.export_dzi import export_image_to_dzi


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
