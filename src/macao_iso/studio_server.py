"""Local interactive Macau Quadrant Map Studio (FastAPI + single-page Canvas UI)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response

from macao_iso.db import (
    get_bounds,
    get_quadrant,
    get_stats,
    get_stored_config,
    list_quadrants_summary,
    open_db,
    upsert_quadrant_generation,
)
from macao_iso.geo import (
    QUADRANT_OFFSETS,
    QUADRANT_SIZE,
    TILE_SIZE,
    build_infill_template,
    image_to_png_bytes,
    load_config,
    png_bytes_to_image,
    split_tile_into_quadrants,
)
from macao_iso.stitch_preview import stitch_region
from PIL import Image

FULL_BLEED_PROMPT = """Generate a low-resolution, isometric pixel art conversion of the attached 3D map render of Macau, strictly adhering to the visual style of late 1990s PC strategy games like SimCity 3000 and RollerCoaster Tycoon.

It should look like a crunchy, retro, low-fi SVGA isometric map tile rendered for a late-1990s PC city-building game — NOT high-definition voxel art, NOT smooth digital painting, and NOT a blurred or downsampled photograph.

STRICT FULL-BLEED MAP TILE (NO UI / NO HUD):
- Output ONLY the full-bleed edge-to-edge city map image filling 100% of the canvas from corner to corner.
- Strictly NO game UI, NO HUD, NO sidebar, NO toolbar, NO minimap, NO buttons, NO money or population counters, NO date, NO news ticker, NO text overlays, NO labels, NO borders, and NO frames.

GEOMETRY & COMPOSITION (Adhere Strictly):
- Preserve the EXACT camera angle, orthographic isometric projection, building footprints, heights, road layout, plazas, coastline, and proportions from the attached image. Do NOT invent extra skyscrapers or move landmarks.
- Keep Macau's distinctive architecture and color cues faithful to the reference image: pastel Portuguese colonial facades (ochre yellow, mint green, terracotta pink, white trim), wave-patterned mosaic stone plazas, dense older residential apartment blocks with recessed balconies and rooftop clutter, traditional Chinese pitched-tile roofs, gilded/glass landmark towers (such as Grand Lisboa and Cotai resorts), bridges, trees, and water.

PIXEL ART TECHNIQUES (Apply Aggressively):
- Heavy Dithering: Render all gradients, shadows, water, asphalt, and building facades using visible cross-hatch or Bayer pattern dithering. NO smooth color transitions.
- Indexed Color Palette: Use a strictly limited retro SVGA palette (around 256 colors) with flat, distinct, slightly warm sunlit tones and crisp cool shadows.
- Aliased Edges: Every building, roof, tree, bridge cable, and vehicle must have sharp, jagged, non-anti-aliased pixel edges on a consistent pixel grid.
- Tiled Textures: Windows, colonial shutters, terracotta roofs, brickwork, and mosaic pavement should read as repeating grids of crisp pixel tiles, not photorealistic textures.
- Sprites: Render cars, buses, and boats on the roads and harbor as tiny, distinct pixel art sprites, not blurry blobs.
- Water & Trees: Keep water flat and unified in a retro teal-blue palette with crisp dithered shading; render trees as clean clustered pixel canopies rather than noisy speckles."""

INFILL_PROMPT = """Fill in ONLY the red-outlined 3D-rendered section of the attached 1024x1024 Macau map tile with late-1990s SimCity 3000 isometric pixel art, completely removing the red border line.

SEAMLESS CONTINUATION RULES (Critical):
- Leave the surrounding already-pixelated areas 100% unchanged in layout, colors, lighting, pixel grid size, and dithering style.
- Extend streets, sidewalks, mosaic plazas, buildings, rooftops, trees, and water seamlessly across the former red border with ZERO visible seams or color shifts.
- Follow the exact building geometry, heights, roads, and orthographic isometric projection shown inside the red-outlined 3D render.
- Output a pure full-bleed 1:1 edge-to-edge map tile with strictly NO UI, NO HUD, NO sidebar, NO text, NO borders, and NO red outline left over."""


def _parse_targets(raw: str) -> list[tuple[int, int]]:
    indices: list[int] = []
    for part in raw.split(","):
        p = part.strip()
        if not p:
            continue
        idx = int(p)
        if idx not in (0, 1, 2, 3):
            raise HTTPException(status_code=400, detail=f"Invalid target index: {idx}")
        if idx not in indices:
            indices.append(idx)
    if not indices:
        return list(QUADRANT_OFFSETS)
    return [QUADRANT_OFFSETS[i] for i in indices]


def _render_studio_html() -> str:
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Zhen · Isometric Macau — 象限拼图工作台</title>
<style>
  :root {
    --bg: #0e1015;
    --surface: #171b22;
    --elevated: #202530;
    --border: #2c3342;
    --text: #edf1f7;
    --muted: #98a2b3;
    --primary: #3b82f6;
    --accent: #10b981;
    --warn: #f59e0b;
    --danger: #ef4444;
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0; padding: 0; width: 100%; height: 100%;
    background: var(--bg); color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    overflow: hidden;
  }
  #app { display: flex; width: 100vw; height: 100vh; }
  #viewport-wrap {
    flex: 1; position: relative; min-width: 0; background: #090b0f; overflow: hidden;
    cursor: grab;
  }
  #viewport-wrap.dragging { cursor: grabbing; }
  #map-canvas { display: block; width: 100%; height: 100%; }
  #hud-top {
    position: absolute; top: 12px; left: 12px;
    display: flex; gap: 8px; align-items: center; flex-wrap: wrap;
    background: rgba(23, 27, 34, 0.9); border: 1px solid var(--border);
    padding: 8px 12px; border-radius: 10px; backdrop-filter: blur(8px);
    font-size: 12px;
  }
  #hud-top button, #hud-top label {
    display: inline-flex; align-items: center; gap: 4px;
  }
  .pill {
    padding: 4px 10px; border-radius: 999px; border: 1px solid var(--border);
    background: var(--elevated); color: var(--text); font-size: 12px; cursor: pointer;
  }
  .pill.active { background: var(--primary); border-color: var(--primary); color: #fff; }
  #sidebar {
    width: 350px; flex-shrink: 0; background: var(--surface); border-left: 1px solid var(--border);
    padding: 14px 16px 20px; overflow-y: auto; display: flex; flex-direction: column; gap: 12px;
  }
  h1 { margin: 0; font-size: 18px; }
  .sub { font-size: 12px; color: var(--muted); }
  .panel {
    background: var(--elevated); border: 1px solid var(--border); border-radius: 10px;
    padding: 12px; display: flex; flex-direction: column; gap: 8px;
  }
  .panel h2 {
    margin: 0; font-size: 12px; color: var(--muted); font-weight: 600; letter-spacing: 0.04em;
  }
  .stat-row { display: flex; justify-content: space-between; font-size: 12px; }
  .quad-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .quad-btn {
    padding: 8px 6px; border-radius: 7px; border: 1px solid var(--border);
    background: #141820; color: var(--text); font-size: 11px; cursor: pointer; text-align: center;
  }
  .quad-btn.target {
    border-color: var(--danger); background: rgba(239, 68, 68, 0.16); color: #fecaca;
  }
  .quad-btn.has-gen { box-shadow: inset 0 0 0 1px rgba(16, 185, 129, 0.55); }
  .btn {
    border: 1px solid var(--border); border-radius: 7px; padding: 8px 10px;
    background: #272e3c; color: var(--text); font-size: 12px; font-weight: 600;
    cursor: pointer; text-align: center;
  }
  .btn:hover:not(:disabled) { background: #323b4d; }
  .btn:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn-primary { background: var(--primary); border-color: var(--primary); color: #fff; }
  .btn-accent { background: var(--accent); border-color: var(--accent); color: #052e1c; }
  .row { display: flex; gap: 6px; align-items: center; font-size: 12px; }
  select, input[type="file"] { font-size: 12px; color: var(--text); }
  select {
    background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 4px 6px;
  }
  #feedback { font-size: 12px; color: #6ee7b7; min-height: 18px; margin: 0; }
  .hint { font-size: 11px; color: var(--muted); line-height: 1.5; margin: 0; }
</style>
</head>
<body>
<div id="app">
  <div id="viewport-wrap">
    <canvas id="map-canvas"></canvas>
    <div id="hud-top">
      <button class="pill active" data-layer="hybrid">混合视图</button>
      <button class="pill" data-layer="render">3D 底图</button>
      <button class="pill" data-layer="generation">像素画</button>
      <label style="cursor:pointer; margin-left:6px;"><input id="toggle-grid" type="checkbox" checked /> 网格/坐标</label>
      <button class="pill" id="btn-fit">适应窗口</button>
    </div>
  </div>
  <aside id="sidebar">
    <div>
      <h1>Zhen · Isometric Macau Studio</h1>
      <div class="sub">象限拼图 · 红框续画 · 写回预览</div>
    </div>

    <div class="panel">
      <h2>数据库统计</h2>
      <div class="stat-row"><span>总象限</span><span id="stat-total">-</span></div>
      <div class="stat-row"><span>已渲染 3D 底图</span><span id="stat-rendered">-</span></div>
      <div class="stat-row"><span>已写入像素画</span><span id="stat-generated">-</span></div>
      <button class="btn" id="btn-export-stitch">🖼️ 导出整图拼接 PNG</button>
    </div>

    <div class="panel">
      <h2>当前 2×2 选区: <span id="sel-label">点击画布选择</span></h2>
      <p class="hint">点击下列象限切换「红色待重绘目标」（未选中的邻块将保留现有像素画作上下文）：</p>
      <div class="quad-grid" id="target-grid">
        <button class="quad-btn target" data-idx="0">TL (0)</button>
        <button class="quad-btn target" data-idx="1">TR (1)</button>
        <button class="quad-btn target" data-idx="2">BL (2)</button>
        <button class="quad-btn target" data-idx="3">BR (3)</button>
      </div>
      <div class="row" style="justify-content: space-between;">
        <button class="btn" id="btn-sel-all" style="flex:1;">全选 2×2</button>
        <button class="btn" id="btn-sel-new" style="flex:1;">仅选未像素化</button>
      </div>
    </div>

    <div class="panel">
      <h2>1. 导出底图 & Prompt</h2>
      <button class="btn btn-primary" id="btn-dl-render">下载 3D 底图 (1024×1024)</button>
      <button class="btn" id="btn-dl-infill">下载红框续画模板 (Omni-Infill)</button>
      <div class="row">
        <button class="btn" id="btn-copy-full" style="flex:1;">复制满屏 Prompt</button>
        <button class="btn" id="btn-copy-infill" style="flex:1;">复制续画 Prompt</button>
      </div>
    </div>

    <div class="panel">
      <h2>2. 上传像素画写回地图</h2>
      <input id="file-import" type="file" accept="image/*" />
      <label class="row" style="cursor:pointer;">
        <input id="chk-only-targets" type="checkbox" checked /> 仅覆盖红色目标象限（保护已画邻块）
      </label>
      <div class="row">
        <span>缩放算法:</span>
        <select id="sel-resample">
          <option value="LANCZOS">LANCZOS（推荐 Gemini 大图）</option>
          <option value="NEAREST">NEAREST（硬像素保持）</option>
        </select>
      </div>
      <button class="btn btn-accent" id="btn-import">写回当前选区并刷新</button>
      <p id="feedback"></p>
    </div>
  </aside>
</div>

<script>
const CELL = 512;
let info = null;
let layer = "hybrid";
let showGrid = true;
let quadMap = new Map();
let imgCache = new Map();
let cacheVersion = 1;

let selX = null;
let selY = null;
let targets = new Set([0, 1, 2, 3]);

let camX = 0, camY = 0, zoom = 0.25;
let dragging = false, moved = false, dragStartX = 0, dragStartY = 0, camStartX = 0, camStartY = 0;

const wrap = document.getElementById("viewport-wrap");
const canvas = document.getElementById("map-canvas");
const ctx = canvas.getContext("2d");
const feedback = document.getElementById("feedback");

function msg(t, isErr = false) {
  feedback.textContent = t;
  feedback.style.color = isErr ? "#fca5a5" : "#6ee7b7";
}

function resizeCanvas() {
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.floor(wrap.clientWidth * dpr));
  canvas.height = Math.max(1, Math.floor(wrap.clientHeight * dpr));
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  draw();
}
window.addEventListener("resize", resizeCanvas);

function fitView() {
  if (!info || !info.bounds) return;
  const b = info.bounds;
  const w = b.width_q * CELL;
  const h = b.height_q * CELL;
  const vw = wrap.clientWidth;
  const vh = wrap.clientHeight;
  zoom = Math.min((vw - 60) / w, (vh - 100) / h);
  if (zoom <= 0 || !isFinite(zoom)) zoom = 0.25;
  camX = (b.x_min + b.width_q / 2) * CELL;
  camY = (b.y_min + b.height_q / 2) * CELL;
  draw();
}

function getQuadImg(qx, qy) {
  const key = `${qx}_${qy}_${layer}_${cacheVersion}`;
  if (imgCache.has(key)) return imgCache.get(key);
  const img = new Image();
  img.onload = () => draw();
  img.src = `/api/quadrant/${qx}/${qy}?layer=${layer}&v=${cacheVersion}`;
  imgCache.set(key, img);
  return img;
}

function screenToWorld(sx, sy) {
  return {
    x: (sx - wrap.clientWidth / 2) / zoom + camX,
    y: (sy - wrap.clientHeight / 2) / zoom + camY,
  };
}

function draw() {
  const vw = wrap.clientWidth, vh = wrap.clientHeight;
  ctx.clearRect(0, 0, vw, vh);
  ctx.fillStyle = "#090b0f";
  ctx.fillRect(0, 0, vw, vh);

  if (!info || !info.bounds) {
    ctx.fillStyle = "#98a2b3";
    ctx.font = "14px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("数据库暂无象限，请先运行 capture_batch 抓取 3D 底图", vw / 2, vh / 2);
    return;
  }

  ctx.save();
  ctx.translate(vw / 2, vh / 2);
  ctx.scale(zoom, zoom);
  ctx.translate(-camX, -camY);

  ctx.imageSmoothingEnabled = zoom < 1.0 && layer !== "generation";

  for (const q of info.quadrants) {
    const img = getQuadImg(q.qx, q.qy);
    const x = q.qx * CELL;
    const y = q.qy * CELL;
    if (img.complete && img.naturalWidth > 0) {
      ctx.drawImage(img, x, y, CELL, CELL);
    } else {
      ctx.fillStyle = "#171b22";
      ctx.fillRect(x, y, CELL, CELL);
    }

    if (showGrid) {
      ctx.strokeStyle = q.has_generation ? "rgba(16,185,129,0.7)" : "rgba(255,255,255,0.2)";
      ctx.lineWidth = Math.max(1 / zoom, 1.5);
      ctx.strokeRect(x, y, CELL, CELL);
      if (zoom >= 0.14) {
        const fs = Math.max(16, Math.round(13 / zoom));
        ctx.fillStyle = "rgba(0,0,0,0.55)";
        ctx.fillRect(x + 6, y + 6, fs * 4.6, fs * 1.45);
        ctx.fillStyle = q.has_generation ? "#6ee7b7" : "#e2e8f0";
        ctx.font = `bold ${fs}px monospace`;
        ctx.textAlign = "left";
        ctx.textBaseline = "top";
        ctx.fillText(`${q.qx},${q.qy}${q.has_generation ? " ★" : ""}`, x + 12, y + 10);
      }
    }
  }

  if (selX !== null && selY !== null) {
    const offsets = [[0,0],[1,0],[0,1],[1,1]];
    offsets.forEach(([dx, dy], idx) => {
      if (targets.has(idx)) {
        ctx.fillStyle = "rgba(239,68,68,0.18)";
        ctx.fillRect((selX + dx) * CELL, (selY + dy) * CELL, CELL, CELL);
      }
    });
    ctx.strokeStyle = "#3b82f6";
    ctx.lineWidth = Math.max(3 / zoom, 4);
    ctx.strokeRect(selX * CELL, selY * CELL, CELL * 2, CELL * 2);
  }
  ctx.restore();
}

function updateSelectionUI() {
  const lbl = document.getElementById("sel-label");
  lbl.textContent = selX === null ? "点击画布选择" : `(${selX}, ${selY})`;
  const offsets = [[0,0],[1,0],[0,1],[1,1]];
  const names = ["TL", "TR", "BL", "BR"];
  document.querySelectorAll(".quad-btn").forEach((btn) => {
    const idx = Number(btn.dataset.idx);
    const [dx, dy] = offsets[idx];
    const q = selX !== null ? quadMap.get(`${selX + dx},${selY + dy}`) : null;
    btn.classList.toggle("target", targets.has(idx));
    btn.classList.toggle("has-gen", Boolean(q && q.has_generation));
    const status = q ? (q.has_generation ? "已画★" : q.has_render ? "仅3D" : "空") : "-";
    const coord = selX !== null ? `(${selX+dx},${selY+dy})` : "";
    btn.textContent = `${names[idx]} ${coord} · ${status}`;
  });
}

async function loadInfo(resetView = false) {
  const res = await fetch("/api/info");
  info = await res.json();
  quadMap.clear();
  for (const q of info.quadrants) quadMap.set(`${q.qx},${q.qy}`, q);
  document.getElementById("stat-total").textContent = info.stats.total;
  document.getElementById("stat-rendered").textContent = info.stats.rendered;
  document.getElementById("stat-generated").textContent = info.stats.generated;
  if (selX === null && info.bounds) {
    selX = info.bounds.x_min;
    selY = info.bounds.y_min;
  }
  updateSelectionUI();
  if (resetView) fitView(); else draw();
}

wrap.addEventListener("mousedown", (e) => {
  if (e.target.closest("#hud-top")) return;
  dragging = true; moved = false;
  dragStartX = e.clientX; dragStartY = e.clientY;
  camStartX = camX; camStartY = camY;
  wrap.classList.add("dragging");
});
window.addEventListener("mousemove", (e) => {
  if (!dragging) return;
  const dx = e.clientX - dragStartX;
  const dy = e.clientY - dragStartY;
  if (Math.abs(dx) > 4 || Math.abs(dy) > 4) moved = true;
  camX = camStartX - dx / zoom;
  camY = camStartY - dy / zoom;
  draw();
});
window.addEventListener("mouseup", (e) => {
  if (!dragging) return;
  dragging = false;
  wrap.classList.remove("dragging");
  if (!moved) {
    const rect = wrap.getBoundingClientRect();
    const w = screenToWorld(e.clientX - rect.left, e.clientY - rect.top);
    const qx = Math.floor(w.x / CELL);
    const qy = Math.floor(w.y / CELL);
    selX = qx;
    selY = qy;
    if (info && info.bounds) {
      if (selX >= info.bounds.x_max) selX = info.bounds.x_max - 1;
      if (selY >= info.bounds.y_max) selY = info.bounds.y_max - 1;
    }
    updateSelectionUI();
    draw();
  }
});
wrap.addEventListener("wheel", (e) => {
  e.preventDefault();
  const rect = wrap.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  const before = screenToWorld(mx, my);
  const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
  zoom = Math.max(0.04, Math.min(2.5, zoom * factor));
  const after = screenToWorld(mx, my);
  camX += before.x - after.x;
  camY += before.y - after.y;
  draw();
}, { passive: false });

document.querySelectorAll("#hud-top [data-layer]").forEach((btn) => {
  btn.addEventListener("click", () => {
    layer = btn.dataset.layer;
    document.querySelectorAll("#hud-top [data-layer]").forEach((b) => b.classList.toggle("active", b === btn));
    draw();
  });
});
document.getElementById("toggle-grid").addEventListener("change", (e) => {
  showGrid = e.target.checked; draw();
});
document.getElementById("btn-fit").addEventListener("click", fitView);

document.querySelectorAll(".quad-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    const idx = Number(btn.dataset.idx);
    if (targets.has(idx)) {
      if (targets.size > 1) targets.delete(idx);
    } else {
      targets.add(idx);
    }
    updateSelectionUI();
    draw();
  });
});
document.getElementById("btn-sel-all").addEventListener("click", () => {
  targets = new Set([0, 1, 2, 3]);
  updateSelectionUI(); draw();
});
document.getElementById("btn-sel-new").addEventListener("click", () => {
  if (selX === null) return;
  const offsets = [[0,0],[1,0],[0,1],[1,1]];
  const next = new Set();
  offsets.forEach(([dx, dy], idx) => {
    const q = quadMap.get(`${selX + dx},${selY + dy}`);
    if (!q || !q.has_generation) next.add(idx);
  });
  targets = next.size > 0 ? next : new Set([0, 1, 2, 3]);
  updateSelectionUI(); draw();
});

function targetParam() {
  return Array.from(targets).sort().join(",");
}

document.getElementById("btn-dl-render").addEventListener("click", () => {
  if (selX === null) return;
  window.open(`/api/tile/${selX}/${selY}/export?mode=render&targets=0,1,2,3`, "_blank");
  msg(`已下载 3D 底图 tile (${selX},${selY})`);
});
document.getElementById("btn-dl-infill").addEventListener("click", () => {
  if (selX === null) return;
  window.open(`/api/tile/${selX}/${selY}/export?mode=infill&targets=${targetParam()}`, "_blank");
  msg(`已下载红框续画模板 tile (${selX},${selY}) 目标=${targetParam()}`);
});

async function copyPrompt(kind) {
  const res = await fetch(`/api/prompts/${kind}`);
  const data = await res.json();
  await navigator.clipboard.writeText(data.prompt);
  msg(kind === "full" ? "已复制纯满屏 Prompt！" : "已复制红框续画 Prompt！");
}
document.getElementById("btn-copy-full").addEventListener("click", () => copyPrompt("full"));
document.getElementById("btn-copy-infill").addEventListener("click", () => copyPrompt("infill"));

document.getElementById("btn-import").addEventListener("click", async () => {
  if (selX === null) return msg("请先在画布上选择 2×2 选区", true);
  const fileInput = document.getElementById("file-import");
  if (!fileInput.files || !fileInput.files[0]) return msg("请先选择要上传的像素画图片", true);
  const onlyTargets = document.getElementById("chk-only-targets").checked;
  const resample = document.getElementById("sel-resample").value;

  const fd = new FormData();
  fd.append("file", fileInput.files[0]);
  fd.append("targets", onlyTargets ? targetParam() : "0,1,2,3");
  fd.append("resample", resample);

  msg("正在切片写回数据库...");
  const res = await fetch(`/api/tile/${selX}/${selY}/import`, { method: "POST", body: fd });
  const data = await res.json();
  if (!res.ok) return msg(data.detail || "写回失败", true);
  cacheVersion++;
  imgCache.clear();
  fileInput.value = "";
  await loadInfo(false);
  msg(`✅ 已写回 ${data.saved.length} 个象限！`);
});

document.getElementById("btn-export-stitch").addEventListener("click", async () => {
  msg("正在生成整图拼接 PNG...");
  const res = await fetch(`/api/export-stitch?layer=${layer}`, { method: "POST" });
  const data = await res.json();
  if (!res.ok) return msg(data.detail || "导出失败", true);
  window.open(`/api/download-stitch?layer=${layer}&v=${Date.now()}`, "_blank");
  msg(`✅ 已导出 ${data.width}×${data.height} (${data.path})`);
});

resizeCanvas();
loadInfo(true);
</script>
</body>
</html>
"""


def create_app(gen_dir: Path, config_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="Zhen · Isometric Macau Quadrant Studio")

    def _get_config(conn) -> dict[str, Any]:
        cfg = get_stored_config(conn)
        if cfg:
            return cfg
        fallback = config_path or Path("macao_config.json")
        if fallback.exists():
            return load_config(fallback)
        return {
            "name": "macao",
            "seed": {"lat": 22.1906, "lng": 113.5432},
            "camera_azimuth_degrees": -20,
            "camera_elevation_degrees": -45,
            "width_px": TILE_SIZE,
            "height_px": TILE_SIZE,
            "view_height_meters": 300,
        }

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        return HTMLResponse(_render_studio_html())

    @app.get("/api/prompts/{kind}")
    def get_prompt(kind: str) -> dict[str, str]:
        if kind == "full":
            return {"prompt": FULL_BLEED_PROMPT}
        if kind == "infill":
            return {"prompt": INFILL_PROMPT}
        raise HTTPException(status_code=404, detail="Unknown prompt kind")

    @app.get("/api/info")
    def api_info() -> dict[str, Any]:
        if not (gen_dir / "quadrants.db").exists():
            return {
                "stats": {"total": 0, "rendered": 0, "generated": 0},
                "bounds": None,
                "config": None,
                "quadrants": [],
            }
        conn = open_db(gen_dir)
        try:
            return {
                "stats": get_stats(conn),
                "bounds": get_bounds(conn),
                "config": _get_config(conn),
                "quadrants": list_quadrants_summary(conn),
            }
        finally:
            conn.close()

    @app.get("/api/quadrant/{qx}/{qy}")
    def api_quadrant(
        qx: int,
        qy: int,
        layer: str = Query("hybrid", pattern="^(hybrid|render|generation)$"),
    ) -> Response:
        conn = open_db(gen_dir)
        try:
            render_blob, gen_blob = get_quadrant(conn, qx, qy)
        finally:
            conn.close()
        if layer == "render":
            blob = render_blob
        elif layer == "generation":
            blob = gen_blob
        else:
            blob = gen_blob if gen_blob is not None else render_blob
        if blob is None:
            raise HTTPException(status_code=404, detail="Quadrant image not found")
        return Response(
            content=blob,
            media_type="image/png",
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/api/tile/{qx}/{qy}/export")
    def api_tile_export(
        qx: int,
        qy: int,
        mode: str = Query("render", pattern="^(render|infill)$"),
        targets: str = Query("0,1,2,3"),
    ) -> Response:
        target_offsets = _parse_targets(targets)
        conn = open_db(gen_dir)
        try:
            qmap: dict[tuple[int, int], tuple[bytes | None, bytes | None]] = {}
            for dx, dy in QUADRANT_OFFSETS:
                qmap[(dx, dy)] = get_quadrant(conn, qx + dx, qy + dy)
        finally:
            conn.close()

        if mode == "render":
            img = build_infill_template(
                {k: (v[0], None) for k, v in qmap.items()},
                target_offsets=[],
                border_px=0,
            )
            filename = f"macao_render_{qx}_{qy}.png"
        else:
            img = build_infill_template(qmap, target_offsets=target_offsets, border_px=2)
            filename = f"macao_infill_{qx}_{qy}.png"

        return Response(
            content=image_to_png_bytes(img),
            media_type="image/png",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.post("/api/tile/{qx}/{qy}/import")
    async def api_tile_import(
        qx: int,
        qy: int,
        file: UploadFile = File(...),
        targets: str = Form("0,1,2,3"),
        resample: str = Form("LANCZOS"),
    ) -> dict[str, Any]:
        target_offsets = _parse_targets(targets)
        raw = await file.read()
        try:
            uploaded = png_bytes_to_image(raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"无法解码图片: {exc}") from exc

        resampler = (
            Image.Resampling.NEAREST
            if resample.upper() == "NEAREST"
            else Image.Resampling.LANCZOS
        )
        quads = split_tile_into_quadrants(
            uploaded, quadrant_size=QUADRANT_SIZE, resample=resampler
        )

        conn = open_db(gen_dir)
        try:
            cfg = _get_config(conn)
            saved: list[list[int]] = []
            for dx, dy in target_offsets:
                upsert_quadrant_generation(
                    conn,
                    cfg,
                    qx + dx,
                    qy + dy,
                    image_to_png_bytes(quads[(dx, dy)]),
                )
                saved.append([qx + dx, qy + dy])
            conn.commit()
        finally:
            conn.close()

        return {"status": "ok", "saved": saved}

    @app.post("/api/export-stitch")
    def api_export_stitch(
        layer: str = Query("hybrid", pattern="^(hybrid|render|generation)$"),
    ) -> dict[str, Any]:
        conn = open_db(gen_dir)
        try:
            img = stitch_region(conn, layer=layer, scale=1.0)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        finally:
            conn.close()

        out_path = gen_dir / f"stitched_{layer}.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(out_path, format="PNG")
        return {
            "path": str(out_path),
            "width": img.width,
            "height": img.height,
        }

    @app.get("/api/download-stitch")
    def api_download_stitch(
        layer: str = Query("hybrid", pattern="^(hybrid|render|generation)$"),
    ) -> FileResponse:
        out_path = gen_dir / f"stitched_{layer}.png"
        if not out_path.exists():
            raise HTTPException(status_code=404, detail="Stitched image not yet exported")
        return FileResponse(out_path, media_type="image/png", filename=out_path.name)

    return app


def main() -> None:
    parser = argparse.ArgumentParser(
        description="启动本地澳门象限拼图与红框续画工作台（FastAPI）。"
    )
    parser.add_argument(
        "--gen-dir",
        type=Path,
        default=Path("generations/macao"),
        help="包含 quadrants.db 的目录（默认: generations/macao）",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("macao_config.json"),
        help="配置文件路径（默认: macao_config.json）",
    )
    parser.add_argument("--host", type=str, default="127.0.0.1", help="监听地址")
    parser.add_argument("--port", type=int, default=5174, help="监听端口（默认: 5174）")
    args = parser.parse_args()

    print(f"🗺️ 启动 Zhen · Isometric Macau 象限工作台: http://{args.host}:{args.port}/")
    app = create_app(gen_dir=args.gen_dir, config_path=args.config)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
