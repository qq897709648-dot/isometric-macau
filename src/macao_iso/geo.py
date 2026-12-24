"""Geographic projection, quadrant grid math, splitting, and Omni-Infill helpers."""

from __future__ import annotations

import json
import math
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

QUADRANT_SIZE = 512
TILE_SIZE = QUADRANT_SIZE * 2

# Quadrant offsets inside a 2x2 tile: 0=TL, 1=TR, 2=BL, 3=BR
QUADRANT_OFFSETS: list[tuple[int, int]] = [
    (0, 0),  # TL (index 0)
    (1, 0),  # TR (index 1)
    (0, 1),  # BL (index 2)
    (1, 1),  # BR (index 3)
]

# Approximate Macau SAR land + cross-harbour bridge polygons in (lat, lon)
MACAU_POLYGONS: dict[str, list[tuple[float, float]]] = {
    "peninsula": [
        (22.2175, 113.5360), (22.2185, 113.5535), (22.2145, 113.5675),
        (22.2085, 113.5775), (22.1985, 113.5775), (22.1920, 113.5625),
        (22.1850, 113.5520), (22.1775, 113.5415), (22.1775, 113.5325),
        (22.1865, 113.5290), (22.2040, 113.5345),
    ],
    "bridges": [
        (22.1840, 113.5315), (22.1955, 113.5680), (22.1930, 113.5780),
        (22.1650, 113.5810), (22.1605, 113.5355),
    ],
    "taipa_cotai": [
        (22.1665, 113.5375), (22.1680, 113.5825), (22.1605, 113.5970),
        (22.1310, 113.5970), (22.1310, 113.5510), (22.1490, 113.5480),
        (22.1580, 113.5405),
    ],
    "coloane": [
        (22.1355, 113.5505), (22.1365, 113.5965), (22.1235, 113.5965),
        (22.1155, 113.5890), (22.1045, 113.5665), (22.1045, 113.5490),
        (22.1210, 113.5485),
    ],
}

# Contiguous even-sized quadrant bounding boxes (x_min, y_min, x_max, y_max) inclusive
PRESETS: dict[str, dict[str, Any]] = {
    "mini": {
        "label": "迷你验证区（新葡京 + 葡京）",
        "bounds": (-2, -2, 1, 1),  # 4x4 quadrants = 4 tiles (2048x2048)
    },
    "core": {
        "label": "半岛核心区（新葡京 / 议事亭 / 大三巴 / 十六浦 / 南湾湖）",
        "bounds": (-4, -5, 3, 2),  # 8x8 quadrants = 16 tiles (4096x4096)
    },
    "peninsula": {
        "label": "澳门半岛全核心（含旅游塔 / 西湾湖 / 东望洋 / 外港）",
        "bounds": (-8, -8, 7, 7),  # 16x16 quadrants = 64 tiles (8192x8192)
    },
    "macau_peninsula": {
        "label": "澳门半岛全境（关闸 / 青洲 / 东望洋 / A区 / 妈阁 / 旅游塔）",
        "bounds": (-10, -13, 24, 5),
        "polygons": [MACAU_POLYGONS["peninsula"]],
    },
    "macau_bridges": {
        "label": "跨海大桥走廊（西湾 / 嘉乐庇 / 友谊 / 澳门大桥）",
        "bounds": (-12, 1, 22, 17),
        "polygons": [MACAU_POLYGONS["bridges"]],
    },
    "macau_taipa_cotai": {
        "label": "氹仔 + 路氹城 + 澳门机场",
        "bounds": (-10, 11, 24, 37),
        "polygons": [MACAU_POLYGONS["taipa_cotai"]],
    },
    "macau_coloane": {
        "label": "路环全境（石排湾 / 路环市区 / 黑沙 / 竹湾 / 九澳）",
        "bounds": (-16, 29, 22, 45),
        "polygons": [MACAU_POLYGONS["coloane"]],
    },
    "macau_full": {
        "label": "全澳全境（半岛 + 四大桥 + 氹仔 + 路氹 + 机场 + 路环）",
        "bounds": (-16, -13, 24, 45),
        "polygons": list(MACAU_POLYGONS.values()),
    },
}

DEFAULT_BG_COLOR = (26, 29, 36, 255)
INFILL_BORDER_COLOR = (255, 0, 0, 255)


def load_config(config_path: Path | str) -> dict[str, Any]:
    """Load a generation/macao configuration JSON file."""
    path = Path(config_path)
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def calculate_offset(
    lat_center: float,
    lon_center: float,
    shift_x_px: float,
    shift_y_px: float,
    view_height_meters: float,
    viewport_height_px: int,
    azimuth_deg: float,
    elevation_deg: float,
) -> tuple[float, float]:
    """
    Calculate the new (lat, lon) center after shifting an orthographic view
    by (shift_x_px, shift_y_px) pixels.

    Matches cannoneyed/isometric-nyc seed_tiles.py exactly:
    - shift_x_px > 0 moves right across the viewport
    - shift_y_px > 0 moves up across the viewport (so increasing quadrant_y uses negative shift_y_px)
    """
    meters_per_pixel = view_height_meters / viewport_height_px

    shift_right_meters = shift_x_px * meters_per_pixel
    shift_up_meters = shift_y_px * meters_per_pixel

    elev_rad = math.radians(elevation_deg)
    sin_elev = math.sin(elev_rad)

    if abs(sin_elev) < 1e-6:
        raise ValueError(f"Elevation {elevation_deg} is too close to 0/180.")

    delta_rot_x = shift_right_meters
    delta_rot_y = -shift_up_meters / sin_elev

    azimuth_rad = math.radians(azimuth_deg)
    cos_a = math.cos(azimuth_rad)
    sin_a = math.sin(azimuth_rad)

    delta_east_meters = delta_rot_x * cos_a + delta_rot_y * sin_a
    delta_north_meters = -delta_rot_x * sin_a + delta_rot_y * cos_a

    delta_lat = delta_north_meters / 111111.0
    delta_lon = delta_east_meters / (111111.0 * math.cos(math.radians(lat_center)))

    return lat_center + delta_lat, lon_center + delta_lon


def quadrant_to_tile_center(
    config: dict[str, Any], qx: int, qy: int
) -> tuple[float, float]:
    """
    Return the (lat, lng) center of the 1024x1024 tile whose TL quadrant is (qx, qy).

    At (qx, qy) == (0, 0), the center equals config['seed'].
    """
    seed_lat = float(config["seed"]["lat"])
    seed_lng = float(config["seed"]["lng"])
    view_height_meters = float(config["view_height_meters"])
    viewport_height_px = int(config.get("height_px", TILE_SIZE))
    azimuth_deg = float(config["camera_azimuth_degrees"])
    elevation_deg = float(config["camera_elevation_degrees"])

    if qx == 0 and qy == 0:
        return seed_lat, seed_lng

    shift_x_px = qx * QUADRANT_SIZE
    shift_y_px = -qy * QUADRANT_SIZE
    return calculate_offset(
        seed_lat,
        seed_lng,
        shift_x_px,
        shift_y_px,
        view_height_meters,
        viewport_height_px,
        azimuth_deg,
        elevation_deg,
    )


def latlon_to_quadrant(
    config: dict[str, Any], lat: float, lon: float
) -> tuple[float, float]:
    """
    Invert calculate_offset around config['seed'] to continuous quadrant coords.

    Returns (qx, qy) where tile (0, 0) spans [0..2] x [0..2] and seed is at (1, 1).
    """
    seed_lat = float(config["seed"]["lat"])
    seed_lng = float(config["seed"]["lng"])
    view_height_meters = float(config["view_height_meters"])
    viewport_height_px = int(config.get("height_px", TILE_SIZE))
    azimuth_deg = float(config["camera_azimuth_degrees"])
    elevation_deg = float(config["camera_elevation_degrees"])

    elev_rad = math.radians(elevation_deg)
    sin_elev = math.sin(elev_rad)
    if abs(sin_elev) < 1e-6:
        raise ValueError(f"Elevation {elevation_deg} is too close to 0/180.")

    azimuth_rad = math.radians(azimuth_deg)
    cos_a = math.cos(azimuth_rad)
    sin_a = math.sin(azimuth_rad)

    delta_north_meters = (lat - seed_lat) * 111111.0
    delta_east_meters = (lon - seed_lng) * (111111.0 * math.cos(math.radians(seed_lat)))

    delta_rot_x = delta_east_meters * cos_a - delta_north_meters * sin_a
    delta_rot_y = delta_east_meters * sin_a + delta_north_meters * cos_a

    shift_right_meters = delta_rot_x
    shift_up_meters = -delta_rot_y * sin_elev

    meters_per_pixel = view_height_meters / viewport_height_px
    shift_x_px = shift_right_meters / meters_per_pixel
    shift_y_px = shift_up_meters / meters_per_pixel

    return shift_x_px / QUADRANT_SIZE + 1.0, -shift_y_px / QUADRANT_SIZE + 1.0


def point_in_polygon(
    lat: float, lon: float, polygon: list[tuple[float, float]]
) -> bool:
    """Ray-casting point-in-polygon check for (lat, lon) coordinates."""
    inside = False
    n = len(polygon)
    for i in range(n):
        y1, x1 = polygon[i]
        y2, x2 = polygon[(i + 1) % n]
        if ((y1 > lat) != (y2 > lat)) and (
            lon < (x2 - x1) * (lat - y1) / (y2 - y1 + 1e-12) + x1
        ):
            inside = not inside
    return inside


def plan_serpentine_tiles(
    x_min: int, y_min: int, x_max: int, y_max: int
) -> list[tuple[int, int]]:
    """
    Generate non-overlapping 2x2 tile origin coordinates (qx, qy) covering
    [x_min..x_max] x [y_min..y_max] in serpentine order to maximize 3D cache reuse.
    """
    if x_min > x_max or y_min > y_max:
        raise ValueError(f"Invalid bounds: ({x_min}, {y_min})..({x_max}, {y_max})")

    ys = list(range(y_min, y_max + 1, 2))
    xs = list(range(x_min, x_max + 1, 2))

    origins: list[tuple[int, int]] = []
    for row_idx, qy in enumerate(ys):
        row_xs = xs if row_idx % 2 == 0 else list(reversed(xs))
        for qx in row_xs:
            origins.append((qx, qy))
    return origins


def plan_masked_serpentine_tiles(
    config: dict[str, Any],
    x_min: int,
    y_min: int,
    x_max: int,
    y_max: int,
    polygons: list[list[tuple[float, float]]],
) -> list[tuple[int, int]]:
    """
    Filter serpentine 2x2 tile origins to those intersecting any target polygon.

    Samples 9 points across each tile footprint (offsets -0.5, 0.0, 0.5) so coastal
    tiles and narrow bridges are retained without capturing empty ocean.
    """
    selected: list[tuple[int, int]] = []
    for qx, qy in plan_serpentine_tiles(x_min, y_min, x_max, y_max):
        hit = False
        for ox in (-0.5, 0.0, 0.5):
            if hit:
                break
            for oy in (-0.5, 0.0, 0.5):
                lat, lon = quadrant_to_tile_center(config, qx + ox, qy + oy)
                if any(point_in_polygon(lat, lon, poly) for poly in polygons):
                    hit = True
                    break
        if hit:
            selected.append((qx, qy))
    return selected


def image_to_png_bytes(img: Image.Image) -> bytes:
    """Encode a PIL Image as PNG bytes."""
    buf = BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def png_bytes_to_image(data: bytes) -> Image.Image:
    """Decode PNG/JPEG bytes into an RGBA PIL Image."""
    return Image.open(BytesIO(data)).convert("RGBA")


def split_tile_into_quadrants(
    tile_img: Image.Image,
    quadrant_size: int = QUADRANT_SIZE,
    resample: Image.Resampling = Image.Resampling.LANCZOS,
) -> dict[tuple[int, int], Image.Image]:
    """
    Split a 2x2 tile image into four quadrant_size x quadrant_size images.

    Returns dict keyed by offset (dx, dy):
      (0, 0): TL, (1, 0): TR, (0, 1): BL, (1, 1): BR
    """
    expected = quadrant_size * 2
    img = tile_img.convert("RGBA")
    if img.size != (expected, expected):
        img = img.resize((expected, expected), resample=resample)

    return {
        (0, 0): img.crop((0, 0, quadrant_size, quadrant_size)),
        (1, 0): img.crop((quadrant_size, 0, expected, quadrant_size)),
        (0, 1): img.crop((0, quadrant_size, quadrant_size, expected)),
        (1, 1): img.crop((quadrant_size, quadrant_size, expected, expected)),
    }


def build_infill_template(
    quadrants_map: dict[tuple[int, int], tuple[bytes | None, bytes | None]],
    target_offsets: list[tuple[int, int]],
    border_px: int = 2,
    quadrant_size: int = QUADRANT_SIZE,
) -> Image.Image:
    """
    Build a 1024x1024 Omni-Infill template for seamless neighbor continuation.

    - Non-target quadrants use `generation` pixels (falling back to `render` if missing).
    - Target quadrants use raw `render` pixels.
    - A crisp solid red (#FF0000) border of width `border_px` is drawn strictly
      along the outer perimeter edges of the target region inside target cells.
    """
    target_set = set(target_offsets)
    canvas_size = quadrant_size * 2
    canvas = Image.new("RGBA", (canvas_size, canvas_size), DEFAULT_BG_COLOR)

    for dx, dy in QUADRANT_OFFSETS:
        render_bytes, gen_bytes = quadrants_map.get((dx, dy), (None, None))
        if (dx, dy) in target_set:
            src_bytes = render_bytes
        else:
            src_bytes = gen_bytes if gen_bytes is not None else render_bytes

        if src_bytes is None:
            continue

        quad_img = png_bytes_to_image(src_bytes)
        if quad_img.size != (quadrant_size, quadrant_size):
            quad_img = quad_img.resize(
                (quadrant_size, quadrant_size), resample=Image.Resampling.LANCZOS
            )
        canvas.paste(quad_img, (dx * quadrant_size, dy * quadrant_size))

    if border_px > 0 and target_set:
        draw = ImageDraw.Draw(canvas)
        for dx, dy in sorted(target_set):
            x0 = dx * quadrant_size
            y0 = dy * quadrant_size
            x1 = x0 + quadrant_size - 1
            y1 = y0 + quadrant_size - 1

            # Draw red edge strictly inside the target cell whenever that side faces a non-target cell
            if (dx, dy - 1) not in target_set:
                draw.rectangle([x0, y0, x1, y0 + border_px - 1], fill=INFILL_BORDER_COLOR)
            if (dx, dy + 1) not in target_set:
                draw.rectangle([x0, y1 - border_px + 1, x1, y1], fill=INFILL_BORDER_COLOR)
            if (dx - 1, dy) not in target_set:
                draw.rectangle([x0, y0, x0 + border_px - 1, y1], fill=INFILL_BORDER_COLOR)
            if (dx + 1, dy) not in target_set:
                draw.rectangle([x1 - border_px + 1, y0, x1, y1], fill=INFILL_BORDER_COLOR)

    return canvas
