"""Single-session Playwright batch 3D tile capturer for Isometric Macau."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

from macao_iso.db import (
    get_bounds,
    get_stats,
    has_quadrant_render,
    init_db,
    upsert_quadrant_render,
)
from macao_iso.geo import (
    PRESETS,
    QUADRANT_OFFSETS,
    QUADRANT_SIZE,
    TILE_SIZE,
    image_to_png_bytes,
    load_config,
    plan_serpentine_tiles,
    png_bytes_to_image,
    quadrant_to_tile_center,
    split_tile_into_quadrants,
)
from macao_iso.stitch_preview import stitch_region

REPO_ROOT = Path(__file__).resolve().parents[2]
WEB_RENDER_DIR = REPO_ROOT / "web_render"

CHROMIUM_ARGS = [
    "--enable-webgl",
    "--use-gl=angle",
    "--ignore-gpu-blocklist",
]


def _is_server_alive(port: int, timeout: float = 2.0) -> bool:
    url = f"http://localhost:{port}/"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def _start_vite_server(port: int) -> subprocess.Popen[bytes]:
    npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
    print(f"🌐 未检测到本地服务，正在启动 web_render ({npm_cmd} run dev -- --port {port})...")
    proc = subprocess.Popen(
        [npm_cmd, "run", "dev", "--", "--port", str(port)],
        cwd=WEB_RENDER_DIR,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    deadline = time.time() + 30.0
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError("web_render 开发服务器启动失败，请手动检查 npm.cmd run dev。")
        if _is_server_alive(port):
            print(f"✅ web_render 已就绪: http://localhost:{port}/")
            return proc
        time.sleep(0.5)
    proc.terminate()
    raise TimeoutError(f"等待 http://localhost:{port}/ 启动超时。")


def _resolve_auth(cli_token: str | None) -> tuple[str, str]:
    """Return (query_param_name, token) without ever printing the raw token."""
    if cli_token and cli_token.strip():
        token = cli_token.strip()
        return ("cesiumToken" if token.startswith("eyJ") else "apiKey"), token

    cesium_token = (os.getenv("VITE_CESIUM_ION_TOKEN") or "").strip()
    if cesium_token:
        return "cesiumToken", cesium_token

    google_key = (os.getenv("VITE_GOOGLE_TILES_API_KEY") or "").strip()
    if google_key:
        return "apiKey", google_key

    print(
        "❌ 未找到 3D Tiles 密钥！\n"
        "请先在项目根目录创建 d:\\file\\macao\\.env 并填入：\n"
        '  VITE_CESIUM_ION_TOKEN="eyJ..."\n'
        "（或 VITE_GOOGLE_TILES_API_KEY=\"AIza...\"），\n"
        "也可以在命令中传参 --token \"eyJ...\"。"
    )
    sys.exit(2)


def _wait_for_tile_ready(page, timeout_s: float) -> dict:
    deadline = time.time() + timeout_s
    last_stats = {}
    while time.time() < deadline:
        stats = page.evaluate(
            "() => (window.MACAO_STUDIO ? window.MACAO_STUDIO.getStats() : null)"
        )
        if stats:
            last_stats = stats
            if stats.get("error"):
                raise RuntimeError(f"3D Tiles 加载报错: {stats['error']}")
            if stats.get("tilesLoaded"):
                return stats
        time.sleep(0.3)
    raise TimeoutError(
        f"等待瓦片加载超时（{timeout_s}s）。最后状态: {last_stats}"
    )


def _launch_browser(playwright, headless: bool):
    try:
        browser = playwright.chromium.launch(
            channel="chrome",
            headless=headless,
            args=CHROMIUM_ARGS,
        )
        print("🚀 使用系统 Google Chrome 启动渲染。")
        return browser
    except Exception:
        browser = playwright.chromium.launch(
            headless=headless,
            args=CHROMIUM_ARGS,
        )
        print("🚀 使用 Playwright 内置 Chromium 启动渲染。")
        return browser


def run_batch(args: argparse.Namespace) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    load_dotenv(REPO_ROOT / ".env")
    auth_param, auth_token = _resolve_auth(args.token)
    provider_label = "Cesium ion" if auth_param == "cesiumToken" else "Google Cloud"

    config = load_config(args.config)
    if args.preset:
        x_min, y_min, x_max, y_max = PRESETS[args.preset]["bounds"]
        preset_desc = f"{args.preset} — {PRESETS[args.preset]['label']}"
    else:
        if None in (args.x_min, args.y_min, args.x_max, args.y_max):
            raise ValueError("请指定 --preset，或同时指定 --x-min --y-min --x-max --y-max。")
        x_min, y_min, x_max, y_max = args.x_min, args.y_min, args.x_max, args.y_max
        preset_desc = f"自定义 ({x_min},{y_min})..({x_max},{y_max})"

    all_origins = plan_serpentine_tiles(x_min, y_min, x_max, y_max)
    db_path, conn = init_db(args.gen_dir, config)

    pending_origins: list[tuple[int, int]] = []
    for qx, qy in all_origins:
        if not args.overwrite and all(
            has_quadrant_render(conn, qx + dx, qy + dy) for dx, dy in QUADRANT_OFFSETS
        ):
            continue
        pending_origins.append((qx, qy))

    print(f"🗺️ 区域: {preset_desc}")
    print(f"🔐 数据源: {provider_label}（单会话复用模式，整批只消耗 1 次根会话）")
    print(f"💾 数据库: {db_path}")
    print(
        f"🧩 总瓦片块: {len(all_origins)}（每块 2×2 象限），待抓取: {len(pending_origins)}，已跳过: {len(all_origins) - len(pending_origins)}"
    )

    if not pending_origins:
        print("✨ 所有目标象限均已存在，无需重新抓取。如需覆盖请加 --overwrite。")
        conn.close()
        return

    server_proc = None
    try:
        if not _is_server_alive(args.port):
            server_proc = _start_vite_server(args.port)

        width_px = int(config.get("width_px", TILE_SIZE))
        height_px = int(config.get("height_px", TILE_SIZE))
        azimuth = float(config["camera_azimuth_degrees"])
        elevation = float(config["camera_elevation_degrees"])
        view_height = float(config["view_height_meters"])
        target_height = float(config.get("target_height_meters", 0))

        first_qx, first_qy = pending_origins[0]
        first_lat, first_lon = quadrant_to_tile_center(config, first_qx, first_qy)
        initial_query = urllib.parse.urlencode(
            {
                "export": "true",
                "lat": f"{first_lat:.7f}",
                "lon": f"{first_lon:.7f}",
                "azimuth": azimuth,
                "elevation": elevation,
                "view_height": view_height,
                "target_height": target_height,
                "width": width_px,
                "height": height_px,
                auth_param: auth_token,
            }
        )
        initial_url = f"http://localhost:{args.port}/?{initial_query}"

        batch_start = time.time()
        with sync_playwright() as p:
            browser = _launch_browser(p, headless=args.headless)
            try:
                page = browser.new_page(viewport={"width": width_px, "height": height_px})
                page.on("pageerror", lambda e: print(f"⚠️ 页面错误: {e}"))
                page.on("crash", lambda: print("💥 浏览器标签页崩溃"))
                print("⏳ 正在建立唯一 3D Tiles 会话并等待首块加载...")
                page.goto(initial_url, wait_until="domcontentloaded", timeout=60_000)
                page.wait_for_function("() => Boolean(window.MACAO_STUDIO)", timeout=30_000)

                for idx, (qx, qy) in enumerate(pending_origins, start=1):
                    tile_start = time.time()
                    lat, lon = quadrant_to_tile_center(config, qx, qy)

                    if idx > 1:
                        page.evaluate(
                            "p => window.MACAO_STUDIO.moveTo(p)",
                            {
                                "lat": lat,
                                "lon": lon,
                                "azimuth": azimuth,
                                "elevation": elevation,
                                "viewHeight": view_height,
                                "targetHeight": target_height,
                            },
                        )
                        time.sleep(0.25)

                    _wait_for_tile_ready(page, timeout_s=args.timeout)
                    tile_bytes = page.screenshot(
                        type="png",
                        clip={"x": 0, "y": 0, "width": width_px, "height": height_px},
                    )
                    tile_img = png_bytes_to_image(tile_bytes)
                    quads = split_tile_into_quadrants(tile_img, quadrant_size=QUADRANT_SIZE)

                    for (dx, dy), quad_img in quads.items():
                        upsert_quadrant_render(
                            conn,
                            config,
                            qx + dx,
                            qy + dy,
                            image_to_png_bytes(quad_img),
                        )
                    conn.commit()

                    elapsed = time.time() - tile_start
                    print(
                        f"[{idx:02d}/{len(pending_origins):02d}] "
                        f"tile ({qx:>3},{qy:>3}) @ ({lat:.5f}, {lon:.5f}) -> 4 quadrants saved ({elapsed:.1f}s)"
                    )
            finally:
                browser.close()

        stats = get_stats(conn)
        bounds = get_bounds(conn)
        total_elapsed = time.time() - batch_start
        print(
            f"\n🎉 批量抓取完成！耗时 {total_elapsed:.1f}s | "
            f"库内象限: {stats['rendered']} 已渲染 / {stats['generated']} 已像素化"
        )

        # Auto-export stitched preview PNG (capped at 4096px wide)
        if bounds:
            full_w = bounds["width_q"] * QUADRANT_SIZE
            full_h = bounds["height_q"] * QUADRANT_SIZE
            max_dim = max(full_w, full_h)
            scale = min(1.0, 4096.0 / max_dim) if max_dim > 0 else 1.0
            preview_img = stitch_region(conn, layer="render", scale=scale)
            preview_path = args.gen_dir / "preview_render.png"
            preview_img.save(preview_path, format="PNG")
            print(
                f"🖼️ 已生成总览拼接图: {preview_path} ({preview_img.width}x{preview_img.height} px)"
            )
    finally:
        conn.close()
        if server_proc is not None:
            server_proc.terminate()
            try:
                server_proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                server_proc.kill()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="单会话 Playwright 批量抓取澳门 3D 正交底图并写入 SQLite 象限库。"
    )
    parser.add_argument(
        "--gen-dir",
        type=Path,
        default=Path("generations/macao"),
        help="输出目录（默认: generations/macao）",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("macao_config.json"),
        help="配置文件路径（默认: macao_config.json）",
    )
    parser.add_argument(
        "--preset",
        choices=list(PRESETS.keys()),
        default=None,
        help="预设区域: mini (4×4) | core (8×8) | peninsula (16×16)",
    )
    parser.add_argument("--x-min", type=int, default=None, help="自定义象限 X 最小值")
    parser.add_argument("--y-min", type=int, default=None, help="自定义象限 Y 最小值")
    parser.add_argument("--x-max", type=int, default=None, help="自定义象限 X 最大值")
    parser.add_argument("--y-max", type=int, default=None, help="自定义象限 Y 最大值")
    parser.add_argument("--port", type=int, default=5173, help="web_render 端口（默认: 5173）")
    parser.add_argument(
        "--token",
        type=str,
        default=None,
        help="临时覆盖 Cesium ion Token 或 Google API Key（优先读 .env）",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="覆盖已有 3D 底图的象限（默认跳过已抓取块）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=60.0,
        help="单块 3D 瓦片等待超时秒数（默认: 60）",
    )
    parser.add_argument(
        "--headless",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否无头模式运行（默认 --headless；如需提速 GPU 可用 --no-headless）",
    )
    args = parser.parse_args()
    if args.preset is None and None in (args.x_min, args.y_min, args.x_max, args.y_max):
        args.preset = "core"
    run_batch(args)


if __name__ == "__main__":
    main()
