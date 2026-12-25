"""Pure-water quadrant detector and seamless procedural pixel-art ocean generator."""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import deque
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

from macao_iso.db import (
    get_detailed_stats,
    get_stored_config,
    open_db,
    upsert_quadrant_generation,
)
from macao_iso.geo import QUADRANT_SIZE, image_to_png_bytes, load_config
from macao_iso.stitch_preview import stitch_region

PROCEDURAL_WATER_NOTE = "procedural_water"

# Curated W4-W13 corridor quadrants strictly reserved for AI Omni-Infill
PROTECTED_COORDS: frozenset[tuple[int, int]] = frozenset(
    {
        (-5, 1),
        (-5, 2),
        (-5, 3),
        (-4, 3),
        (-5, 4),
        (-4, 4),
        (-5, 5),
        (-4, 5),
        (-6, 4),
        (-6, 5),
        (-6, 3),
        (-7, 4),
        (-7, 5),
        (-6, 1),
        (-6, 2),
        (-7, 1),
        (-7, 2),
        (-8, 1),
        (-8, 2),
        # Macau Bridge (澳氹第四条跨海大桥) southern span missing in pre-2024 Google imagery seam;
        # reserved for AI reconstruction during the `bridges` phase (Option B).
        (16, 12),
        (16, 13),
        (16, 14),
        (16, 15),
        (15, 14),
        # New Urban Zone C (新城 C 区, 32 ha reclaimed north of Ocean Gardens);
        # reserved for AI reconstruction during the `taipa_cotai` phase.
        (-6, 13),
        (-5, 13),
        (-4, 13),
        (-3, 13),
    }
)

# Canonical ocean/lake base RGB anchored to sampled AI pixel-art water (~RGB 42, 113, 125)
TARGET_WATER_RGB: tuple[int, int, int] = (42, 113, 125)
WATER_PALETTE: tuple[tuple[int, int, int], ...] = (
    (40, 110, 122),  # 0: subtle micro-trough (-2,-3,-3)
    (42, 113, 125),  # 1: canonical calm ocean base
    (44, 116, 128),  # 2: subtle micro-lift (+2,+3,+3)
    (55, 129, 140),  # 3: crisp 2px horizontal shimmer fleck
    (78, 152, 162),  # 4: sparse sunlit glint dot
)

# Classic 4x4 ordered Bayer matrix (0..15)
_BAYER_4X4: tuple[tuple[int, int, int, int], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)


def _iter_pixels(im: Image.Image) -> Any:
    if hasattr(im, "get_flattened_data"):
        return im.get_flattened_data()
    return im.getdata()


def is_pure_water_render(render_bytes: bytes) -> bool:
    """
    Strictly classify whether a raw 3D render quadrant contains only open water.

    Conservative thresholds protect narrow cross-harbour bridges, pylons, piers,
    boats, beaches, and runways from ever being misclassified as pure water.
    """
    if not render_bytes:
        return False

    im = Image.open(BytesIO(render_bytes)).convert("RGB")
    small = im.resize((128, 128), resample=Image.Resampling.BOX)

    st = ImageStat.Stat(small)
    mr, mg, mb = st.mean
    sr, sg, sb = st.stddev
    max_std = max(sr, sg, sb)

    # Water hue: teal/greenish-blue/olive sea, excluding dark asphalt, bright roofs, tan land
    if not (mg >= mr - 6.0 and mb >= mr - 24.0 and mr < 165.0 and mg > 60.0):
        return False
    if max_std > 8.5:
        return False

    edges = small.filter(ImageFilter.FIND_EDGES).crop((3, 3, 125, 125))
    edge_mean = sum(ImageStat.Stat(edges).mean) / 3.0
    edge_max = max(b[1] for b in edges.getextrema())
    if edge_mean > 3.5 or edge_max > 40:
        return False

    # Reject if ANY pixel looks like a bright bridge deck/pylon/foam, warm shore, or roof
    for r, g, b in _iter_pixels(small):
        if max(r, g, b) > 195 or (r - b) > 25 or (r - g) > 18:
            return False

    return True


def _hash2(x: int, y: int) -> int:
    """Deterministic 32-bit integer hash for tile-seamless glint/ripple placement."""
    n = (x * 374761393 + y * 668265263) & 0xFFFFFFFF
    n = ((n ^ (n >> 13)) * 1274126177) & 0xFFFFFFFF
    return (n ^ (n >> 16)) & 0xFFFFFFFF


def generate_pixel_water_quadrant(
    qx: int,
    qy: int,
    size: int = QUADRANT_SIZE,
    pixel_size: int = 2,
) -> Image.Image:
    """
    Generate a crisp retro pixel-art ocean quadrant aligned to global world coords.

    Because every pixel derives purely from global logical coordinates (gx, gy),
    adjacent quadrants tile 100% seamlessly with zero grid borders.
    """
    if pixel_size < 1 or size % pixel_size != 0:
        raise ValueError(f"size ({size}) must be a positive multiple of pixel_size ({pixel_size})")

    grid_w = size // pixel_size
    gx0 = qx * grid_w
    gy0 = qy * grid_w

    # Blob-free calm ocean: micro-dithered +/-3 RGB variation around TARGET_WATER_RGB
    # plus hash-jittered short horizontal 2px shimmer flecks (zero macro oval patterns).
    pal_bytes = tuple(bytes(c) for c in WATER_PALETTE)
    buf = bytearray(grid_w * grid_w * 3)
    pos = 0

    for y in range(grid_w):
        gy = gy0 + y
        bayer_row = _BAYER_4X4[gy & 3]
        glint_row = (gy & 1) == 0

        for x in range(grid_w):
            gx = gx0 + x
            # Deterministic fine-scale hash ripple in [-1, 1] (zero large repeating ovals)
            micro_h = _hash2(gx >> 2, gy >> 1)
            micro = ((micro_h & 15) / 15.0) * 2.0 - 1.0
            dither = (bayer_row[gx & 3] / 16.0) - 0.5
            v = micro * 0.45 + dither * 0.55

            if v < -0.52:
                idx = 0
            elif v < 0.52:
                idx = 1
            else:
                idx = 2

            # Short scattered horizontal shimmer dashes inside jittered 18x12 world cells
            cell_x = gx // 18
            cell_y = gy // 12
            h = _hash2(cell_x, cell_y)
            if (h & 7) < 3:  # ~37% of cells carry one gentle crest fleck
                fx = (h >> 4) % 12
                fy = (h >> 9) % 12
                dash_len = 2 + ((h >> 14) & 3)  # 2..5 logical px wide (4..10 screen px)
                lx = gx % 18
                ly = gy % 12
                if ly == fy and fx <= lx < fx + dash_len:
                    idx = 3
                    if glint_row and lx == fx + (dash_len >> 1) and ((h >> 18) & 15) == 0:
                        idx = 4

            rgb = pal_bytes[idx]
            buf[pos] = rgb[0]
            buf[pos + 1] = rgb[1]
            buf[pos + 2] = rgb[2]
            pos += 3

    low = Image.frombytes("RGB", (grid_w, grid_w), bytes(buf))
    if pixel_size > 1:
        low = low.resize((size, size), resample=Image.Resampling.NEAREST)
    return low.convert("RGBA")


def _is_strict_water_rgb(r: int, g: int, b: int) -> bool:
    return g >= r + 15 and b >= r + 20 and b >= g - 5 and r < 125 and g < 190 and b < 200


def _is_relaxed_water_rgb(r: int, g: int, b: int) -> bool:
    return g >= r + 10 and b >= r + 16 and b >= g - 8 and r < 140 and g < 200 and b < 210


def _pad_replicate(im: Image.Image, pad: int) -> Image.Image:
    """Replicate edge pixels outward by `pad` px on all 4 sides to prevent filter border artifacts."""
    w, h = im.size
    out = Image.new(im.mode, (w + 2 * pad, h + 2 * pad))
    out.paste(im, (pad, pad))
    # Top & bottom strips
    out.paste(im.crop((0, 0, w, 1)).resize((w, pad), Image.Resampling.NEAREST), (pad, 0))
    out.paste(im.crop((0, h - 1, w, h)).resize((w, pad), Image.Resampling.NEAREST), (pad, h + pad))
    # Left & right strips (spanning full padded height so corners fill cleanly)
    out.paste(out.crop((pad, 0, pad + 1, h + 2 * pad)).resize((pad, h + 2 * pad), Image.Resampling.NEAREST), (0, 0))
    out.paste(
        out.crop((w + pad - 1, 0, w + pad, h + 2 * pad)).resize((pad, h + 2 * pad), Image.Resampling.NEAREST),
        (w + pad, 0),
    )
    return out


def harmonize_water_quadrant(
    img: Image.Image,
    target_rgb: tuple[int, int, int] = TARGET_WATER_RGB,
    strength: float = 1.0,
    detail_keep: float = 0.45,
) -> Image.Image:
    """
    Pull low-frequency ocean/lake/river water color drift onto `target_rgb`
    with zero quadrant-border frame artifacts, while preserving gentle ripples,
    boat wakes, tower reflections, cyan glass facades, trees, and tiny pools.
    """
    rgb = img.convert("RGB")
    w, h = rgb.size
    sz = 128

    # Border-safe morphological local range (MaxFilter(5) - MinFilter(5)) replaces FIND_EDGES
    # so quadrant edges never spike to 255 and rippled water is never false-rejected.
    luma = rgb.convert("L")
    luma_pad = _pad_replicate(luma, 4)
    hi_range_pad = ImageChops.subtract(
        luma_pad.filter(ImageFilter.MaxFilter(5)),
        luma_pad.filter(ImageFilter.MinFilter(5)),
    )
    hi_range = hi_range_pad.crop((4, 4, w + 4, h + 4))
    luma.close()
    luma_pad.close()
    hi_range_pad.close()

    k = max(3, (max(w, h) // sz) | 1)
    kp = k // 2 + 1
    hr_pad = _pad_replicate(hi_range, kp)
    hr_pooled = hr_pad.filter(ImageFilter.MaxFilter(k)).crop((kp, kp, w + kp, h + kp))
    hi_range_px = list(_iter_pixels(hr_pooled.resize((sz, sz), resample=Image.Resampling.NEAREST)))
    hi_range.close()
    hr_pad.close()
    hr_pooled.close()

    small = rgb.resize((sz, sz), resample=Image.Resampling.BOX)
    small_px = list(_iter_pixels(small))

    n = sz * sz
    raw_bytes = bytearray(n)
    relaxed_mask = bytearray(n)
    for i, (r, g, b) in enumerate(small_px):
        hr = hi_range_px[i]
        if _is_relaxed_water_rgb(r, g, b) and hr <= 75:
            relaxed_mask[i] = 1
            if _is_strict_water_rgb(r, g, b) and hr <= 68:
                raw_bytes[i] = 255

    # Border-replicated morphological opening preserves narrow coastal strips touching tile edges
    raw_img = Image.frombytes("L", (sz, sz), bytes(raw_bytes))
    raw_pad = _pad_replicate(raw_img, 2)
    opened_img = raw_pad.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3)).crop((2, 2, sz + 2, sz + 2))
    opened_px = list(_iter_pixels(opened_img))
    raw_img.close()
    raw_pad.close()
    opened_img.close()

    # Connected-component filter: keep bodies >= 100 px, or edge-touching slivers >= 12 px
    visited = bytearray(n)
    kept_bytes = bytearray(n)
    kept_count = 0
    for start in range(n):
        if not opened_px[start] or visited[start]:
            continue
        q: deque[int] = deque([start])
        visited[start] = 1
        comp: list[int] = []
        touches_edge = False
        while q:
            idx = q.popleft()
            comp.append(idx)
            y, x = divmod(idx, sz)
            if x == 0 or y == 0 or x == sz - 1 or y == sz - 1:
                touches_edge = True
            if x > 0 and opened_px[idx - 1] and not visited[idx - 1]:
                visited[idx - 1] = 1
                q.append(idx - 1)
            if x < sz - 1 and opened_px[idx + 1] and not visited[idx + 1]:
                visited[idx + 1] = 1
                q.append(idx + 1)
            if y > 0 and opened_px[idx - sz] and not visited[idx - sz]:
                visited[idx - sz] = 1
                q.append(idx - sz)
            if y < sz - 1 and opened_px[idx + sz] and not visited[idx + sz]:
                visited[idx + sz] = 1
                q.append(idx + sz)
        if len(comp) >= 100 or (len(comp) >= 12 and touches_edge):
            for idx in comp:
                kept_bytes[idx] = 255
            kept_count += len(comp)

    if kept_count < 12:
        small.close()
        return rgb

    # Border-padded normalized low-frequency water color field (GaussianBlur radius=10)
    mask_f = Image.frombytes("L", (sz, sz), bytes(kept_bytes))
    pad_b = 20
    mask_pad = _pad_replicate(mask_f, pad_b)
    mask_blur_px = list(
        _iter_pixels(mask_pad.filter(ImageFilter.GaussianBlur(radius=10)).crop((pad_b, pad_b, sz + pad_b, sz + pad_b)))
    )
    mask_pad.close()

    blurred_ch: list[list[int]] = []
    for ch_idx in range(3):
        ch_masked = bytearray(small_px[i][ch_idx] if kept_bytes[i] else 0 for i in range(n))
        ch_img = Image.frombytes("L", (sz, sz), bytes(ch_masked))
        ch_pad = _pad_replicate(ch_img, pad_b)
        blurred_ch.append(
            list(_iter_pixels(ch_pad.filter(ImageFilter.GaussianBlur(radius=10)).crop((pad_b, pad_b, sz + pad_b, sz + pad_b))))
        )
        ch_img.close()
        ch_pad.close()

    # Border-padded feathered application mask strictly gated to relaxed water hue pixels
    m_pad2 = _pad_replicate(mask_f, 2)
    dilated_px = list(_iter_pixels(m_pad2.filter(ImageFilter.MaxFilter(3)).crop((2, 2, sz + 2, sz + 2))))
    m_pad2.close()
    mask_f.close()

    app_bytes = bytearray(255 if (dilated_px[i] and relaxed_mask[i]) else 0 for i in range(n))
    app_img = Image.frombytes("L", (sz, sz), bytes(app_bytes))
    app_pad = _pad_replicate(app_img, 4)
    soft_raw = list(
        _iter_pixels(app_pad.filter(ImageFilter.GaussianBlur(radius=1.5)).crop((4, 4, sz + 4, sz + 4)))
    )
    app_img.close()
    app_pad.close()

    soft_bytes = bytearray(soft_raw[i] if relaxed_mask[i] else 0 for i in range(n))
    if strength < 1.0:
        s_clamped = max(0.0, float(strength))
        for i in range(n):
            if soft_bytes[i]:
                soft_bytes[i] = min(255, int(round(soft_bytes[i] * s_clamped)))

    # Build normalized low-frequency RGB image at 128x128 for C-speed full-res composite
    l_buf = bytearray(n * 3)
    br, bg, bb = blurred_ch
    for i in range(n):
        o = i * 3
        mb = mask_blur_px[i]
        if relaxed_mask[i] and mb > 0:
            inv_mb = 255.0 / mb
            l_buf[o] = max(0, min(255, int(round(br[i] * inv_mb))))
            l_buf[o + 1] = max(0, min(255, int(round(bg[i] * inv_mb))))
            l_buf[o + 2] = max(0, min(255, int(round(bb[i] * inv_mb))))
        else:
            sr, sg, sb = small_px[i]
            l_buf[o] = sr
            l_buf[o + 1] = sg
            l_buf[o + 2] = sb

    small.close()
    l_up = Image.frombytes("RGB", (sz, sz), bytes(l_buf)).resize(rgb.size, resample=Image.Resampling.BILINEAR)
    soft_up = Image.frombytes("L", (sz, sz), bytes(soft_bytes)).resize(rgb.size, resample=Image.Resampling.BILINEAR)
    t_img = Image.new("RGB", rgb.size, target_rgb)

    dk = max(0.0, min(1.0, float(detail_keep)))
    lut = [int(round(v * dk)) for v in range(256)] * 3
    w_pos = ImageChops.subtract(rgb, l_up).point(lut)
    w_neg = ImageChops.subtract(l_up, rgb).point(lut)
    harmonized_water = ImageChops.subtract(ImageChops.add(t_img, w_pos), w_neg)
    out = Image.composite(harmonized_water, rgb, soft_up)

    l_up.close()
    soft_up.close()
    t_img.close()
    w_pos.close()
    w_neg.close()
    harmonized_water.close()
    return out


def detect_pure_water_quadrants(
    conn: sqlite3.Connection,
) -> list[tuple[int, int]]:
    """Return sorted list of ungenerated pure-water quadrants outside PROTECTED_COORDS."""
    rows = conn.execute(
        """
        SELECT quadrant_x, quadrant_y, render
        FROM quadrants
        WHERE generation IS NULL AND render IS NOT NULL
        ORDER BY quadrant_y, quadrant_x
        """
    ).fetchall()

    detected: list[tuple[int, int]] = []
    for row in rows:
        qx = int(row["quadrant_x"])
        qy = int(row["quadrant_y"])
        if (qx, qy) in PROTECTED_COORDS:
            continue
        if is_pure_water_render(row["render"]):
            detected.append((qx, qy))
    return detected


def clear_procedural_water(conn: sqlite3.Connection) -> int:
    """Clear previously generated procedural water rows so they can be rolled back cleanly."""
    cur = conn.execute(
        """
        UPDATE quadrants
        SET generation = NULL, notes = NULL
        WHERE notes = ?
        """,
        (PROCEDURAL_WATER_NOTE,),
    )
    conn.commit()
    return int(cur.rowcount or 0)


def apply_procedural_water(
    conn: sqlite3.Connection,
    config: dict[str, Any],
    coords: list[tuple[int, int]],
    pixel_size: int = 2,
) -> int:
    """Write seamless procedural pixel-art water into ungenerated quadrants."""
    written = 0
    for qx, qy in coords:
        # Guard against overwriting any already-generated quadrant
        row = conn.execute(
            "SELECT generation FROM quadrants WHERE quadrant_x = ? AND quadrant_y = ?",
            (qx, qy),
        ).fetchone()
        if row is None or row["generation"] is not None:
            continue
        img = generate_pixel_water_quadrant(
            qx, qy, size=QUADRANT_SIZE, pixel_size=pixel_size
        )
        upsert_quadrant_generation(
            conn,
            config,
            qx,
            qy,
            image_to_png_bytes(img),
            notes=PROCEDURAL_WATER_NOTE,
        )
        written += 1
    conn.commit()
    return written


def build_water_mask_preview(
    conn: sqlite3.Connection,
    coords: list[tuple[int, int]],
    scale: float = 0.15,
) -> Image.Image:
    """Render a full-map preview highlighting detected pure-water quadrants in cyan."""
    row = conn.execute(
        "SELECT MIN(quadrant_x), MIN(quadrant_y), MAX(quadrant_x), MAX(quadrant_y) FROM quadrants"
    ).fetchone()
    bounds = (int(row[0]), int(row[1]), int(row[2]), int(row[3]))
    x_min, y_min, _, _ = bounds
    cell_px = max(1, int(round(QUADRANT_SIZE * scale)))

    base = stitch_region(conn, layer="hybrid", scale=scale, bounds=bounds)
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    for qx, qy in coords:
        x0 = (qx - x_min) * cell_px
        y0 = (qy - y_min) * cell_px
        x1 = x0 + cell_px - 1
        y1 = y0 + cell_px - 1
        draw.rectangle([x0, y0, x1, y1], fill=(0, 235, 255, 95), outline=(0, 255, 255, 230), width=2)

    return Image.alpha_composite(base, overlay)


def build_water_sample_tile(pixel_size: int = 2) -> Image.Image:
    """Stitch a 2x2 sample tile (1024x1024) of adjacent procedural water quadrants."""
    canvas = Image.new("RGBA", (QUADRANT_SIZE * 2, QUADRANT_SIZE * 2))
    for dy in range(2):
        for dx in range(2):
            tile = generate_pixel_water_quadrant(
                10 + dx, 10 + dy, size=QUADRANT_SIZE, pixel_size=pixel_size
            )
            canvas.paste(tile, (dx * QUADRANT_SIZE, dy * QUADRANT_SIZE))
    return canvas


def main() -> None:
    parser = argparse.ArgumentParser(
        description="检测纯海面象限并生成无缝 2px 复古像素海面。"
    )
    parser.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    parser.add_argument("--config", type=Path, default=Path("macao_config.json"))
    parser.add_argument("--dry-run", action="store_true", help="仅检测统计，不写数据库（默认）")
    parser.add_argument("--apply", action="store_true", help="写入纯海面像素图到 quadrants.db")
    parser.add_argument("--clear-procedural", action="store_true", help="回滚清理 procedural_water 象限")
    parser.add_argument("--pixel-size", type=int, default=2)
    parser.add_argument("--preview-out", type=Path, default=None)
    parser.add_argument("--sample-out", type=Path, default=None)
    args = parser.parse_args()

    conn = open_db(args.gen_dir)
    try:
        config = get_stored_config(conn) or load_config(args.config)
        before = get_detailed_stats(conn)

        if args.clear_procedural:
            removed = clear_procedural_water(conn)
            after = get_detailed_stats(conn)
            print(json.dumps({"action": "clear_procedural", "removed": removed, "before": before, "after": after}, ensure_ascii=False, indent=2))
            return

        detected = detect_pure_water_quadrants(conn)

        if args.preview_out is not None:
            args.preview_out.parent.mkdir(parents=True, exist_ok=True)
            preview = build_water_mask_preview(conn, detected, scale=0.15)
            preview.save(args.preview_out, format="PNG")
            print(f"🖼️ 已保存海面掩码预览: {args.preview_out} ({preview.width}x{preview.height} px)")

        if args.sample_out is not None:
            args.sample_out.parent.mkdir(parents=True, exist_ok=True)
            sample = build_water_sample_tile(pixel_size=args.pixel_size)
            sample.save(args.sample_out, format="PNG")
            print(f"🌊 已保存 2×2 无缝海面样本: {args.sample_out} ({sample.width}x{sample.height} px)")

        if args.apply:
            written = apply_procedural_water(conn, config, detected, pixel_size=args.pixel_size)
            after = get_detailed_stats(conn)
            print(
                json.dumps(
                    {
                        "action": "apply",
                        "detected": len(detected),
                        "written": written,
                        "before": before,
                        "after": after,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            xs = [c[0] for c in detected]
            ys = [c[1] for c in detected]
            bounds = [min(xs), min(ys), max(xs), max(ys)] if detected else None
            print(
                json.dumps(
                    {
                        "action": "dry_run",
                        "detected": len(detected),
                        "bounds": bounds,
                        "before": before,
                        "sample_coords": detected[:12],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
    finally:
        conn.close()


if __name__ == "__main__":
    main()
