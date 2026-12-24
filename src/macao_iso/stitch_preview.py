"""Stitch quadrants from quadrants.db into a composite PNG overview."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

from PIL import Image

from macao_iso.db import get_bounds, open_db
from macao_iso.geo import QUADRANT_SIZE, png_bytes_to_image

BG_COLOR = (15, 17, 21, 255)


def stitch_region(
    conn: sqlite3.Connection,
    layer: str = "hybrid",
    scale: float = 1.0,
    bounds: tuple[int, int, int, int] | None = None,
    quadrant_size: int = QUADRANT_SIZE,
) -> Image.Image:
    """
    Stitch stored quadrants into one composite RGBA image.

    layer:
      - 'render': only 3D renders
      - 'generation': only pixel-art generations
      - 'hybrid': generation where available, otherwise render
    """
    if layer not in ("render", "generation", "hybrid"):
        raise ValueError(f"Unsupported layer: {layer}")
    if scale <= 0:
        raise ValueError(f"scale must be > 0, got {scale}")

    if bounds is None:
        db_bounds = get_bounds(conn)
        if db_bounds is None:
            raise ValueError("Database has no quadrants to stitch.")
        x_min, y_min, x_max, y_max = (
            db_bounds["x_min"],
            db_bounds["y_min"],
            db_bounds["x_max"],
            db_bounds["y_max"],
        )
    else:
        x_min, y_min, x_max, y_max = bounds

    width_q = x_max - x_min + 1
    height_q = y_max - y_min + 1
    cell_px = max(1, int(round(quadrant_size * scale)))

    canvas = Image.new("RGBA", (width_q * cell_px, height_q * cell_px), BG_COLOR)

    rows = conn.execute(
        """
        SELECT quadrant_x, quadrant_y, render, generation
        FROM quadrants
        WHERE quadrant_x BETWEEN ? AND ?
          AND quadrant_y BETWEEN ? AND ?
        """,
        (x_min, x_max, y_min, y_max),
    ).fetchall()

    for row in rows:
        qx = int(row["quadrant_x"])
        qy = int(row["quadrant_y"])
        render_blob = row["render"]
        gen_blob = row["generation"]

        if layer == "render":
            blob = render_blob
        elif layer == "generation":
            blob = gen_blob
        else:
            blob = gen_blob if gen_blob is not None else render_blob

        if blob is None:
            continue

        img = png_bytes_to_image(blob)
        if img.size != (cell_px, cell_px):
            resample = (
                Image.Resampling.NEAREST
                if layer == "generation"
                else Image.Resampling.LANCZOS
            )
            img = img.resize((cell_px, cell_px), resample=resample)

        px = (qx - x_min) * cell_px
        py = (qy - y_min) * cell_px
        canvas.paste(img, (px, py))

    return canvas


def main() -> None:
    parser = argparse.ArgumentParser(
        description="将 quadrants.db 中的象限拼接为一张总览 PNG 图片。"
    )
    parser.add_argument(
        "--gen-dir",
        type=Path,
        default=Path("generations/macao"),
        help="包含 quadrants.db 的目录（默认: generations/macao）",
    )
    parser.add_argument(
        "--layer",
        choices=["hybrid", "render", "generation"],
        default="hybrid",
        help="拼接图层（默认: hybrid）",
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="缩放比例，例如 0.5 表示每个象限输出 256×256（默认: 1.0）",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="输出 PNG 路径（默认: <gen-dir>/stitched_<layer>.png）",
    )
    args = parser.parse_args()

    out_path = args.out or (args.gen_dir / f"stitched_{args.layer}.png")
    conn = open_db(args.gen_dir)
    try:
        img = stitch_region(conn, layer=args.layer, scale=args.scale)
    finally:
        conn.close()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")
    print(f"✅ 已导出拼接图: {out_path} ({img.width}x{img.height} px)")


if __name__ == "__main__":
    main()
