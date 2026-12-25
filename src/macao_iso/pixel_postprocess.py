"""Retro 1990s SVGA pixel-art post-processor using pure Pillow (grid snap, MEDIANCUT palette, 4x4 Bayer dithering)."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter

# Classic 4x4 ordered Bayer threshold matrix (0..15)
BAYER_4X4: list[list[int]] = [
    [0, 8, 2, 10],
    [12, 4, 14, 6],
    [3, 11, 1, 9],
    [15, 7, 13, 5],
]


def _make_bayer_offset_images(
    width: int, height: int, strength: float
) -> tuple[Image.Image, Image.Image]:
    """Build tiled RGB positive and negative 4x4 Bayer offset images in pure bytes."""
    pos_rows: list[bytes] = []
    neg_rows: list[bytes] = []
    row_reps = (width + 3) // 4

    for y in range(4):
        p_row = bytearray()
        n_row = bytearray()
        for x in range(4):
            offset = ((BAYER_4X4[y][x] / 16.0) - 0.5) * strength
            p_val = max(0, min(255, int(round(offset))))
            n_val = max(0, min(255, int(round(-offset))))
            p_row.extend((p_val, p_val, p_val))
            n_row.extend((n_val, n_val, n_val))
        pos_rows.append((bytes(p_row) * row_reps)[: width * 3])
        neg_rows.append((bytes(n_row) * row_reps)[: width * 3])

    col_reps = (height + 3) // 4
    pos_bytes = (b"".join(pos_rows) * col_reps)[: width * height * 3]
    neg_bytes = (b"".join(neg_rows) * col_reps)[: width * height * 3]

    return (
        Image.frombytes("RGB", (width, height), pos_bytes),
        Image.frombytes("RGB", (width, height), neg_bytes),
    )


def build_shared_retro_palette(
    images: list[Image.Image],
    max_colors: int = 192,
    extra_colors: list[tuple[int, int, int]] | None = None,
    sharpen: bool = True,
) -> Image.Image:
    """
    Build a shared indexed palette across multiple tiles so adjacent quadrants
    and streaming row strips quantize identically with zero boundary color seams.
    """
    if max_colors < 2 or max_colors > 256:
        raise ValueError(f"max_colors must be in [2, 256], got {max_colors}")

    samples = images[:64]
    thumb_sz = 64
    cols = max(1, min(8, len(samples) or 1))
    rows = (len(samples) + cols - 1) // cols if samples else 1
    extra_rows = 1 if extra_colors else 0
    mosaic_w = max(cols * thumb_sz, (len(extra_colors) * 16) if extra_colors else thumb_sz)
    mosaic_h = rows * thumb_sz + extra_rows * 16
    mosaic = Image.new("RGB", (mosaic_w, mosaic_h), (42, 113, 125))

    for idx, src in enumerate(samples):
        thumb = src.convert("RGB")
        if sharpen:
            thumb = thumb.filter(ImageFilter.UnsharpMask(radius=1.0, percent=135, threshold=2))
            thumb = ImageEnhance.Color(thumb).enhance(1.10)
        thumb = thumb.resize((thumb_sz, thumb_sz), resample=Image.Resampling.BOX)
        cx = (idx % cols) * thumb_sz
        cy = (idx // cols) * thumb_sz
        mosaic.paste(thumb, (cx, cy))

    if extra_colors:
        draw = ImageDraw.Draw(mosaic)
        y0 = rows * thumb_sz
        for i, rgb in enumerate(extra_colors):
            x0 = i * 16
            draw.rectangle([x0, y0, x0 + 15, y0 + 15], fill=rgb)

    return mosaic.quantize(
        colors=max_colors,
        method=Image.Quantize.MEDIANCUT,
        dither=Image.Dither.NONE,
    )


def pixelize_retro(
    img: Image.Image,
    pixel_size: int = 2,
    max_colors: int = 192,
    dither_strength: float = 20.0,
    sharpen: bool = True,
    palette_img: Image.Image | None = None,
) -> Image.Image:
    """
    Convert an isometric image into crisp late-1990s SVGA pixel art:
    1. Optional mild unsharp mask + slight saturation boost for retro pop.
    2. Downsample by pixel_size using BOX resampling onto a strict pixel grid.
    3. Extract an optimal <= max_colors indexed palette (MEDIANCUT), or reuse `palette_img`.
    4. Apply 4x4 ordered Bayer dithering via saturated add/subtract.
    5. Quantize to the fixed palette (no error diffusion) & nearest-upscale back to (W, H).
    """
    if pixel_size < 1:
        raise ValueError(f"pixel_size must be >= 1, got {pixel_size}")
    if max_colors < 2 or max_colors > 256:
        raise ValueError(f"max_colors must be in [2, 256], got {max_colors}")

    orig_w, orig_h = img.size
    work = img.convert("RGB")
    if sharpen:
        work = work.filter(ImageFilter.UnsharpMask(radius=1.0, percent=135, threshold=2))
        work = ImageEnhance.Color(work).enhance(1.10)

    gw = max(1, orig_w // pixel_size)
    gh = max(1, orig_h // pixel_size)
    cropped = work.crop((0, 0, gw * pixel_size, gh * pixel_size))
    small = (
        cropped
        if pixel_size == 1
        else cropped.resize((gw, gh), resample=Image.Resampling.BOX)
    )

    pal_img = (
        palette_img
        if palette_img is not None
        else small.quantize(
            colors=max_colors,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.NONE,
        )
    )

    if dither_strength > 0:
        pos_img, neg_img = _make_bayer_offset_images(gw, gh, float(dither_strength))
        dithered_src = ImageChops.subtract(ImageChops.add(small, pos_img), neg_img)
    else:
        dithered_src = small

    mapped = dithered_src.quantize(palette=pal_img, dither=Image.Dither.NONE).convert("RGB")
    return mapped.resize((orig_w, orig_h), resample=Image.Resampling.NEAREST)


def make_comparison_image(
    original: Image.Image,
    retro: Image.Image,
    crop_box: tuple[int, int, int, int] | None = None,
    zoom: int = 2,
    left_label: str = "ORIGINAL (AI Stylized)",
    right_label: str = "RETRO 2px BAYER SVGA",
) -> Image.Image:
    """Create a side-by-side zoomed comparison image with subtle divider and label bar."""
    orig_rgb = original.convert("RGB")
    retro_rgb = retro.convert("RGB")

    if crop_box is not None:
        orig_rgb = orig_rgb.crop(crop_box)
        retro_rgb = retro_rgb.crop(crop_box)

    if zoom > 1:
        size = (orig_rgb.width * zoom, orig_rgb.height * zoom)
        orig_rgb = orig_rgb.resize(size, resample=Image.Resampling.NEAREST)
        retro_rgb = retro_rgb.resize(size, resample=Image.Resampling.NEAREST)

    header_h = 44
    divider_w = 4
    w = orig_rgb.width
    h = orig_rgb.height
    canvas = Image.new("RGB", (w * 2 + divider_w, h + header_h), (18, 22, 29))
    canvas.paste(orig_rgb, (0, header_h))
    canvas.paste(retro_rgb, (w + divider_w, header_h))

    draw = ImageDraw.Draw(canvas)
    draw.rectangle([w, 0, w + divider_w - 1, h + header_h], fill=(245, 197, 66))
    draw.text((16, 15), left_label, fill=(230, 236, 245))
    draw.text((w + divider_w + 16, 15), right_label, fill=(110, 231, 183))
    return canvas


def main() -> None:
    parser = argparse.ArgumentParser(
        description="为澳门等距地图应用 90 年代复古像素网格 + 调色盘量化 + 4×4 Bayer 抖动后处理。"
    )
    parser.add_argument("--input", type=Path, required=True, help="输入 PNG/JPG 图片")
    parser.add_argument("--out", type=Path, required=True, help="输出复古像素 PNG 路径")
    parser.add_argument("--pixel-size", type=int, default=2, help="像素块大小（默认: 2）")
    parser.add_argument("--colors", type=int, default=192, help="调色盘颜色上限（默认: 192）")
    parser.add_argument("--dither", type=float, default=20.0, help="Bayer 抖动强度（默认: 20）")
    parser.add_argument("--no-sharpen", action="store_true", help="关闭轻度锐化预处理")
    parser.add_argument(
        "--compare-out",
        type=Path,
        default=None,
        help="可选：输出原图 vs 复古像素版并排对比图",
    )
    parser.add_argument(
        "--crop",
        type=str,
        default=None,
        help="对比图裁剪框 x0,y0,x1,y1（可选）",
    )
    parser.add_argument("--zoom", type=int, default=2, help="对比图放大倍数（默认: 2）")
    args = parser.parse_args()

    src = Image.open(args.input).convert("RGB")
    retro = pixelize_retro(
        src,
        pixel_size=args.pixel_size,
        max_colors=args.colors,
        dither_strength=args.dither,
        sharpen=not args.no_sharpen,
    )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    retro.save(args.out, format="PNG")
    colors_list = retro.getcolors(maxcolors=512)
    n_colors = len(colors_list) if colors_list is not None else -1
    print(
        f"✅ 已生成复古像素图: {args.out} "
        f"({retro.width}x{retro.height} px, pixel_size={args.pixel_size}, unique_colors={n_colors})"
    )

    if args.compare_out is not None:
        crop_box = None
        if args.crop:
            parts = [int(p.strip()) for p in args.crop.split(",")]
            if len(parts) != 4:
                raise ValueError("--crop 必须是 x0,y0,x1,y1")
            crop_box = (parts[0], parts[1], parts[2], parts[3])
        comp = make_comparison_image(
            src,
            retro,
            crop_box=crop_box,
            zoom=args.zoom,
            right_label=f"RETRO {args.pixel_size}px BAYER ({n_colors} colors)",
        )
        args.compare_out.parent.mkdir(parents=True, exist_ok=True)
        comp.save(args.compare_out, format="PNG")
        print(f"🖼️ 已生成对比图: {args.compare_out} ({comp.width}x{comp.height} px)")


if __name__ == "__main__":
    main()
