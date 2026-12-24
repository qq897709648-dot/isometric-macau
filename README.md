# 澳门等距像素地图（阶段一：3D 实景正交取景工作台）

基于 Google Maps **Photorealistic 3D Tiles API** + Three.js 正交相机搭建的本地取景工具，用于：
1. 在浏览器中以**真等距（正交）视角**漫游澳门各地标；
2. 挑选最适合全城的方位角（`azimuth`）、俯仰角（`elevation`）与比例尺；
3. 导出像素精确的 **`1024×1024` PNG** 底图，直接丢进 **Google AI Pro（`gemini.google.com`）** 测试像素化效果；
4. 兼容 `cannoneyed/isometric-nyc` 的 `generation_config.json` 与 `?export=true` URL 接口，后续可直接接入自动批量截图流水线。

---

## 1. 获取 3D Tiles 密钥（免绑卡 / 绑卡二选一）

### 方式 1：Cesium ion 免费社区版（免绑卡，推荐）
1. 打开 [ion.cesium.com](https://ion.cesium.com/) 注册或登录免费 **Community** 账号（无需绑卡，每月提供 **1,000 次免费 Google Photorealistic 3D Tiles 会话**）。
2. 进入左侧 **Asset Depot**，搜索 **Google Photorealistic 3D Tiles**（资产 ID `2275207`），点击添加到 **My Assets**。
3. 进入 **Access Tokens**，复制你的 **Default Access Token**（`eyJ...` 开头）。
4. 粘贴到网页弹窗（或写入根目录 `.env` 的 `VITE_CESIUM_ION_TOKEN`），工作台会自动识别并连接。

### 方式 2：Google Cloud Map Tiles API（需要绑定结算账号）
1. 登录 [Google Cloud Console](https://console.cloud.google.com/)，新建项目并绑定结算账号（每月赠送 1,000 次免费根会话）。
2. 在 **API 和服务 → 库** 中启用 **`Map Tiles API`**，然后前往 **凭据** 创建 API 密钥（`AIza...` 开头）。
3. 粘贴到网页弹窗（或写入 `.env` 的 `VITE_GOOGLE_TILES_API_KEY`）。

---

## 2. 启动本地取景工作台

在 Windows PowerShell 中执行（注意使用 `npm.cmd`，避开系统 `npm.ps1` 执行策略限制）：

```powershell
cd d:\file\macao\web_render
npm.cmd run dev
```

浏览器打开：http://localhost:5173

---

## 3. 填入 API Key（二选一）

- **方式 A（最快）**：直接在网页弹出的输入框里粘贴你的 Cesium ion Token（`eyJ...`）或 Google API Key（`AIza...`），点击保存（仅存在你本地浏览器 `localStorage` 中）。
- **方式 B（推荐）**：把 `.env.example` 复制为 `d:\file\macao\.env`，填入：
  ```env
  VITE_CESIUM_ION_TOKEN="你的CesiumToken"
  # 或：VITE_GOOGLE_TILES_API_KEY="你的GoogleAPI密钥"
  ```
  保存后重启 `npm.cmd run dev` 即可自动读取。

---

## 4. 拍出第一张澳门像素图

1. 在右侧栏点击地标预设（建议先试 **新葡京 & 葡京**、**大三巴 & 议事亭前地**、**威尼斯人 / 巴黎人**）。
2. 用滑块调整 **Azimuth（方位角）**（比如 `-20°`、`0°`、`+25°`），观察哪个角度地标正面最舒展、不被遮挡。**切换预设和角度会复用同一 3D 会话，不会额外消耗免费额度。**
3. 等右上/侧边状态变成 **✅ 瓦片加载完成，可导出**。
4. 点击 **📸 导出 1024×1024 PNG** 下载无 UI 遮挡的底图。
5. 点击 **📋 复制像素画 Prompt**（也可查看 [prompts/macao_pixel_art.md](prompts/macao_pixel_art.md) 内的精细地标版）。
6. 打开 [gemini.google.com](https://gemini.google.com/)（使用你的 Google AI Pro 订阅），上传导出的 PNG 并粘贴 Prompt，即可看到第一张澳门等距像素图！
7. 选定最终全城角度后，点击 **📋 复制当前 config JSON** 覆盖保存进 [macao_config.json](macao_config.json)。

---

## 批量截图 URL 参数（后续自动化兼容）

工作台原生兼容 `?export=true` 模式，隐藏侧边栏并把画布锁定为左上角 `1024×1024`，同时维护 `window.TILES_LOADED` 状态位与 `window.MACAO_STUDIO` 单会话控制接口：

```text
http://localhost:5173/?export=true&lat=22.1906&lon=113.5432&azimuth=-20&elevation=-45&view_height=300&target_height=0&width=1024&height=1024
```

---

## 阶段二：澳门半岛 MVP 批量管线

### 1. 安装 Python 依赖
```powershell
cd d:\file\macao
uv sync
```

### 2. 配置 `.env`
将 `.env.example` 复制为 `d:\file\macao\.env`，填入你的 Cesium ion Default Token（或 Google Map Tiles API Key）：
```env
VITE_CESIUM_ION_TOKEN="eyJ..."
```

### 3. 单会话批量抓取 3D 底图（整批仅耗 1 次 Cesium ion 根会话）
```powershell
# 迷你验证区（4×4 象限 = 4 张，新葡京 + 葡京）
uv run python -m macao_iso.capture_batch --preset mini

# 推荐：澳门半岛核心区（8×8 象限 = 16 张，新葡京 / 议事亭 / 大三巴 / 十六浦 / 南湾湖）
uv run python -m macao_iso.capture_batch --preset core

# 扩大范围：澳门半岛全核心（16×16 象限 = 64 张，含旅游塔 / 西湾湖 / 东望洋 / 外港）
uv run python -m macao_iso.capture_batch --preset peninsula
```
抓取结果写入 `generations/macao/quadrants.db`（兼容 `cannoneyed/isometric-nyc` Schema v3），并自动生成 `generations/macao/preview_render.png`。

### 4. 启动本地象限拼图工作台（红框续画 + 写回预览）
```powershell
uv run python -m macao_iso.studio_server --gen-dir generations/macao --port 5174
```
浏览器打开 `http://localhost:5174`，可平移缩放浏览整张澳门拼接图、点选任意 `2×2` 选区、下载纯净 3D 底图或带红框的 **Omni-Infill** 续画模板、复制 Prompt，并将像素化后的图片切片写回数据库实时刷新。

### 5. 手动导出整图拼接 PNG
```powershell
uv run python -m macao_iso.stitch_preview --gen-dir generations/macao --layer hybrid --scale 1.0
```

### 6. 复古 `2px` Bayer 像素后处理（可选）
```powershell
uv run python -m macao_iso.pixel_postprocess `
  --input generations/macao/macao_downtown_3x4.png `
  --out generations/macao/macao_downtown_3x4_retro2px.png `
  --pixel-size 2 --colors 192 --dither 20
```

---

## 阶段三：OpenSeadragon 深缩放展示网页（`isometric.nyc` 同款）

### 1. 导出 3 套 WebP DZI 瓦片金字塔（纯 Pillow，低内存）
```powershell
cd d:\file\macao
uv run python -m macao_iso.export_dzi --gen-dir generations/macao --out-dir viewer/public/dzi
```
会导出 `downtown_retro`（无损 WebP `2px` Bayer 复古像素）、`downtown_hd`（高清插画版）与 `peninsula_hybrid`（`8×8` 半岛全览混合视图）。后续补齐更多象限后，重跑这一条命令即可一键刷新网站。

### 2. 启动本地展示网页（端口 `5175`）
```powershell
cd d:\file\macao\viewer
npm.cmd install
npm.cmd run dev
```
打开 `http://localhost:5175/` 即可体验滚轮无极缩放、新葡京/旧葡京/亚马喇前地/南湾湖/市政署/永利/大三巴/玫瑰堂快捷传送、**复古像素 ↔ 高清插画同位闪烁对比**、CRT 扫描线与壁纸模式（快捷键 `1`/`2`/`3`、`S`、`H`、`0`）。

### 3. 打包部署（静态站点）
```powershell
cd d:\file\macao\viewer
npm.cmd run build
```
输出的 `viewer/dist/` 已配置 `base: "./"`，可直接部署到 GitHub Pages 或 Cloudflare Pages。
