"""Pure-Pillow Deep Zoom Image (DZI) WebP pyramid exporter for OpenSeadragon."""

from __future__ import annotations

import argparse
import gc
import json
import math
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from PIL import Image

from macao_iso.db import get_bounds, get_stats, get_stored_config, open_db
from macao_iso.geo import QUADRANT_SIZE, latlon_to_quadrant, load_config, png_bytes_to_image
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

LANDMARKS_MACAU_FULL_LL: list[dict[str, Any]] = [
    {"id": "grand_lisboa", "label": "新葡京", "sub": "Grand Lisboa", "lat": 22.1906, "lon": 113.5432, "zoom": 1.15},
    {"id": "st_pauls", "label": "大三巴牌坊", "sub": "Ruins of St. Paul's", "lat": 22.1977, "lon": 113.5409, "zoom": 1.35},
    {"id": "guia", "label": "东望洋灯塔", "sub": "Guia Lighthouse", "lat": 22.1966, "lon": 113.5497, "zoom": 1.2},
    {"id": "portas_cerco", "label": "关闸", "sub": "Portas do Cerco", "lat": 22.2155, "lon": 113.5495, "zoom": 1.1},
    {"id": "macau_tower", "label": "澳门旅游塔", "sub": "Macau Tower", "lat": 22.1806, "lon": 113.5367, "zoom": 1.1},
    {"id": "sai_van_bridge", "label": "西湾大桥", "sub": "Sai Van Bridge", "lat": 22.1710, "lon": 113.5400, "zoom": 0.8},
    {"id": "friendship_bridge", "label": "友谊大桥", "sub": "Friendship Bridge", "lat": 22.1800, "lon": 113.5640, "zoom": 0.8},
    {"id": "taipa_village", "label": "官也街", "sub": "Taipa Village", "lat": 22.1536, "lon": 113.5565, "zoom": 1.3},
    {"id": "cotai_strip", "label": "威尼斯人 / 路氹城", "sub": "Cotai Strip", "lat": 22.1465, "lon": 113.5608, "zoom": 0.85},
    {"id": "macau_airport", "label": "澳门国际机场", "sub": "Macau Airport", "lat": 22.1495, "lon": 113.5915, "zoom": 0.75},
    {"id": "coloane_village", "label": "路环市区", "sub": "Coloane Village", "lat": 22.1173, "lon": 113.5515, "zoom": 1.3},
    {"id": "hac_sa", "label": "黑沙海滩", "sub": "Hac Sa Beach", "lat": 22.1205, "lon": 113.5735, "zoom": 1.0},
]


def _build_full_macau_landmarks(config: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for lm in LANDMARKS_MACAU_FULL_LL:
        qx, qy = latlon_to_quadrant(config, lm["lat"], lm["lon"])
        out.append(
            {
                "id": lm["id"],
                "label": lm["label"],
                "sub": lm["sub"],
                "qx": qx,
                "qy": qy,
                "zoom": lm["zoom"],
            }
        )
    return out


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


class _StreamingLevelWriter:
    """Emit DZI tiles row-by-row from streamed horizontal RGB strips with exact overlap."""

    def __init__(
        self,
        files_dir: Path,
        level: int,
        width: int,
        height: int,
        tile_size: int,
        overlap: int,
        fmt: str,
        lossless: bool,
        quality: int,
    ) -> None:
        self.level_dir = files_dir / str(level)
        self.level_dir.mkdir(parents=True, exist_ok=True)
        self.width = width
        self.height = height
        self.tile_size = tile_size
        self.overlap = overlap
        self.fmt = fmt
        self.lossless = lossless
        self.quality = quality
        self.cols = math.ceil(width / tile_size)
        self.rows = math.ceil(height / tile_size)
        self.buf: Image.Image | None = None
        self.buf_y0 = 0
        self.buf_end_y = 0
        self.next_row = 0
        self.tile_count = 0

    def push_strip(self, strip: Image.Image) -> None:
        if strip.size[0] != self.width:
            strip = strip.resize((self.width, strip.size[1]), resample=Image.Resampling.BOX)
        if self.buf is None:
            self.buf = strip.copy()
            self.buf_y0 = self.buf_end_y
        else:
            combined = Image.new("RGB", (self.width, self.buf.height + strip.height))
            combined.paste(self.buf, (0, 0))
            combined.paste(strip, (0, self.buf.height))
            self.buf.close()
            self.buf = combined
        self.buf_end_y += strip.height
        self._flush(final=False)

    def finish(self) -> int:
        self._flush(final=True)
        if self.buf is not None:
            self.buf.close()
            self.buf = None
        return self.tile_count

    def _flush(self, final: bool) -> None:
        while self.next_row < self.rows and self.buf is not None:
            row = self.next_row
            y_base0 = row * self.tile_size
            y_base1 = min(self.height, (row + 1) * self.tile_size)
            crop_y0 = y_base0 - (self.overlap if row > 0 else 0)
            crop_y1 = min(
                self.height, y_base1 + (self.overlap if row < self.rows - 1 else 0)
            )
            if self.buf_end_y < crop_y1 and not final:
                break

            rel_y0 = max(0, crop_y0 - self.buf_y0)
            rel_y1 = min(self.buf.height, crop_y1 - self.buf_y0)
            for col in range(self.cols):
                x0 = col * self.tile_size - (self.overlap if col > 0 else 0)
                x1 = min(
                    self.width,
                    (col + 1) * self.tile_size + (self.overlap if col < self.cols - 1 else 0),
                )
                tile = self.buf.crop((x0, rel_y0, x1, rel_y1))
                tile_path = self.level_dir / f"{col}_{row}.{self.fmt}"
                if self.fmt.lower() == "webp":
                    tile.save(
                        tile_path,
                        format="WEBP",
                        lossless=self.lossless,
                        quality=self.quality,
                        method=4,
                    )
                else:
                    tile.save(tile_path)
                tile.close()
                self.tile_count += 1

            self.next_row += 1
            if self.next_row < self.rows:
                keep_from = self.next_row * self.tile_size - self.overlap
                if keep_from > self.buf_y0:
                    trim_y = min(self.buf.height, keep_from - self.buf_y0)
                    new_buf = self.buf.crop((0, trim_y, self.width, self.buf.height))
                    self.buf.close()
                    self.buf = new_buf
                    self.buf_y0 += trim_y
            else:
                self.buf.close()
                self.buf = None


def export_db_to_dzi(
    conn: sqlite3.Connection,
    out_dir: Path | str,
    name: str,
    bounds: tuple[int, int, int, int],
    layer: str = "hybrid",
    scale: float = 0.5,
    tile_size: int = 256,
    overlap: int = 1,
    fmt: str = "webp",
    lossless: bool = False,
    quality: int = 82,
    bg_color: tuple[int, int, int] = (15, 17, 21),
    quadrant_size: int = QUADRANT_SIZE,
) -> dict[str, Any]:
    """
    Stream quadrants directly from SQLite into a DZI WebP pyramid with low peak RAM.

    Processes one quadrant row at a time for max_level and (max_level - 1), and keeps
    only a 1/4-scale overview canvas in memory for levels (max_level - 2) down to 0.
    """
    if layer not in ("render", "generation", "hybrid"):
        raise ValueError(f"Unsupported layer: {layer}")
    if scale <= 0:
        raise ValueError(f"scale must be > 0, got {scale}")

    x_min, y_min, x_max, y_max = bounds
    width_q = x_max - x_min + 1
    height_q = y_max - y_min + 1
    cell_px = max(1, int(round(quadrant_size * scale)))
    width = width_q * cell_px
    height = height_q * cell_px
    max_level = math.ceil(math.log2(max(width, height)))

    if max_level < 2 or cell_px % 4 != 0:
        img = stitch_region(
            conn, layer=layer, scale=scale, bounds=bounds, quadrant_size=quadrant_size
        )
        return export_image_to_dzi(
            img,
            out_dir,
            name,
            tile_size=tile_size,
            overlap=overlap,
            fmt=fmt,
            lossless=lossless,
            quality=quality,
        )

    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    files_dir = target_dir / f"{name}_files"
    if files_dir.exists():
        shutil.rmtree(files_dir)
    files_dir.mkdir(parents=True, exist_ok=True)

    w_l1 = max(1, math.ceil(width / 2))
    h_l1 = max(1, math.ceil(height / 2))
    w_l2 = max(1, math.ceil(width / 4))
    h_l2 = max(1, math.ceil(height / 4))

    writer_l0 = _StreamingLevelWriter(
        files_dir, max_level, width, height, tile_size, overlap, fmt, lossless, quality
    )
    writer_l1 = _StreamingLevelWriter(
        files_dir, max_level - 1, w_l1, h_l1, tile_size, overlap, fmt, lossless, quality
    )
    overview = Image.new("RGB", (w_l2, h_l2), bg_color)

    for row_idx, qy in enumerate(range(y_min, y_max + 1)):
        strip = Image.new("RGB", (width, cell_px), bg_color)
        rows = conn.execute(
            """
            SELECT quadrant_x, render, generation
            FROM quadrants
            WHERE quadrant_y = ?
              AND quadrant_x BETWEEN ? AND ?
            """,
            (qy, x_min, x_max),
        ).fetchall()

        for row in rows:
            qx = int(row["quadrant_x"])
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

            q_img = png_bytes_to_image(blob).convert("RGB")
            if q_img.size != (cell_px, cell_px):
                resample = (
                    Image.Resampling.NEAREST
                    if layer == "generation"
                    else Image.Resampling.LANCZOS
                )
                q_img = q_img.resize((cell_px, cell_px), resample=resample)
            strip.paste(q_img, ((qx - x_min) * cell_px, 0))
            q_img.close()

        writer_l0.push_strip(strip)

        strip_l1 = strip.resize((w_l1, cell_px // 2), resample=Image.Resampling.BOX)
        writer_l1.push_strip(strip_l1)
        strip_l1.close()

        strip_l2 = strip.resize((w_l2, cell_px // 4), resample=Image.Resampling.BOX)
        overview.paste(strip_l2, (0, row_idx * (cell_px // 4)))
        strip_l2.close()
        strip.close()

    total_tiles = writer_l0.finish() + writer_l1.finish()

    # Export levels (max_level - 2) down to 0 from the compact 1/4-scale overview
    for level in range(max_level - 2, -1, -1):
        scale_div = 2 ** (max_level - level)
        w_l = max(1, math.ceil(width / scale_div))
        h_l = max(1, math.ceil(height / scale_div))
        if level == max_level - 2:
            level_img = overview
        else:
            level_img = overview.resize((w_l, h_l), resample=Image.Resampling.BOX)

        level_dir = files_dir / str(level)
        level_dir.mkdir(parents=True, exist_ok=True)
        cols = math.ceil(w_l / tile_size)
        rows_cnt = math.ceil(h_l / tile_size)
        for r in range(rows_cnt):
            for c in range(cols):
                x0 = c * tile_size - (overlap if c > 0 else 0)
                y0 = r * tile_size - (overlap if r > 0 else 0)
                x1 = min(w_l, (c + 1) * tile_size + (overlap if c < cols - 1 else 0))
                y1 = min(h_l, (r + 1) * tile_size + (overlap if r < rows_cnt - 1 else 0))
                tile = level_img.crop((x0, y0, x1, y1))
                tile_path = level_dir / f"{c}_{r}.{fmt}"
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
                tile.close()
                total_tiles += 1

        if level != max_level - 2:
            level_img.close()

    overview.close()
    gc.collect()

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
    full_scale: float | None = None,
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
        width_q = full_bounds_dict["width_q"]
        height_q = full_bounds_dict["height_q"]
        is_full_macau = max(width_q, height_q) > 12
        effective_full_scale = (
            full_scale if full_scale is not None else (0.5 if is_full_macau else 1.0)
        )
        layer_id = "macau_full" if is_full_macau else "peninsula_hybrid"
        layer_label = "全澳地图 (全境)" if is_full_macau else "半岛全览 (8×8)"
        layer_short = "全澳地图" if is_full_macau else "半岛全览"
        full_quality = 82 if is_full_macau else 90

        config = get_stored_config(conn)
        if config is None:
            cfg_path = Path("macao_config.json")
            config = load_config(cfg_path) if cfg_path.exists() else None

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

        # Clean up stale alternate 3rd layer files when switching between peninsula_hybrid and macau_full
        stale_id = "peninsula_hybrid" if is_full_macau else "macau_full"
        stale_dzi = out_dir / f"{stale_id}.dzi"
        stale_files = out_dir / f"{stale_id}_files"
        if stale_dzi.exists():
            stale_dzi.unlink()
        if stale_files.exists():
            shutil.rmtree(stale_files)

        # 3. Full Hybrid Progress (low-RAM band-streaming DZI)
        print(
            f"🗺️ [3/3] 导出 {layer_id} ({width_q}×{height_q} 象限, scale={effective_full_scale}, 流式低内存导出)..."
        )
        pen_info = export_db_to_dzi(
            conn,
            out_dir,
            layer_id,
            bounds=full_bounds,
            layer="hybrid",
            scale=effective_full_scale,
            fmt="webp",
            lossless=False,
            quality=full_quality,
        )
        print(
            f"   -> {pen_info['width']}x{pen_info['height']}, {pen_info['tile_count']} tiles"
        )
    finally:
        conn.close()

    if is_full_macau and config is not None:
        pen_landmarks = _build_full_macau_landmarks(config)
    else:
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
                "id": layer_id,
                "label": layer_label,
                "shortLabel": layer_short,
                "icon": "🗺️",
                "pixelated": False,
                "syncGroup": layer_id,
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
    parser.add_argument(
        "--full-scale",
        type=float,
        default=None,
        help="全览层缩放比例（默认：>12 象限时 0.5，否则 1.0）",
    )
    args = parser.parse_args()

    export_macao_viewer_assets(
        gen_dir=args.gen_dir,
        out_dir=args.out_dir,
        pixel_size=args.pixel_size,
        colors=args.colors,
        dither=args.dither,
        full_scale=args.full_scale,
    )


if __name__ == "__main__":
    main()
