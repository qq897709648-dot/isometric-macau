"""Pure-Pillow Deep Zoom Image (DZI) WebP pyramid exporter for OpenSeadragon."""

from __future__ import annotations

import argparse
import gc
import json
import math
import shutil
from pathlib import Path
from typing import Any

from PIL import Image

from macao_iso.db import get_bounds, get_stats, open_db
from macao_iso.pixel_postprocess import pixelize_retro
from macao_iso.stitch_preview import stitch_region

DOWNTOWN_BOUNDS = (-1, -1, 1, 2)  # 3x4 = 12 contiguous completed downtown quadrants (1536x2048)

# Landmark coordinates expressed in continuous quadrant space (qx, qy)
LANDMARKS_CORE: list[dict[str, Any]] = [
    {"id": "grand_lisboa", "label": "新葡京", "sub": "Grand Lisboa", "qx": 1.0, "qy": 0.35, "zoom": 2.4},
    {"id": "hotel_lisboa", "label": "旧葡京", "sub": "Hotel Lisboa", "qx": 1.45, "qy": 1.30, "zoom": 2.8},
    {"id": "roundabout", "label": "亚马喇前地", "sub": "Roundabout", "qx": 0.55, "qy": 2.05, "zoom": 2.6},
    {"id": "nam_van", "label": "南湾湖", "sub": "Nam Van Lake", "qx": -0.18, "qy": 1.45, "zoom": 2.5},
    {"id": "leal_senado", "label": "市政署", "sub": "Leal Senado", "qx": -0.62, "qy": -0.72, "zoom": 3.0},
    {"id": "wynn", "label": "永利澳门", "sub": "Wynn Macau", "qx": 1.80, "qy": 2.65, "zoom": 3.2},
]

LANDMARKS_EXTRA_PENINSULA: list[dict[str, Any]] = [
    {"id": "st_pauls", "label": "大三巴牌坊", "sub": "Ruins of St. Paul's", "qx": 0.82, "qy": -2.85, "zoom": 4.5},
    {"id": "monte_fort", "label": "大炮台", "sub": "Monte Fort", "qx": 1.65, "qy": -2.60, "zoom": 4.2},
    {"id": "st_dominics", "label": "玫瑰堂", "sub": "St. Dominic's", "qx": 0.22, "qy": -1.60, "zoom": 4.5},
    {"id": "ponte_16", "label": "十六浦内港", "sub": "Ponte 16", "qx": -2.10, "qy": -3.55, "zoom": 4.2},
]


def _normalize_landmarks(
    landmarks: list[dict[str, Any]], bounds: tuple[int, int, int, int]
) -> list[dict[str, Any]]:
    x_min, y_min, x_max, y_max = bounds
    w_q = x_max - x_min + 1
    h_q = y_max - y_min + 1
    out: list[dict[str, Any]] = []
    for lm in landmarks:
        nx = (lm["qx"] - x_min) / w_q
        ny = (lm["qy"] - y_min) / h_q
        if 0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0:
            out.append(
                {
                    "id": lm["id"],
                    "label": lm["label"],
                    "sub": lm["sub"],
                    "x": round(nx, 5),
                    "y": round(ny, 5),
                    "zoom": lm["zoom"],
                }
            )
    return out


def export_image_to_dzi(
    img: Image.Image,
    out_dir: Path | str,
    name: str,
    tile_size: int = 256,
    overlap: int = 1,
    fmt: str = "webp",
    lossless: bool = False,
    quality: int = 92,
) -> dict[str, Any]:
    """
    Export a PIL Image into a standard Deep Zoom Image (DZI) tile pyramid.

    Writes:
      - <out_dir>/<name>.dzi
      - <out_dir>/<name>_files/<level>/<col>_<row>.<fmt>
    """
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    files_dir = target_dir / f"{name}_files"
    if files_dir.exists():
        shutil.rmtree(files_dir)
    files_dir.mkdir(parents=True, exist_ok=True)

    rgb = img.convert("RGB")
    width, height = rgb.size
    max_level = math.ceil(math.log2(max(width, height)))

    total_tiles = 0
    for level in range(max_level, -1, -1):
        scale_div = 2 ** (max_level - level)
        w_l = max(1, math.ceil(width / scale_div))
        h_l = max(1, math.ceil(height / scale_div))

        if level == max_level:
            level_img = rgb
        else:
            level_img = rgb.resize((w_l, h_l), resample=Image.Resampling.BOX)

        level_dir = files_dir / str(level)
        level_dir.mkdir(parents=True, exist_ok=True)

        cols = math.ceil(w_l / tile_size)
        rows = math.ceil(h_l / tile_size)
        for row in range(rows):
            for col in range(cols):
                x0 = col * tile_size - (overlap if col > 0 else 0)
                y0 = row * tile_size - (overlap if row > 0 else 0)
                x1 = min(w_l, (col + 1) * tile_size + (overlap if col < cols - 1 else 0))
                y1 = min(h_l, (row + 1) * tile_size + (overlap if row < rows - 1 else 0))
                tile = level_img.crop((x0, y0, x1, y1))
                tile_path = level_dir / f"{col}_{row}.{fmt}"
                if fmt.lower() == "webp":
                    tile.save(
                        tile_path,
                        format="WEBP",
                        lossless=lossless,
                        quality=quality,
                        method=4,
                    )
                else:
                    tile.save(tile_path)
                total_tiles += 1

        if level != max_level:
            level_img.close()

    dzi_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Image xmlns="http://schemas.microsoft.com/deepzoom/2008"\n'
        f'  Format="{fmt}"\n'
        f'  Overlap="{overlap}"\n'
        f'  TileSize="{tile_size}">\n'
        f'  <Size Height="{height}" Width="{width}"/>\n'
        '</Image>\n'
    )
    dzi_path = target_dir / f"{name}.dzi"
    dzi_path.write_text(dzi_xml, encoding="utf-8")

    return {
        "name": name,
        "dzi": f"./dzi/{name}.dzi",
        "width": width,
        "height": height,
        "max_level": max_level,
        "tile_count": total_tiles,
        "format": fmt,
        "lossless": lossless,
    }


def export_macao_viewer_assets(
    gen_dir: Path,
    out_dir: Path,
    pixel_size: int = 2,
    colors: int = 192,
    dither: float = 20.0,
) -> dict[str, Any]:
    """Export all 3 Macau viewer DZI pyramids sequentially to keep RAM minimal."""
    conn = open_db(gen_dir)
    try:
        stats = get_stats(conn)
        full_bounds_dict = get_bounds(conn)
        if full_bounds_dict is None:
            raise ValueError("Database has no quadrants to export.")
        full_bounds = (
            full_bounds_dict["x_min"],
            full_bounds_dict["y_min"],
            full_bounds_dict["x_max"],
            full_bounds_dict["y_max"],
        )

        # 1. Downtown Retro (2px Bayer, lossless WebP)
        print("🕹️ [1/3] 导出 downtown_retro (无损 WebP 2px Bayer)...")
        dt_hd = stitch_region(
            conn, layer="generation", scale=1.0, bounds=DOWNTOWN_BOUNDS
        )
        dt_retro = pixelize_retro(
            dt_hd,
            pixel_size=pixel_size,
            max_colors=colors,
            dither_strength=dither,
        )
        retro_info = export_image_to_dzi(
            dt_retro, out_dir, "downtown_retro", fmt="webp", lossless=True, quality=100
        )
        del dt_retro
        gc.collect()
        print(
            f"   -> {retro_info['width']}x{retro_info['height']}, "
            f"{retro_info['tile_count']} tiles (lossless)"
        )

        # 2. Downtown HD (original stylized AI output)
        print("✨ [2/3] 导出 downtown_hd (高清插画版)...")
        hd_info = export_image_to_dzi(
            dt_hd, out_dir, "downtown_hd", fmt="webp", lossless=False, quality=94
        )
        del dt_hd
        gc.collect()
        print(f"   -> {hd_info['width']}x{hd_info['height']}, {hd_info['tile_count']} tiles")

        # 3. Full 8x8 Peninsula Hybrid Progress
        print("🗺️ [3/3] 导出 peninsula_hybrid (8×8 半岛全览混合视图)...")
        pen_img = stitch_region(conn, layer="hybrid", scale=1.0, bounds=full_bounds)
        pen_info = export_image_to_dzi(
            pen_img, out_dir, "peninsula_hybrid", fmt="webp", lossless=False, quality=90
        )
        del pen_img
        gc.collect()
        print(f"   -> {pen_info['width']}x{pen_info['height']}, {pen_info['tile_count']} tiles")
    finally:
        conn.close()

    pen_landmarks = LANDMARKS_CORE + LANDMARKS_EXTRA_PENINSULA
    metadata: dict[str, Any] = {
        "title": "Isometric Macau",
        "stats": stats,
        "retro_params": {
            "pixel_size": pixel_size,
            "colors": colors,
            "dither": dither,
        },
        "default_layer": "downtown_retro",
        "layers": [
            {
                "id": "downtown_retro",
                "label": f"复古像素 ({pixel_size}px)",
                "shortLabel": "复古像素",
                "icon": "🕹️",
                "pixelated": True,
                "syncGroup": "downtown",
                "bounds": list(DOWNTOWN_BOUNDS),
                **retro_info,
                "landmarks": _normalize_landmarks(LANDMARKS_CORE, DOWNTOWN_BOUNDS),
            },
            {
                "id": "downtown_hd",
                "label": "高清插画",
                "shortLabel": "高清插画",
                "icon": "✨",
                "pixelated": False,
                "syncGroup": "downtown",
                "bounds": list(DOWNTOWN_BOUNDS),
                **hd_info,
                "landmarks": _normalize_landmarks(LANDMARKS_CORE, DOWNTOWN_BOUNDS),
            },
            {
                "id": "peninsula_hybrid",
                "label": "半岛全览 (8×8)",
                "shortLabel": "半岛全览",
                "icon": "🗺️",
                "pixelated": False,
                "syncGroup": "peninsula",
                "bounds": list(full_bounds),
                **pen_info,
                "landmarks": _normalize_landmarks(pen_landmarks, full_bounds),
            },
        ],
    }

    meta_path = out_dir / "metadata.json"
    meta_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"✅ 已生成 metadata.json: {meta_path}")
    return metadata


def main() -> None:
    parser = argparse.ArgumentParser(
        description="将 quadrants.db 导出为 OpenSeadragon DZI WebP 瓦片金字塔。"
    )
    parser.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    parser.add_argument("--out-dir", type=Path, default=Path("viewer/public/dzi"))
    parser.add_argument("--pixel-size", type=int, default=2)
    parser.add_argument("--colors", type=int, default=192)
    parser.add_argument("--dither", type=float, default=20.0)
    args = parser.parse_args()

    export_macao_viewer_assets(
        gen_dir=args.gen_dir,
        out_dir=args.out_dir,
        pixel_size=args.pixel_size,
        colors=args.colors,
        dither=args.dither,
    )


if __name__ == "__main__":
    main()
