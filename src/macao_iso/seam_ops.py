"""Half-quadrant seam-straddle Omni-Infill template exporter and feathered lossless-outside importer."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from macao_iso.db import get_stored_config, open_db, upsert_quadrant_generation
from macao_iso.geo import (
    DEFAULT_BG_COLOR,
    INFILL_BORDER_COLOR,
    QUADRANT_SIZE,
    image_to_png_bytes,
    load_config,
    png_bytes_to_image,
)

CANVAS_SIZE = QUADRANT_SIZE * 2


def parse_box(spec: str) -> tuple[int, int, int, int]:
    """Parse 'x0,y0,x1,y1' into validated pixel coordinates inside [0..CANVAS_SIZE]."""
    parts = [p.strip() for p in spec.split(",")]
    if len(parts) != 4:
        raise ValueError(f"Expected 4 comma-separated integers for box, got: {spec!r}")
    x0, y0, x1, y1 = (int(p) for p in parts)
    if not (0 <= x0 < x1 <= CANVAS_SIZE and 0 <= y0 < y1 <= CANVAS_SIZE):
        raise ValueError(
            f"Box {(x0, y0, x1, y1)} out of bounds for {CANVAS_SIZE}x{CANVAS_SIZE} canvas"
        )
    return (x0, y0, x1, y1)


def _origin_to_global_px(origin_qx: float, origin_qy: float) -> tuple[int, int]:
    gx0 = int(round(origin_qx * QUADRANT_SIZE))
    gy0 = int(round(origin_qy * QUADRANT_SIZE))
    return gx0, gy0


def _overlapping_quadrants(
    gx0: int, gy0: int, width: int, height: int
) -> list[tuple[int, int]]:
    """Enumerate all integer (qx, qy) quadrants intersecting [gx0..gx0+width) x [gy0..gy0+height)."""
    qxmin = math.floor(gx0 / QUADRANT_SIZE)
    qxmax = math.floor((gx0 + width - 1) / QUADRANT_SIZE)
    qymin = math.floor(gy0 / QUADRANT_SIZE)
    qymax = math.floor((gy0 + height - 1) / QUADRANT_SIZE)
    return [
        (qx, qy)
        for qy in range(qymin, qymax + 1)
        for qx in range(qxmin, qxmax + 1)
    ]


def compose_window_from_db(
    conn: Any,
    origin_qx: float,
    origin_qy: float,
    size: int = CANVAS_SIZE,
    layer: str = "generation",
) -> Image.Image:
    """Stitch an exact size x size RGBA window starting at (origin_qx, origin_qy) from DB."""
    if layer not in ("generation", "render"):
        raise ValueError(f"Unsupported layer: {layer!r}")
    gx0, gy0 = _origin_to_global_px(origin_qx, origin_qy)
    canvas = Image.new("RGBA", (size, size), DEFAULT_BG_COLOR)

    for qx, qy in _overlapping_quadrants(gx0, gy0, size, size):
        row = conn.execute(
            "SELECT render, generation FROM quadrants WHERE quadrant_x = ? AND quadrant_y = ?",
            (qx, qy),
        ).fetchone()
        if not row:
            continue
        if layer == "render":
            blob = row["render"] if row["render"] is not None else row["generation"]
        else:
            blob = row["generation"] if row["generation"] is not None else row["render"]
        if blob is None:
            continue

        quad_img = png_bytes_to_image(blob)
        if quad_img.size != (QUADRANT_SIZE, QUADRANT_SIZE):
            quad_img = quad_img.resize(
                (QUADRANT_SIZE, QUADRANT_SIZE), resample=Image.Resampling.LANCZOS
            )

        qpx0 = qx * QUADRANT_SIZE
        qpy0 = qy * QUADRANT_SIZE
        ix0 = max(gx0, qpx0)
        iy0 = max(gy0, qpy0)
        ix1 = min(gx0 + size, qpx0 + QUADRANT_SIZE)
        iy1 = min(gy0 + size, qpy0 + QUADRANT_SIZE)
        if ix1 <= ix0 or iy1 <= iy0:
            continue

        crop = quad_img.crop((ix0 - qpx0, iy0 - qpy0, ix1 - qpx0, iy1 - qpy0))
        canvas.paste(crop, (ix0 - gx0, iy0 - gy0))

    return canvas


def preblend_seam_in_box(
    base_img: Image.Image,
    box: tuple[int, int, int, int],
    seam_axis: str = "none",
    sample_px: int = 36,
    max_shift: float = 28.0,
) -> Image.Image:
    """
    Smooth low-frequency cross-seam brightness/color cliffs strictly inside `box`
    before handing the template to Gemini so the model does not echo the old step.
    """
    if seam_axis == "none":
        return base_img
    if seam_axis not in ("vertical", "horizontal"):
        raise ValueError(f"Unsupported seam_axis: {seam_axis!r}")

    out = base_img.convert("RGBA").copy()
    x0, y0, x1, y1 = box
    px = out.load()

    def _clamp_u8(v: float) -> int:
        if v < 0.0:
            return 0
        if v > 255.0:
            return 255
        return int(round(v))

    def _clamp_shift(v: float) -> float:
        return -max_shift if v < -max_shift else (max_shift if v > max_shift else v)

    smooth_r = 24
    if seam_axis == "vertical":
        cx = (x0 + x1) // 2
        if cx <= x0 or cx >= x1:
            return out
        raw_d: list[tuple[float, float, float]] = []
        for y in range(y0, y1):
            lx0 = max(x0, cx - sample_px)
            rx1 = min(x1, cx + sample_px)
            lc = max(1, cx - lx0)
            rc = max(1, rx1 - cx)
            lr = lg = lb = rr = rg = rb = 0.0
            for x in range(lx0, cx):
                r, g, b, _ = px[x, y]
                lr += r
                lg += g
                lb += b
            for x in range(cx, rx1):
                r, g, b, _ = px[x, y]
                rr += r
                rg += g
                rb += b
            raw_d.append((rr / rc - lr / lc, rg / rc - lg / lc, rb / rc - lb / lc))

        h = y1 - y0
        l_span = max(1, cx - x0)
        r_span = max(1, (x1 - 1) - cx)
        for i in range(h):
            s0 = max(0, i - smooth_r)
            s1 = min(h, i + smooth_r + 1)
            cnt = s1 - s0
            dr = _clamp_shift(sum(raw_d[k][0] for k in range(s0, s1)) / cnt)
            dg = _clamp_shift(sum(raw_d[k][1] for k in range(s0, s1)) / cnt)
            db = _clamp_shift(sum(raw_d[k][2] for k in range(s0, s1)) / cnt)
            y = y0 + i
            for x in range(x0, cx):
                t = 0.5 * ((x - x0) / l_span)
                r, g, b, a = px[x, y]
                px[x, y] = (
                    _clamp_u8(r + t * dr),
                    _clamp_u8(g + t * dg),
                    _clamp_u8(b + t * db),
                    a,
                )
            for x in range(cx, x1):
                t = 0.5 * (((x1 - 1) - x) / r_span)
                r, g, b, a = px[x, y]
                px[x, y] = (
                    _clamp_u8(r - t * dr),
                    _clamp_u8(g - t * dg),
                    _clamp_u8(b - t * db),
                    a,
                )
    else:
        cy = (y0 + y1) // 2
        if cy <= y0 or cy >= y1:
            return out
        raw_d = []
        for x in range(x0, x1):
            ty0 = max(y0, cy - sample_px)
            by1 = min(y1, cy + sample_px)
            tc = max(1, cy - ty0)
            bc = max(1, by1 - cy)
            tr = tg = tb = br = bg = bb = 0.0
            for y in range(ty0, cy):
                r, g, b, _ = px[x, y]
                tr += r
                tg += g
                tb += b
            for y in range(cy, by1):
                r, g, b, _ = px[x, y]
                br += r
                bg += g
                bb += b
            raw_d.append((br / bc - tr / tc, bg / bc - tg / tc, bb / bc - tb / tc))

        w = x1 - x0
        t_span = max(1, cy - y0)
        b_span = max(1, (y1 - 1) - cy)
        for i in range(w):
            s0 = max(0, i - smooth_r)
            s1 = min(w, i + smooth_r + 1)
            cnt = s1 - s0
            dr = _clamp_shift(sum(raw_d[k][0] for k in range(s0, s1)) / cnt)
            dg = _clamp_shift(sum(raw_d[k][1] for k in range(s0, s1)) / cnt)
            db = _clamp_shift(sum(raw_d[k][2] for k in range(s0, s1)) / cnt)
            x = x0 + i
            for y in range(y0, cy):
                t = 0.5 * ((y - y0) / t_span)
                r, g, b, a = px[x, y]
                px[x, y] = (
                    _clamp_u8(r + t * dr),
                    _clamp_u8(g + t * dg),
                    _clamp_u8(b + t * db),
                    a,
                )
            for y in range(cy, y1):
                t = 0.5 * (((y1 - 1) - y) / b_span)
                r, g, b, a = px[x, y]
                px[x, y] = (
                    _clamp_u8(r - t * dr),
                    _clamp_u8(g - t * dg),
                    _clamp_u8(b - t * db),
                    a,
                )

    return out


def build_seam_template(
    base_img: Image.Image,
    box: tuple[int, int, int, int],
    border_px: int = 2,
) -> Image.Image:
    """Draw a closed #FF0000 border strictly inside `box` on a copy of `base_img`."""
    x0, y0, x1, y1 = box
    out = base_img.convert("RGBA").copy()
    if border_px > 0:
        draw = ImageDraw.Draw(out)
        draw.rectangle([x0, y0, x1 - 1, y0 + border_px - 1], fill=INFILL_BORDER_COLOR)
        draw.rectangle([x0, y1 - border_px, x1 - 1, y1 - 1], fill=INFILL_BORDER_COLOR)
        draw.rectangle([x0, y0, x0 + border_px - 1, y1 - 1], fill=INFILL_BORDER_COLOR)
        draw.rectangle([x1 - border_px, y0, x1 - 1, y1 - 1], fill=INFILL_BORDER_COLOR)
    return out


def build_feathered_box_mask(
    size: int,
    box: tuple[int, int, int, int],
    feather_px: int = 12,
) -> Image.Image:
    """
    Create an 'L' mask: 0 outside `box`, 255 deep inside, linear ramp across `feather_px`
    inward from every internal edge while keeping flush canvas edges at 255.
    """
    x0, y0, x1, y1 = box
    f = max(0, int(feather_px))
    ramp_left = x0 > 0 and f > 0
    ramp_right = x1 < size and f > 0
    ramp_top = y0 > 0 and f > 0
    ramp_bottom = y1 < size and f > 0

    buf = bytearray(size * size)
    row_w = bytearray(x1 - x0)

    # Precompute horizontal weights once
    for i, x in enumerate(range(x0, x1)):
        w = 1.0
        if ramp_left:
            d = x - x0
            if d < f:
                w = min(w, (d + 1) / float(f + 1))
        if ramp_right:
            d = (x1 - 1) - x
            if d < f:
                w = min(w, (d + 1) / float(f + 1))
        row_w[i] = int(round(w * 255.0))

    for y in range(y0, y1):
        wy = 1.0
        if ramp_top:
            d = y - y0
            if d < f:
                wy = min(wy, (d + 1) / float(f + 1))
        if ramp_bottom:
            d = (y1 - 1) - y
            if d < f:
                wy = min(wy, (d + 1) / float(f + 1))

        base_idx = y * size + x0
        if wy >= 1.0:
            buf[base_idx : base_idx + (x1 - x0)] = row_w
        else:
            for i, wx in enumerate(row_w):
                buf[base_idx + i] = int(round(wx * wy))

    return Image.frombytes("L", (size, size), bytes(buf))


def export_seam_template(
    gen_dir: Path,
    origin_qx: float,
    origin_qy: float,
    box: tuple[int, int, int, int],
    out_path: Path,
    border_px: int = 2,
    preblend_seam: str = "none",
    box_source: str = "generation",
) -> dict[str, Any]:
    """Export a 1024x1024 seam-straddle red-box template from DB."""
    if box_source not in ("generation", "render"):
        raise ValueError(f"Unsupported box_source: {box_source!r}")
    gx0, gy0 = _origin_to_global_px(origin_qx, origin_qy)
    x0, y0, x1, y1 = box
    conn = open_db(gen_dir)
    try:
        base_img = compose_window_from_db(
            conn, origin_qx, origin_qy, size=CANVAS_SIZE, layer="generation"
        )
        if box_source == "render":
            render_img = compose_window_from_db(
                conn, origin_qx, origin_qy, size=CANVAS_SIZE, layer="render"
            )
            prepped = base_img.copy()
            prepped.paste(render_img.crop(box), (x0, y0))
        else:
            prepped = preblend_seam_in_box(base_img, box=box, seam_axis=preblend_seam)
    finally:
        conn.close()

    tpl = build_seam_template(prepped, box=box, border_px=border_px)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tpl.save(out_path, format="PNG")

    affected = _overlapping_quadrants(gx0 + x0, gy0 + y0, x1 - x0, y1 - y0)
    return {
        "origin_qx": origin_qx,
        "origin_qy": origin_qy,
        "box": list(box),
        "border_px": border_px,
        "preblend_seam": preblend_seam,
        "box_source": box_source,
        "affected_quadrants": [list(c) for c in affected],
        "template_path": str(out_path.resolve()),
    }


def import_seam_repair(
    gen_dir: Path,
    origin_qx: float,
    origin_qy: float,
    box: tuple[int, int, int, int],
    image_path: Path,
    feather_px: int = 12,
    config_path: Path | None = None,
) -> list[tuple[int, int]]:
    """
    Composite a repaired 1024x1024 seam image into DB using a feathered box mask so
    pixels outside `box` remain bit-for-bit identical to original quadrant generations.
    """
    if not image_path.exists():
        raise FileNotFoundError(f"Repair image not found: {image_path}")

    gen_img = Image.open(image_path).convert("RGBA")
    if gen_img.size != (CANVAS_SIZE, CANVAS_SIZE):
        gen_img = gen_img.resize((CANVAS_SIZE, CANVAS_SIZE), resample=Image.Resampling.LANCZOS)

    gx0, gy0 = _origin_to_global_px(origin_qx, origin_qy)
    x0, y0, x1, y1 = box
    mask = build_feathered_box_mask(CANVAS_SIZE, box=box, feather_px=feather_px)
    affected = _overlapping_quadrants(gx0 + x0, gy0 + y0, x1 - x0, y1 - y0)

    conn = open_db(gen_dir)
    updated: list[tuple[int, int]] = []
    try:
        config = get_stored_config(conn) or load_config(config_path or Path("macao_config.json"))
        base_img = compose_window_from_db(conn, origin_qx, origin_qy, size=CANVAS_SIZE)
        merged = Image.composite(gen_img, base_img, mask)

        for qx, qy in affected:
            row = conn.execute(
                "SELECT render, generation FROM quadrants WHERE quadrant_x = ? AND quadrant_y = ?",
                (qx, qy),
            ).fetchone()
            if not row:
                continue
            orig_blob = row["generation"] if row["generation"] is not None else row["render"]
            if orig_blob is None:
                continue

            q_img = png_bytes_to_image(orig_blob)
            if q_img.size != (QUADRANT_SIZE, QUADRANT_SIZE):
                q_img = q_img.resize(
                    (QUADRANT_SIZE, QUADRANT_SIZE), resample=Image.Resampling.LANCZOS
                )

            qpx0 = qx * QUADRANT_SIZE
            qpy0 = qy * QUADRANT_SIZE
            ix0 = max(gx0 + x0, qpx0)
            iy0 = max(gy0 + y0, qpy0)
            ix1 = min(gx0 + x1, qpx0 + QUADRANT_SIZE)
            iy1 = min(gy0 + y1, qpy0 + QUADRANT_SIZE)
            if ix1 <= ix0 or iy1 <= iy0:
                continue

            patch = merged.crop((ix0 - gx0, iy0 - gy0, ix1 - gx0, iy1 - gy0))
            q_img.paste(patch, (ix0 - qpx0, iy0 - qpy0))
            upsert_quadrant_generation(
                conn,
                config,
                qx,
                qy,
                image_to_png_bytes(q_img),
                notes=None,
            )
            updated.append((qx, qy))

        conn.commit()
    finally:
        conn.close()

    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description="半格偏移骑缝修补模板导出与羽化无损写回工具。")
    sub = parser.add_subparsers(dest="command", required=True)

    p_exp = sub.add_parser("export", help="导出 1024×1024 骑缝红框模板")
    p_exp.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    p_exp.add_argument("--origin-qx", type=float, required=True)
    p_exp.add_argument("--origin-qy", type=float, required=True)
    p_exp.add_argument("--box", type=str, required=True, help="x0,y0,x1,y1 inside 1024x1024")
    p_exp.add_argument("--out", type=Path, required=True)
    p_exp.add_argument("--border-px", type=int, default=2)
    p_exp.add_argument(
        "--preblend-seam",
        choices=("none", "vertical", "horizontal"),
        default="none",
        help="Export-time cross-seam brightness equalizer strictly inside box",
    )
    p_exp.add_argument(
        "--box-source",
        choices=("generation", "render"),
        default="generation",
        help="Fill inside red box with stylized `generation` or continuous raw 3D `render`",
    )

    p_imp = sub.add_parser("import", help="羽化融合并无损写回红框内像素至 quadrants.db")
    p_imp.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    p_imp.add_argument("--origin-qx", type=float, required=True)
    p_imp.add_argument("--origin-qy", type=float, required=True)
    p_imp.add_argument("--box", type=str, required=True, help="x0,y0,x1,y1 inside 1024x1024")
    p_imp.add_argument("--image", type=Path, required=True)
    p_imp.add_argument("--feather-px", type=int, default=12)
    p_imp.add_argument("--config", type=Path, default=None)

    args = parser.parse_args()
    box = parse_box(args.box)

    if args.command == "export":
        info = export_seam_template(
            gen_dir=args.gen_dir,
            origin_qx=args.origin_qx,
            origin_qy=args.origin_qy,
            box=box,
            out_path=args.out,
            border_px=args.border_px,
            preblend_seam=args.preblend_seam,
            box_source=args.box_source,
        )
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        updated = import_seam_repair(
            gen_dir=args.gen_dir,
            origin_qx=args.origin_qx,
            origin_qy=args.origin_qy,
            box=box,
            image_path=args.image,
            feather_px=args.feather_px,
            config_path=args.config,
        )
        print(f"✅ 已羽化写回 {len(updated)} 个象限: {updated}")


if __name__ == "__main__":
    main()
