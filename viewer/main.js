import OpenSeadragon from "openseadragon";

const osdContainer = document.getElementById("osd-viewer");
const scanlinesEl = document.getElementById("scanlines");
const progressBadgeEl = document.getElementById("progress-badge");
const layerTabsEl = document.getElementById("layer-tabs");
const landmarkBarEl = document.getElementById("landmark-bar");
const zoomReadoutEl = document.getElementById("zoom-readout");

const btnScanlines = document.getElementById("btn-scanlines");
const btnMinimap = document.getElementById("btn-minimap");
const btnHideHud = document.getElementById("btn-hide-hud");
const btnShowHud = document.getElementById("btn-show-hud");

const btnZoomOut = document.getElementById("btn-zoom-out");
const btnZoomIn = document.getElementById("btn-zoom-in");
const btnZoom1x = document.getElementById("btn-zoom-1x");
const btnZoom4x = document.getElementById("btn-zoom-4x");
const btnFit = document.getElementById("btn-fit");

let metadata = null;
let viewer = null;
let activeLayer = null;
let minimapVisible = true;
let scanlinesOn = false;
let hudHidden = false;

function enforceCrispSmoothing() {
  if (!viewer || !activeLayer) return;
  osdContainer.classList.toggle("pixelated", Boolean(activeLayer.pixelated));
  const ctx = viewer.drawer && viewer.drawer.context;
  if (ctx) {
    ctx.imageSmoothingEnabled = !activeLayer.pixelated;
  }
}

function updateZoomReadout() {
  if (!viewer || !viewer.world || viewer.world.getItemCount() === 0) return;
  const item = viewer.world.getItemAt(0);
  const vpZoom = viewer.viewport.getZoom(true);
  const imgZoom = item.viewportToImageZoom(vpZoom);
  const pct = Math.round(imgZoom * 100);
  zoomReadoutEl.textContent = `${pct}%`;
}

function renderLayerTabs() {
  layerTabsEl.innerHTML = "";
  metadata.layers.forEach((layer, idx) => {
    const btn = document.createElement("button");
    btn.className = "tab-btn";
    btn.dataset.layerId = layer.id;
    btn.textContent = `${layer.icon} ${layer.label}`;
    btn.title = `${layer.label} (快捷键 ${idx + 1})`;
    btn.addEventListener("click", () => switchLayer(layer.id));
    layerTabsEl.appendChild(btn);
  });
}

function syncActiveTabUI() {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", activeLayer && btn.dataset.layerId === activeLayer.id);
  });
}

function renderLandmarks() {
  landmarkBarEl.innerHTML = "";
  if (!activeLayer || !activeLayer.landmarks) return;
  activeLayer.landmarks.forEach((lm) => {
    const btn = document.createElement("button");
    btn.className = "lm-chip";
    btn.textContent = lm.label;
    btn.title = `定位至 ${lm.label} (${lm.sub})`;
    btn.addEventListener("click", () => jumpToLandmark(lm));
    landmarkBarEl.appendChild(btn);
  });
}

function jumpToLandmark(lm) {
  if (!viewer || !activeLayer || viewer.world.getItemCount() === 0) return;
  const item = viewer.world.getItemAt(0);
  const pt = item.imageToViewportCoordinates(
    lm.x * activeLayer.width,
    lm.y * activeLayer.height
  );
  const targetVpZoom = item.imageToViewportZoom(lm.zoom || 2.5);
  viewer.viewport.panTo(pt, false);
  viewer.viewport.zoomTo(targetVpZoom, pt, false);
}

function switchLayer(layerId) {
  if (!metadata || !viewer) return;
  const next = metadata.layers.find((l) => l.id === layerId);
  if (!next || (activeLayer && activeLayer.id === next.id)) return;

  const prev = activeLayer;
  const canPreserveView =
    prev &&
    prev.syncGroup &&
    prev.syncGroup === next.syncGroup &&
    viewer.world.getItemCount() > 0;

  let savedCenter = null;
  let savedZoom = null;
  if (canPreserveView) {
    savedCenter = viewer.viewport.getCenter(true);
    savedZoom = viewer.viewport.getZoom(true);
  }

  activeLayer = next;
  syncActiveTabUI();
  renderLandmarks();
  enforceCrispSmoothing();

  viewer.addOnceHandler("open", () => {
    enforceCrispSmoothing();
    if (savedCenter && savedZoom) {
      viewer.viewport.panTo(savedCenter, true);
      viewer.viewport.zoomTo(savedZoom, savedCenter, true);
    } else {
      viewer.viewport.goHome(true);
    }
    updateZoomReadout();
  });

  viewer.open(next.dzi);
}

function toggleScanlines() {
  scanlinesOn = !scanlinesOn;
  scanlinesEl.classList.toggle("hidden", !scanlinesOn);
  btnScanlines.classList.toggle("active", scanlinesOn);
}

function toggleMinimap() {
  minimapVisible = !minimapVisible;
  btnMinimap.classList.toggle("active", minimapVisible);
  if (viewer && viewer.navigator && viewer.navigator.element) {
    viewer.navigator.element.style.display = minimapVisible ? "" : "none";
  }
}

function setHudHidden(hidden) {
  hudHidden = hidden;
  document.body.classList.toggle("hud-hidden", hudHidden);
  btnShowHud.classList.toggle("hidden", !hudHidden);
}

function zoomToImageScale(scale) {
  if (!viewer || viewer.world.getItemCount() === 0) return;
  const item = viewer.world.getItemAt(0);
  const vpZoom = item.imageToViewportZoom(scale);
  viewer.viewport.zoomTo(vpZoom);
}

function initViewer() {
  const defaultLayer =
    metadata.layers.find((l) => l.id === metadata.default_layer) ||
    metadata.layers[0];
  activeLayer = defaultLayer;

  viewer = OpenSeadragon({
    element: osdContainer,
    drawer: "canvas",
    tileSources: defaultLayer.dzi,
    showNavigationControl: false,
    showNavigator: true,
    navigatorPosition: "BOTTOM_RIGHT",
    navigatorSizeRatio: 0.14,
    navigatorMaintainSizeRatio: true,
    maxZoomPixelRatio: 6,
    minZoomImageRatio: 0.65,
    visibilityRatio: 0.6,
    constrainDuringPan: true,
    animationTime: 0.65,
    springStiffness: 8.5,
    blendTime: 0.12,
    gestureSettingsMouse: {
      clickToZoom: false,
      dblClickToZoom: true,
      scrollToZoom: true,
    },
  });

  viewer.addHandler("open", () => {
    enforceCrispSmoothing();
    updateZoomReadout();
  });
  viewer.addHandler("tile-drawn", enforceCrispSmoothing);
  viewer.addHandler("update-viewport", enforceCrispSmoothing);
  viewer.addHandler("zoom", updateZoomReadout);
  viewer.addHandler("animation", updateZoomReadout);

  renderLayerTabs();
  syncActiveTabUI();
  renderLandmarks();
  enforceCrispSmoothing();

  // Wire controls
  btnScanlines.addEventListener("click", toggleScanlines);
  btnMinimap.addEventListener("click", toggleMinimap);
  btnHideHud.addEventListener("click", () => setHudHidden(true));
  btnShowHud.addEventListener("click", () => setHudHidden(false));

  btnZoomOut.addEventListener("click", () => viewer.viewport.zoomBy(1 / 1.4));
  btnZoomIn.addEventListener("click", () => viewer.viewport.zoomBy(1.4));
  btnZoom1x.addEventListener("click", () => zoomToImageScale(1.0));
  btnZoom4x.addEventListener("click", () => zoomToImageScale(4.0));
  btnFit.addEventListener("click", () => viewer.viewport.goHome());

  window.addEventListener("keydown", (e) => {
    if (e.target && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) {
      return;
    }
    const k = e.key.toLowerCase();
    if (k === "h") setHudHidden(!hudHidden);
    else if (k === "s") toggleScanlines();
    else if (k === "0") viewer.viewport.goHome();
    else if (k === "+" || k === "=") viewer.viewport.zoomBy(1.4);
    else if (k === "-") viewer.viewport.zoomBy(1 / 1.4);
    else if (k === "1" && metadata.layers[0]) switchLayer(metadata.layers[0].id);
    else if (k === "2" && metadata.layers[1]) switchLayer(metadata.layers[1].id);
    else if (k === "3" && metadata.layers[2]) switchLayer(metadata.layers[2].id);
  });
}

async function bootstrap() {
  const res = await fetch(`./dzi/metadata.json?t=${Date.now()}`);
  if (!res.ok) {
    progressBadgeEl.textContent = "未找到 DZI 元数据，请先运行 export_dzi";
    return;
  }
  metadata = await res.json();
  const { generated, rendered } = metadata.stats;
  progressBadgeEl.textContent = `已完成 ${generated} / ${rendered} 象限 · 可无限缩放`;
  initViewer();
}

bootstrap();
