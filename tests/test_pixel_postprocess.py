"""Unit tests for pure-Pillow retro pixel-art post-processing."""

from __future__ import annotations

from PIL import Image

from macao_iso.pixel_postprocess import make_comparison_image, pixelize_retro


def _make_gradient_image(w: int = 128, h: int = 96) -> Image.Image:
    img = Image.new("RGB", (w, h))
    pixels = [
        (
            x * 255 // max(1, w - 1),
            y * 255 // max(1, h - 1),
            (x + y) * 255 // max(1, w + h - 2),
        )
        for y in range(h)
        for x in range(w)
    ]
    img.putdata(pixels)
    return img


def test_pixelize_retro_dimensions_palette_and_block_uniformity():
    src = _make_gradient_image(128, 96)
    max_colors = 32
    p = 2
    out = pixelize_retro(src, pixel_size=p, max_colors=max_colors, dither_strength=18.0)

    assert out.size == src.size
    colors = out.getcolors(maxcolors=512)
    assert colors is not None
    assert len(colors) <= max_colors

    px = out.load()
    for by in range(0, src.height, p):
        for bx in range(0, src.width, p):
            ref = px[bx, by]
            for dy in range(p):
                for dx in range(p):
                    assert px[bx + dx, by + dy] == ref


def test_make_comparison_image():
    src = _make_gradient_image(128, 128)
    retro = pixelize_retro(src, pixel_size=2, max_colors=64, dither_strength=16.0)
    comp = make_comparison_image(src, retro, crop_box=(16, 16, 80, 80), zoom=2)
    # 64*2 = 128 per side -> 128*2 + 4 divider = 260 wide, 128 + 44 header = 172 tall
    assert comp.size == (260, 172)
