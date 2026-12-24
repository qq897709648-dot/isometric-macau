# 澳门等距像素画 Prompt 模板

使用方法：从 `web_render` 导出 `1024×1024` 正交 3D 截图后，打开 Google AI Pro（`gemini.google.com`），上传导出的 PNG 图片，粘贴下面的 Prompt 即可测试出图效果。

---

## 模板 1：经典复古版（SimCity 3000 / RollerCoaster Tycoon 风格）

> 适合全城批量统一风格，也是最贴近 `isometric.nyc` 的像素颗粒感。

```text
Generate a low-resolution, isometric pixel art conversion of the attached 3D map render of Macau, strictly adhering to the visual style of late 1990s PC strategy games like SimCity 3000 and RollerCoaster Tycoon.

It should look like a crunchy, retro, low-fi SVGA isometric map tile rendered for a late-1990s PC city-building game — NOT high-definition voxel art, NOT smooth digital painting, and NOT a blurred or downsampled photograph.

STRICT FULL-BLEED MAP TILE (NO UI / NO HUD):
- Output ONLY the full-bleed edge-to-edge city map image filling 100% of the canvas from corner to corner.
- Strictly NO game UI, NO HUD, NO sidebar, NO toolbar, NO minimap, NO buttons, NO money/population counters, NO date, NO news ticker, NO text overlays, NO labels, NO borders, and NO frames.

GEOMETRY & COMPOSITION (Adhere Strictly):
- Preserve the EXACT camera angle, orthographic isometric projection, building footprints, heights, road layout, plazas, coastline, and proportions from the attached image. Do NOT invent extra skyscrapers or move landmarks.
- Keep Macau's distinctive architecture and color cues faithful to the reference image: pastel Portuguese colonial facades (ochre yellow, mint green, terracotta pink, white trim), wave-patterned mosaic stone plazas, dense older residential apartment blocks with recessed balconies and rooftop clutter, traditional Chinese pitched-tile roofs, gilded/glass landmark towers (such as Grand Lisboa and Cotai resorts), bridges, trees, and water.

PIXEL ART TECHNIQUES (Apply Aggressively):
- Heavy Dithering: Render all gradients, shadows, water, asphalt, and building facades using visible cross-hatch or Bayer pattern dithering. NO smooth color transitions.
- Indexed Color Palette: Use a strictly limited retro SVGA palette (around 256 colors) with flat, distinct, slightly warm sunlit tones and crisp cool shadows.
- Aliased Edges: Every building, roof, tree, bridge cable, and vehicle must have sharp, jagged, non-anti-aliased pixel edges on a consistent pixel grid.
- Tiled Textures: Windows, colonial shutters, terracotta roofs, brickwork, and mosaic pavement should read as repeating grids of crisp pixel tiles, not photorealistic textures.
- Sprites: Render cars, buses, and boats on the roads and harbor as tiny, distinct pixel art sprites, not blurry blobs.
- Water & Trees: Keep water flat and unified in a retro teal-blue palette with crisp dithered shading; render trees as clean clustered pixel canopies rather than noisy speckles.
```

---

## 模板 2：精细地标版（2000 年代早期高精像素风）

> 适合大三巴牌坊、新葡京莲花立面、旅游塔、威尼斯人/巴黎人铁塔、官也街等细节特别复杂的地标单图测试。

```text
Convert the attached orthographic 3D render of Macau into a richly detailed isometric pixel art illustration inspired by classic early-2000s city-building games.

STRICT GEOMETRY:
- Match every building silhouette, height, facade orientation, road, bridge, plaza, tree cluster, and coastline in the reference image exactly. Do NOT alter the camera angle or perspective (keep it strictly orthographic/isometric).
- Faithfully preserve Macau's signature visual details: pastel Portuguese heritage buildings, stone-paved calçada mosaic plazas, dense mid-rise Cantonese tenement blocks with balconies and signage, red/green tiled roofs, intricate stone landmark facades (like the Ruins of St. Paul's), ornate gold/glass resort architecture, and lush hillside greenery.

PIXEL ART RENDERING RULES:
- Crisp, deliberate hand-pixelled aesthetic with aliased edges (no blur, no anti-aliasing, no soft painterly brushwork, no photographic grain).
- Consistent square pixel grid across the entire image (looks like native 2x upscaled pixel art).
- Controlled, cohesive daylight color palette with warm sunlight from one side, crisp architectural shadows, and clean Bayer dithering for large flat gradients and shadow areas.
- Replace noisy 3D photogrammetry textures with clean, readable tiled pixel patterns for windows, arches, railings, roof tiles, and road markings.
- Turn vehicles and vessels into crisp miniature isometric pixel sprites; keep water smooth and stylistically uniform with subtle pixel ripples.
```

---

## 调试小贴士

- 如果模型把视角改歪了（变成近大远小透视）：追加一句 `Keep the exact parallel orthographic projection and identical frame boundaries so tiles can stitch seamlessly.`
- 如果某张图太像照片不够像素化：把开头的分辨率感强调为 `Use chunky 2x2 visible pixel clusters with strong pixel outlines and zero photographic blur.`
- 遇到树林变成“菜花糊团”时：追加 `Render foliage as distinct rounded clusters of 3-4 flat green pixel tones with clear dark undersides.`
- 拿到满意的 1 张图后，后续给同一区域出图时，把满意的那张一起上传并注明“严格复用这张图的光照、像素颗粒度和调色盘”。
