"""Pure-Pillow Deep Zoom Image (DZI) WebP pyramid exporter for OpenSeadragon."""

from __future__ import annotations

import argparse
import gc
import json
import math
import shutil
import sqlite3
import time
from pathlib import Path
from typing import Any

from PIL import Image

from macao_iso.db import (
    get_ai_generated_bounds,
    get_bounds,
    get_stats,
    get_stored_config,
    open_db,
)
from macao_iso.geo import QUADRANT_SIZE, latlon_to_quadrant, load_config, png_bytes_to_image
from macao_iso.pixel_postprocess import build_shared_retro_palette, pixelize_retro
from macao_iso.water_fill import (
    PROCEDURAL_WATER_NOTE,
    WATER_PALETTE,
    harmonize_water_quadrant,
)

DOWNTOWN_BOUNDS = (-1, -3, 2, 2)  # Fallback core bounds if no AI quadrants exist yet

# Landmark coordinates expressed in continuous quadrant space (qx, qy)
LANDMARKS_CORE: list[dict[str, Any]] = [
    {
        "id": "grand_lisboa",
        "label": "新葡京",
        "sub": "Grand Lisboa",
        "zone": "peninsula",
        "tier": 1,
        "category": "landmark",
        "desc": "高 258 米的莲花造型地标，澳门半岛天际线视觉核心。",
        "qx": 1.0,
        "qy": 0.35,
        "zoom": 2.4,
    },
    {
        "id": "hotel_lisboa",
        "label": "旧葡京",
        "sub": "Hotel Lisboa",
        "zone": "peninsula",
        "tier": 1,
        "category": "landmark",
        "desc": "1970 年落成的经典鸟笼造型酒店，承载老澳门记忆。",
        "qx": 1.45,
        "qy": 1.30,
        "zoom": 2.8,
    },
    {
        "id": "roundabout",
        "label": "亚马喇前地",
        "sub": "Praça de Ferreira do Amaral",
        "zone": "peninsula",
        "tier": 1,
        "category": "transport",
        "desc": "连接新葡京、友谊大马路与跨海大桥的重要环形枢纽。",
        "qx": 0.55,
        "qy": 2.05,
        "zoom": 2.6,
    },
    {
        "id": "nam_van",
        "label": "南湾湖",
        "sub": "Nam Van Lake",
        "zone": "peninsula",
        "tier": 1,
        "category": "nature",
        "desc": "澳门半岛南侧人工湖泊，金融楼群与湖岸步道相映。",
        "qx": -0.65,
        "qy": 1.85,
        "zoom": 2.5,
    },
    {
        "id": "leal_senado",
        "label": "市政署",
        "sub": "Leal Senado",
        "zone": "peninsula",
        "tier": 1,
        "category": "heritage",
        "desc": "新古典葡式市政建筑，紧邻议事亭前地世遗核心区。",
        "qx": -0.85,
        "qy": -0.93,
        "zoom": 3.0,
    },
    {
        "id": "wynn",
        "label": "永利澳门",
        "sub": "Wynn Macau",
        "zone": "peninsula",
        "tier": 1,
        "category": "resort",
        "desc": "坐落南湾湖东侧的综合度假村，以表演湖与黄金树著称。",
        "qx": 1.80,
        "qy": 2.65,
        "zoom": 3.2,
    },
    {
        "id": "st_pauls",
        "label": "大三巴牌坊",
        "sub": "Ruins of St. Paul's",
        "zone": "peninsula",
        "tier": 1,
        "category": "heritage",
        "desc": "圣保禄学院天主之母教堂遗址，澳门最具代表性的世遗地标。",
        "qx": 1.32,
        "qy": -2.88,
        "zoom": 2.8,
    },
    {
        "id": "monte_fort",
        "label": "大炮台",
        "sub": "Monte Fort",
        "zone": "peninsula",
        "tier": 1,
        "category": "heritage",
        "desc": "建于 17 世纪初的古老堡垒，俯瞰大三巴与全城街景。",
        "qx": 2.35,
        "qy": -2.33,
        "zoom": 2.6,
    },
    {
        "id": "st_dominics",
        "label": "玫瑰堂",
        "sub": "St. Dominic's Church",
        "zone": "peninsula",
        "tier": 1,
        "category": "heritage",
        "desc": "巴洛克式鹅黄色立面教堂，议事亭前地北端打卡点。",
        "qx": 0.12,
        "qy": -1.40,
        "zoom": 3.0,
    },
]

LANDMARKS_EXTRA_PENINSULA: list[dict[str, Any]] = [
    {"id": "ponte_16", "label": "十六浦内港", "sub": "Ponte 16", "zone": "peninsula", "tier": 2, "category": "landmark", "desc": "内港历史码头区，隔江望见珠海湾仔海岸。", "qx": -2.10, "qy": -3.55, "zoom": 4.2},
]

# 28 curated full-Macau landmarks across 4 zones, 3 zoom tiers, and 6 categories
LANDMARKS_MACAU_FULL_LL: list[dict[str, Any]] = [
    # Tier 1 (8): Always visible in full-map overview
    {"id": "grand_lisboa", "label": "新葡京", "sub": "Grand Lisboa", "zone": "peninsula", "tier": 1, "category": "landmark", "desc": "高 258 米的莲花造型地标，澳门半岛天际线视觉核心。", "lat": 22.1906, "lon": 113.5432, "zoom": 1.2},
    {"id": "st_pauls", "label": "大三巴牌坊", "sub": "Ruins of St. Paul's", "zone": "peninsula", "tier": 1, "category": "heritage", "desc": "圣保禄学院天主之母教堂正壁遗址，澳门历史城区标志。", "lat": 22.1977, "lon": 113.5409, "zoom": 1.4},
    {"id": "macau_tower", "label": "澳门旅游塔", "sub": "Macau Tower", "zone": "peninsula", "tier": 1, "category": "landmark", "desc": "高 338 米的观光塔，俯瞰珠江口、西湾大桥与氹仔海岸。", "lat": 22.1797, "lon": 113.5367, "zoom": 1.2},
    {"id": "portas_cerco", "label": "关闸", "sub": "Portas do Cerco", "zone": "peninsula", "tier": 1, "category": "transport", "desc": "澳门最北端连接珠海拱北的陆路口岸与凯旋门广场。", "lat": 22.2155, "lon": 113.5495, "zoom": 1.1},
    {"id": "venetian", "label": "威尼斯人", "sub": "The Venetian Macao", "zone": "taipa_cotai", "tier": 1, "category": "resort", "desc": "路氹城旗舰综合度假村，以大运河室内天幕与贡多拉闻名。", "lat": 22.1470, "lon": 113.5612, "zoom": 1.0},
    {"id": "macau_airport", "label": "澳门国际机场", "sub": "Macau Int'l Airport", "zone": "taipa_cotai", "tier": 1, "category": "transport", "desc": "建于填海人工岛上的海上跑道机场，位于氹仔东侧。", "lat": 22.1495, "lon": 113.5915, "zoom": 0.75},
    {"id": "coloane_village", "label": "路环市区", "sub": "Coloane Village", "zone": "coloane", "tier": 1, "category": "heritage", "desc": "保留宁静渔村风貌的南端小镇，以彩色小屋与蛋挞闻名。", "lat": 22.1173, "lon": 113.5515, "zoom": 1.3},
    {"id": "hac_sa", "label": "黑沙海滩", "sub": "Hac Sa Beach", "zone": "coloane", "tier": 1, "category": "nature", "desc": "路环东南海岸天然半月形海湾，澳门最大的公共泳滩。", "lat": 22.1205, "lon": 113.5735, "zoom": 1.0},
    # Tier 2 (12): Visible at medium zoom (imageZoom >= 0.22)
    {"id": "guia", "label": "东望洋灯塔", "sub": "Guia Lighthouse", "zone": "peninsula", "tier": 2, "category": "heritage", "desc": "中国沿海第一座现代化灯塔，坐落澳门半岛最高点松山。", "lat": 22.1966, "lon": 113.5497, "zoom": 1.3},
    {"id": "senado", "label": "议事亭前地", "sub": "Senado Square", "zone": "peninsula", "tier": 2, "category": "heritage", "desc": "碎石波浪地砖与葡式粉彩骑楼环绕的历史广场。", "lat": 22.1936, "lon": 113.5398, "zoom": 1.5},
    {"id": "a_ma", "label": "妈阁庙", "sub": "A-Ma Temple", "zone": "peninsula", "tier": 2, "category": "heritage", "desc": "逾五百年历史的沿海庙宇，葡文地名 Macau 起源之地。", "lat": 22.1862, "lon": 113.5311, "zoom": 1.4},
    {"id": "hzmb", "label": "港珠澳大桥口岸", "sub": "HZMB Macau Link", "zone": "peninsula", "tier": 2, "category": "transport", "desc": "新城 A 区东侧跨海连接桥头，直通港珠澳大桥珠澳口岸人工岛与香港、珠海。", "lat": 22.1996, "lon": 113.5704, "zoom": 0.85},
    {"id": "sai_van_bridge", "label": "西湾大桥", "sub": "Sai Van Bridge", "zone": "bridges", "tier": 2, "category": "bridge", "desc": "连接妈阁与氹仔海洋花园的双塔斜拉桥，含台风下层通道。", "lat": 22.1715, "lon": 113.5382, "zoom": 0.75},
    {"id": "old_bridge", "label": "嘉乐庇总督大桥", "sub": "Gov. Nobre de Carvalho Bridge", "zone": "bridges", "tier": 2, "category": "bridge", "desc": "1974 年通车的澳门首座澳氹跨海大桥，线条优雅修长。", "lat": 22.1755, "lon": 113.5472, "zoom": 0.75},
    {"id": "friendship_bridge", "label": "友谊大桥", "sub": "Friendship Bridge", "zone": "bridges", "tier": 2, "category": "bridge", "desc": "连接外港与北安码头的双拱形钢索跨海大桥，全长 4.7 公里。", "lat": 22.1800, "lon": 113.5640, "zoom": 0.75},
    {"id": "macau_bridge", "label": "澳门大桥", "sub": "Macau Bridge", "zone": "bridges", "tier": 2, "category": "bridge", "desc": "澳门第四座跨海大桥，双向八车道衔接新城 A 区与 E 区。", "lat": 22.1812, "lon": 113.5725, "zoom": 0.75},
    {"id": "taipa_village", "label": "官也街", "sub": "Rua do Cunha · Taipa", "zone": "taipa_cotai", "tier": 2, "category": "heritage", "desc": "氹仔旧城区手信与地道美食街，葡式墙绘与老店林立。", "lat": 22.1536, "lon": 113.5565, "zoom": 1.4},
    {"id": "galaxy", "label": "澳门银河", "sub": "Galaxy Macau", "zone": "taipa_cotai", "tier": 2, "category": "resort", "desc": "金色穹顶建筑群与空中冲浪池，路氹城西侧大型综合体。", "lat": 22.1495, "lon": 113.5535, "zoom": 1.0},
    {"id": "parisian", "label": "巴黎人 / 伦敦人", "sub": "The Parisian & Londoner", "zone": "taipa_cotai", "tier": 2, "category": "resort", "desc": "路氹金光大道中段的 1:2 埃菲尔铁塔与英伦地标群。", "lat": 22.1438, "lon": 113.5625, "zoom": 1.1},
    {"id": "seac_pai_van", "label": "石排湾郊野公园", "sub": "Seac Pai Van · Giant Pandas", "zone": "coloane", "tier": 2, "category": "nature", "desc": "路环西北麓绿肺公园，设有澳门大熊猫馆与自然步道。", "lat": 22.1260, "lon": 113.5592, "zoom": 1.2},
    # Tier 3 (8): Visible when zoomed in closely (imageZoom >= 0.45)
    {"id": "monte_fort", "label": "大炮台", "sub": "Monte Fort", "zone": "peninsula", "tier": 3, "category": "heritage", "desc": "紧邻大三巴的 17 世纪军事炮台遗址与澳门博物馆所在地。", "lat": 22.1972, "lon": 113.5427, "zoom": 1.5},
    {"id": "ponte_16", "label": "十六浦 / 内港", "sub": "Ponte 16 · Inner Harbour", "zone": "peninsula", "tier": 3, "category": "landmark", "desc": "内港码头沿岸欧陆风格综合建筑，见证老港区繁华变迁。", "lat": 22.1978, "lon": 113.5364, "zoom": 1.4},
    {"id": "fishermans_wharf", "label": "渔人码头 / 科学馆", "sub": "Fisherman's Wharf & Science Center", "zone": "peninsula", "tier": 3, "category": "landmark", "desc": "新口岸海滨贝聿铭银锥科学馆与古罗马竞技场主题街区。", "lat": 22.1880, "lon": 113.5570, "zoom": 1.1},
    {"id": "taipa_houses", "label": "龙环葡韵", "sub": "Taipa Houses-Museum", "zone": "taipa_cotai", "tier": 3, "category": "heritage", "desc": "五幢薄荷绿葡式海边住宅博物馆，紧邻湿地生态池。", "lat": 22.1538, "lon": 113.5595, "zoom": 1.5},
    {"id": "wynn_palace", "label": "永利皇宫", "sub": "Wynn Palace", "zone": "taipa_cotai", "tier": 3, "category": "resort", "desc": "环湖缆车与大型音乐喷泉表演湖，位于路氹城东侧。", "lat": 22.1458, "lon": 113.5703, "zoom": 1.2},
    {"id": "studio_city", "label": "新濠影汇", "sub": "Studio City", "zone": "taipa_cotai", "tier": 3, "category": "resort", "desc": "中央嵌有全球首座 8 字形摩天轮的好莱坞主题度假村。", "lat": 22.1404, "lon": 113.5610, "zoom": 1.2},
    {"id": "cheoc_van", "label": "竹湾海滩", "sub": "Cheoc Van Beach", "zone": "coloane", "tier": 3, "category": "nature", "desc": "路环南端翠山环抱的宁静小海湾，水清沙幼氛围惬意。", "lat": 22.1112, "lon": 113.5608, "zoom": 1.3},
    {"id": "ka_ho", "label": "九澳圣母村", "sub": "Ka Ho Village", "zone": "coloane", "tier": 3, "category": "heritage", "desc": "路环东端历史村落，保留七苦圣母小堂与灯塔海岸景观。", "lat": 22.1310, "lon": 113.5875, "zoom": 1.2},
]

REGIONS_MACAU_LL: list[dict[str, Any]] = [
    {"id": "reg_peninsula", "label": "澳門半島", "sub": "Macau Peninsula", "lat": 22.1960, "lon": 113.5450},
    {"id": "reg_taipa", "label": "氹仔", "sub": "Taipa", "lat": 22.1590, "lon": 113.5565},
    {"id": "reg_cotai", "label": "路氹城", "sub": "Cotai", "lat": 22.1450, "lon": 113.5610},
    {"id": "reg_coloane", "label": "路環", "sub": "Coloane", "lat": 22.1210, "lon": 113.5645},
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
                "zone": lm["zone"],
                "tier": lm["tier"],
                "category": lm["category"],
                "desc": lm["desc"],
                "qx": qx,
                "qy": qy,
                "zoom": lm["zoom"],
            }
        )
    return out


def _build_macau_regions(config: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for reg in REGIONS_MACAU_LL:
        qx, qy = latlon_to_quadrant(config, reg["lat"], reg["lon"])
        out.append(
            {
                "id": reg["id"],
                "label": reg["label"],
                "sub": reg["sub"],
                "qx": qx,
                "qy": qy,
            }
        )
    return out


def _build_showcase_landmarks(
    config: dict[str, Any] | None,
    bounds: tuple[int, int, int, int],
    showcase_scale: float = 1.0,
) -> list[dict[str, Any]]:
    """Combine calibrated LANDMARKS_CORE with any full-Macau landmarks inside showcase bounds."""
    x_min, y_min, x_max, y_max = bounds
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _in_bounds(lm: dict[str, Any]) -> bool:
        return (x_min <= lm["qx"] <= x_max + 1) and (y_min <= lm["qy"] <= y_max + 1)

    for lm in LANDMARKS_CORE:
        if _in_bounds(lm):
            entry = dict(lm)
            if showcase_scale != 1.0:
                entry["zoom"] = round(max(1.0, float(lm["zoom"]) * showcase_scale), 2)
            out.append(entry)
            seen_ids.add(lm["id"])

    if config is not None:
        for lm in _build_full_macau_landmarks(config):
            if lm["id"] in seen_ids or not _in_bounds(lm):
                continue
            entry = dict(lm)
            base_z = max(1.2, min(2.4, float(lm["zoom"]) * 1.4))
            entry["zoom"] = round(
                base_z if showcase_scale == 1.0 else max(0.9, base_z * showcase_scale),
                2,
            )
            out.append(entry)
            seen_ids.add(lm["id"])
    return out


def build_shared_retro_palette_from_db(
    conn: sqlite3.Connection, max_colors: int = 192
) -> Image.Image | None:
    """Build a shared 192-color retro palette sampled across all AI-generated quadrants."""
    rows = conn.execute(
        """
        SELECT generation
        FROM quadrants
        WHERE generation IS NOT NULL
          AND COALESCE(notes, '') != ?
        ORDER BY quadrant_y, quadrant_x
        """,
        (PROCEDURAL_WATER_NOTE,),
    ).fetchall()
    if not rows:
        return None

    total = len(rows)
    max_samples = 64
    if total > max_samples:
        indices = [int(i * (total - 1) / (max_samples - 1)) for i in range(max_samples)]
        sampled_rows = [rows[i] for i in indices]
    else:
        sampled_rows = rows

    images: list[Image.Image] = []
    try:
        for r in sampled_rows:
            raw_im = png_bytes_to_image(r["generation"]).convert("RGB")
            harm_im = harmonize_water_quadrant(raw_im)
            raw_im.close()
            images.append(harm_im)
        return build_shared_retro_palette(
            images,
            max_colors=max_colors,
            extra_colors=list(WATER_PALETTE),
            sharpen=True,
        )
    finally:
        for im in images:
            im.close()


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
            entry: dict[str, Any] = {
                "id": lm["id"],
                "label": lm["label"],
                "sub": lm["sub"],
                "x": round(nx, 5),
                "y": round(ny, 5),
                "zoom": lm["zoom"],
            }
            for key in ("zone", "tier", "category", "desc"):
                if key in lm:
                    entry[key] = lm[key]
            out.append(entry)
    return out


def _normalize_regions(
    regions: list[dict[str, Any]], bounds: tuple[int, int, int, int]
) -> list[dict[str, Any]]:
    x_min, y_min, x_max, y_max = bounds
    w_q = x_max - x_min + 1
    h_q = y_max - y_min + 1
    out: list[dict[str, Any]] = []
    for reg in regions:
        nx = (reg["qx"] - x_min) / w_q
        ny = (reg["qy"] - y_min) / h_q
        if 0.0 <= nx <= 1.0 and 0.0 <= ny <= 1.0:
            out.append(
                {
                    "id": reg["id"],
                    "label": reg["label"],
                    "sub": reg["sub"],
                    "x": round(nx, 5),
                    "y": round(ny, 5),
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


def _prepare_quadrant_image(
    render_blob: bytes | None,
    gen_blob: bytes | None,
    notes: str,
    layer: str,
    cell_px: int,
    scale: float,
    retro_generated: bool,
    pixel_size: int,
    max_colors: int,
    dither_strength: float,
    palette_img: Image.Image | None,
) -> Image.Image | None:
    if layer == "render":
        blob = render_blob
        is_gen = False
    elif layer == "generation":
        blob = gen_blob
        is_gen = gen_blob is not None
    else:
        blob = gen_blob if gen_blob is not None else render_blob
        is_gen = gen_blob is not None
    if blob is None:
        return None

    is_proc_water = is_gen and (notes == PROCEDURAL_WATER_NOTE)
    q_img = png_bytes_to_image(blob).convert("RGB")
    if is_gen and not is_proc_water:
        q_harm = harmonize_water_quadrant(q_img)
        q_img.close()
        q_img = q_harm
    if retro_generated and is_gen:
        if is_proc_water:
            if q_img.size != (cell_px, cell_px):
                q_img = q_img.resize((cell_px, cell_px), resample=Image.Resampling.NEAREST)
        else:
            if q_img.size != (cell_px, cell_px):
                q_img = q_img.resize((cell_px, cell_px), resample=Image.Resampling.BOX)
            eff_px = max(1, int(round(pixel_size * scale)))
            q_retro = pixelize_retro(
                q_img,
                pixel_size=eff_px,
                max_colors=max_colors,
                dither_strength=dither_strength,
                sharpen=True,
                palette_img=palette_img,
            )
            q_img.close()
            q_img = q_retro
    elif q_img.size != (cell_px, cell_px):
        resample = (
            Image.Resampling.NEAREST
            if is_proc_water
            else Image.Resampling.LANCZOS
        )
        q_img = q_img.resize((cell_px, cell_px), resample=resample)
    return q_img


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
    retro_generated: bool = False,
    pixel_size: int = 2,
    max_colors: int = 192,
    dither_strength: float = 20.0,
    palette_img: Image.Image | None = None,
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
        canvas = Image.new("RGB", (width, height), bg_color)
        rows = conn.execute(
            """
            SELECT quadrant_x, quadrant_y, render, generation, COALESCE(notes, '') AS notes
            FROM quadrants
            WHERE quadrant_x BETWEEN ? AND ?
              AND quadrant_y BETWEEN ? AND ?
            """,
            (x_min, x_max, y_min, y_max),
        ).fetchall()
        for row in rows:
            q_img = _prepare_quadrant_image(
                render_blob=row["render"],
                gen_blob=row["generation"],
                notes=str(row["notes"] or ""),
                layer=layer,
                cell_px=cell_px,
                scale=scale,
                retro_generated=retro_generated,
                pixel_size=pixel_size,
                max_colors=max_colors,
                dither_strength=dither_strength,
                palette_img=palette_img,
            )
            if q_img is None:
                continue
            canvas.paste(
                q_img,
                ((int(row["quadrant_x"]) - x_min) * cell_px, (int(row["quadrant_y"]) - y_min) * cell_px),
            )
            q_img.close()
        try:
            return export_image_to_dzi(
                canvas,
                out_dir,
                name,
                tile_size=tile_size,
                overlap=overlap,
                fmt=fmt,
                lossless=lossless,
                quality=quality,
            )
        finally:
            canvas.close()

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
            SELECT quadrant_x, render, generation, COALESCE(notes, '') AS notes
            FROM quadrants
            WHERE quadrant_y = ?
              AND quadrant_x BETWEEN ? AND ?
            """,
            (qy, x_min, x_max),
        ).fetchall()

        for row in rows:
            qx = int(row["quadrant_x"])
            q_img = _prepare_quadrant_image(
                render_blob=row["render"],
                gen_blob=row["generation"],
                notes=str(row["notes"] or ""),
                layer=layer,
                cell_px=cell_px,
                scale=scale,
                retro_generated=retro_generated,
                pixel_size=pixel_size,
                max_colors=max_colors,
                dither_strength=dither_strength,
                palette_img=palette_img,
            )
            if q_img is None:
                continue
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
        full_quality = 92

        config = get_stored_config(conn)
        if config is None:
            cfg_path = Path("macao_config.json")
            config = load_config(cfg_path) if cfg_path.exists() else None

        ai_bounds_dict = get_ai_generated_bounds(conn)
        if ai_bounds_dict is not None:
            showcase_bounds = (
                ai_bounds_dict["x_min"],
                ai_bounds_dict["y_min"],
                ai_bounds_dict["x_max"],
                ai_bounds_dict["y_max"],
            )
            showcase_w_q = ai_bounds_dict["width_q"]
            showcase_h_q = ai_bounds_dict["height_q"]
        else:
            showcase_bounds = DOWNTOWN_BOUNDS
            showcase_w_q = DOWNTOWN_BOUNDS[2] - DOWNTOWN_BOUNDS[0] + 1
            showcase_h_q = DOWNTOWN_BOUNDS[3] - DOWNTOWN_BOUNDS[1] + 1

        max_span = max(showcase_w_q, showcase_h_q)
        if max_span <= 16:
            showcase_scale = 1.0
            retro_lossless = True
            retro_quality = 100
            hd_quality = 92
        else:
            showcase_scale = 0.5
            retro_lossless = False
            retro_quality = 92
            hd_quality = 90

        print(f"🎨 构建共享 {colors} 色复古调色盘...")
        shared_palette = build_shared_retro_palette_from_db(conn, max_colors=colors)

        # 1. Retro Pixel Showcase (all AI-generated quadrants, fine pixel grid + shared palette)
        print(
            f"🕹️ [1/3] 导出 downtown_retro ({showcase_w_q}×{showcase_h_q} 象限, "
            f"scale={showcase_scale}, {pixel_size}px Bayer, lossless={retro_lossless})..."
        )
        retro_info = export_db_to_dzi(
            conn,
            out_dir,
            "downtown_retro",
            bounds=showcase_bounds,
            layer="generation",
            scale=showcase_scale,
            fmt="webp",
            lossless=retro_lossless,
            quality=retro_quality,
            retro_generated=True,
            pixel_size=pixel_size,
            max_colors=colors,
            dither_strength=dither,
            palette_img=shared_palette,
        )
        gc.collect()
        print(
            f"   -> {retro_info['width']}x{retro_info['height']}, "
            f"{retro_info['tile_count']} tiles (lossless={retro_lossless})"
        )

        # 2. HD Illustration Showcase (exact same bounds/scale/landmarks as downtown_retro)
        print(
            f"✨ [2/3] 导出 downtown_hd ({showcase_w_q}×{showcase_h_q} 象限, scale={showcase_scale})..."
        )
        hd_info = export_db_to_dzi(
            conn,
            out_dir,
            "downtown_hd",
            bounds=showcase_bounds,
            layer="generation",
            scale=showcase_scale,
            fmt="webp",
            lossless=False,
            quality=hd_quality,
            retro_generated=False,
        )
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

        # 3. Full Hybrid Progress (fine retro pixel art applied to all generated tiles!)
        print(
            f"🗺️ [3/3] 导出 {layer_id} ({width_q}×{height_q} 象限, scale={effective_full_scale}, "
            f"细像素 Bayer + 流式低内存导出)..."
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
            retro_generated=True,
            pixel_size=pixel_size,
            max_colors=colors,
            dither_strength=dither,
            palette_img=shared_palette,
        )
        print(
            f"   -> {pen_info['width']}x{pen_info['height']}, {pen_info['tile_count']} tiles"
        )
    finally:
        conn.close()

    showcase_landmarks = _normalize_landmarks(
        _build_showcase_landmarks(config, showcase_bounds, showcase_scale),
        showcase_bounds,
    )
    if is_full_macau and config is not None:
        pen_landmarks = _build_full_macau_landmarks(config)
        pen_regions = _normalize_regions(_build_macau_regions(config), full_bounds)
    else:
        pen_landmarks = LANDMARKS_CORE + LANDMARKS_EXTRA_PENINSULA
        pen_regions = []

    metadata: dict[str, Any] = {
        "title": "Zhen · Isometric Macau",
        "export_id": str(int(time.time())),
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
                "bounds": list(showcase_bounds),
                **retro_info,
                "landmarks": showcase_landmarks,
                "regions": [],
            },
            {
                "id": "downtown_hd",
                "label": "高清插画",
                "shortLabel": "高清插画",
                "icon": "✨",
                "pixelated": False,
                "syncGroup": "downtown",
                "bounds": list(showcase_bounds),
                **hd_info,
                "landmarks": showcase_landmarks,
                "regions": [],
            },
            {
                "id": layer_id,
                "label": layer_label,
                "shortLabel": layer_short,
                "icon": "🗺️",
                "pixelated": True,
                "syncGroup": layer_id,
                "bounds": list(full_bounds),
                **pen_info,
                "landmarks": _normalize_landmarks(pen_landmarks, full_bounds),
                "regions": pen_regions,
            },
        ],
    }

    meta_path = out_dir / "metadata.json"
    meta_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"✅ 已生成 metadata.json: {meta_path}")
    return metadata


def refresh_metadata_only(gen_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Update stats, landmarks, and regions in metadata.json without re-encoding tiles."""
    meta_path = out_dir / "metadata.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"metadata.json not found: {meta_path}")

    metadata: dict[str, Any] = json.loads(meta_path.read_text(encoding="utf-8"))
    metadata["export_id"] = str(int(time.time()))
    config = None
    db_path = gen_dir / "quadrants.db"
    if db_path.exists():
        conn = open_db(gen_dir)
        try:
            metadata["stats"] = get_stats(conn)
            config = get_stored_config(conn)
        finally:
            conn.close()

    if config is None:
        cfg_path = Path("macao_config.json")
        if cfg_path.exists():
            config = load_config(cfg_path)

    for layer in metadata.get("layers", []):
        bounds = tuple(layer["bounds"])
        lid = layer["id"]
        if lid in ("downtown_retro", "downtown_hd"):
            bw = bounds[2] - bounds[0] + 1
            bh = bounds[3] - bounds[1] + 1
            s_scale = 1.0 if max(bw, bh) <= 16 else 0.5
            layer["landmarks"] = _normalize_landmarks(
                _build_showcase_landmarks(config, bounds, s_scale), bounds
            )
            layer["regions"] = []
        elif lid == "macau_full" and config is not None:
            layer["pixelated"] = True
            layer["landmarks"] = _normalize_landmarks(
                _build_full_macau_landmarks(config), bounds
            )
            layer["regions"] = _normalize_regions(_build_macau_regions(config), bounds)
        else:
            layer["landmarks"] = _normalize_landmarks(
                LANDMARKS_CORE + LANDMARKS_EXTRA_PENINSULA, bounds
            )
            layer["regions"] = []

    meta_path.write_text(
        json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(f"✅ 已刷新 metadata.json（未重切瓦片）: {meta_path}")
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
    parser.add_argument(
        "--metadata-only",
        action="store_true",
        help="仅更新 metadata.json 的地标、片区标签与统计数据，不重新导出 WebP 瓦片",
    )
    args = parser.parse_args()

    if args.metadata_only:
        refresh_metadata_only(gen_dir=args.gen_dir, out_dir=args.out_dir)
        return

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
