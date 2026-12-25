import OpenSeadragon from "openseadragon";

const ZONE_META = {
  all: { label: "全部" },
  peninsula: { label: "🏛️ 澳门半岛" },
  bridges: { label: "🌉 跨海四桥" },
  taipa_cotai: { label: "🎰 氹仔 & 路氹" },
  coloane: { label: "🌴 路环" },
};

const CATEGORY_META = {
  heritage: { label: "世遗古迹", color: "#f5c542" },
  landmark: { label: "城市地标", color: "#38bdf8" },
  resort: { label: "度假综合体", color: "#f472b6" },
  bridge: { label: "跨海大桥", color: "#2dd4bf" },
  transport: { label: "口岸枢纽", color: "#a78bfa" },
  nature: { label: "海滩自然", color: "#4ade80" },
};

const osdContainer = document.getElementById("osd-viewer");
const scanlinesEl = document.getElementById("scanlines");
const progressBadgeEl = document.getElementById("progress-badge");
const layerTabsEl = document.getElementById("layer-tabs");
const landmarkBarEl = document.getElementById("landmark-bar");
const zoomReadoutEl = document.getElementById("zoom-readout");

const btnLabels = document.getElementById("btn-labels");
const btnScanlines = document.getElementById("btn-scanlines");
const btnMinimap = document.getElementById("btn-minimap");
const btnHideHud = document.getElementById("btn-hide-hud");
const btnShowHud = document.getElementById("btn-show-hud");

const btnZoomOut = document.getElementById("btn-zoom-out");
const btnZoomIn = document.getElementById("btn-zoom-in");
const btnZoom1x = document.getElementById("btn-zoom-1x");
const btnZoom4x = document.getElementById("btn-zoom-4x");
const btnFit = document.getElementById("btn-fit");

const landmarkCardEl = document.getElementById("landmark-card");
const cardCategoryEl = document.getElementById("card-category");
const cardZoneEl = document.getElementById("card-zone");
const cardTitleEl = document.getElementById("card-title");
const cardSubEl = document.getElementById("card-sub");
const cardDescEl = document.getElementById("card-desc");
const btnCardClose = document.getElementById("btn-card-close");
const btnCardCenter = document.getElementById("btn-card-center");

const btnGuideToggle = document.getElementById("btn-guide-toggle");
const guideDrawerEl = document.getElementById("guide-drawer");
const guideCountEl = document.getElementById("guide-count");
const btnGuideClose = document.getElementById("btn-guide-close");
const guideSearchEl = document.getElementById("guide-search");
const guideZonesEl = document.getElementById("guide-zones");
const guideListEl = document.getElementById("guide-list");

let metadata = null;
let viewer = null;
let activeLayer = null;
let selectedLandmarkId = null;
let minimapVisible = true;
let labelsVisible = true;
let scanlinesOn = false;
let hudHidden = false;
let guideOpen = false;
let activeZone = "all";
let searchQuery = "";

let overlayEntries = []; // { el, kind: 'pin'|'region', tier?, id? }
let overlayTrackers = [];

function getCategory(catKey) {
  return CATEGORY_META[catKey] || { label: "地标", color: "#f5c542" };
}

function getZoneLabel(zoneKey) {
  return (ZONE_META[zoneKey] && ZONE_META[zoneKey].label) || "澳门";
}

function enforceCrispSmoothing() {
  if (!viewer || !activeLayer) return;
  osdContainer.classList.toggle("pixelated", Boolean(activeLayer.pixelated));
  const ctx = viewer.drawer && viewer.drawer.context;
  if (ctx) {
    ctx.imageSmoothingEnabled = !activeLayer.pixelated;
  }
}

function buildTileSource(layer) {
  const tilesBase = layer.dzi.replace(/\.dzi(\?.*)?$/, "_files/");
  const ver = `${metadata.export_id || metadata.stats.generated}_${layer.width}x${layer.height}_${layer.pixelated ? "px" : "hd"}`;
  const fmt = layer.format || "webp";
  return {
    width: layer.width,
    height: layer.height,
    tileSize: 256,
    tileOverlap: 1,
    minLevel: 0,
    maxLevel: layer.max_level,
    getTileUrl(level, x, y) {
      return `${tilesBase}${level}/${x}_${y}.${fmt}?v=${ver}`;
    },
  };
}

function getCurrentImageZoom() {
  if (!viewer || !viewer.world || viewer.world.getItemCount() === 0) return null;
  const item = viewer.world.getItemAt(0);
  return item.viewportToImageZoom(viewer.viewport.getZoom(true));
}

function updateZoomReadout() {
  const imgZoom = getCurrentImageZoom();
  if (imgZoom === null) return;
  zoomReadoutEl.textContent = `${Math.round(imgZoom * 100)}%`;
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

function getLayerLandmarks() {
  return (activeLayer && Array.isArray(activeLayer.landmarks))
    ? activeLayer.landmarks
    : [];
}

function isMultiTierLayer() {
  const list = getLayerLandmarks();
  return list.some((lm) => Number(lm.tier || 1) > 1);
}

function renderQuickBar() {
  landmarkBarEl.innerHTML = "";
  const list = getLayerLandmarks();
  const quickList = list.filter((lm) => Number(lm.tier || 1) === 1);
  const shown = quickList.length > 0 ? quickList : list.slice(0, 6);

  shown.forEach((lm) => {
    const cat = getCategory(lm.category);
    const btn = document.createElement("button");
    btn.className = "lm-chip";
    btn.dataset.landmarkId = lm.id;
    btn.title = `定位至 ${lm.label} (${lm.sub})`;
    btn.innerHTML = `<span class="lm-dot" style="background:${cat.color}"></span>${lm.label}`;
    btn.addEventListener("click", () => selectLandmark(lm, { closeDrawerOnMobile: true }));
    landmarkBarEl.appendChild(btn);
  });

  if (btnGuideToggle) {
    btnGuideToggle.textContent = `📍 地标导览 (${list.length})`;
  }
  if (guideCountEl) {
    guideCountEl.textContent = String(list.length);
  }
}

function renderGuideZones() {
  guideZonesEl.innerHTML = "";
  const list = getLayerLandmarks();
  const zoneKeys = ["all"];
  ["peninsula", "bridges", "taipa_cotai", "coloane"].forEach((z) => {
    if (list.some((lm) => lm.zone === z)) zoneKeys.push(z);
  });

  if (!zoneKeys.includes(activeZone)) activeZone = "all";

  zoneKeys.forEach((z) => {
    const count = z === "all" ? list.length : list.filter((lm) => lm.zone === z).length;
    const btn = document.createElement("button");
    btn.className = `zone-tab${activeZone === z ? " active" : ""}`;
    btn.textContent = `${ZONE_META[z].label} (${count})`;
    btn.addEventListener("click", () => {
      activeZone = z;
      renderGuideZones();
      renderGuideList();
    });
    guideZonesEl.appendChild(btn);
  });
}

function renderGuideList() {
  guideListEl.innerHTML = "";
  const list = getLayerLandmarks();
  const q = searchQuery.trim().toLowerCase();

  const filtered = list.filter((lm) => {
    if (activeZone !== "all" && lm.zone !== activeZone) return false;
    if (!q) return true;
    const hay = `${lm.label} ${lm.sub || ""} ${lm.desc || ""} ${getZoneLabel(lm.zone)} ${getCategory(lm.category).label}`.toLowerCase();
    return hay.includes(q);
  });

  if (filtered.length === 0) {
    const empty = document.createElement("div");
    empty.className = "guide-empty";
    empty.textContent = "未找到匹配地标，试试换个关键词";
    guideListEl.appendChild(empty);
    return;
  }

  filtered.forEach((lm) => {
    const cat = getCategory(lm.category);
    const item = document.createElement("button");
    item.className = `guide-item${selectedLandmarkId === lm.id ? " is-active" : ""}`;
    item.dataset.landmarkId = lm.id;
    item.innerHTML = `
      <span class="guide-item-dot" style="background:${cat.color};box-shadow:0 0 8px ${cat.color}"></span>
      <span class="guide-item-body">
        <span class="guide-item-head">
          <span class="guide-item-title">${lm.label}</span>
          <span class="guide-item-cat">${cat.label}</span>
        </span>
        <span class="guide-item-sub">${lm.sub || ""}</span>
        ${lm.desc ? `<span class="guide-item-desc">${lm.desc}</span>` : ""}
      </span>
    `;
    item.addEventListener("click", () => selectLandmark(lm, { closeDrawerOnMobile: true }));
    guideListEl.appendChild(item);
  });
}

function syncActiveLandmarkUI() {
  document.querySelectorAll(".map-pin").forEach((el) => {
    el.classList.toggle("is-active", el.dataset.landmarkId === selectedLandmarkId);
  });
  document.querySelectorAll(".lm-chip").forEach((el) => {
    el.classList.toggle("active", el.dataset.landmarkId === selectedLandmarkId);
  });
  document.querySelectorAll(".guide-item").forEach((el) => {
    el.classList.toggle("is-active", el.dataset.landmarkId === selectedLandmarkId);
  });
}

function showLandmarkCard(lm) {
  if (!lm) {
    landmarkCardEl.classList.add("hidden");
    return;
  }
  const cat = getCategory(lm.category);
  cardCategoryEl.textContent = cat.label;
  cardCategoryEl.style.background = cat.color;
  cardZoneEl.textContent = getZoneLabel(lm.zone);
  cardTitleEl.textContent = lm.label;
  cardSubEl.textContent = lm.sub || "";
  cardDescEl.textContent = lm.desc || "";
  landmarkCardEl.classList.remove("hidden");
}

function clearSelection() {
  selectedLandmarkId = null;
  showLandmarkCard(null);
  syncActiveLandmarkUI();
}

function jumpToLandmark(lm) {
  if (!viewer || !activeLayer || viewer.world.getItemCount() === 0) return;
  const item = viewer.world.getItemAt(0);
  const targetImgZoom = Math.max(0.2, Number(lm.zoom) || 1.2);
  const containerSize = viewer.viewport.getContainerSize();
  const visibleImgW = containerSize.x / targetImgZoom;
  const visibleImgH = containerSize.y / targetImgZoom;
  const imgX = lm.x * activeLayer.width;
  const imgY = lm.y * activeLayer.height;

  const vpTL = item.imageToViewportCoordinates(
    imgX - visibleImgW / 2,
    imgY - visibleImgH / 2
  );
  const vpBR = item.imageToViewportCoordinates(
    imgX + visibleImgW / 2,
    imgY + visibleImgH / 2
  );
  const targetRect = new OpenSeadragon.Rect(
    vpTL.x,
    vpTL.y,
    vpBR.x - vpTL.x,
    vpBR.y - vpTL.y
  );
  viewer.viewport.fitBoundsWithConstraints(targetRect, false);
}

function selectLandmark(lm, { closeDrawerOnMobile = false } = {}) {
  selectedLandmarkId = lm.id;
  syncActiveLandmarkUI();
  showLandmarkCard(lm);
  jumpToLandmark(lm);
  updateOverlayVisibility();

  if (closeDrawerOnMobile && window.innerWidth <= 780) {
    setGuideOpen(false);
  }
}

function clearMapOverlays() {
  overlayTrackers.forEach((t) => {
    try {
      t.destroy();
    } catch {
      // Ignore tracker cleanup errors
    }
  });
  overlayTrackers = [];
  overlayEntries = [];
  if (viewer) {
    viewer.clearOverlays();
  }
}

function renderMapOverlays() {
  if (!viewer || !activeLayer || viewer.world.getItemCount() === 0) return;
  clearMapOverlays();
  const item = viewer.world.getItemAt(0);

  // Panoramic regional watermarks
  const regions = Array.isArray(activeLayer.regions) ? activeLayer.regions : [];
  regions.forEach((reg) => {
    const el = document.createElement("div");
    el.className = "map-region-label";
    el.innerHTML = `<div class="map-region-inner"><span>${reg.label}</span><small>${reg.sub || ""}</small></div>`;
    const pt = item.imageToViewportCoordinates(
      reg.x * activeLayer.width,
      reg.y * activeLayer.height
    );
    viewer.addOverlay({
      element: el,
      location: pt,
      placement: OpenSeadragon.Placement.CENTER,
      checkResize: false,
    });
    overlayEntries.push({ el, kind: "region", id: reg.id });
  });

  // Interactive landmark pins
  const landmarks = getLayerLandmarks();
  landmarks.forEach((lm) => {
    const cat = getCategory(lm.category);
    const el = document.createElement("div");
    el.className = "map-pin";
    el.dataset.landmarkId = lm.id;
    el.style.setProperty("--pin-color", cat.color);
    el.title = `${lm.label} · ${lm.sub || ""}`;
    el.innerHTML = `<div class="map-pin-inner"><span class="map-pin-dot"></span><span class="map-pin-label">${lm.label}</span></div>`;

    const pt = item.imageToViewportCoordinates(
      lm.x * activeLayer.width,
      lm.y * activeLayer.height
    );
    viewer.addOverlay({
      element: el,
      location: pt,
      placement: OpenSeadragon.Placement.BOTTOM,
      checkResize: false,
    });

    const tracker = new OpenSeadragon.MouseTracker({
      element: el,
      clickHandler: (ev) => {
        if (ev.quick) {
          selectLandmark(lm, { closeDrawerOnMobile: true });
        }
      },
    });
    overlayTrackers.push(tracker);
    overlayEntries.push({
      el,
      kind: "pin",
      tier: Number(lm.tier || 1),
      id: lm.id,
    });
  });

  syncActiveLandmarkUI();
  updateOverlayVisibility();
}

function updateOverlayVisibility() {
  if (!viewer || overlayEntries.length === 0) return;
  const imgZoom = getCurrentImageZoom();
  if (imgZoom === null) return;
  const multiTier = isMultiTierLayer();

  overlayEntries.forEach((entry) => {
    if (!labelsVisible || hudHidden) {
      entry.el.classList.add("pin-hidden");
      return;
    }

    if (entry.kind === "region") {
      entry.el.classList.toggle("pin-hidden", imgZoom >= 0.26);
      return;
    }

    // Always keep the currently selected landmark pin visible
    if (entry.id === selectedLandmarkId) {
      entry.el.classList.remove("pin-hidden");
      return;
    }

    if (!multiTier) {
      entry.el.classList.remove("pin-hidden");
      return;
    }

    let visible = true;
    if (entry.tier === 2) visible = imgZoom >= 0.22;
    else if (entry.tier >= 3) visible = imgZoom >= 0.45;
    entry.el.classList.toggle("pin-hidden", !visible);
  });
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
  } else {
    clearSelection();
  }

  activeLayer = next;
  syncActiveTabUI();
  renderQuickBar();
  renderGuideZones();
  renderGuideList();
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
    renderMapOverlays();
  });

  viewer.open(buildTileSource(next));
}

function toggleLabels() {
  labelsVisible = !labelsVisible;
  document.body.classList.toggle("labels-hidden", !labelsVisible);
  btnLabels.classList.toggle("active", labelsVisible);
  updateOverlayVisibility();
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

function setGuideOpen(open) {
  guideOpen = Boolean(open);
  guideDrawerEl.classList.toggle("hidden", !guideOpen);
  btnGuideToggle.classList.toggle("active", guideOpen);
  if (guideOpen) {
    renderGuideZones();
    renderGuideList();
  }
}

function setHudHidden(hidden) {
  hudHidden = hidden;
  document.body.classList.toggle("hud-hidden", hudHidden);
  btnShowHud.classList.toggle("hidden", !hudHidden);
  updateOverlayVisibility();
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
    tileSources: buildTileSource(defaultLayer),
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
    renderMapOverlays();
  });
  viewer.addHandler("tile-drawn", enforceCrispSmoothing);
  viewer.addHandler("update-viewport", enforceCrispSmoothing);
  viewer.addHandler("zoom", () => {
    updateZoomReadout();
    updateOverlayVisibility();
  });
  viewer.addHandler("animation", () => {
    updateZoomReadout();
    updateOverlayVisibility();
  });
  viewer.addHandler("animation-finish", () => {
    updateZoomReadout();
    updateOverlayVisibility();
  });

  renderLayerTabs();
  syncActiveTabUI();
  renderQuickBar();
  renderGuideZones();
  renderGuideList();
  enforceCrispSmoothing();

  // Wire controls
  btnLabels.addEventListener("click", toggleLabels);
  btnScanlines.addEventListener("click", toggleScanlines);
  btnMinimap.addEventListener("click", toggleMinimap);
  btnHideHud.addEventListener("click", () => setHudHidden(true));
  btnShowHud.addEventListener("click", () => setHudHidden(false));

  btnGuideToggle.addEventListener("click", () => setGuideOpen(!guideOpen));
  btnGuideClose.addEventListener("click", () => setGuideOpen(false));
  guideSearchEl.addEventListener("input", () => {
    searchQuery = guideSearchEl.value;
    renderGuideList();
  });

  btnCardClose.addEventListener("click", clearSelection);
  btnCardCenter.addEventListener("click", () => {
    const lm = getLayerLandmarks().find((item) => item.id === selectedLandmarkId);
    if (lm) jumpToLandmark(lm);
  });

  btnZoomOut.addEventListener("click", () => viewer.viewport.zoomBy(1 / 1.4));
  btnZoomIn.addEventListener("click", () => viewer.viewport.zoomBy(1.4));
  btnZoom1x.addEventListener("click", () => zoomToImageScale(1.0));
  btnZoom4x.addEventListener("click", () => zoomToImageScale(4.0));
  btnFit.addEventListener("click", () => {
    clearSelection();
    viewer.viewport.goHome();
  });

  window.addEventListener("keydown", (e) => {
    const tag = e.target && e.target.tagName;
    if (tag && ["INPUT", "TEXTAREA", "SELECT"].includes(tag)) {
      if (e.key === "Escape") {
        e.target.blur();
        setGuideOpen(false);
      }
      return;
    }
    const k = e.key.toLowerCase();
    if (k === "h") setHudHidden(!hudHidden);
    else if (k === "l") toggleLabels();
    else if (k === "g") setGuideOpen(!guideOpen);
    else if (k === "s") toggleScanlines();
    else if (k === "escape") {
      setGuideOpen(false);
      clearSelection();
    } else if (k === "0") {
      clearSelection();
      viewer.viewport.goHome();
    } else if (k === "+" || k === "=") viewer.viewport.zoomBy(1.4);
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
