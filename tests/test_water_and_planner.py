"""Unit tests for procedural pure-water pixelation and tiered auto-expansion planner."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from macao_iso.auto_planner import (
    CURATED_MACAU_BRIDGE_REPAIR,
    CURATED_W4_W13,
    CURATED_ZONE_C_RECLAMATION,
    export_next_template,
    get_status_summary,
    plan_next_tile,
)
from macao_iso.seam_ops import (
    export_seam_template,
    import_seam_repair,
    parse_box,
    preblend_seam_in_box,
)
from macao_iso.db import (
    get_detailed_stats,
    get_quadrant,
    get_stats,
    init_db,
    upsert_quadrant_generation,
    upsert_quadrant_render,
)
from macao_iso.geo import QUADRANT_OFFSETS, QUADRANT_SIZE, image_to_png_bytes
from macao_iso.water_fill import (
    PROCEDURAL_WATER_NOTE,
    TARGET_WATER_RGB,
    WATER_PALETTE,
    clear_procedural_water,
    detect_pure_water_quadrants,
    generate_pixel_water_quadrant,
    harmonize_water_quadrant,
    is_pure_water_render,
)

SAMPLE_CONFIG = {
    "name": "macao",
    "seed": {"lat": 22.1906, "lng": 113.5432},
    "camera_azimuth_degrees": -20,
    "camera_elevation_degrees": -45,
    "view_height_meters": 300,
    "height_px": 1024,
}


def _png(img: Image.Image) -> bytes:
    return image_to_png_bytes(img.convert("RGBA"))


def test_is_pure_water_render_accepts_smooth_water_and_rejects_features():
    # Smooth teal-green open water (subtle variation)
    water = Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), (74, 114, 126))
    draw_w = ImageDraw.Draw(water)
    for y in range(0, QUADRANT_SIZE, 16):
        draw_w.line([(0, y), (QUADRANT_SIZE, y)], fill=(77, 117, 129), width=4)
    assert is_pure_water_render(_png(water)) is True

    # Thin bright bridge deck across water MUST be rejected
    with_bridge = water.copy()
    ImageDraw.Draw(with_bridge).line([(0, 120), (511, 240)], fill=(215, 215, 210), width=6)
    assert is_pure_water_render(_png(with_bridge)) is False

    # Warm building / sandy coastline patch MUST be rejected
    with_building = water.copy()
    ImageDraw.Draw(with_building).rectangle([200, 200, 230, 230], fill=(175, 130, 95))
    assert is_pure_water_render(_png(with_building)) is False

    # High-variance urban land MUST be rejected
    land = Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), (120, 125, 128))
    dl = ImageDraw.Draw(land)
    for x in range(0, QUADRANT_SIZE, 32):
        for y in range(0, QUADRANT_SIZE, 32):
            c = (155, 150, 145) if ((x + y) // 32) % 2 == 0 else (75, 80, 86)
            dl.rectangle([x, y, x + 28, y + 28], fill=c)
    assert is_pure_water_render(_png(land)) is False


def test_generate_pixel_water_quadrant_is_retro_aligned_and_deterministic():
    im1 = generate_pixel_water_quadrant(5, 7, size=512, pixel_size=2)
    im2 = generate_pixel_water_quadrant(5, 7, size=512, pixel_size=2)
    assert im1.size == (512, 512)
    assert im1.mode == "RGBA"
    assert im1.tobytes() == im2.tobytes()

    # Check 2x2 pixel-block alignment and exact palette membership
    pal_set = set(WATER_PALETTE)
    rgb = im1.convert("RGB")
    for y in range(0, 64, 2):
        for x in range(0, 64, 2):
            p = rgb.getpixel((x, y))
            assert p in pal_set
            assert rgb.getpixel((x + 1, y)) == p
            assert rgb.getpixel((x, y + 1)) == p
            assert rgb.getpixel((x + 1, y + 1)) == p

    # Adjacent quadrant seam color distribution should be continuous (no stark step)
    right = generate_pixel_water_quadrant(6, 7, size=512, pixel_size=2).convert("RGB")
    left_edge_r = [rgb.getpixel((511, y))[0] for y in range(0, 512, 2)]
    right_edge_r = [right.getpixel((0, y))[0] for y in range(0, 512, 2)]
    assert abs(sum(left_edge_r) - sum(right_edge_r)) / len(left_edge_r) < 10.0


def test_db_notes_detailed_stats_and_clear_procedural(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    render_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), (70, 110, 122)))
    gen_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), (42, 113, 125)))

    for qx, qy in [(0, 0), (1, 0), (2, 0), (-5, 1)]:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, render_blob)
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 0, 0, gen_blob)  # AI
    upsert_quadrant_generation(
        conn, SAMPLE_CONFIG, 1, 0, gen_blob, notes=PROCEDURAL_WATER_NOTE
    )
    conn.commit()

    # Existing get_stats contract must remain strictly unchanged
    assert get_stats(conn) == {"total": 4, "rendered": 4, "generated": 2}
    assert get_detailed_stats(conn) == {
        "total": 4,
        "rendered": 4,
        "generated": 2,
        "procedural_water": 1,
        "ai_generated": 1,
    }

    # Protected curated coord (-5, 1) must NOT be detected as pure water
    detected = detect_pure_water_quadrants(conn)
    assert (2, 0) in detected
    assert (-5, 1) not in detected

    # AI upsert overwrites and clears procedural_water note
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 1, 0, gen_blob)
    conn.commit()
    assert get_detailed_stats(conn)["procedural_water"] == 0
    assert get_detailed_stats(conn)["ai_generated"] == 2

    # Add procedural row and verify clean rollback
    upsert_quadrant_generation(
        conn, SAMPLE_CONFIG, 2, 0, gen_blob, notes=PROCEDURAL_WATER_NOTE
    )
    conn.commit()
    assert clear_procedural_water(conn) == 1
    assert get_quadrant(conn, 2, 0)[1] is None
    assert get_stats(conn)["generated"] == 2
    conn.close()


def test_auto_planner_curated_order_modes_and_done(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    blob = _png(Image.new("RGB", (64, 64), (80, 120, 130)))

    # Seed W4 and W5 quadrants; mark W4 already AI-generated -> planner must jump to W5
    w4_qx, w4_qy, w4_idx, _ = CURATED_W4_W13[0]
    w5_qx, w5_qy, w5_idx, _ = CURATED_W4_W13[1]
    for i in w4_idx:
        dx, dy = QUADRANT_OFFSETS[i]
        upsert_quadrant_render(conn, SAMPLE_CONFIG, w4_qx + dx, w4_qy + dy, blob)
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, w4_qx + dx, w4_qy + dy, blob)
    for i in w5_idx:
        dx, dy = QUADRANT_OFFSETS[i]
        upsert_quadrant_render(conn, SAMPLE_CONFIG, w5_qx + dx, w5_qy + dy, blob)
    conn.commit()

    p = plan_next_tile(conn, SAMPLE_CONFIG)
    assert p["done"] is False
    assert (p["qx"], p["qy"]) == (w5_qx, w5_qy)
    assert p["targets"] == ",".join(str(i) for i in w5_idx)

    # Mark W5 done and add a precision-zone 2x2 near Macau Airport (20, 30) -> precision-2quad
    for i in w5_idx:
        dx, dy = QUADRANT_OFFSETS[i]
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, w5_qx + dx, w5_qy + dy, blob)

    for dx, dy in QUADRANT_OFFSETS:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, 20 + dx, 30 + dy, blob)
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 20, 30, blob)
    conn.commit()

    p_prec = plan_next_tile(conn, SAMPLE_CONFIG)
    assert p_prec["done"] is False
    assert (p_prec["qx"], p_prec["qy"]) == (20, 30)
    assert p_prec["infill_mode"] == "precision-2quad"
    assert len(p_prec["target_indices"]) == 2

    # Mark Airport tile done; add non-precision 2x2 far out (16, 40) with 1 AI anchor -> fast-3quad-L
    for dx, dy in QUADRANT_OFFSETS:
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, 20 + dx, 30 + dy, blob)

    for dx, dy in QUADRANT_OFFSETS:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, 16 + dx, 40 + dy, blob)
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 16, 40, blob)
    conn.commit()

    p2 = plan_next_tile(conn, SAMPLE_CONFIG)
    assert p2["done"] is False
    assert (p2["qx"], p2["qy"]) == (16, 40)
    assert p2["infill_mode"] == "fast-3quad-L"
    assert p2["targets"] == "1,2,3"

    # Mark remaining cells generated -> done=True
    for dx, dy in QUADRANT_OFFSETS:
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, 16 + dx, 40 + dy, blob)
    conn.commit()
    assert plan_next_tile(conn, SAMPLE_CONFIG)["done"] is True
    conn.close()


def test_harmonize_water_quadrant_unifies_drift_and_preserves_structures():
    tile = Image.new("RGB", (512, 512), (38, 93, 114))  # Drifted dark Inner Harbour water
    draw = ImageDraw.Draw(tile)
    # Right half: drifted bright Sai Van water
    draw.rectangle([256, 0, 511, 511], fill=(63, 137, 145))
    # Warm beige building block containing a tiny 16x16 inland turquoise swimming pool
    draw.rectangle([180, 180, 320, 320], fill=(210, 190, 165))
    draw.rectangle([240, 240, 255, 255], fill=(65, 165, 175))
    # High-edge cyan glass skyscraper window grid (must remain untouched)
    for y in range(20, 100, 4):
        draw.rectangle([380, y, 440, y + 1], fill=(45, 130, 145))
        draw.rectangle([380, y + 2, 440, y + 3], fill=(15, 35, 45))

    out = harmonize_water_quadrant(tile, target_rgb=TARGET_WATER_RGB, strength=0.95)
    assert out.size == (512, 512)

    tr, tg, tb = TARGET_WATER_RGB
    left_px = out.getpixel((64, 64))
    right_px = out.getpixel((450, 400))
    for ch, tgt in zip(left_px, (tr, tg, tb)):
        assert abs(ch - tgt) <= 3, f"Left water drift not fixed: {left_px}"
    for ch, tgt in zip(right_px, (tr, tg, tb)):
        assert abs(ch - tgt) <= 3, f"Right water drift not fixed: {right_px}"

    # Outer border pixels (x=0, x=511, y=0, y=511) must also be harmonized with zero frame artifacts
    for bx, by in [(0, 64), (511, 400), (64, 0), (450, 511)]:
        bp = out.getpixel((bx, by))
        for ch, tgt in zip(bp, (tr, tg, tb)):
            assert abs(ch - tgt) <= 3, f"Border pixel ({bx},{by}) not harmonized: {bp}"

    # Beige building & tiny inland swimming pool remain untouched
    assert out.getpixel((200, 200)) == (210, 190, 165)
    assert out.getpixel((248, 248)) == (65, 165, 175)
    # High-edge cyan glass skyscraper mullions remain untouched
    assert out.getpixel((410, 24)) == (45, 130, 145)
    assert out.getpixel((410, 26)) == (15, 35, 45)


def test_auto_planner_option_b_macau_bridge_repair_after_peninsula(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    blob = _png(Image.new("RGB", (64, 64), (80, 120, 130)))

    # Seed one undone peninsula cell (0, 0) plus all curated Macau Bridge repair coords
    upsert_quadrant_render(conn, SAMPLE_CONFIG, 0, 0, blob)

    procedural_gap = {(16, 12), (16, 13), (16, 14), (16, 15), (15, 14)}
    raw_bridge = {(17, 11), (17, 12), (15, 15), (15, 16), (16, 16)}
    for qx, qy in procedural_gap:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
        upsert_quadrant_generation(
            conn, SAMPLE_CONFIG, qx, qy, blob, notes=PROCEDURAL_WATER_NOTE
        )
    for qx, qy in raw_bridge:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
    conn.commit()

    summary = get_status_summary(conn, SAMPLE_CONFIG)
    assert summary["remaining_by_phase"]["peninsula"] == 1
    assert summary["remaining_by_phase"]["bridges"] == len(procedural_gap) + len(raw_bridge)
    assert summary["remaining"] == 1 + len(procedural_gap) + len(raw_bridge)

    # Option B: peninsula MUST finish before Macau Bridge repair starts
    first = plan_next_tile(conn, SAMPLE_CONFIG)
    assert first["done"] is False
    assert first["phase"] == "peninsula"
    assert [0, 0] in first["target_coords"]

    # Once peninsula is done, B1 -> B2 -> B3 -> B4 -> B5 must execute in exact order,
    # overriding procedural_water on B2/B3/B4
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 0, 0, blob)
    conn.commit()

    expected = [
        (16, 11, "1,3"),
        (16, 12, "0,2"),
        (15, 13, "2,3"),
        (15, 14, "2,3"),
        (15, 15, "2,3"),
    ]
    assert len(CURATED_MACAU_BRIDGE_REPAIR) == len(expected)
    for exp_qx, exp_qy, exp_targets in expected:
        step = plan_next_tile(conn, SAMPLE_CONFIG)
        assert step["done"] is False
        assert step["phase"] == "bridges"
        assert (step["qx"], step["qy"], step["targets"]) == (exp_qx, exp_qy, exp_targets)
        assert step["infill_mode"] == "curated-2quad"
        for tx, ty in step["target_coords"]:
            upsert_quadrant_generation(conn, SAMPLE_CONFIG, tx, ty, blob)
        conn.commit()

    assert plan_next_tile(conn, SAMPLE_CONFIG)["done"] is True
    conn.close()


def test_auto_planner_zone_c_reclamation_and_modern_cotai_hints(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    blob = _png(Image.new("RGB", (64, 64), (80, 120, 130)))

    # Seed Zone C reclamation (qy=13) + Ocean Gardens shore (qy=14)
    procedural_zone_c = {(-6, 13), (-5, 13), (-4, 13), (-3, 13)}
    raw_zone_c = {(-7, 13), (-7, 14), (-6, 14), (-5, 14), (-4, 14), (-3, 14)}
    for qx, qy in procedural_zone_c:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
        upsert_quadrant_generation(
            conn, SAMPLE_CONFIG, qx, qy, blob, notes=PROCEDURAL_WATER_NOTE
        )
    for qx, qy in raw_zone_c:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
    conn.commit()

    summary = get_status_summary(conn, SAMPLE_CONFIG)
    assert summary["remaining_by_phase"]["taipa_cotai"] == len(procedural_zone_c) + len(raw_zone_c)

    expected_zone_c = [
        (-3, 13, "0,2"),
        (-4, 13, "0,2"),
        (-5, 13, "0,2"),
        (-6, 13, "0,2"),
        (-7, 13, "0,2"),
    ]
    assert len(CURATED_ZONE_C_RECLAMATION) == len(expected_zone_c)
    for exp_qx, exp_qy, exp_targets in expected_zone_c:
        step = plan_next_tile(conn, SAMPLE_CONFIG)
        assert step["done"] is False
        assert step["phase"] == "taipa_cotai"
        assert (step["qx"], step["qy"], step["targets"]) == (exp_qx, exp_qy, exp_targets)
        assert step["infill_mode"] == "curated-2quad"
        for tx, ty in step["target_coords"]:
            upsert_quadrant_generation(conn, SAMPLE_CONFIG, tx, ty, blob)
        conn.commit()

    # Seed Outdoor Performance Venue tile (8,30)-(9,31) with 1 AI anchor -> MUST force precision-2quad
    for qx, qy in [(8, 30), (9, 30), (8, 31), (9, 31)]:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 8, 31, blob)
    conn.commit()

    cotai_step = plan_next_tile(conn, SAMPLE_CONFIG)
    assert cotai_step["done"] is False
    assert cotai_step["phase"] == "taipa_cotai"
    assert cotai_step["infill_mode"] == "precision-2quad"
    assert "澳门户外表演区" in cotai_step["zone_hint"]
    conn.close()


def test_auto_planner_lcorner_zipper_prevents_blind_ai_seams(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    blob = _png(Image.new("RGB", (64, 64), (80, 120, 130)))

    # Real-world L-corner: (-6,-3), (-6,-2), (-6,-1), (-7,-1) already AI-generated;
    # (-7,-3) and (-7,-2) remain undone.
    for qx, qy in [(-6, -3), (-6, -2), (-6, -1), (-7, -1)]:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, qx, qy, blob)
    for qx, qy in [(-7, -3), (-7, -2)]:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
    conn.commit()

    # Must pick (-7,-2) as lcorner-1quad inside (-7,-2) window so (-6,-2) & (-7,-1) are both visible
    step1 = plan_next_tile(conn, SAMPLE_CONFIG)
    assert step1["done"] is False
    assert step1["infill_mode"] == "lcorner-1quad"
    assert (step1["qx"], step1["qy"]) == (-7, -2)
    assert step1["target_coords"] == [[-7, -2]]

    # Once (-7,-2) is done, (-7,-3) closes cleanly with zero blind AI edges
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, -7, -2, blob)
    conn.commit()
    step2 = plan_next_tile(conn, SAMPLE_CONFIG)
    assert step2["done"] is False
    assert step2["target_coords"] == [[-7, -3]]
    conn.close()


def test_seam_ops_half_quadrant_export_and_feathered_import_roundtrip(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    orig_colors = {
        (0, 0): (20, 40, 200),
        (1, 0): (60, 80, 190),
        (2, 0): (100, 110, 180),
        (0, 1): (180, 60, 40),
        (1, 1): (190, 90, 50),
        (2, 1): (200, 120, 60),
    }
    for (qx, qy), color in orig_colors.items():
        img = Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), color)
        blob = _png(img)
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, qx, qy, blob)
    conn.commit()
    conn.close()

    box = parse_box("128,352,896,672")
    tpl_path = tmp_path / "seam_tpl.png"
    info = export_seam_template(
        gen_dir=tmp_path,
        origin_qx=0.5,
        origin_qy=0.0,
        box=box,
        out_path=tpl_path,
        border_px=2,
    )
    assert info["affected_quadrants"] == [[0, 0], [1, 0], [2, 0], [0, 1], [1, 1], [2, 1]]
    tpl = Image.open(tpl_path).convert("RGB")
    assert tpl.size == (1024, 1024)
    # Red border strictly inside box edges
    assert tpl.getpixel((128, 512)) == (255, 0, 0)
    assert tpl.getpixel((895, 512)) == (255, 0, 0)
    assert tpl.getpixel((512, 352)) == (255, 0, 0)
    assert tpl.getpixel((512, 671)) == (255, 0, 0)

    # Import solid bright green repair with 12px feather
    green = (10, 220, 30)
    repair_path = tmp_path / "seam_fix.png"
    Image.new("RGB", (1024, 1024), green).save(repair_path)

    updated = import_seam_repair(
        gen_dir=tmp_path,
        origin_qx=0.5,
        origin_qy=0.0,
        box=box,
        image_path=repair_path,
        feather_px=12,
        config_path=None,
    )
    assert updated == [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)]

    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    try:
        q00 = Image.open(_png_io(get_quadrant(conn, 0, 0)[1])).convert("RGB")
        q10 = Image.open(_png_io(get_quadrant(conn, 1, 0)[1])).convert("RGB")
        q21 = Image.open(_png_io(get_quadrant(conn, 2, 1)[1])).convert("RGB")

        # Deep inside box (seam center across quads): exact green
        assert q00.getpixel((450, 500)) == green
        assert q10.getpixel((256, 500)) == green
        assert q21.getpixel((100, 10)) == green

        # Outside box: 100% bit-for-bit identical to original colors
        assert q00.getpixel((10, 100)) == orig_colors[(0, 0)]
        assert q00.getpixel((450, 100)) == orig_colors[(0, 0)]
        assert q10.getpixel((256, 100)) == orig_colors[(1, 0)]
        assert q21.getpixel((100, 400)) == orig_colors[(2, 1)]

        # Feather ramp (6px inward from top box edge y=352 in q10): smoothly blended
        blended = q10.getpixel((256, 357))
        assert orig_colors[(1, 0)][1] < blended[1] < green[1]
    finally:
        conn.close()


def _png_io(data: bytes | None):
    from io import BytesIO
    assert data is not None
    return BytesIO(data)


def test_seam_ops_preblend_vertical_removes_brightness_cliff():
    img = Image.new("RGB", (1024, 1024), (100, 130, 70))
    ImageDraw.Draw(img).rectangle([512, 0, 1023, 1023], fill=(130, 156, 94))

    out = preblend_seam_in_box(img, (320, 0, 704, 1024), seam_axis="vertical").convert("RGB")
    left_seam = out.getpixel((511, 500))
    right_seam = out.getpixel((512, 500))
    for lc, rc in zip(left_seam, right_seam):
        assert abs(lc - rc) <= 2, f"Vertical brightness cliff remained: {left_seam} vs {right_seam}"

    # Outer box anchors & outside pixels remain seamless with original colors
    for ch, orig in zip(out.getpixel((320, 500)), (100, 130, 70)):
        assert abs(ch - orig) <= 1
    for ch, orig in zip(out.getpixel((703, 500)), (130, 156, 94)):
        assert abs(ch - orig) <= 1
    assert out.getpixel((100, 500)) == (100, 130, 70)
    assert out.getpixel((900, 500)) == (130, 156, 94)


def test_seam_ops_export_box_source_render_uses_continuous_render_inside_box(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    render_color = (90, 120, 110)
    gen_top = (20, 40, 200)
    gen_bot = (200, 60, 40)
    render_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), render_color))
    top_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), gen_top))
    bot_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), gen_bot))

    for qx in (0, 1):
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, 0, render_blob)
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, qx, 0, top_blob)
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, 1, render_blob)
        upsert_quadrant_generation(conn, SAMPLE_CONFIG, qx, 1, bot_blob)
    conn.commit()
    conn.close()

    tpl_path = tmp_path / "seam_render_box.png"
    info = export_seam_template(
        gen_dir=tmp_path,
        origin_qx=0.0,
        origin_qy=0.0,
        box=(128, 352, 896, 672),
        out_path=tpl_path,
        border_px=2,
        box_source="render",
    )
    assert info["box_source"] == "render"
    tpl = Image.open(tpl_path).convert("RGB")
    # Inside box: continuous raw render color on both sides of y=512 (zero seam)
    assert tpl.getpixel((512, 500)) == render_color
    assert tpl.getpixel((512, 520)) == render_color
    # Outside box: preserved stylized generation anchors
    assert tpl.getpixel((512, 100)) == gen_top
    assert tpl.getpixel((512, 900)) == gen_bot


def test_export_next_template_harmonizes_anchor_water(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    raw_color = (90, 120, 110)
    raw_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), raw_color))
    tr_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), (55, 130, 140)))
    br_blob = _png(Image.new("RGB", (QUADRANT_SIZE, QUADRANT_SIZE), (38, 95, 112)))

    for dx, dy in QUADRANT_OFFSETS:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, dx, dy, raw_blob)
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 1, 0, tr_blob)
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 0, 1, br_blob)
    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 1, 1, br_blob)
    conn.commit()

    out_path = tmp_path / "next_harm.png"
    export_next_template(
        conn,
        {"qx": 0, "qy": 0, "target_indices": [0]},
        out_path,
        border_px=2,
    )
    conn.close()

    tpl = Image.open(out_path).convert("RGB")
    tr, tg, tb = TARGET_WATER_RGB
    for px in (tpl.getpixel((768, 256)), tpl.getpixel((768, 768))):
        for ch, tgt in zip(px, (tr, tg, tb)):
            assert abs(ch - tgt) <= 3, f"Anchor water not harmonized: {px}"
    # Target (0, 0) center stays raw render untouched
    assert tpl.getpixel((256, 256)) == raw_color


def test_auto_planner_optional_priority_queue(tmp_path: Path):
    _, conn = init_db(tmp_path, SAMPLE_CONFIG)
    blob = _png(Image.new("RGB", (64, 64), (80, 120, 130)))
    for qx, qy in [(0, 6), (1, 6), (5, 2)]:
        upsert_quadrant_render(conn, SAMPLE_CONFIG, qx, qy, blob)
    conn.commit()

    pq = [(-1, 5, [3], "User Box 1 Step 1"), (0, 5, [3], "User Box 1 Step 2")]
    p1 = plan_next_tile(conn, SAMPLE_CONFIG, priority_queue=pq)
    assert p1["done"] is False
    assert (p1["qx"], p1["qy"], p1["targets"]) == (-1, 5, "3")
    assert p1["infill_mode"] == "priority-1quad"

    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 0, 6, blob)
    conn.commit()
    p2 = plan_next_tile(conn, SAMPLE_CONFIG, priority_queue=pq)
    assert (p2["qx"], p2["qy"], p2["targets"]) == (0, 5, "3")

    upsert_quadrant_generation(conn, SAMPLE_CONFIG, 1, 6, blob)
    conn.commit()
    p3 = plan_next_tile(conn, SAMPLE_CONFIG, priority_queue=pq)
    assert p3["target_coords"] == [[5, 2]]
    conn.close()
