"""CLI helper to export 2x2 render/infill tiles and import generated pixel art into quadrants.db."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

from macao_iso.db import (
    get_quadrant,
    get_stats,
    get_stored_config,
    open_db,
    upsert_quadrant_generation,
)
from macao_iso.geo import (
    QUADRANT_OFFSETS,
    QUADRANT_SIZE,
    build_infill_template,
    image_to_png_bytes,
    load_config,
    split_tile_into_quadrants,
)


def _parse_targets(raw: str) -> list[tuple[int, int]]:
    indices: list[int] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        idx = int(p)
        if idx not in (0, 1, 2, 3):
            raise ValueError(f"Invalid target quadrant index: {idx} (expected 0..3)")
        if idx not in indices:
            indices.append(idx)
    if not indices:
        return list(QUADRANT_OFFSETS)
    return [QUADRANT_OFFSETS[i] for i in indices]


def cmd_export(args: argparse.Namespace) -> None:
    target_offsets = _parse_targets(args.targets)
    conn = open_db(args.gen_dir)
    try:
        qmap: dict[tuple[int, int], tuple[bytes | None, bytes | None]] = {}
        for dx, dy in QUADRANT_OFFSETS:
            qmap[(dx, dy)] = get_quadrant(conn, args.qx + dx, args.qy + dy)
    finally:
        conn.close()

    if args.mode == "render":
        img = build_infill_template(
            {k: (v[0], None) for k, v in qmap.items()},
            target_offsets=[],
            border_px=0,
            quadrant_size=QUADRANT_SIZE,
        )
    else:
        img = build_infill_template(
            qmap,
            target_offsets=target_offsets,
            border_px=args.border_px,
            quadrant_size=QUADRANT_SIZE,
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    img.save(args.out, format="PNG")
    print(
        f"✅ 已导出 {args.mode} 模板: {args.out} "
        f"({img.width}x{img.height} px, tile=({args.qx},{args.qy}), targets={args.targets})"
    )


def cmd_import(args: argparse.Namespace) -> None:
    target_offsets = _parse_targets(args.targets)
    if not args.image.exists():
        raise FileNotFoundError(f"Image not found: {args.image}")

    uploaded = Image.open(args.image).convert("RGBA")
    resampler = (
        Image.Resampling.NEAREST
        if args.resample == "NEAREST"
        else Image.Resampling.LANCZOS
    )
    quads = split_tile_into_quadrants(
        uploaded, quadrant_size=QUADRANT_SIZE, resample=resampler
    )

    conn = open_db(args.gen_dir)
    try:
        config = get_stored_config(conn) or load_config(args.config)
        saved: list[tuple[int, int]] = []
        for dx, dy in target_offsets:
            qx = args.qx + dx
            qy = args.qy + dy
            upsert_quadrant_generation(
                conn,
                config,
                qx,
                qy,
                image_to_png_bytes(quads[(dx, dy)]),
            )
            saved.append((qx, qy))
        conn.commit()
        stats = get_stats(conn)
    finally:
        conn.close()

    print(
        f"✅ 已写回 {len(saved)} 个象限: {saved} | "
        f"当前库统计: total={stats['total']}, rendered={stats['rendered']}, generated={stats['generated']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="导出 2×2 3D/红框续画模板，或将像素化结果切片写回 quadrants.db。"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_exp = sub.add_parser("export", help="导出 1024×1024 render 或 infill 模板")
    p_exp.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    p_exp.add_argument("--qx", type=int, required=True)
    p_exp.add_argument("--qy", type=int, required=True)
    p_exp.add_argument("--mode", choices=["render", "infill"], default="render")
    p_exp.add_argument("--targets", type=str, default="0,1,2,3")
    p_exp.add_argument("--border-px", type=int, default=2)
    p_exp.add_argument("--out", type=Path, required=True)
    p_exp.set_defaults(func=cmd_export)

    p_imp = sub.add_parser("import", help="将 2×2 像素画切片写回 quadrants.db")
    p_imp.add_argument("--gen-dir", type=Path, default=Path("generations/macao"))
    p_imp.add_argument("--config", type=Path, default=Path("macao_config.json"))
    p_imp.add_argument("--qx", type=int, required=True)
    p_imp.add_argument("--qy", type=int, required=True)
    p_imp.add_argument("--targets", type=str, default="0,1,2,3")
    p_imp.add_argument("--image", type=Path, required=True)
    p_imp.add_argument("--resample", choices=["LANCZOS", "NEAREST"], default="LANCZOS")
    p_imp.set_defaults(func=cmd_import)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
