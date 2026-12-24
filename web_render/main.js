import {
  TilesRenderer,
  WGS84_ELLIPSOID,
  GlobeControls,
  CameraTransitionManager,
  CAMERA_FRAME,
} from "3d-tiles-renderer";
import {
  CesiumIonAuthPlugin,
  GoogleCloudAuthPlugin,
  GLTFExtensionsPlugin,
  TileCompressionPlugin,
} from "3d-tiles-renderer/plugins";
import {
  Matrix4,
  Scene,
  WebGLRenderer,
  PerspectiveCamera,
  OrthographicCamera,
  MathUtils,
} from "three";
import { DRACOLoader } from "three/addons/loaders/DRACOLoader.js";

import defaultConfig from "../macao_config.json";

const STORAGE_KEY_API = "MACAO_GOOGLE_TILES_API_KEY";
const STORAGE_KEY_CESIUM = "MACAO_CESIUM_ION_TOKEN";
const CESIUM_GOOGLE_3D_TILES_ASSET_ID = "2275207";
const DRACO_DECODER_PATH = "/draco/";

const LANDMARK_PRESETS = [
  {
    id: "grand_lisboa",
    label: "新葡京 & 葡京",
    subtitle: "Grand Lisboa",
    lat: 22.1906,
    lon: 113.5432,
    view_height: 300,
  },
  {
    id: "st_pauls",
    label: "大三巴 & 议事亭",
    subtitle: "Ruins of St. Paul's",
    lat: 22.1965,
    lon: 113.5404,
    view_height: 260,
  },
  {
    id: "macau_tower",
    label: "澳门旅游塔",
    subtitle: "Macau Tower",
    lat: 22.1800,
    lon: 113.5367,
    view_height: 360,
  },
  {
    id: "cotai_strip",
    label: "威尼斯人 / 巴黎人",
    subtitle: "Cotai Strip",
    lat: 22.1465,
    lon: 113.5608,
    view_height: 400,
  },
  {
    id: "taipa_village",
    label: "官也街 & 龙环葡韵",
    subtitle: "Taipa Village",
    lat: 22.1536,
    lon: 113.5565,
    view_height: 280,
  },
  {
    id: "sai_van_bridge",
    label: "西湾大桥",
    subtitle: "Sai Van Bridge",
    lat: 22.1778,
    lon: 113.5418,
    view_height: 380,
  },
  {
    id: "coloane_village",
    label: "路环市区",
    subtitle: "Coloane Village",
    lat: 22.1173,
    lon: 113.5515,
    view_height: 300,
  },
];

const MACAO_PIXEL_ART_PROMPT = `Generate a low-resolution, isometric pixel art conversion of the attached 3D map render of Macau, strictly adhering to the visual style of late 1990s PC strategy games like SimCity 3000 and RollerCoaster Tycoon.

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
- Water & Trees: Keep water flat and unified in a retro teal-blue palette with crisp dithered shading; render trees as clean clustered pixel canopies rather than noisy speckles.`;

function parseNumParam(params, key, fallback) {
  const raw = params.get(key);
  if (raw === null || raw === "") return fallback;
  const parsed = Number(raw);
  return Number.isNaN(parsed) ? fallback : parsed;
}

const urlParams = new URLSearchParams(window.location.search);
const EXPORT_MODE = urlParams.get("export") === "true";

if (EXPORT_MODE) {
  document.body.classList.add("export-mode");
}

const CANVAS_WIDTH = Math.round(
  parseNumParam(urlParams, "width", defaultConfig.width_px || 1024)
);
const CANVAS_HEIGHT = Math.round(
  parseNumParam(urlParams, "height", defaultConfig.height_px || 1024)
);

const state = {
  presetId: "grand_lisboa",
  lat: parseNumParam(urlParams, "lat", defaultConfig.seed.lat),
  lon: parseNumParam(
    urlParams,
    "lon",
    parseNumParam(urlParams, "lng", defaultConfig.seed.lng)
  ),
  azimuth: parseNumParam(
    urlParams,
    "azimuth",
    defaultConfig.camera_azimuth_degrees
  ),
  elevation: parseNumParam(
    urlParams,
    "elevation",
    defaultConfig.camera_elevation_degrees
  ),
  viewHeight: parseNumParam(
    urlParams,
    "view_height",
    defaultConfig.view_height_meters || 300
  ),
  targetHeight: parseNumParam(
    urlParams,
    "target_height",
    defaultConfig.target_height_meters ?? 0
  ),
};

function detectProvider(token) {
  return token.startsWith("eyJ") ? "cesium" : "google";
}

function resolveTileAuth() {
  const urlCesiumToken = (urlParams.get("cesiumToken") || "").trim();
  if (urlCesiumToken) {
    return { provider: "cesium", token: urlCesiumToken, source: "URL 参数 (Cesium ion)" };
  }

  const urlKey = (urlParams.get("apiKey") || "").trim();
  if (urlKey) {
    const provider = detectProvider(urlKey);
    return { provider, token: urlKey, source: "URL 参数" };
  }

  const envCesiumToken = (import.meta.env.VITE_CESIUM_ION_TOKEN || "").trim();
  if (envCesiumToken) {
    return { provider: "cesium", token: envCesiumToken, source: ".env (Cesium ion)" };
  }

  const envKey = (import.meta.env.VITE_GOOGLE_TILES_API_KEY || "").trim();
  if (envKey) {
    return { provider: "google", token: envKey, source: ".env (Google Cloud)" };
  }

  try {
    const storedCesium = (localStorage.getItem(STORAGE_KEY_CESIUM) || "").trim();
    if (storedCesium) {
      return {
        provider: "cesium",
        token: storedCesium,
        source: "浏览器缓存 (Cesium ion)",
      };
    }

    const storedKey = (localStorage.getItem(STORAGE_KEY_API) || "").trim();
    if (storedKey) {
      return {
        provider: detectProvider(storedKey),
        token: storedKey,
        source: "浏览器缓存",
      };
    }
  } catch {
    // Ignore storage access errors
  }

  return { provider: null, token: "", source: "未配置" };
}

// DOM references
const canvasEl = document.getElementById("render-canvas");
const apiKeyOverlay = document.getElementById("api-key-overlay");
const overlayKeyInput = document.getElementById("overlay-api-key-input");
const overlaySaveBtn = document.getElementById("overlay-save-key-btn");
const sidebarKeyInput = document.getElementById("sidebar-api-key-input");
const sidebarSaveBtn = document.getElementById("sidebar-save-key-btn");
const sidebarClearBtn = document.getElementById("sidebar-clear-key-btn");
const apiKeySourceEl = document.getElementById("api-key-source");
const tileStatusBadge = document.getElementById("tile-status-badge");
const cameraModeBadge = document.getElementById("camera-mode-badge");
const presetGridEl = document.getElementById("preset-grid");
const actionFeedbackEl = document.getElementById("action-feedback");

const inputLat = document.getElementById("input-lat");
const inputLon = document.getElementById("input-lon");
const inputAzimuth = document.getElementById("input-azimuth");
const sliderAzimuth = document.getElementById("slider-azimuth");
const inputElevation = document.getElementById("input-elevation");
const sliderElevation = document.getElementById("slider-elevation");
const inputViewHeight = document.getElementById("input-view-height");
const sliderViewHeight = document.getElementById("slider-view-height");
const inputTargetHeight = document.getElementById("input-target-height");
const sliderTargetHeight = document.getElementById("slider-target-height");

const applyCameraBtn = document.getElementById("apply-camera-btn");
const toggleOrthoBtn = document.getElementById("toggle-ortho-btn");
const exportPngBtn = document.getElementById("export-png-btn");
const copyPromptBtn = document.getElementById("copy-prompt-btn");
const copyConfigBtn = document.getElementById("copy-config-btn");

// Three.js & 3D Tiles state
let scene = null;
let renderer = null;
let controls = null;
let tiles = null;
let transition = null;
let isOrthographic = true;
let rendererInitialized = false;
let tilesetLoaded = false;
let tilesError = null;
let cameraInitialized = false;
let tilesStableStartTime = 0;
let lastStabilityResetAt = 0;
let feedbackTimer = null;
let logTimeout = null;
let lastCameraState = { az: 0, el: 0, height: 0, zoom: 1 };

window.TILES_LOADED = false;

function setFeedback(message, isError = false) {
  if (!actionFeedbackEl) return;
  actionFeedbackEl.textContent = message;
  actionFeedbackEl.style.color = isError ? "#fca5a5" : "#6ee7b7";
  if (feedbackTimer) clearTimeout(feedbackTimer);
  if (message) {
    feedbackTimer = setTimeout(() => {
      actionFeedbackEl.textContent = "";
    }, 3500);
  }
}

function setTileStatus(mode, text) {
  if (!tileStatusBadge) return;
  tileStatusBadge.className = `badge badge-${mode}`;
  tileStatusBadge.textContent = text;
}

function updateModeBadge() {
  if (!cameraModeBadge) return;
  cameraModeBadge.textContent = isOrthographic
    ? "正交 (Isometric)"
    : "透视 (Perspective)";
}

function syncControlsFromState() {
  inputLat.value = state.lat.toFixed(4);
  inputLon.value = state.lon.toFixed(4);
  inputAzimuth.value = String(Math.round(state.azimuth));
  sliderAzimuth.value = String(Math.round(state.azimuth));
  inputElevation.value = String(Math.round(state.elevation));
  sliderElevation.value = String(Math.round(state.elevation));
  inputViewHeight.value = String(Math.round(state.viewHeight));
  sliderViewHeight.value = String(Math.round(state.viewHeight));
  inputTargetHeight.value = String(Math.round(state.targetHeight));
  sliderTargetHeight.value = String(Math.round(state.targetHeight));

  document.querySelectorAll(".preset-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.presetId === state.presetId);
  });
}

function readStateFromInputs() {
  const lat = Number(inputLat.value);
  const lon = Number(inputLon.value);
  const az = Number(inputAzimuth.value);
  const el = Number(inputElevation.value);
  const vh = Number(inputViewHeight.value);
  const th = Number(inputTargetHeight.value);

  if (!Number.isNaN(lat)) state.lat = lat;
  if (!Number.isNaN(lon)) state.lon = lon;
  if (!Number.isNaN(az)) state.azimuth = az;
  if (!Number.isNaN(el)) state.elevation = el;
  if (!Number.isNaN(vh) && vh > 0) state.viewHeight = vh;
  if (!Number.isNaN(th)) state.targetHeight = th;
}

function markTilesDirty() {
  tilesStableStartTime = 0;
  lastStabilityResetAt = performance.now();
  window.TILES_LOADED = false;
  if (tilesetLoaded && !tilesError) {
    setTileStatus("loading", "⏳ 加载 3D 瓦片中...");
  }
}

function applyCameraState(opts = {}) {
  Object.assign(state, opts);
  syncControlsFromState();

  if (!rendererInitialized || !transition || !tiles || !controls) {
    return;
  }

  // Snap to perspective so framing always cleanly updates both cameras without animation lag
  transition.mode = "perspective";

  const persp = transition.perspectiveCamera;

  // Frame camera around the target coordinate in local WGS84 coordinates
  WGS84_ELLIPSOID.getObjectFrame(
    state.lat * MathUtils.DEG2RAD,
    state.lon * MathUtils.DEG2RAD,
    state.targetHeight,
    state.azimuth * MathUtils.DEG2RAD,
    state.elevation * MathUtils.DEG2RAD,
    0,
    persp.matrixWorld,
    CAMERA_FRAME
  );

  // Pull camera back 2000m along local Z so the orthographic frustum captures cleanly
  persp.matrixWorld.multiply(new Matrix4().makeTranslation(0, 0, 2000));

  // Apply tiles group rotation transform (Z-up -> Y-up)
  persp.matrixWorld.premultiply(tiles.group.matrixWorld);
  persp.matrixWorld.decompose(persp.position, persp.quaternion, persp.scale);
  persp.updateMatrixWorld(true);

  const ortho = transition.orthographicCamera;
  ortho.position.copy(persp.position);
  ortho.quaternion.copy(persp.quaternion);
  ortho.scale.copy(persp.scale);
  ortho.updateMatrixWorld(true);

  // Keep transition fixedPoint anchored on the target coordinate for smooth O-key toggles
  const targetMat = new Matrix4();
  WGS84_ELLIPSOID.getObjectFrame(
    state.lat * MathUtils.DEG2RAD,
    state.lon * MathUtils.DEG2RAD,
    state.targetHeight,
    0,
    0,
    0,
    targetMat,
    CAMERA_FRAME
  );
  targetMat.premultiply(tiles.group.matrixWorld);
  transition.fixedPoint.setFromMatrixPosition(targetMat);

  controls.adjustCamera(persp);
  controls.adjustCamera(ortho);

  transition.mode = isOrthographic ? "orthographic" : "perspective";

  const aspect = CANVAS_WIDTH / CANVAS_HEIGHT;
  const halfHeight = state.viewHeight / 2;
  const halfWidth = halfHeight * aspect;

  ortho.top = halfHeight;
  ortho.bottom = -halfHeight;
  ortho.left = -halfWidth;
  ortho.right = halfWidth;
  ortho.zoom = 1.0;
  ortho.updateProjectionMatrix();
  ortho.updateMatrixWorld(true);

  updateModeBadge();
  markTilesDirty();

  console.log(
    `📷 Framed: Lat=${state.lat.toFixed(4)}° Lon=${state.lon.toFixed(4)}° ` +
      `Az=${state.azimuth}° El=${state.elevation}° ViewH=${state.viewHeight}m TargetH=${state.targetHeight}m`
  );
}

function toggleOrthographic() {
  if (!rendererInitialized || !transition || !controls) return;

  controls.getPivotPoint(transition.fixedPoint);

  if (!transition.animating) {
    transition.syncCameras();
    controls.adjustCamera(transition.perspectiveCamera);
    controls.adjustCamera(transition.orthographicCamera);
  }

  transition.toggle();
  isOrthographic = transition.mode === "orthographic";
  updateModeBadge();
  markTilesDirty();

  console.log(
    `Switched to ${
      isOrthographic ? "ORTHOGRAPHIC (isometric)" : "PERSPECTIVE"
    } camera`
  );
}

function getCameraInfo() {
  if (!tiles || !tiles.group || !transition) return null;

  const camera = transition.camera;
  const cartographicResult = {};
  const tilesMatInv = tiles.group.matrixWorld.clone().invert();
  const localCameraMat = camera.matrixWorld.clone().premultiply(tilesMatInv);

  WGS84_ELLIPSOID.getCartographicFromObjectFrame(
    localCameraMat,
    cartographicResult,
    CAMERA_FRAME
  );

  return {
    lat: cartographicResult.lat * MathUtils.RAD2DEG,
    lon: cartographicResult.lon * MathUtils.RAD2DEG,
    height: cartographicResult.height,
    azimuth: cartographicResult.azimuth * MathUtils.RAD2DEG,
    elevation: cartographicResult.elevation * MathUtils.RAD2DEG,
    roll: cartographicResult.roll * MathUtils.RAD2DEG,
    zoom: camera.zoom,
  };
}

function logCameraState() {
  const info = getCameraInfo();
  if (!info) return;

  const changed =
    Math.abs(info.azimuth - lastCameraState.az) > 0.5 ||
    Math.abs(info.elevation - lastCameraState.el) > 0.5 ||
    Math.abs(info.height - lastCameraState.height) > 1 ||
    Math.abs(info.zoom - lastCameraState.zoom) > 0.01;

  if (changed) {
    lastCameraState = {
      az: info.azimuth,
      el: info.elevation,
      height: info.height,
      zoom: info.zoom,
    };

    if (logTimeout) clearTimeout(logTimeout);
    logTimeout = setTimeout(() => {
      console.log(
        `📷 Camera: Az=${info.azimuth.toFixed(1)}° El=${info.elevation.toFixed(1)}° ` +
          `Height=${info.height.toFixed(0)}m Zoom=${info.zoom.toFixed(2)} | ` +
          `Lat=${info.lat.toFixed(4)}° Lon=${info.lon.toFixed(4)}°`
      );
    }, 200);
  }
}

function initRenderer(auth) {
  if (rendererInitialized) return;
  rendererInitialized = true;

  tilesError = null;
  tilesetLoaded = false;
  cameraInitialized = false;
  window.TILES_LOADED = false;
  setTileStatus(
    "loading",
    auth.provider === "cesium"
      ? "⏳ 正在通过 Cesium ion 连接 3D Tiles..."
      : "⏳ 正在连接 Google 3D Tiles..."
  );

  const aspect = CANVAS_WIDTH / CANVAS_HEIGHT;

  renderer = new WebGLRenderer({
    canvas: canvasEl,
    antialias: true,
    preserveDrawingBuffer: true,
  });
  renderer.setClearColor(0x87ceeb);
  renderer.setPixelRatio(1);
  // In export mode update CSS size to exact pixel size; in interactive mode let CSS scale square canvas
  renderer.setSize(CANVAS_WIDTH, CANVAS_HEIGHT, EXPORT_MODE);

  scene = new Scene();

  transition = new CameraTransitionManager(
    new PerspectiveCamera(60, aspect, 1, 160000000),
    new OrthographicCamera(-1, 1, 1, -1, 1, 160000000)
  );
  transition.autoSync = false;
  transition.orthographicPositionalZoom = false;

  transition.addEventListener("camera-change", ({ camera, prevCamera }) => {
    tiles.deleteCamera(prevCamera);
    tiles.setCamera(camera);
    controls.setCamera(camera);
  });

  tiles = new TilesRenderer();
  if (auth.provider === "cesium") {
    tiles.registerPlugin(
      new CesiumIonAuthPlugin({
        apiToken: auth.token,
        assetId: CESIUM_GOOGLE_3D_TILES_ASSET_ID,
        autoRefreshToken: true,
      })
    );
  } else {
    tiles.registerPlugin(new GoogleCloudAuthPlugin({ apiToken: auth.token }));
  }
  tiles.registerPlugin(new TileCompressionPlugin());
  tiles.registerPlugin(
    new GLTFExtensionsPlugin({
      dracoLoader: new DRACOLoader().setDecoderPath(DRACO_DECODER_PATH),
    })
  );

  // Rotate tiles so Z-up becomes Y-up (Three.js convention)
  tiles.group.rotation.x = -Math.PI / 2;
  scene.add(tiles.group);

  controls = new GlobeControls(scene, transition.camera, renderer.domElement, null);
  controls.enableDamping = true;
  controls.minZoom = 0.1;
  controls.maxZoom = 20.0;

  tiles.addEventListener("load-tile-set", () => {
    tilesetLoaded = true;
    tilesError = null;
    controls.setEllipsoid(tiles.ellipsoid, tiles.group);
    setTileStatus("loading", "⏳ 加载 3D 瓦片中...");

    requestAnimationFrame(() => {
      requestAnimationFrame(() => {
        if (!cameraInitialized) {
          cameraInitialized = true;
          applyCameraState();
        }
      });
    });
  });

  tiles.addEventListener("load-error", (e) => {
    console.error("3D Tiles load error:", e);
    if (!tilesetLoaded) {
      tilesError =
        auth.provider === "cesium"
          ? "加载失败：请确认已在 Cesium ion Asset Depot 添加 Google Photorealistic 3D Tiles（ID 2275207）到 My Assets，且 Token 拥有 assets:read 权限。"
          : "加载失败（请检查 Google Map Tiles API Key / 结算状态）";
      setTileStatus("error", "❌ 瓦片加载失败");
      setFeedback(tilesError, true);
    }
  });

  tiles.setCamera(transition.camera);
  tiles.setResolutionFromRenderer(transition.camera, renderer);

  animate();
}

function animate() {
  requestAnimationFrame(animate);

  if (!rendererInitialized) return;

  if (!EXPORT_MODE) {
    controls.enabled = !transition.animating;
    controls.update();
  }
  transition.update();

  const camera = transition.camera;
  camera.updateMatrixWorld();
  tiles.setCamera(camera);
  tiles.setResolutionFromRenderer(camera, renderer);
  tiles.update();

  // Gate TILES_LOADED on root tileset loaded + visible meshes + quiet window
  const settleMs = EXPORT_MODE ? 500 : 300;
  const quietMs = EXPORT_MODE ? 1200 : 1000;
  const visibleCount = tiles.visibleTiles ? tiles.visibleTiles.size : 0;

  if (
    tilesetLoaded &&
    cameraInitialized &&
    !tilesError &&
    visibleCount > 0 &&
    tiles.stats.downloading === 0 &&
    tiles.stats.parsing === 0 &&
    performance.now() - lastStabilityResetAt > settleMs
  ) {
    if (tilesStableStartTime === 0) {
      tilesStableStartTime = performance.now();
    } else if (performance.now() - tilesStableStartTime > quietMs) {
      if (!window.TILES_LOADED) {
        window.TILES_LOADED = true;
        setTileStatus("ready", "✅ 瓦片加载完成，可导出");
        console.log("✅ Tiles fully loaded and stable");
      }
    }
  } else if (tilesetLoaded && !tilesError) {
    tilesStableStartTime = 0;
    if (window.TILES_LOADED) {
      window.TILES_LOADED = false;
      setTileStatus("loading", "⏳ 加载 3D 瓦片中...");
    }
  }

  logCameraState();
  renderer.render(scene, camera);
}

// Single-session automation API for Playwright batch capture (reuses one Cesium ion/Google session)
window.MACAO_STUDIO = {
  moveTo(params = {}) {
    const next = {};
    if (params.lat !== undefined) next.lat = Number(params.lat);
    if (params.lon !== undefined) next.lon = Number(params.lon);
    else if (params.lng !== undefined) next.lon = Number(params.lng);
    if (params.azimuth !== undefined) next.azimuth = Number(params.azimuth);
    if (params.elevation !== undefined) next.elevation = Number(params.elevation);
    if (params.viewHeight !== undefined) next.viewHeight = Number(params.viewHeight);
    else if (params.view_height !== undefined) next.viewHeight = Number(params.view_height);
    if (params.targetHeight !== undefined) next.targetHeight = Number(params.targetHeight);
    else if (params.target_height !== undefined) next.targetHeight = Number(params.target_height);

    next.presetId = "custom";
    applyCameraState(next);
    return true;
  },
  isReady() {
    return Boolean(window.TILES_LOADED);
  },
  getStats() {
    return {
      tilesetLoaded,
      cameraInitialized,
      tilesLoaded: Boolean(window.TILES_LOADED),
      visibleTiles: tiles && tiles.visibleTiles ? tiles.visibleTiles.size : 0,
      downloading: tiles && tiles.stats ? tiles.stats.downloading : -1,
      parsing: tiles && tiles.stats ? tiles.stats.parsing : -1,
      error: tilesError,
    };
  },
  capturePngBase64() {
    if (!rendererInitialized || !renderer || !scene || !transition) {
      throw new Error("Renderer not initialized");
    }
    renderer.render(scene, transition.camera);
    const dataUrl = renderer.domElement.toDataURL("image/png");
    return dataUrl.split(",")[1];
  },
};

function buildExportFilename() {
  const name = state.presetId || "custom";
  const az = Math.round(state.azimuth);
  const el = Math.round(state.elevation);
  const vh = Math.round(state.viewHeight);
  return `macao_${name}_az${az}_el${el}_h${vh}.png`;
}

function exportPng() {
  if (!rendererInitialized || !renderer || !scene || !transition) {
    setFeedback("请先配置 API Key 并等待瓦片加载。", true);
    return;
  }

  renderer.render(scene, transition.camera);
  const dataUrl = renderer.domElement.toDataURL("image/png");
  const link = document.createElement("a");
  link.href = dataUrl;
  link.download = buildExportFilename();
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  setFeedback(`已导出 ${CANVAS_WIDTH}×${CANVAS_HEIGHT} PNG：${link.download}`);
}

async function copyText(text, successMsg) {
  try {
    await navigator.clipboard.writeText(text);
    setFeedback(successMsg);
  } catch {
    // Fallback for environments where clipboard API is restricted
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    document.execCommand("copy");
    document.body.removeChild(textarea);
    setFeedback(successMsg);
  }
}

function saveApiKey(rawKey) {
  const key = rawKey.trim();
  if (!key) {
    setFeedback("请输入有效的 Cesium ion Token 或 Google API Key。", true);
    return;
  }

  const provider = detectProvider(key);

  try {
    if (provider === "cesium") {
      localStorage.setItem(STORAGE_KEY_CESIUM, key);
      localStorage.removeItem(STORAGE_KEY_API);
    } else {
      localStorage.setItem(STORAGE_KEY_API, key);
      localStorage.removeItem(STORAGE_KEY_CESIUM);
    }
  } catch {
    setFeedback("无法写入 localStorage，请改用 .env 文件。", true);
    return;
  }

  apiKeyOverlay.classList.add("hidden");
  sidebarKeyInput.value = "";
  overlayKeyInput.value = "";
  apiKeySourceEl.textContent =
    provider === "cesium" ? "浏览器缓存 (Cesium ion)" : "浏览器缓存 (Google Cloud)";

  if (!rendererInitialized) {
    initRenderer({ provider, token: key });
    setFeedback(
      provider === "cesium"
        ? "Cesium ion Token 已保存，正在加载 3D 瓦片..."
        : "Google API Key 已保存，正在加载 3D 瓦片..."
    );
  } else {
    window.location.reload();
  }
}

function clearSavedApiKey() {
  try {
    localStorage.removeItem(STORAGE_KEY_CESIUM);
    localStorage.removeItem(STORAGE_KEY_API);
  } catch {
    // Ignore
  }
  const resolved = resolveTileAuth();
  if (!resolved.token) {
    setFeedback("已清除浏览器保存的密钥，正在刷新...");
    setTimeout(() => window.location.reload(), 400);
  } else {
    apiKeySourceEl.textContent = resolved.source;
    setFeedback(`已清除本地缓存，当前仍使用来自「${resolved.source}」的密钥。`);
  }
}

function bindSliderAndInput(slider, input, onChange) {
  slider.addEventListener("input", () => {
    input.value = slider.value;
    onChange(Number(slider.value));
  });
  input.addEventListener("input", () => {
    const val = Number(input.value);
    if (!Number.isNaN(val)) {
      slider.value = String(val);
    }
  });
}

function setupUI() {
  // Render landmark presets
  LANDMARK_PRESETS.forEach((preset) => {
    const btn = document.createElement("button");
    btn.className = "preset-btn";
    btn.dataset.presetId = preset.id;
    btn.innerHTML = `${preset.label}<small>${preset.subtitle}</small>`;
    btn.addEventListener("click", () => {
      applyCameraState({
        presetId: preset.id,
        lat: preset.lat,
        lon: preset.lon,
        viewHeight: preset.view_height,
      });
      setFeedback(`已切换至「${preset.label}」（复用当前 3D 会话）`);
    });
    presetGridEl.appendChild(btn);
  });

  bindSliderAndInput(sliderAzimuth, inputAzimuth, (val) => {
    applyCameraState({ azimuth: val });
  });
  bindSliderAndInput(sliderElevation, inputElevation, (val) => {
    applyCameraState({ elevation: val });
  });
  bindSliderAndInput(sliderViewHeight, inputViewHeight, (val) => {
    applyCameraState({ viewHeight: val });
  });
  bindSliderAndInput(sliderTargetHeight, inputTargetHeight, (val) => {
    applyCameraState({ targetHeight: val });
  });

  applyCameraBtn.addEventListener("click", () => {
    readStateFromInputs();
    // If coordinates don't match current preset, switch preset id to custom
    const currentPreset = LANDMARK_PRESETS.find((p) => p.id === state.presetId);
    if (
      !currentPreset ||
      Math.abs(currentPreset.lat - state.lat) > 0.0001 ||
      Math.abs(currentPreset.lon - state.lon) > 0.0001
    ) {
      state.presetId = "custom";
    }
    applyCameraState();
    setFeedback("已应用相机参数。");
  });

  toggleOrthoBtn.addEventListener("click", toggleOrthographic);
  exportPngBtn.addEventListener("click", exportPng);

  copyPromptBtn.addEventListener("click", () => {
    copyText(
      MACAO_PIXEL_ART_PROMPT,
      "已复制像素画 Prompt，直接去 Google AI Pro 粘贴即可！"
    );
  });

  copyConfigBtn.addEventListener("click", () => {
    const configObj = {
      name: defaultConfig.name || "macao",
      seed: {
        lat: Number(state.lat.toFixed(6)),
        lng: Number(state.lon.toFixed(6)),
      },
      n_tiles_x: defaultConfig.n_tiles_x ?? 2,
      n_tiles_y: defaultConfig.n_tiles_y ?? 2,
      camera_azimuth_degrees: Number(state.azimuth),
      camera_elevation_degrees: Number(state.elevation),
      target_height_meters: Number(state.targetHeight),
      width_px: CANVAS_WIDTH,
      height_px: CANVAS_HEIGHT,
      view_height_meters: Number(state.viewHeight),
      tile_step: defaultConfig.tile_step ?? 0.5,
    };
    copyText(
      JSON.stringify(configObj, null, 2),
      "已复制 macao_config.json 配置！"
    );
  });

  overlaySaveBtn.addEventListener("click", () => saveApiKey(overlayKeyInput.value));
  overlayKeyInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") saveApiKey(overlayKeyInput.value);
  });

  sidebarSaveBtn.addEventListener("click", () => saveApiKey(sidebarKeyInput.value));
  sidebarKeyInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") saveApiKey(sidebarKeyInput.value);
  });

  sidebarClearBtn.addEventListener("click", clearSavedApiKey);

  window.addEventListener("keydown", (event) => {
    const tag = (event.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea") return;
    if (event.key === "o" || event.key === "O") {
      toggleOrthographic();
    }
  });

  syncControlsFromState();
  updateModeBadge();
}

function bootstrap() {
  setupUI();

  // Keep internal canvas size exact even before tiles load
  canvasEl.width = CANVAS_WIDTH;
  canvasEl.height = CANVAS_HEIGHT;

  const auth = resolveTileAuth();
  apiKeySourceEl.textContent = auth.source;

  if (!auth.token) {
    setTileStatus("idle", "等待 3D 密钥");
    if (!EXPORT_MODE) {
      apiKeyOverlay.classList.remove("hidden");
    } else {
      console.error(
        "Missing VITE_CESIUM_ION_TOKEN / VITE_GOOGLE_TILES_API_KEY in export mode."
      );
    }
    return;
  }

  apiKeyOverlay.classList.add("hidden");
  initRenderer(auth);
}

bootstrap();
