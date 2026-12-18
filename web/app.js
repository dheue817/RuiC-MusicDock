/* MusicDock 前端：原生 JS，无构建步骤。所有用户数据都走 textContent，避免 XSS。 */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const ACTIVE_STATES = new Set(["queued", "resolving", "downloading", "tagging"]);
const SUGGESTIONS = ["晴天 周杰伦", "五月天 温柔", "久石让 summer", "lofi"];
const SOURCE_WEIGHT = {
  netease: 9,
  kuwo: 8,
  qq: 7,
  kugou: 7,
  audius: 5,
  ccmixter: 5,
  wikimedia: 5,
  jamendo: 4,
  fma: 4,
  internetarchive: 3,
  "5sing": 2,
};
const LOW_PRIORITY_WORDS = ["伴奏", "翻唱", "原唱", "cover", "karaoke", "ktv", "纯音乐"];
const LOAD_TIMEOUT_MS = 35000; // 跨音源 fallback 需要时间；加载无进展超过这个时长判定无法播放，自动跳过

const state = {
  view: "search",
  sources: [],
  enabled: new Set(),
  results: new Map(),
  order: [],
  selected: new Set(),
  quality: "lossless",
  search: {
    active: false,
    done: false,
    keyword: "",
    total: 0,
    expected: 0,
    status: {},
  },
  queue: { active: [], recent: [] },
  library: [],
  favorites: [],
  favoriteUids: new Set(),
  favoritesFilter: "",
  playlists: [],
  activePlaylistId: null,
  activePlaylist: null,
  playbackQueue: [],
  playbackIndex: -1,
  playbackSource: "",
  playbackToken: 0, // 每次换歌/用户介入 +1，旧的失败回调靠它作废，防竞态误跳
  expectedSrc: "", // 当前曲目期望的 audio.src，过滤旧资源的 error 事件
  unplayableUids: new Set(), // 本队列里已确认无法播放的歌（队列面板标灰）
  failedUids: new Set(), // 自上次成功播放以来连续失败的歌，防死循环
  skipHandledToken: -1, // 同一首歌 error + play() reject 只处理一次
  loadWatch: null, // 加载超时看门狗 { token, timer, lastActivity, bufferedEnd }
  playMode: ["sequence", "loop", "single", "shuffle"].includes(localStorage.getItem("musicdock.playMode"))
    ? localStorage.getItem("musicdock.playMode")
    : "sequence",
  settings: null,
  playing: null,
  searchSource: null,
  libraryFilter: "",
  animatedRows: new Set(),
  lyrics: { lines: [], active: -1, token: 0 },
};

let blankTemplate = null;

/* ---------- 小工具 ---------- */

function icon(name, cls = "") {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  if (cls) svg.setAttribute("class", cls);
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
  use.setAttribute("href", `#i-${name}`);
  svg.append(use);
  return svg;
}

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key === "html") node.innerHTML = value;
    else if (key === "style") node.setAttribute("style", value);
    else if (key === "dataset") Object.assign(node.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === "checked") node.checked = value;
    else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

function normalizeMatch(text) {
  return String(text || "")
    .toLowerCase()
    .replace(/[\s\-_·.,，。!！?？()（）\[\]【】'"]+/g, "");
}

function sortResults() {
  const target = normalizeMatch(state.search.keyword);
  const tokens = state.search.keyword
    .split(/\s+/)
    .map(normalizeMatch)
    .filter(Boolean);
  const score = (track) => {
    const title = normalizeMatch(track.title);
    const haystack = title + normalizeMatch(track.artist_text);
    const matched = tokens.filter((token) => haystack.includes(token)).length;
    const titleHits = tokens.filter((token) => title.includes(token)).length;
    const exact = title === target ? 1 : 0;
    const penalty = LOW_PRIORITY_WORDS.some((word) => title.includes(word)) ? 1 : 0;
    return (
      (SOURCE_WEIGHT[track.source] || 3) * 100 +
      exact * 25 -
      penalty * 18 +
      (tokens.length && matched === tokens.length ? 10 : 0) +
      titleHits * 4 +
      matched * 2 +
      (track.lossless ? 3 : 0)
    );
  };
  state.order.sort((a, b) => {
    const left = state.results.get(a);
    const right = state.results.get(b);
    if (!left || !right) return 0;
    return score(right) - score(left);
  });
}

function fmtDuration(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}` : `${m}:${String(s).padStart(2, "0")}`;
}

function fmtBytes(bytes) {
  const value = Number(bytes) || 0;
  if (value >= 1024 ** 3) return `${(value / 1024 ** 3).toFixed(2)} GB`;
  if (value >= 1024 ** 2) return `${(value / 1024 ** 2).toFixed(1)} MB`;
  if (value >= 1024) return `${(value / 1024).toFixed(0)} KB`;
  return `${value} B`;
}

function fmtSpeed(bytesPerSecond) {
  const value = Number(bytesPerSecond) || 0;
  if (value <= 0) return "";
  return `${(value / 1024 / 1024).toFixed(1)} MB/s`;
}

function sourceMeta(key) {
  return state.sources.find((item) => item.key === key) || {
    key,
    name: key,
    short: key,
    accent: "#8d9187",
  };
}

function safeColor(value) {
  return /^#[0-9a-f]{3,8}$/i.test(value || "") ? value : "#8d9187";
}

function toast(title, message = "", kind = "info", timeout = 4200) {
  const container = $("#toasts");
  const node = el(
    "div",
    { class: `toast ${kind === "error" ? "is-error" : kind === "success" ? "is-success" : ""}` },
    el("div", {}, el("strong", { text: title }), message ? el("p", { text: message }) : null)
  );
  container.prepend(node);
  while (container.children.length > 4) container.lastElementChild.remove();
  setTimeout(() => {
    node.style.opacity = "0";
    node.style.transform = "translateX(12px)";
    node.style.transition = "opacity 180ms ease, transform 180ms ease";
    setTimeout(() => node.remove(), 220);
  }, timeout);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  let payload = {};
  try {
    payload = await response.json();
  } catch {
    payload = {};
  }
  if (!response.ok) {
    const detail = typeof payload.detail === "string" ? payload.detail : `请求失败（${response.status}）`;
    throw new Error(detail);
  }
  return payload;
}

/* ---------- 启动 ---------- */

/* ---------- 界面透明度（液态玻璃） ---------- */

const GLASS_OPACITY_KEY = "musicdock.glassOpacity";
const GLASS_OPACITY_DEFAULT = 72;
const GLASS_OPACITY_MIN = 5;
const GLASS_OPACITY_MAX = 95;

function applyGlassOpacity(value) {
  const clamped = Math.min(
    GLASS_OPACITY_MAX,
    Math.max(GLASS_OPACITY_MIN, Number.isFinite(value) ? Math.round(value) : GLASS_OPACITY_DEFAULT),
  );
  const glassAlpha = Math.max(0.03, Math.pow((100 - clamped) / 100, 1.6) * 0.92);
  document.documentElement.style.setProperty("--glass-alpha", glassAlpha.toFixed(3));
  const slider = $("#glassOpacity");
  if (slider) {
    slider.value = String(clamped);
    slider.style.setProperty(
      "--fill-pct",
      `${((clamped - GLASS_OPACITY_MIN) / (GLASS_OPACITY_MAX - GLASS_OPACITY_MIN)) * 100}%`,
    );
  }
  const output = $("#glassOpacityValue");
  if (output) output.textContent = `${clamped}%`;
  return clamped;
}

function resetGlassOpacity() {
  applyGlassOpacity(GLASS_OPACITY_DEFAULT);
  localStorage.setItem(GLASS_OPACITY_KEY, String(GLASS_OPACITY_DEFAULT));
}

function initGlassOpacity() {
  const saved = Number(localStorage.getItem(GLASS_OPACITY_KEY));
  applyGlassOpacity(Number.isFinite(saved) && saved > 0 ? saved : GLASS_OPACITY_DEFAULT);
}

/* ---------- 个性化设置（外观 / 播放 / 歌词 / 通用） ---------- */

const THEMES = {
  rose:   { accent: "#fa2d48", soft: "#ff5c73", deep: "#d61f38", rgb: "250, 45, 72",  softRgb: "255, 92, 115" },
  blue:   { accent: "#0a84ff", soft: "#409cff", deep: "#0066d6", rgb: "10, 132, 255", softRgb: "64, 156, 255" },
  purple: { accent: "#bf5af2", soft: "#da8fff", deep: "#9d3fd1", rgb: "191, 90, 242", softRgb: "218, 143, 255" },
  green:  { accent: "#30d158", soft: "#63e68a", deep: "#1fae46", rgb: "48, 209, 88",  softRgb: "99, 230, 138" },
  orange: { accent: "#ff9f0a", soft: "#ffb340", deep: "#e07f00", rgb: "255, 159, 10", softRgb: "255, 179, 64" },
  teal:   { accent: "#00c7be", soft: "#5ee8e0", deep: "#00a39c", rgb: "0, 199, 190",  softRgb: "94, 232, 224" },
};
const AMBIENT_LEVELS = {
  off:  { scale: 0,    sat: 1 },
  soft: { scale: 1,    sat: 1 },
  rich: { scale: 1.7,  sat: 1.35 },
};
const COVER_RADII = { square: "0px", small: "5px", large: "9px", round: "50%" };
const LYRICS_SIZES = { small: "12px", medium: "13.5px", large: "16.5px" };
const SPEED_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 2];

const PREF_DEFAULTS = {
  theme: "rose",
  ambient: "soft",
  density: "comfortable",
  coverRadius: "large",
  speed: 1,
  volume: 100,
  startupView: "search",
  lyricsSize: "medium",
  lyricsAccent: false,
};
const PREF_KEYS = {
  theme: "musicdock.theme",
  ambient: "musicdock.ambient",
  density: "musicdock.density",
  coverRadius: "musicdock.coverRadius",
  speed: "musicdock.speed",
  volume: "musicdock.volume",
  startupView: "musicdock.startupView",
  lyricsSize: "musicdock.lyricsSize",
  lyricsAccent: "musicdock.lyricsAccent",
};
const prefs = { ...PREF_DEFAULTS };

function loadPrefs() {
  for (const name of Object.keys(PREF_DEFAULTS)) {
    const raw = localStorage.getItem(PREF_KEYS[name]);
    if (raw === null) continue;
    if (name === "speed" || name === "volume") {
      const num = Number(raw);
      if (Number.isFinite(num)) prefs[name] = num;
    } else if (name === "lyricsAccent") {
      prefs[name] = raw === "1";
    } else {
      prefs[name] = raw;
    }
  }
  if (!THEMES[prefs.theme]) prefs.theme = PREF_DEFAULTS.theme;
  if (!AMBIENT_LEVELS[prefs.ambient]) prefs.ambient = PREF_DEFAULTS.ambient;
  if (!["comfortable", "compact"].includes(prefs.density)) prefs.density = PREF_DEFAULTS.density;
  if (!COVER_RADII[prefs.coverRadius]) prefs.coverRadius = PREF_DEFAULTS.coverRadius;
  if (!SPEED_STEPS.includes(prefs.speed)) prefs.speed = PREF_DEFAULTS.speed;
  prefs.volume = Math.min(100, Math.max(0, Math.round(prefs.volume)));
  if (!["search", "library", "favorites", "playlists"].includes(prefs.startupView)) {
    prefs.startupView = PREF_DEFAULTS.startupView;
  }
  if (!LYRICS_SIZES[prefs.lyricsSize]) prefs.lyricsSize = PREF_DEFAULTS.lyricsSize;
}

function savePref(name) {
  const value = name === "lyricsAccent" ? (prefs[name] ? "1" : "0") : String(prefs[name]);
  localStorage.setItem(PREF_KEYS[name], value);
}

function formatSpeed(rate) {
  return `${String(rate).replace(/\.0$/, "")}×`;
}

function applyPrefs() {
  const root = document.documentElement;
  const theme = THEMES[prefs.theme];
  root.style.setProperty("--accent", theme.accent);
  root.style.setProperty("--accent-soft", theme.soft);
  root.style.setProperty("--accent-deep", theme.deep);
  root.style.setProperty("--accent-rgb", theme.rgb);
  root.style.setProperty("--accent-soft-rgb", theme.softRgb);

  const ambient = AMBIENT_LEVELS[prefs.ambient];
  root.style.setProperty("--ambient-scale", String(ambient.scale));
  root.style.setProperty("--ambient-sat", String(ambient.sat));

  root.dataset.density = prefs.density;
  root.style.setProperty("--cover-radius", COVER_RADII[prefs.coverRadius]);
  root.style.setProperty("--lyrics-size", LYRICS_SIZES[prefs.lyricsSize]);
  root.dataset.lyricsAccent = prefs.lyricsAccent ? "on" : "off";

  const audio = $("#audio");
  if (audio) {
    audio.playbackRate = prefs.speed;
    audio.preservesPitch = true;
    audio.volume = prefs.volume / 100;
  }
  syncPrefControls();
}

function syncPrefControls() {
  $$(".seg[data-pref]").forEach((seg) => {
    const name = seg.dataset.pref;
    $$("button[data-value]", seg).forEach((button) => {
      const value = name === "speed" ? Number(button.dataset.value) : button.dataset.value;
      button.classList.toggle("is-on", value === prefs[name]);
      button.setAttribute("aria-pressed", String(value === prefs[name]));
    });
  });
  $$("#themeDots .theme-dot").forEach((dot) => {
    dot.classList.toggle("is-on", dot.dataset.theme === prefs.theme);
    dot.setAttribute("aria-pressed", String(dot.dataset.theme === prefs.theme));
  });
  const volume = $("#volumeRange");
  if (volume) {
    volume.value = String(prefs.volume);
    volume.style.setProperty("--fill-pct", `${prefs.volume}%`);
  }
  const volumeValue = $("#volumeValue");
  if (volumeValue) volumeValue.textContent = `${prefs.volume}%`;
  const startup = $("#startupView");
  if (startup) startup.value = prefs.startupView;
  const lyricsAccent = $("#lyricsAccentToggle");
  if (lyricsAccent) lyricsAccent.checked = prefs.lyricsAccent;
  const speedBtn = $("#playerSpeed");
  if (speedBtn) {
    speedBtn.textContent = formatSpeed(prefs.speed);
    speedBtn.classList.toggle("is-custom", prefs.speed !== 1);
    speedBtn.title = `播放速度 ${formatSpeed(prefs.speed)}，点击切换`;
  }
}

function setPref(name, value) {
  prefs[name] = value;
  savePref(name);
  applyPrefs();
}

/* 睡眠定时：只对本次打开有效，不持久化 */
let sleepTimerId = null;
let sleepTickId = null;
let sleepDeadline = 0;
let sleepAfterTrack = false;

function updateSleepStatus() {
  const status = $("#sleepStatus");
  if (!status) return;
  if (sleepAfterTrack) {
    status.textContent = "已开启：播完当前歌曲后自动停止。选「关」可取消。";
  } else if (sleepDeadline) {
    const remain = Math.max(0, sleepDeadline - Date.now());
    const mins = Math.ceil(remain / 60000);
    status.textContent = `已开启：约 ${mins} 分钟后停止播放。选「关」可取消。`;
  } else {
    status.textContent = "未开启。定时只对本次打开有效，刷新后自动关闭。";
  }
}

function clearSleepTimer() {
  if (sleepTimerId) clearTimeout(sleepTimerId);
  if (sleepTickId) clearInterval(sleepTickId);
  sleepTimerId = null;
  sleepTickId = null;
  sleepDeadline = 0;
  sleepAfterTrack = false;
}

function setSleepTimer(value) {
  clearSleepTimer();
  if (value === "track") {
    sleepAfterTrack = true;
    toast("睡眠定时已开启", "播完当前歌曲后自动停止。", "success");
  } else if (value !== "off") {
    const minutes = Number(value);
    sleepDeadline = Date.now() + minutes * 60000;
    sleepTimerId = setTimeout(() => {
      clearSleepTimer();
      const select = $("#sleepTimer");
      if (select) select.value = "off";
      $("#audio").pause();
      updateSleepStatus();
      toast("睡眠定时已到", "已停止播放，晚安。", "success");
    }, minutes * 60000);
    sleepTickId = setInterval(updateSleepStatus, 30000);
    toast("睡眠定时已开启", `${minutes} 分钟后自动停止播放。`, "success");
  }
  updateSleepStatus();
}

function resetPrefs() {
  if (!window.confirm("恢复默认个性化设置？透明度、主题色、倍速、音量等都会重置，收藏和播放列表不受影响。")) return;
  for (const key of Object.values(PREF_KEYS)) localStorage.removeItem(key);
  Object.assign(prefs, PREF_DEFAULTS);
  clearSleepTimer();
  const sleepSelect = $("#sleepTimer");
  if (sleepSelect) sleepSelect.value = "off";
  updateSleepStatus();
  resetGlassOpacity();
  applyPrefs();
  toast("已恢复默认设置", "个性化选项已重置。", "success");
}

function bindPrefEvents() {
  $$(".seg[data-pref]").forEach((seg) => {
    seg.addEventListener("click", (event) => {
      const button = event.target.closest("button[data-value]");
      if (!button) return;
      const name = seg.dataset.pref;
      setPref(name, name === "speed" ? Number(button.dataset.value) : button.dataset.value);
    });
  });
  $("#themeDots").addEventListener("click", (event) => {
    const dot = event.target.closest("[data-theme]");
    if (dot) setPref("theme", dot.dataset.theme);
  });
  $("#volumeRange").addEventListener("input", (event) => {
    setPref("volume", Number(event.target.value));
  });
  $("#sleepTimer").addEventListener("change", (event) => setSleepTimer(event.target.value));
  $("#startupView").addEventListener("change", (event) => setPref("startupView", event.target.value));
  $("#lyricsAccentToggle").addEventListener("change", (event) => {
    setPref("lyricsAccent", event.target.checked);
  });
  $("#resetPrefsBtn").addEventListener("click", resetPrefs);
  $("#playerSpeed").addEventListener("click", () => {
    const index = SPEED_STEPS.indexOf(prefs.speed);
    setPref("speed", SPEED_STEPS[(index + 1) % SPEED_STEPS.length]);
  });
}

function initPrefs() {
  loadPrefs();
  applyPrefs();
}

async function init() {
  initGlassOpacity();
  initPrefs();
  blankTemplate = $("#blankState").cloneNode(true);
  bindGlobalEvents();
  buildSuggestions();
  initAmbient();
  initPlaceholder();
  await Promise.all([loadSources(), loadSettings(), loadFavoriteUids(), loadPlaylistsMeta()]);
  connectEvents();
  if (localStorage.getItem(PREF_KEYS.startupView)) switchView(prefs.startupView);
  else routeFromHash();
  refreshLibraryStats();
  const initialQuery = new URLSearchParams(location.search).get("q");
  if (initialQuery) {
    $("#searchInput").value = initialQuery;
    runSearch(initialQuery);
  }
}

function bindGlobalEvents() {
  $$("[data-view]").forEach((node) => {
    node.addEventListener("click", (event) => {
      event.preventDefault();
      switchView(node.dataset.view);
    });
  });

  $("#searchForm").addEventListener("submit", (event) => {
    event.preventDefault();
    const keyword = $("#searchInput").value.trim();
    if (!keyword) {
      $("#searchInput").focus();
      return;
    }
    runSearch(keyword);
  });

  $("#suggestions").addEventListener("click", (event) => {
    const button = event.target.closest("[data-q]");
    if (!button) return;
    $("#searchInput").value = button.dataset.q;
    runSearch(button.dataset.q);
  });

  $("#qualitySelect").addEventListener("change", (event) => {
    state.quality = event.target.value;
    localStorage.setItem("musicdock.quality", state.quality);
  });

  $("#sourceFilter").addEventListener("click", (event) => {
    const chip = event.target.closest("[data-source]");
    if (!chip) return;
    toggleSource(chip.dataset.source);
  });

  $("#results").addEventListener("click", (event) => {
    const suggestion = event.target.closest("[data-q]");
    if (suggestion) {
      $("#searchInput").value = suggestion.dataset.q;
      runSearch(suggestion.dataset.q);
      return;
    }
    const action = event.target.closest("[data-act]");
    if (action) {
      const row = action.closest("[data-uid]");
      const track = state.results.get(row?.dataset.uid);
      if (!track) return;
      if (action.dataset.act === "preview") playTrack(track, visibleResults(), "搜索结果");
      if (action.dataset.act === "favorite") toggleFavoriteTrack(track);
      if (action.dataset.act === "playlist") openAddToPlaylistModal([track]);
      if (action.dataset.act === "download") enqueueTracks([track]);
    }
  });

  $("#results").addEventListener("change", (event) => {
    if (event.target.id === "selectAll") {
      const checked = event.target.checked;
      for (const track of visibleResults()) {
        if (checked) state.selected.add(track.uid);
        else state.selected.delete(track.uid);
      }
      renderResults();
      updateSelectionBar();
      return;
    }
    if (event.target.classList.contains("row-check")) {
      const row = event.target.closest("[data-uid]");
      if (!row) return;
      if (event.target.checked) state.selected.add(row.dataset.uid);
      else state.selected.delete(row.dataset.uid);
      row.classList.toggle("is-selected", event.target.checked);
      updateSelectionBar();
    }
  });

  $("#clearSelection").addEventListener("click", () => {
    state.selected.clear();
    renderResults();
    updateSelectionBar();
  });

  $("#playlistSelected").addEventListener("click", () => {
    const tracks = [...state.selected].map((uid) => state.results.get(uid)).filter(Boolean);
    if (!tracks.length) return;
    openAddToPlaylistModal(tracks, () => {
      state.selected.clear();
      renderResults();
      updateSelectionBar();
    });
  });

  $("#downloadSelected").addEventListener("click", () => {
    const tracks = [...state.selected].map((uid) => state.results.get(uid)).filter(Boolean);
    if (!tracks.length) return;
    enqueueTracks(tracks);
    state.selected.clear();
    renderResults();
    updateSelectionBar();
  });

  $("#queueBtn").addEventListener("click", openQueue);
  $("#closeQueue").addEventListener("click", closeQueue);
  $("#overlay").addEventListener("click", () => { closeQueue(); closePlaybackQueue(); });
  $("#queueFolderBtn").addEventListener("click", openMusicFolder);
  $("#folderBtn").addEventListener("click", openMusicFolder);
  $("#libraryFolderBtn").addEventListener("click", openMusicFolder);
  $("#openFolderBtn").addEventListener("click", openMusicFolder);

  $("#libraryFilter").addEventListener("input", (event) => {
    state.libraryFilter = event.target.value.trim();
    renderLibrary();
  });

  $("#favoritesFilter").addEventListener("input", (event) => {
    state.favoritesFilter = event.target.value.trim();
    renderFavorites();
  });
  $("#favoritesList").addEventListener("click", handleFavoritesAction);
  $("#playAllFavoritesBtn").addEventListener("click", () => {
    const items = filteredFavorites();
    if (!items.length) {
      toast("暂无可播放曲目", "先去搜索页或曲库里收藏几首歌吧。", "error");
      return;
    }
    playFromCollection(items, 0, "我的收藏");
  });
  $("#downloadAllFavoritesBtn").addEventListener("click", () => {
    const items = filteredFavorites();
    if (!items.length) {
      toast("没有可下载曲目", "收藏列表为空。", "error");
      return;
    }
    enqueueTracks(items);
  });

  $("#createPlaylistBtn").addEventListener("click", () => openCreatePlaylistModal());
  $("#importToPlaylistBtn").addEventListener("click", openPlaylistModal);
  $("#playlistsSidebar").addEventListener("click", handlePlaylistsSidebarClick);
  $("#playlistDetail").addEventListener("click", handlePlaylistDetailClick);

  $("#settingsForm").addEventListener("submit", saveSettings);
  $("#glassOpacity").addEventListener("input", (event) => {
    applyGlassOpacity(Number(event.target.value));
    localStorage.setItem(GLASS_OPACITY_KEY, String(Number(event.target.value)));
  });
  $("#glassOpacity").addEventListener("dblclick", resetGlassOpacity);
  $("#glassOpacityReset").addEventListener("click", resetGlassOpacity);
  bindPrefEvents();
  $("#libraryList").addEventListener("click", handleLibraryAction);

  $("#playlistBtn").addEventListener("click", openPlaylistModal);
  $("#modalClose").addEventListener("click", closeModal);
  $("#modalLayer").addEventListener("click", (event) => {
    if (event.target.id === "modalLayer") closeModal();
  });

  $("#playerToggle").addEventListener("click", togglePlayback);
  $("#playerPrev").addEventListener("click", () => stepPlayback(-1));
  $("#playerNext").addEventListener("click", () => stepPlayback(1));
  $("#playerFav").addEventListener("click", () => {
    if (state.playing) toggleFavoriteTrack(playingAsTrack());
  });
  $("#playerAddPlaylist").addEventListener("click", () => {
    if (state.playing) openAddToPlaylistModal([playingAsTrack()]);
  });
  $("#playerClose").addEventListener("click", closePlayer);
  $("#playerQueue").addEventListener("click", togglePlaybackQueue);
  $("#playerMode").addEventListener("click", cyclePlayMode);
  $("#playbackModeBtn").addEventListener("click", cyclePlayMode);
  $("#closePlaybackQueue").addEventListener("click", closePlaybackQueue);
  $("#playbackClearBtn").addEventListener("click", clearPlaybackQueue);
  $("#playbackList").addEventListener("click", handlePlaybackListClick);
  syncPlayModeButtons();
  $("#playerLyrics").addEventListener("click", toggleLyrics);
  initLyricsDrag();
  $("#playerSeek").addEventListener("input", (event) => {
    const audio = $("#audio");
    if (Number.isFinite(audio.duration) && audio.duration > 0) {
      audio.currentTime = (Number(event.target.value) / 1000) * audio.duration;
    }
  });

  const audio = $("#audio");
  audio.addEventListener("timeupdate", updatePlayerProgress);
  audio.addEventListener("loadedmetadata", () => {
    audio.playbackRate = prefs.speed;
    audio.preservesPitch = true;
    updatePlayerProgress();
  });
  audio.addEventListener("play", () => {
    $("#playerToggle").replaceChildren(icon("pause"));
    $("#playerToggle").setAttribute("aria-label", "暂停");
    document.body.classList.add("is-playing");
  });
  audio.addEventListener("pause", () => {
    $("#playerToggle").replaceChildren(icon("play"));
    $("#playerToggle").setAttribute("aria-label", "播放");
    document.body.classList.remove("is-playing");
  });
  audio.addEventListener("ended", () => {
    $("#playerToggle").replaceChildren(icon("play"));
    document.body.classList.remove("is-playing");
    if (sleepAfterTrack) {
      clearSleepTimer();
      const select = $("#sleepTimer");
      if (select) select.value = "off";
      updateSleepStatus();
      toast("睡眠定时已到", "当前歌曲播完，已停止播放，晚安。", "success");
      return;
    }
    if (state.playMode === "single" && state.playing) {
      restartCurrentTrack();
    } else if (state.playbackQueue.length > 1 && state.playbackIndex >= 0) {
      stepPlayback(1, { auto: true });
    }
  });
  audio.addEventListener("playing", () => {
    // 成功出声：连续失败清零，这首歌若之前标过无法播放也摘掉标记
    disarmLoadWatchdog();
    state.failedUids.clear();
    if (state.playing && state.unplayableUids.delete(state.playing.uid)) renderPlaybackQueue();
  });
  audio.addEventListener("canplay", noteLoadActivity);
  audio.addEventListener("progress", noteLoadActivity);
  audio.addEventListener("error", () => {
    if (!state.playing) return;
    // 旧资源的 error（切歌后才冒出来）不算当前歌的失败
    if (audio.currentSrc && state.expectedSrc && audio.currentSrc !== state.expectedSrc) return;
    handleUnplayable(state.playbackToken);
  });

  document.addEventListener("keydown", (event) => {
    const tag = document.activeElement?.tagName;
    const typing = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
    if (event.key === "/" && !typing) {
      event.preventDefault();
      switchView("search");
      $("#searchInput").focus();
    }
    if (event.key === "Escape") {
      if (!$("#modalLayer").hidden) closeModal();
      else if ($("#playbackDrawer").classList.contains("is-open")) closePlaybackQueue();
      else if ($("#queueDrawer").classList.contains("is-open")) closeQueue();
      else if (!$("#player").hidden) closePlayer();
    }
    if (event.code === "Space" && !typing && state.playing) {
      event.preventDefault();
      togglePlayback();
    }
  });

  window.addEventListener("hashchange", routeFromHash);
}

function buildSuggestions() {
  const container = $("#suggestions");
  container.replaceChildren();
  for (const keyword of SUGGESTIONS) {
    container.append(el("button", { type: "button", dataset: { q: keyword }, text: keyword }));
  }
}

/* ---------- 数据加载 ---------- */

async function loadSources() {
  try {
    const payload = await api("/api/sources");
    state.sources = payload.sources;
    let saved = null;
    try {
      saved = JSON.parse(localStorage.getItem("musicdock.sources") || "null");
    } catch {
      saved = null;
    }
    const valid = new Set(state.sources.map((source) => source.key));
    const initial = Array.isArray(saved) ? saved.filter((key) => valid.has(key)) : null;
    // 新版本新增的音源（浏览器里从没见过）自动并入默认选择，用户自己关掉的保持关闭
    let known = null;
    try {
      known = JSON.parse(localStorage.getItem("musicdock.sources.known") || "null");
    } catch {
      known = null;
    }
    let merged = initial;
    if (initial && initial.length) {
      const seen = new Set(Array.isArray(known) ? known : initial);
      for (const source of state.sources) {
        if (!seen.has(source.key) && source.default_enabled && !merged.includes(source.key)) {
          merged = [...merged, source.key];
        }
      }
    }
    state.enabled = new Set(
      merged && merged.length ? merged : state.sources.filter((source) => source.default_enabled).map((source) => source.key)
    );
    localStorage.setItem("musicdock.sources.known", JSON.stringify(state.sources.map((source) => source.key)));
    if (merged && merged.length) localStorage.setItem("musicdock.sources", JSON.stringify(merged));
    if (!state.enabled.size) state.enabled.add(state.sources[0].key);
    renderSourceFilter();
    renderSourceBoard();
    renderSourceNotes();
  } catch (error) {
    toast("音源列表加载失败", error.message, "error");
  }
}

async function loadSettings() {
  try {
    const settings = await api("/api/settings");
    state.settings = settings;
    $("#saveDir").value = settings.save_dir;
    $("#concurrency").value = String(settings.concurrency);
    $("#mirrorToggle").checked = settings.mirror_enabled;
    const quality = localStorage.getItem("musicdock.quality");
    state.quality = quality || settings.quality_pref || "lossless";
    $("#qualitySelect").value = state.quality;
    $("#defaultQuality").value = settings.quality_pref || "lossless";
    $("#versionText").textContent = `v${settings.version}`;
  } catch (error) {
    toast("设置加载失败", error.message, "error");
  }
}

async function refreshLibraryStats() {
  try {
    const payload = await api("/api/library?limit=1");
    const stats = payload.stats || { count: 0, size: 0 };
    $("#libraryStats").textContent = stats.count
      ? `${stats.count} 首 · ${fmtBytes(stats.size)}${state.settings ? ` · ${state.settings.save_dir}` : ""}`
      : "还没有下载记录。";
  } catch {
    /* 统计失败不打扰 */
  }
}

/* ---------- 音源状态 ---------- */

function renderSourceFilter() {
  const container = $("#sourceFilter");
  container.replaceChildren();
  for (const source of state.sources) {
    const on = state.enabled.has(source.key);
    const chip = el(
      "button",
      {
        type: "button",
        class: `chip ${on ? "is-on" : "is-off"}`,
        dataset: { source: source.key },
        title: source.note,
        "aria-pressed": on ? "true" : "false",
      },
      el("span", { class: "dot", style: `--c:${safeColor(source.accent)}` }),
      source.short
    );
    container.append(chip);
  }
}

function renderSourceBoard() {
  const board = $("#sourceBoard");
  board.replaceChildren();
  for (const source of state.sources) {
    const status = state.search.status[source.key] || {};
    let uiState = "idle";
    let label = "待命";
    if (!state.enabled.has(source.key)) {
      uiState = "off";
      label = "关闭";
    } else if (state.search.active && !status.done) {
      uiState = status.error ? "error" : "busy";
      label = status.error ? "失败" : "搜索中";
    } else if (status.done) {
      uiState = status.error ? "error" : "ok";
      label = status.error ? "失败" : `${status.count ?? 0} 首`;
    }
    board.append(
      el(
        "li",
        { dataset: { state: uiState }, title: status.error || source.note || "" },
        el("span", { class: "dot" }),
        el("span", { class: "b-name", text: source.name }),
        el("span", { class: "b-state", text: label })
      )
    );
  }
  const enabled = state.sources.filter((source) => state.enabled.has(source.key));
  if (state.search.active) {
    const done = enabled.filter((source) => state.search.status[source.key]?.done).length;
    $("#sourceSummary").textContent = `${done}/${enabled.length} 已返回`;
  } else if (state.search.done) {
    $("#sourceSummary").textContent = `${state.search.total} 首`;
  } else {
    $("#sourceSummary").textContent = `${enabled.length} / ${state.sources.length} 启用`;
  }
}

function renderSourceNotes() {
  const list = $("#sourceNotes");
  list.replaceChildren();
  for (const source of state.sources) {
    list.append(
      el(
        "li",
        {},
        el("span", { class: "dot", style: `--c:${safeColor(source.accent)}` }),
        el("span", { class: "name", text: source.name }),
        el("span", { text: source.note || (source.supports_lossless ? "支持无损" : "公开音源") })
      )
    );
  }
}

function toggleSource(key) {
  if (state.enabled.has(key)) {
    if (state.enabled.size === 1) {
      toast("至少保留一个音源", "全部关掉就搜不了歌了。", "error");
      return;
    }
    state.enabled.delete(key);
  } else {
    state.enabled.add(key);
  }
  localStorage.setItem("musicdock.sources", JSON.stringify([...state.enabled]));
  renderSourceFilter();
  renderSourceBoard();
}

/* ---------- 搜索 ---------- */

function visibleResults() {
  return state.order.map((uid) => state.results.get(uid)).filter(Boolean);
}

function runSearch(keyword) {
  state.searchSource?.close();
  document.body.classList.add("has-search");
  const url = new URL(location.href);
  url.searchParams.set("q", keyword);
  history.replaceState(null, "", url);
  state.search = {
    active: true,
    done: false,
    keyword,
    total: 0,
    expected: state.enabled.size,
    status: {},
  };
  state.results.clear();
  state.order = [];
  state.selected.clear();
  state.animatedRows.clear();
  updateSelectionBar();
  document.body.classList.add("is-searching");
  ambientPulse();
  $("#searchBtn").disabled = true;
  $("#searchBtn").textContent = "搜索中";
  renderSourceBoard();
  renderResults();
  updateSearchMeta();

  const keys = [...state.enabled].join(",");
  const source = new EventSource(
    `/api/search/stream?q=${encodeURIComponent(keyword)}&sources=${encodeURIComponent(keys)}&limit=12`
  );
  state.searchSource = source;
  let received = false;

  source.onmessage = (event) => {
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch {
      return;
    }
    if (payload.type === "start") {
      for (const item of payload.sources) {
        state.search.status[item.key] = { done: false, count: 0, error: null };
      }
      renderSourceBoard();
      return;
    }
    if (payload.type === "result") {
      received = true;
      state.search.status[payload.source] = {
        done: true,
        count: payload.count,
        error: payload.error,
        ms: payload.ms,
      };
      if (payload.tracks?.length) {
        for (const track of payload.tracks) {
          if (!state.results.has(track.uid)) {
            state.results.set(track.uid, track);
            state.order.push(track.uid);
          }
        }
      }
      state.search.total = state.order.length;
      sortResults();
      renderSourceBoard();
      renderResults();
      updateSearchMeta();
      return;
    }
    if (payload.type === "done") {
      finishSearch();
      return;
    }
    if (payload.type === "error") {
      finishSearch(payload.message);
    }
  };

  source.onerror = () => {
    if (!state.search.active) return;
    source.close();
    if (!received) fallbackSearch(keyword);
    else finishSearch("连接中断，已收到部分结果");
  };
}

async function fallbackSearch(keyword) {
  try {
    const keys = [...state.enabled].join(",");
    const payload = await api(
      `/api/search?q=${encodeURIComponent(keyword)}&sources=${encodeURIComponent(keys)}&limit=12`
    );
    for (const [key, result] of Object.entries(payload.results)) {
      state.search.status[key] = { done: true, count: result.count, error: result.error, ms: result.ms };
      for (const track of result.tracks) {
        if (!state.results.has(track.uid)) {
          state.results.set(track.uid, track);
          state.order.push(track.uid);
        }
      }
    }
    state.search.total = state.order.length;
    sortResults();
    finishSearch();
  } catch (error) {
    finishSearch(error.message);
  }
}

function finishSearch(message = "") {
  state.search.active = false;
  state.search.done = true;
  state.searchSource?.close();
  state.searchSource = null;
  document.body.classList.remove("is-searching");
  $("#searchBtn").disabled = false;
  $("#searchBtn").textContent = "搜索";
  renderSourceBoard();
  renderResults();
  updateSearchMeta(message);
  if (!state.order.length) {
    toast("没有找到结果", "换个关键词，或者少开几个音源再试。", "error");
  }
}

function updateSearchMeta(message = "") {
  const meta = $("#searchMeta");
  meta.replaceChildren();
  const enabledCount = state.enabled.size;
  if (state.search.active) {
    meta.append(el("span", { class: "spinner" }));
    const done = Object.values(state.search.status).filter((item) => item.done).length;
    meta.append(
      el("span", { class: "meta-strong", text: `正在搜索「${state.search.keyword}」` }),
      el("span", { text: `已收到 ${state.search.total} 首 · ${done}/${enabledCount} 个音源返回` })
    );
    return;
  }
  if (state.search.done) {
    const failed = Object.entries(state.search.status).filter(([, value]) => value.error);
    meta.append(
      el("span", { class: "meta-strong", text: `「${state.search.keyword}」` }),
      el("span", { text: `${state.search.total} 首` })
    );
    if (failed.length) {
      meta.append(
        el("span", {
          text: `${failed.length} 个音源失败`,
          title: failed.map(([key, value]) => `${sourceMeta(key).name}: ${value.error}`).join("\n"),
        })
      );
    }
    if (message) meta.append(el("span", { text: message }));
  }
}

/* ---------- 结果渲染 ---------- */

function renderResults() {
  const container = $("#results");
  container.replaceChildren();
  container.classList.toggle(
    "is-empty",
    !state.order.length && !state.search.active && !state.search.done
  );

  if (state.search.active && !state.order.length) {
    for (let i = 0; i < 5; i += 1) container.append(skeletonRow(i));
    return;
  }

  if (!state.order.length) {
    if (state.search.done) {
      container.append(emptyResults());
    } else {
      container.append(blankTemplate.cloneNode(true));
    }
    return;
  }

  container.append(resultHead());
  const fragment = document.createDocumentFragment();
  visibleResults().forEach((track, index) => fragment.append(trackRow(track, index)));
  container.append(fragment);
}

function resultHead() {
  const allSelected = visibleResults().every((track) => state.selected.has(track.uid));
  return el(
    "div",
    { class: "result-head" },
    el(
      "label",
      { class: "check" },
      el("input", {
        type: "checkbox",
        id: "selectAll",
        checked: allSelected,
        "aria-label": "全选当前结果",
      })
    ),
    el("span", { text: "歌曲" }),
    el("span", { text: "专辑" }),
    el("span", { text: "时长" }),
    el("span", { text: "音质" }),
    el("span", { text: "音源" }),
    el("span", { text: "操作", style: "text-align:right" })
  );
}

function trackRow(track, index = 0) {
  const meta = sourceMeta(track.source);
  const selected = state.selected.has(track.uid);
  const playing = state.playing?.uid === track.uid;
  const isNew = !state.animatedRows.has(track.uid);
  if (isNew) state.animatedRows.add(track.uid);
  const row = el("div", {
    class: `track-row${selected ? " is-selected" : ""}${playing ? " is-playing" : ""}${isNew ? " row-enter" : ""}`,
    dataset: { uid: track.uid },
    style: `--i:${Math.min(index, 12)}`,
  });

  const favored = state.favoriteUids.has(track.uid);
  row.append(
    el(
      "label",
      { class: "check" },
      el("input", {
        type: "checkbox",
        class: "row-check",
        checked: selected,
        "aria-label": `选择 ${track.title}`,
      })
    ),
    el(
      "div",
      { class: "track-main" },
      coverNode(track, "cover"),
      el(
        "div",
        { class: "track-text" },
        el("span", { class: "t-title", text: track.title, title: track.title }),
        el("span", { class: "t-artist", text: track.artist_text, title: track.artist_text })
      )
    ),
    el("div", { class: "t-album", text: track.album || "—", title: track.album || "" }),
    el("div", { class: "t-duration", text: track.duration ? fmtDuration(track.duration) : "—" }),
    el(
      "div",
      { class: "col-quality" },
      el("span", {
        class: `badge q-${track.max_quality}`,
        text: track.max_quality === "flac" ? "无损" : track.max_quality_label,
      })
    ),
    el(
      "div",
      { class: "col-source" },
      el(
        "span",
        { class: "source-pill" },
        el("span", { class: "dot", style: `--c:${safeColor(meta.accent)}` }),
        meta.short
      )
    ),
    el(
      "div",
      { class: "row-actions" },
      el(
        "button",
        {
          type: "button",
          class: "row-btn",
          dataset: { act: "preview" },
          title: "试听",
          "aria-label": `试听 ${track.title}`,
        },
        icon("play")
      ),
      el(
        "button",
        {
          type: "button",
          class: `row-btn${favored ? " is-fav" : ""}`,
          dataset: { act: "favorite" },
          title: favored ? "取消收藏" : "收藏",
          "aria-label": favored ? `取消收藏 ${track.title}` : `收藏 ${track.title}`,
        },
        icon(favored ? "heart-fill" : "heart")
      ),
      el(
        "button",
        {
          type: "button",
          class: "row-btn",
          dataset: { act: "playlist" },
          title: "加入播放列表",
          "aria-label": `将 ${track.title} 加入播放列表`,
        },
        icon("plus")
      ),
      el(
        "button",
        {
          type: "button",
          class: "row-btn is-accent",
          dataset: { act: "download" },
          title: "下载",
          "aria-label": `下载 ${track.title}`,
        },
        icon("download")
      )
    )
  );
  return row;
}

function skeletonRow(index) {
  return el(
    "div",
    { class: "skeleton-row" },
    el("span"),
    el(
      "div",
      { class: "track-main" },
      el("span", { class: "sk sk-cover" }),
      el("div", { style: "flex:1" }, el("div", { class: "sk sk-title" }), el("div", { class: "sk sk-sub" }))
    ),
    el("span", { class: "sk sk-album" }),
    el("span", { class: "sk sk-duration" }),
    el("span", { class: "sk sk-quality" }),
    el("span", { class: "sk sk-source" }),
    el("span")
  );
}

function emptyResults() {
  return el(
    "div",
    { class: "blank-state" },
    el(
      "div",
      { class: "blank-art", "aria-hidden": "true" },
      ...[28, 54, 42, 72, 46, 62, 34, 58, 40, 68, 44, 60].map((height) =>
        el("span", { style: `--h:${height}%` })
      )
    ),
    el("h2", { text: "没有找到" }),
    el("p", { text: "换个关键词试试，或者打开更多音源。" }),
    el(
      "div",
      { class: "suggestions" },
      ...SUGGESTIONS.slice(0, 3).map((keyword) =>
        el("button", { type: "button", dataset: { q: keyword }, text: keyword })
      )
    )
  );
}

function coverNode(track, className) {
  if (track.cover_url && /^https?:\/\//i.test(track.cover_url)) {
    const image = el("img", {
      class: className,
      src: track.cover_url,
      alt: "",
      loading: "lazy",
      referrerpolicy: "no-referrer",
    });
    image.addEventListener("error", () => {
      image.replaceWith(fallbackCover(className));
    }, { once: true });
    return image;
  }
  return fallbackCover(className);
}

function fallbackCover(className) {
  return el("div", { class: `${className} cover-fallback` }, icon("music"));
}

function updateSelectionBar() {
  const bar = $("#selectionBar");
  const count = state.selected.size;
  bar.hidden = count === 0;
  $("#selectionCount").textContent = String(count);
}

/* ---------- 下载 ---------- */

async function enqueueTracks(tracks) {
  if (!tracks.length) return;
  try {
    const payload = await api("/api/downloads", {
      method: "POST",
      body: JSON.stringify({
        items: tracks.map((track) => serializeTrackPayload(track)),
        quality: state.quality,
      }),
    });
    toast(
      `已加入队列`,
      `${payload.count} 首 · ${state.quality === "lossless" ? "无损优先" : state.quality === "standard" ? "标准音质" : "最高音质"}`,
      "success"
    );
    ambientPulse();
    openQueue();
  } catch (error) {
    toast("加入队列失败", error.message, "error");
  }
}

function connectEvents() {
  const events = new EventSource("/api/events");
  events.onmessage = (event) => {
    let payload;
    try {
      payload = JSON.parse(event.data);
    } catch {
      return;
    }
    if (payload.type === "snapshot") {
      state.queue = payload.data;
      renderQueue();
      return;
    }
    if (payload.type === "job") {
      applyJob(payload.job);
      return;
    }
    if (payload.type === "library") {
      refreshLibraryStats();
      if (state.view === "library") loadLibrary();
      if (state.view === "favorites") loadFavorites();
      if (state.view === "playlists" && state.activePlaylistId) selectPlaylist(state.activePlaylistId);
    }
  };
}

function applyJob(job) {
  const wasDone = state.queue.recent.some((item) => item.id === job.id && item.status === job.status);
  state.queue.active = state.queue.active.filter((item) => item.id !== job.id);
  state.queue.recent = state.queue.recent.filter((item) => item.id !== job.id);
  if (ACTIVE_STATES.has(job.status)) {
    state.queue.active.unshift(job);
  } else {
    state.queue.recent.unshift(job);
    state.queue.recent = state.queue.recent.slice(0, 30);
    if (!wasDone && job.status === "done") {
      toast("下载完成", job.note || `${job.track.title} · ${job.quality_label}`, "success", 5200);
      refreshLibraryStats();
      if (state.view === "library") loadLibrary();
      if (state.view === "favorites") loadFavorites();
      if (state.view === "playlists" && state.activePlaylistId) selectPlaylist(state.activePlaylistId);
    }
    if (!wasDone && job.status === "failed") {
      toast("下载失败", `${job.track.title}：${job.error}`, "error", 6200);
    }
  }
  renderQueue();
}

function renderQueue() {
  const activeContainer = $("#queueActive");
  const recentContainer = $("#queueRecent");
  activeContainer.replaceChildren();
  recentContainer.replaceChildren();
  const activeCount = state.queue.active.length;
  $("#queueCount").hidden = activeCount === 0;
  $("#queueCount").textContent = String(activeCount);
  $("#queueSummary").textContent = activeCount
    ? `${activeCount} 个任务进行中`
    : state.queue.recent.length
      ? "队列空闲"
      : "还没有任务";

  if (!activeCount) {
    activeContainer.append(el("p", { class: "queue-empty", text: "队列空闲。搜索后点下载即可。" }));
  } else {
    for (const job of state.queue.active) activeContainer.append(queueItem(job, true));
  }

  if (!state.queue.recent.length) {
    recentContainer.append(el("p", { class: "queue-empty", text: "还没有完成的任务。" }));
  } else {
    for (const job of state.queue.recent.slice(0, 8)) recentContainer.append(queueItem(job, false));
  }
}

function queueItem(job, active) {
  const percent = Math.max(0, Math.min(100, Number(job.percent) || 0));
  const subtitle = active
    ? job.status === "downloading"
      ? `${fmtBytes(job.bytes_done)} / ${fmtBytes(job.bytes_total)} · ${fmtSpeed(job.speed) || "连接中"}`
      : job.status_text
    : job.status === "done"
      ? `${job.quality_label || ""} · ${fmtBytes(job.bytes_done)}`
      : job.error || job.status_text;

  const item = el(
    "div",
    { class: "queue-item" },
    coverNode(job.track, "cover"),
    el(
      "div",
      { style: "min-width:0" },
      el("div", { class: "q-title", text: job.track.title, title: job.track.title }),
      el("div", { class: "q-sub", text: `${job.track.artist_text} · ${subtitle}` }),
      active
        ? el(
            "div",
            {},
            el("div", { class: "q-progress" }, el("span", { style: `width:${percent}%` })),
            el(
              "div",
              { class: "q-meta" },
              el("span", { text: job.status === "downloading" ? `${percent.toFixed(1)}%` : job.status_text }),
              el("span", { text: job.note || job.quality_label || "" })
            )
          )
        : null
    ),
    active
      ? el(
          "button",
          {
            type: "button",
            class: "icon-btn q-cancel",
            title: "取消",
            "aria-label": "取消下载",
            onclick: () => cancelJob(job.id),
          },
          icon("close")
        )
      : el("span", { title: job.path || "", style: "align-self:center;color:var(--faint);font-size:10px;text-align:right" }, job.status === "done" ? "完成" : "失败")
  );
  return item;
}

async function cancelJob(jobId) {
  try {
    await api(`/api/downloads/${jobId}`, { method: "DELETE" });
  } catch (error) {
    toast("取消失败", error.message, "error");
  }
}

function openQueue() {
  $("#queueDrawer").classList.add("is-open");
  $("#queueDrawer").setAttribute("aria-hidden", "false");
  $("#overlay").hidden = false;
  document.body.classList.add("drawer-open");
  renderQueue();
}

function closeQueue() {
  $("#queueDrawer").classList.remove("is-open");
  $("#queueDrawer").setAttribute("aria-hidden", "true");
  $("#overlay").hidden = true;
  document.body.classList.remove("drawer-open");
}

async function openMusicFolder() {
  try {
    await api("/api/open-folder", { method: "POST", body: "{}" });
  } catch (error) {
    toast("无法打开目录", error.message, "error");
  }
}

/* ---------- 曲库 ---------- */

async function loadLibrary() {
  const container = $("#libraryList");
  if (!state.library.length) {
    container.replaceChildren(
      ...Array.from({ length: 4 }, () => skeletonRow(0))
    );
  }
  try {
    const payload = await api("/api/library?limit=500");
    state.library = payload.items;
    const stats = payload.stats || { count: 0, size: 0 };
    $("#libraryStats").textContent = stats.count
      ? `${stats.count} 首 · ${fmtBytes(stats.size)}${state.settings ? ` · ${state.settings.save_dir}` : ""}`
      : "还没有下载记录。";
    renderLibrary();
  } catch (error) {
    container.replaceChildren(el("p", { class: "queue-empty", text: `曲库加载失败：${error.message}` }));
  }
}

function renderLibrary() {
  const container = $("#libraryList");
  container.replaceChildren();
  const keyword = state.libraryFilter.toLowerCase();
  const items = state.library.filter((item) => {
    if (!keyword) return true;
    return `${item.title} ${item.artist_text} ${item.album || ""}`.toLowerCase().includes(keyword);
  });

  if (!items.length) {
    container.append(
      el(
        "div",
        { class: "library-empty" },
        el("h2", { text: state.library.length ? "没有匹配的曲目" : "曲库还是空的" }),
        el("p", {
          text: state.library.length ? "换个筛选词试试。" : "去搜索页找一首歌，下载后会出现在这里。",
        }),
        state.library.length
          ? null
          : el(
              "button",
              { class: "btn btn-primary", type: "button", onclick: () => switchView("search") },
              "去搜索"
            )
      )
    );
    return;
  }

  container.append(
    el(
      "div",
      { class: "lib-head" },
      el("span", { text: "歌曲" }),
      el("span", { text: "音质" }),
      el("span", { text: "音源" }),
      el("span", { text: "大小" }),
      el("span", { text: "下载时间" }),
      el("span", { text: "操作", style: "text-align:right" })
    )
  );

  for (const item of items) {
    const meta = sourceMeta(item.source);
    const favored = state.favoriteUids.has(item.uid);
    const row = el("div", { class: "lib-row", dataset: { id: String(item.id) } });
    row.append(
      el(
        "div",
        { class: "track-main" },
        coverNode({ cover_url: item.cover_url }, "cover"),
        el(
          "div",
          { class: "track-text" },
          el("span", { class: "t-title", text: item.title, title: item.title }),
          el(
            "span",
            { class: "t-artist" },
            item.artist_text,
            item.exists === false ? el("span", { class: "lib-missing", text: " · 文件已丢失" }) : null
          )
        )
      ),
      el(
        "div",
        {},
        el("span", {
          class: `badge q-${item.quality || "unknown"}`,
          text: item.quality === "flac" ? "无损" : item.quality === "320k" ? "320K" : item.quality === "128k" ? "128K" : "未知",
        })
      ),
      el(
        "div",
        { class: "lib-source" },
        el(
          "span",
          { class: "source-pill" },
          el("span", { class: "dot", style: `--c:${safeColor(meta.accent)}` }),
          meta.short
        )
      ),
      el("div", { class: "lib-size", text: fmtBytes(item.size) }),
      el("div", { class: "lib-date", text: (item.created_at || "").replace("T", " ").slice(0, 16) }),
      el(
        "div",
        { class: "row-actions" },
        el(
          "button",
          { type: "button", class: "row-btn", dataset: { lib: "play", id: String(item.id) }, title: "播放", "aria-label": "播放" },
          icon("play")
        ),
        el(
          "button",
          {
            type: "button",
            class: `row-btn${favored ? " is-fav" : ""}`,
            dataset: { lib: "fav", id: String(item.id) },
            title: favored ? "取消收藏" : "收藏",
            "aria-label": favored ? "取消收藏" : "收藏",
          },
          icon(favored ? "heart-fill" : "heart")
        ),
        el(
          "button",
          { type: "button", class: "row-btn", dataset: { lib: "playlist", id: String(item.id) }, title: "加入播放列表", "aria-label": "加入播放列表" },
          icon("plus")
        ),
        el(
          "button",
          { type: "button", class: "row-btn", dataset: { lib: "cover", id: String(item.id) }, title: "下载专辑封面", "aria-label": "下载专辑封面" },
          icon("download")
        ),
        el(
          "button",
          { type: "button", class: "row-btn", dataset: { lib: "reveal", id: String(item.id) }, title: "在文件夹中显示", "aria-label": "在文件夹中显示" },
          icon("folder")
        ),
        el(
          "button",
          { type: "button", class: "row-btn", dataset: { lib: "delete", id: String(item.id) }, title: "删除", "aria-label": "删除" },
          icon("trash")
        )
      )
    );
    container.append(row);
  }
}

function coverFilename(header, fallback) {
  if (!header) return fallback;
  const utf8 = header.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8) {
    try {
      return decodeURIComponent(utf8[1]);
    } catch {
      return fallback;
    }
  }
  const plain = header.match(/filename="?([^";]+)"?/i);
  return plain ? plain[1] : fallback;
}

async function handleLibraryAction(event) {
  const button = event.target.closest("[data-lib]");
  if (!button) return;
  const id = Number(button.dataset.id);
  const item = state.library.find((entry) => entry.id === id);
  if (!item) return;
  if (button.dataset.lib === "play") {
    const keyword = state.libraryFilter.toLowerCase();
    const visible = state.library.filter((entry) => {
      if (!keyword) return true;
      return `${entry.title} ${entry.artist_text} ${entry.album || ""}`.toLowerCase().includes(keyword);
    });
    const idx = visible.findIndex((entry) => entry.id === item.id);
    if (idx >= 0) {
      playFromCollection(
        visible.map((entry) => libraryItemToTrack(entry)),
        idx,
        "曲库"
      );
    } else {
      playFromCollection([libraryItemToTrack(item)], 0, "曲库");
    }
    return;
  }
  if (button.dataset.lib === "fav") {
    toggleFavoriteTrack(libraryItemToTrack(item));
    return;
  }
  if (button.dataset.lib === "playlist") {
    openAddToPlaylistModal([libraryItemToTrack(item)]);
    return;
  }
  if (button.dataset.lib === "cover") {
    try {
      const response = await fetch(`/api/library/${id}/cover`);
      if (!response.ok) {
        let detail = "这首没有可用封面";
        try {
          detail = (await response.json()).detail || detail;
        } catch {}
        throw new Error(detail);
      }
      const blob = await response.blob();
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = coverFilename(
        response.headers.get("Content-Disposition"),
        `${item.artist_text} - ${item.title}.jpg`
      );
      document.body.append(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(objectUrl);
      toast("封面已保存", item.title, "success");
    } catch (error) {
      toast("没有取到封面", error.message, "error");
    }
    return;
  }
  if (button.dataset.lib === "reveal") {
    try {
      await api(`/api/library/${id}/reveal`, { method: "POST", body: "{}" });
    } catch (error) {
      toast("无法定位文件", error.message, "error");
    }
    return;
  }
  if (button.dataset.lib === "delete") {
    const ok = await confirmDialog(
      "删除这首？",
      `会同时删除本地文件「${item.title}」。这个操作不能撤销。`
    );
    if (!ok) return;
    try {
      await api(`/api/library/${id}?delete_file=true`, { method: "DELETE" });
      state.library = state.library.filter((entry) => entry.id !== id);
      renderLibrary();
      refreshLibraryStats();
      toast("已删除", item.title, "success");
    } catch (error) {
      toast("删除失败", error.message, "error");
    }
  }
}

/* ---------- 歌词（顶部单行，可拖动） ---------- */

const LRC_TIME = /\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/g;
const LYRICS_POS_KEY = "musicdock.lyrics.pos";

function parseLrc(text) {
  const lines = [];
  for (const raw of String(text || "").split(/\r?\n/)) {
    const stamps = [...raw.matchAll(LRC_TIME)];
    const content = raw.replace(/\[[^\]]*\]/g, "").trim();
    if (!stamps.length || !content) continue;
    for (const match of stamps) {
      const fraction = match[3] ? Number(`0.${match[3].padEnd(3, "0")}`) : 0;
      lines.push({
        time: Number(match[1]) * 60 + Number(match[2]) + fraction,
        text: content,
      });
    }
  }
  return lines.sort((a, b) => a.time - b.time);
}

function setLyricText(text) {
  $("#lyricsText").textContent = text;
}

function resetLyrics() {
  state.lyrics.lines = [];
  state.lyrics.active = -1;
  state.lyrics.token += 1;
  if (!$("#lyricsFloat").hidden) setLyricText("正在加载歌词…");
}

async function loadLyrics() {
  const playing = state.playing;
  if (!playing) return;
  const token = ++state.lyrics.token;
  state.lyrics.lines = [];
  state.lyrics.active = -1;
  if (!$("#lyricsFloat").hidden) setLyricText("正在加载歌词…");
  const url =
    playing.kind === "library"
      ? `/api/library/${playing.id}/lyrics`
      : `/api/lyrics/${encodeURIComponent(playing.uid)}`;
  try {
    const payload = await api(url);
    if (token !== state.lyrics.token) return;
    const lines = parseLrc(payload?.lrc);
    state.lyrics.lines = lines;
    if (!lines.length) {
      setLyricText("这首暂时没有歌词");
      return;
    }
    syncLyrics($("#audio").currentTime || 0, true);
  } catch {
    if (token !== state.lyrics.token) return;
    setLyricText("歌词加载失败");
  }
}

function syncLyrics(current = 0, force = false) {
  const lines = state.lyrics.lines;
  if (!lines.length) return;
  let index = -1;
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].time <= current + 0.12) index = i;
    else break;
  }
  if (index === state.lyrics.active && !force) return;
  state.lyrics.active = index;
  if (index >= 0) setLyricText(lines[index].text);
}

function toggleLyrics() {
  const node = $("#lyricsFloat");
  const open = node.hidden;
  node.hidden = !open;
  $("#playerLyrics").classList.toggle("is-on", open);
  if (!open) return;
  if (!state.lyrics.lines.length) loadLyrics();
  else syncLyrics($("#audio").currentTime || 0, true);
}

function clampLyricsPosition() {
  const node = $("#lyricsFloat");
  if (node.hidden || !node.style.left) return;
  const left = Math.min(
    Math.max(0, parseFloat(node.style.left) || 0),
    Math.max(0, window.innerWidth - node.offsetWidth)
  );
  const top = Math.min(
    Math.max(0, parseFloat(node.style.top) || 0),
    Math.max(0, window.innerHeight - node.offsetHeight)
  );
  node.style.left = `${left}px`;
  node.style.top = `${top}px`;
}

function initLyricsDrag() {
  const node = $("#lyricsFloat");
  try {
    const saved = JSON.parse(localStorage.getItem(LYRICS_POS_KEY) || "null");
    if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) {
      node.style.transform = "none";
      node.style.left = `${saved.left}px`;
      node.style.top = `${saved.top}px`;
      clampLyricsPosition();
    }
  } catch {
    /* 位置记录坏了就用默认的顶部居中 */
  }

  let dragging = false;
  let startX = 0;
  let startY = 0;
  let originLeft = 0;
  let originTop = 0;

  node.addEventListener("pointerdown", (event) => {
    if (event.button !== undefined && event.button !== 0) return;
    const rect = node.getBoundingClientRect();
    dragging = true;
    node.classList.add("is-dragging");
    node.style.transform = "none";
    node.style.left = `${rect.left}px`;
    node.style.top = `${rect.top}px`;
    originLeft = rect.left;
    originTop = rect.top;
    startX = event.clientX;
    startY = event.clientY;
    try {
      node.setPointerCapture(event.pointerId);
    } catch {
      /* 某些浏览器拿不到指针捕获，不影响拖动 */
    }
    event.preventDefault();
  });

  node.addEventListener("pointermove", (event) => {
    if (!dragging) return;
    const left = Math.min(
      Math.max(0, originLeft + event.clientX - startX),
      Math.max(0, window.innerWidth - node.offsetWidth)
    );
    const top = Math.min(
      Math.max(0, originTop + event.clientY - startY),
      Math.max(0, window.innerHeight - node.offsetHeight)
    );
    node.style.left = `${left}px`;
    node.style.top = `${top}px`;
  });

  const finish = (event) => {
    if (!dragging) return;
    dragging = false;
    node.classList.remove("is-dragging");
    try {
      node.releasePointerCapture(event.pointerId);
    } catch {
      /* 指针已经释放 */
    }
    localStorage.setItem(
      LYRICS_POS_KEY,
      JSON.stringify({
        left: Math.round(parseFloat(node.style.left) || 0),
        top: Math.round(parseFloat(node.style.top) || 0),
      })
    );
  };
  node.addEventListener("pointerup", finish);
  node.addEventListener("pointercancel", finish);
  window.addEventListener("resize", clampLyricsPosition);
}

/* ---------- 播放器 ---------- */

async function playTrack(track, queueTracks = null, source = "") {
  if (queueTracks?.length) {
    state.playbackQueue = queueTracks.slice();
    state.playbackIndex = state.playbackQueue.findIndex((item) => item.uid === track.uid);
    state.playbackSource = source;
    state.unplayableUids.clear();
    state.failedUids.clear();
  }
  if (state.playing?.uid === track.uid && !queueTracks) {
    togglePlayback();
    return;
  }
  const audio = $("#audio");
  state.playing = { ...track, kind: "preview" };
  ambientPulse();
  resetLyrics();
  if (!$("#lyricsFloat").hidden) loadLyrics();
  if (track.cover_url && /^https?:\/\//i.test(track.cover_url)) {
    $("#playerCover").src = track.cover_url;
    $("#playerCover").hidden = false;
  } else {
    $("#playerCover").removeAttribute("src");
    $("#playerCover").hidden = true;
  }
  $("#playerTitle").textContent = track.title;
  $("#playerArtist").textContent = track.artist_text;
  $("#playerBadge").textContent = track.library_id ? "本地" : "试听";
  $("#player").hidden = false;
  document.body.classList.add("player-open");
  const token = ++state.playbackToken;
  audio.src = track.library_id
    ? `/api/library/${track.library_id}/stream`
    : `/api/preview/${encodeURIComponent(track.uid)}`;
  state.expectedSrc = audio.src;
  armLoadWatchdog(token);
  try {
    await audio.play();
  } catch (error) {
    handlePlayRejection(token, error);
  }
  renderResults();
  refreshPlayingHighlights();
  syncPlayerFavButton();
  renderPlaybackQueue();
}

function playLibraryItem(item) {
  const audio = $("#audio");
  state.playing = { ...item, uid: `library:${item.id}`, kind: "library" };
  ambientPulse();
  resetLyrics();
  if (!$("#lyricsFloat").hidden) loadLyrics();
  if (item.cover_url && /^https?:\/\//i.test(item.cover_url)) {
    $("#playerCover").src = item.cover_url;
    $("#playerCover").hidden = false;
  } else {
    $("#playerCover").removeAttribute("src");
    $("#playerCover").hidden = true;
  }
  $("#playerTitle").textContent = item.title;
  $("#playerArtist").textContent = item.artist_text;
  $("#playerBadge").textContent = item.quality === "flac" ? "本地无损" : "本地";
  $("#player").hidden = false;
  document.body.classList.add("player-open");
  const token = ++state.playbackToken;
  audio.src = `/api/library/${item.id}/stream`;
  state.expectedSrc = audio.src;
  armLoadWatchdog(token);
  audio.play().catch((error) => handlePlayRejection(token, error));
  syncPlayerFavButton();
}

function togglePlayback() {
  const audio = $("#audio");
  if (audio.paused) {
    const token = state.playbackToken;
    audio.play().catch((error) => handlePlayRejection(token, error));
  } else {
    audio.pause();
  }
}

function updatePlayerProgress() {
  const audio = $("#audio");
  const current = Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
  const duration = Number.isFinite(audio.duration) ? audio.duration : 0;
  $("#playerNow").textContent = fmtDuration(current);
  $("#playerTotal").textContent = duration ? fmtDuration(duration) : "--:--";
  if (duration > 0) $("#playerSeek").value = String(Math.round((current / duration) * 1000));
  syncLyrics(current);
}

function closePlayer() {
  const audio = $("#audio");
  state.playbackToken += 1;
  state.expectedSrc = "";
  disarmLoadWatchdog();
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  state.playing = null;
  $("#player").hidden = true;
  $("#lyricsFloat").hidden = true;
  $("#playerLyrics").classList.remove("is-on");
  resetLyrics();
  document.body.classList.remove("player-open", "is-playing");
  renderResults();
}

/* ---------- 设置 ---------- */

async function saveSettings(event) {
  event.preventDefault();
  try {
    const payload = await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        save_dir: $("#saveDir").value.trim(),
        concurrency: Number($("#concurrency").value),
        mirror_enabled: $("#mirrorToggle").checked,
        quality_pref: $("#defaultQuality").value,
      }),
    });
    state.settings = { ...(state.settings || {}), ...payload };
    $("#qualitySelect").value = $("#defaultQuality").value;
    state.quality = $("#defaultQuality").value;
    localStorage.setItem("musicdock.quality", state.quality);
    toast("设置已保存", payload.restart_required ? "并发数会在重启服务后生效。" : "已立即生效。", "success");
    refreshLibraryStats();
  } catch (error) {
    toast("保存失败", error.message, "error");
  }
}

/* ---------- 我的收藏 & 播放列表 ---------- */

function serializeTrackPayload(track) {
  return {
    uid: track.uid,
    source: track.source,
    source_id: track.source_id,
    title: track.title,
    artists: track.artists || [],
    album: track.album || "",
    duration: track.duration || 0,
    cover_url: track.cover_url || "",
    qualities: track.qualities || [],
  };
}

function libraryItemToTrack(item) {
  return {
    uid: item.uid,
    source: item.source,
    source_id: item.source_id,
    title: item.title,
    artists: item.artists || [],
    artist_text: item.artist_text,
    album: item.album || "",
    duration: item.duration || 0,
    cover_url: item.cover_url || "",
    qualities: item.quality ? [item.quality] : [],
    max_quality: item.quality || "unknown",
    library_id: item.id,
  };
}

function playingAsTrack() {
  const current = state.playing;
  if (!current) return null;
  if (current.kind === "library" && current.source && current.source_id) {
    return libraryItemToTrack(current);
  }
  return current;
}

function syncPlayerFavButton() {
  const button = $("#playerFav");
  if (!button) return;
  const track = playingAsTrack();
  const favored = Boolean(track && state.favoriteUids.has(track.uid));
  button.classList.toggle("is-fav", favored);
  button.replaceChildren(icon(favored ? "heart-fill" : "heart"));
  button.title = favored ? "取消收藏" : "收藏";
}

async function loadFavoriteUids() {
  try {
    const payload = await api("/api/favorites?limit=1");
    state.favoriteUids = new Set(payload.uids || []);
  } catch {
    state.favoriteUids = new Set();
  }
  syncPlayerFavButton();
}

async function loadFavorites() {
  const container = $("#favoritesList");
  try {
    const payload = await api("/api/favorites");
    state.favorites = payload.items || [];
    state.favoriteUids = new Set(payload.uids || state.favorites.map((item) => item.uid));
  } catch (error) {
    container.replaceChildren(el("p", { class: "queue-empty", text: `收藏加载失败：${error.message}` }));
    return;
  }
  renderFavorites();
  syncPlayerFavButton();
}

function filteredFavorites() {
  const keyword = state.favoritesFilter.toLowerCase();
  if (!keyword) return state.favorites;
  return state.favorites.filter((item) =>
    `${item.title} ${item.artist_text} ${item.album || ""}`.toLowerCase().includes(keyword)
  );
}

function savedTrackRow(item, { index = 0, actionAttr = "fav", showPosition = false, removable = false } = {}) {
  const meta = sourceMeta(item.source);
  const favored = state.favoriteUids.has(item.uid);
  const playing = playingAsTrack()?.uid === item.uid;
  const row = el("div", {
    class: `fav-row${playing ? " is-playing" : ""}`,
    dataset: { uid: item.uid },
  });
  row.append(
    el(
      "div",
      { class: "track-main" },
      coverNode(item, "cover"),
      el(
        "div",
        { class: "track-text" },
        el(
          "span",
          { class: "t-title", title: item.title },
          showPosition ? `${index + 1}. ${item.title}` : item.title,
          item.library_id ? el("span", { class: "local-tag", text: "本地" }) : null
        ),
        el("span", { class: "t-artist", text: item.artist_text, title: item.artist_text })
      )
    ),
    el("div", { class: "t-album", text: item.album || "—", title: item.album || "" }),
    el("div", { class: "t-duration", text: item.duration ? fmtDuration(item.duration) : "—" }),
    el(
      "div",
      { class: "col-quality" },
      el("span", {
        class: `badge q-${item.max_quality || "unknown"}`,
        text: item.max_quality === "flac" ? "无损" : item.max_quality_label || "未知",
      })
    ),
    el(
      "div",
      { class: "col-source" },
      el(
        "span",
        { class: "source-pill" },
        el("span", { class: "dot", style: `--c:${safeColor(meta.accent)}` }),
        meta.short
      )
    ),
    el("div", { class: "lib-date", text: (item.created_at || "").replace("T", " ").slice(0, 10) }),
    el(
      "div",
      { class: "row-actions" },
      el(
        "button",
        { type: "button", class: "row-btn", dataset: { [actionAttr]: "play" }, title: "播放", "aria-label": `播放 ${item.title}` },
        icon("play")
      ),
      el(
        "button",
        {
          type: "button",
          class: `row-btn${favored ? " is-fav" : ""}`,
          dataset: { [actionAttr]: "favorite" },
          title: favored ? "取消收藏" : "收藏",
          "aria-label": favored ? `取消收藏 ${item.title}` : `收藏 ${item.title}`,
        },
        icon(favored ? "heart-fill" : "heart")
      ),
      el(
        "button",
        { type: "button", class: "row-btn", dataset: { [actionAttr]: "playlist" }, title: "加入播放列表", "aria-label": `将 ${item.title} 加入播放列表` },
        icon("plus")
      ),
      removable
        ? el(
            "button",
            { type: "button", class: "row-btn", dataset: { [actionAttr]: "remove" }, title: "从播放列表移除", "aria-label": `从播放列表移除 ${item.title}` },
            icon("trash")
          )
        : el(
            "button",
            { type: "button", class: "row-btn is-accent", dataset: { [actionAttr]: "download" }, title: "下载", "aria-label": `下载 ${item.title}` },
            icon("download")
          )
    )
  );
  return row;
}

function savedTrackHead() {
  return el(
    "div",
    { class: "fav-head" },
    el("span", { text: "曲目" }),
    el("span", { text: "专辑" }),
    el("span", { text: "时长" }),
    el("span", { text: "音质" }),
    el("span", { text: "音源" }),
    el("span", { text: "添加于" }),
    el("span", { text: "操作", style: "text-align:right" })
  );
}

function renderFavorites() {
  const container = $("#favoritesList");
  const items = filteredFavorites();
  $("#favoritesStats").textContent = state.favorites.length
    ? `共 ${state.favorites.length} 首收藏${state.favoritesFilter ? `，筛选出 ${items.length} 首` : ""}。点「播放全部」按列表顺序播放。`
    : "还没有收藏的歌曲。";
  container.replaceChildren();
  if (!items.length) {
    container.append(
      el(
        "div",
        { class: "library-empty" },
        el("h2", { text: state.favorites.length ? "没有匹配的收藏" : "还没有收藏" }),
        el("p", {
          text: state.favorites.length
            ? "换个关键词试试。"
            : "在搜索结果、曲库或播放器里点爱心，就能把喜欢的歌收进来。",
        })
      )
    );
    return;
  }
  container.append(savedTrackHead());
  items.forEach((item, index) => container.append(savedTrackRow(item, { index, actionAttr: "fav" })));
}

function handleFavoritesAction(event) {
  const button = event.target.closest("[data-fav]");
  if (!button) return;
  const uid = button.closest("[data-uid]")?.dataset.uid;
  const items = filteredFavorites();
  const index = items.findIndex((item) => item.uid === uid);
  if (index < 0) return;
  const item = items[index];
  if (button.dataset.fav === "play") playFromCollection(items, index, "我的收藏");
  else if (button.dataset.fav === "favorite") toggleFavoriteTrack(item);
  else if (button.dataset.fav === "playlist") openAddToPlaylistModal([item]);
  else if (button.dataset.fav === "download") enqueueTracks([item]);
}

async function toggleFavoriteTrack(track) {
  if (!track?.uid) return;
  const favored = state.favoriteUids.has(track.uid);
  try {
    if (favored) {
      await api(`/api/favorites/${encodeURIComponent(track.uid)}`, { method: "DELETE" });
      state.favoriteUids.delete(track.uid);
      state.favorites = state.favorites.filter((item) => item.uid !== track.uid);
      toast("已取消收藏", track.title, "success");
    } else {
      const payload = await api("/api/favorites", {
        method: "POST",
        body: JSON.stringify({ uid: track.uid, track: serializeTrackPayload(track) }),
      });
      state.favoriteUids.add(track.uid);
      if (payload.favorite && !state.favorites.some((item) => item.uid === track.uid)) {
        state.favorites.unshift(payload.favorite);
      }
      toast("已收藏", track.title, "success");
    }
  } catch (error) {
    toast(favored ? "取消收藏失败" : "收藏失败", error.message, "error");
    return;
  }
  renderResults();
  if (state.view === "favorites") renderFavorites();
  if (state.view === "library") renderLibrary();
  if (state.view === "playlists" && state.activePlaylist) renderPlaylistDetail();
  syncPlayerFavButton();
  renderPlaybackQueue();
}

/* ---------- 播放列表（本地歌单） ---------- */

async function loadPlaylistsMeta() {
  try {
    const payload = await api("/api/playlists");
    state.playlists = payload.playlists || [];
  } catch {
    state.playlists = [];
  }
  renderPlaylistsSidebar();
}

function renderPlaylistsSidebar() {
  const sidebar = $("#playlistsSidebar");
  if (!sidebar) return;
  $("#playlistsStats").textContent = state.playlists.length
    ? `共 ${state.playlists.length} 个播放列表。点开任意一个，按顺序播放。`
    : "创建本地歌单，跨音源自由编排。";
  sidebar.replaceChildren();
  if (!state.playlists.length) {
    sidebar.append(el("p", { class: "pl-sidebar-empty", text: "还没有播放列表，点右上角新建一个。" }));
    return;
  }
  for (const playlist of state.playlists) {
    sidebar.append(
      el(
        "button",
        {
          type: "button",
          class: `pl-card${playlist.id === state.activePlaylistId ? " is-active" : ""}`,
          dataset: { playlistId: String(playlist.id) },
        },
        coverNode(playlist, "cover"),
        el(
          "span",
          {},
          el("span", { class: "pl-card-title", text: playlist.name, title: playlist.name }),
          el("span", {
            class: "pl-card-meta",
            text: `${playlist.track_count} 首${playlist.total_duration ? ` · ${fmtDuration(playlist.total_duration)}` : ""}`,
          })
        )
      )
    );
  }
}

async function selectPlaylist(playlistId) {
  state.activePlaylistId = playlistId;
  renderPlaylistsSidebar();
  try {
    const payload = await api(`/api/playlists/${playlistId}`);
    state.activePlaylist = payload.playlist;
  } catch (error) {
    state.activePlaylist = null;
    $("#playlistDetail").replaceChildren(
      el("p", { class: "pl-sidebar-empty", text: `加载失败：${error.message}` })
    );
    return;
  }
  renderPlaylistDetail();
}

function renderPlaylistDetail() {
  const container = $("#playlistDetail");
  const playlist = state.activePlaylist;
  container.replaceChildren();
  if (!playlist) {
    container.append(el("p", { class: "pl-sidebar-empty", text: "从左侧选择一个播放列表，或新建一个。" }));
    return;
  }
  const tracks = playlist.tracks || [];
  container.append(
    el(
      "div",
      { class: "pl-hero" },
      coverNode(playlist, "pl-hero-cover"),
      el(
        "div",
        { class: "pl-hero-info" },
        el("h2", { text: playlist.name }),
        playlist.description ? el("p", { class: "pl-hero-desc", text: playlist.description }) : null,
        el("p", {
          class: "pl-hero-meta",
          text: `${tracks.length} 首${playlist.total_duration ? ` · 总时长 ${fmtDuration(playlist.total_duration)}` : ""}`,
        })
      ),
      el(
        "div",
        { class: "pl-hero-actions" },
        el(
          "button",
          { type: "button", class: "btn btn-primary", dataset: { pl: "play-all" } },
          icon("play"),
          "顺序播放"
        ),
        el(
          "button",
          { type: "button", class: "btn btn-ghost", dataset: { pl: "download-all" } },
          icon("download"),
          "全部下载"
        ),
        el(
          "button",
          { type: "button", class: "btn btn-ghost", dataset: { pl: "rename" } },
          icon("edit"),
          "重命名"
        ),
        el(
          "button",
          { type: "button", class: "btn btn-ghost", dataset: { pl: "delete" } },
          icon("trash"),
          "删除"
        )
      )
    )
  );
  if (!tracks.length) {
    container.append(
      el("p", { class: "pl-sidebar-empty", text: "这个播放列表还是空的。在搜索结果、收藏或曲库里点「+」把歌加进来。" })
    );
    return;
  }
  container.append(savedTrackHead());
  tracks.forEach((item, index) =>
    container.append(savedTrackRow(item, { index, actionAttr: "pl-track", showPosition: true, removable: true }))
  );
}

function handlePlaylistsSidebarClick(event) {
  const card = event.target.closest("[data-playlist-id]");
  if (!card) return;
  selectPlaylist(Number(card.dataset.playlistId));
}

async function handlePlaylistDetailClick(event) {
  const playlist = state.activePlaylist;
  if (!playlist) return;
  const tracks = playlist.tracks || [];
  const trackButton = event.target.closest("[data-pl-track]");
  if (trackButton) {
    const uid = trackButton.closest("[data-uid]")?.dataset.uid;
    const index = tracks.findIndex((item) => item.uid === uid);
    if (index < 0) return;
    const item = tracks[index];
    if (trackButton.dataset.plTrack === "play") playFromCollection(tracks, index, `播放列表 · ${playlist.name}`);
    else if (trackButton.dataset.plTrack === "favorite") toggleFavoriteTrack(item);
    else if (trackButton.dataset.plTrack === "playlist") openAddToPlaylistModal([item]);
    else if (trackButton.dataset.plTrack === "remove") {
      try {
        await api(`/api/playlists/${playlist.id}/tracks/${encodeURIComponent(uid)}`, { method: "DELETE" });
        toast("已移除", item.title, "success");
        await loadPlaylistsMeta();
        await selectPlaylist(playlist.id);
      } catch (error) {
        toast("移除失败", error.message, "error");
      }
    }
    return;
  }
  const button = event.target.closest("[data-pl]");
  if (!button) return;
  if (button.dataset.pl === "play-all") {
    if (!tracks.length) {
      toast("播放列表是空的", "先加几首歌进来吧。", "error");
      return;
    }
    playFromCollection(tracks, 0, `播放列表 · ${playlist.name}`);
  } else if (button.dataset.pl === "download-all") {
    if (!tracks.length) {
      toast("没有可下载曲目", "播放列表为空。", "error");
      return;
    }
    enqueueTracks(tracks);
  } else if (button.dataset.pl === "rename") {
    openCreatePlaylistModal({ playlist });
  } else if (button.dataset.pl === "delete") {
    const ok = await confirmDialog("删除这个播放列表？", `「${playlist.name}」会被删除，里面的歌曲文件不受影响。`);
    if (!ok) return;
    try {
      await api(`/api/playlists/${playlist.id}`, { method: "DELETE" });
      state.activePlaylist = null;
      state.activePlaylistId = null;
      toast("已删除播放列表", playlist.name, "success");
      await loadPlaylistsMeta();
      renderPlaylistDetail();
    } catch (error) {
      toast("删除失败", error.message, "error");
    }
  }
}

function openCreatePlaylistModal({ tracks = [], playlist = null, onDone = null } = {}) {
  const nameInput = el("input", {
    type: "text",
    id: "playlistName",
    placeholder: "播放列表名称",
    maxlength: "80",
    autocomplete: "off",
    value: playlist?.name || "",
  });
  const descInput = el("input", {
    type: "text",
    id: "playlistDesc",
    placeholder: "描述（可选）",
    maxlength: "300",
    autocomplete: "off",
    value: playlist?.description || "",
  });
  const form = el(
    "form",
    { class: "playlist-form", style: "flex-direction:column" },
    nameInput,
    descInput,
    el(
      "button",
      { class: "btn btn-primary", type: "submit" },
      playlist ? "保存" : tracks.length ? `新建并加入 ${tracks.length} 首` : "新建播放列表"
    )
  );
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = nameInput.value.trim();
    if (!name) {
      nameInput.focus();
      return;
    }
    try {
      let saved;
      if (playlist) {
        const payload = await api(`/api/playlists/${playlist.id}`, {
          method: "PUT",
          body: JSON.stringify({ name, description: descInput.value.trim() }),
        });
        saved = payload.playlist;
        toast("已保存", name, "success");
      } else {
        const payload = await api("/api/playlists", {
          method: "POST",
          body: JSON.stringify({
            name,
            description: descInput.value.trim(),
            items: tracks.map((track) => serializeTrackPayload(track)),
          }),
        });
        saved = payload.playlist;
        toast("播放列表已创建", tracks.length ? `${name} · 已加入 ${tracks.length} 首` : name, "success");
      }
      closeModal();
      await loadPlaylistsMeta();
      if (saved?.id) await selectPlaylist(saved.id);
      if (onDone) onDone();
    } catch (error) {
      toast(playlist ? "保存失败" : "创建失败", error.message, "error");
    }
  });
  openModal({ title: playlist ? "编辑播放列表" : "新建播放列表", body: form });
  setTimeout(() => nameInput.focus(), 50);
}

async function openAddToPlaylistModal(tracks, onDone = null) {
  if (!tracks.length) return;
  await loadPlaylistsMeta();
  const list = el("div", { class: "pl-picker-list" });
  if (!state.playlists.length) {
    list.append(el("p", { class: "fine", text: "还没有播放列表，先新建一个吧。" }));
  }
  for (const playlist of state.playlists) {
    list.append(
      el(
        "button",
        {
          type: "button",
          class: "pl-picker-item",
          onclick: async () => {
            try {
              const payload = await api(`/api/playlists/${playlist.id}/tracks`, {
                method: "POST",
                body: JSON.stringify({ items: tracks.map((track) => serializeTrackPayload(track)) }),
              });
              toast(
                "已加入播放列表",
                payload.added ? `${playlist.name} · 新增 ${payload.added} 首` : `${playlist.name} · 已在列表中`,
                "success"
              );
              closeModal();
              await loadPlaylistsMeta();
              if (state.activePlaylistId === playlist.id) await selectPlaylist(playlist.id);
              if (onDone) onDone();
            } catch (error) {
              toast("加入失败", error.message, "error");
            }
          },
        },
        el("span", { class: "pl-picker-name", text: playlist.name }),
        el("span", { class: "pl-picker-count", text: `${playlist.track_count} 首` })
      )
    );
  }
  openModal({
    title: `加入播放列表（${tracks.length} 首）`,
    body: list,
    footer: el(
      "button",
      {
        class: "btn btn-primary",
        type: "button",
        onclick: () => openCreatePlaylistModal({ tracks, onDone }),
      },
      icon("plus"),
      "新建播放列表并加入"
    ),
  });
}

/* ---------- 播放队列（酷狗式面板 + 播放模式） ---------- */

const PLAY_MODES = [
  { id: "sequence", label: "顺序播放", icon: "sequence" },
  { id: "loop", label: "列表循环", icon: "repeat" },
  { id: "single", label: "单曲循环", icon: "repeat-one" },
  { id: "shuffle", label: "随机播放", icon: "shuffle" },
];

function playFromCollection(items, index, source = "") {
  if (!items.length || index < 0 || index >= items.length) return;
  state.playbackQueue = items.slice();
  state.playbackIndex = index;
  state.playbackSource = source;
  state.unplayableUids.clear();
  state.failedUids.clear();
  playTrack(state.playbackQueue[index]);
}

function restartCurrentTrack() {
  const audio = $("#audio");
  const token = ++state.playbackToken;
  state.expectedSrc = audio.src;
  armLoadWatchdog(token);
  audio.currentTime = 0;
  audio.play().catch((error) => handlePlayRejection(token, error));
}

function stepPlayback(delta, { auto = false } = {}) {
  const queue = state.playbackQueue;
  if (!queue.length || state.playbackIndex < 0) return;
  if (queue.length === 1) {
    if (auto && state.playMode === "loop") restartCurrentTrack();
    return;
  }
  let next;
  if (state.playMode === "shuffle") {
    do {
      next = Math.floor(Math.random() * queue.length);
    } while (next === state.playbackIndex);
  } else {
    next = state.playbackIndex + delta;
    if (next < 0 || next >= queue.length) {
      if (state.playMode === "loop") {
        next = (next + queue.length) % queue.length;
      } else {
        if (!auto) toast(delta > 0 ? "已经是最后一首" : "已经是第一首", "", "info", 2200);
        return;
      }
    }
  }
  state.playbackIndex = next;
  playTrack(queue[next]);
}

/* ---------- 无法播放自动跳过 ---------- */

// play() 被拒绝时分类：切歌/暂停打断的 AbortError 不是坏歌；
// NotAllowedError 是浏览器拦截自动播放，跳再多首也没用，只提示。
function handlePlayRejection(token, error) {
  if (token !== state.playbackToken) return;
  if (error?.name === "AbortError") return;
  if (error?.name === "NotAllowedError") {
    disarmLoadWatchdog();
    toast("播放被浏览器拦截", "点一下播放按钮即可继续。", "error");
    return;
  }
  handleUnplayable(token);
}

function armLoadWatchdog(token) {
  disarmLoadWatchdog();
  const watch = { token, lastActivity: Date.now(), bufferedEnd: 0, timer: null };
  watch.timer = setInterval(() => {
    if (state.loadWatch !== watch || token !== state.playbackToken) {
      clearInterval(watch.timer);
      return;
    }
    const audio = $("#audio");
    if (audio.paused) {
      watch.lastActivity = Date.now(); // 用户暂停期间不计时
      return;
    }
    if (Date.now() - watch.lastActivity >= LOAD_TIMEOUT_MS) {
      disarmLoadWatchdog();
      handleUnplayable(token);
    }
  }, 1000);
  state.loadWatch = watch;
}

function disarmLoadWatchdog() {
  if (state.loadWatch) clearInterval(state.loadWatch.timer);
  state.loadWatch = null;
}

// canplay / 缓冲有增长都算有进展，重置超时计时，避免误杀慢网络
function noteLoadActivity() {
  const watch = state.loadWatch;
  if (!watch) return;
  const audio = $("#audio");
  let bufferedEnd = 0;
  try {
    if (audio.buffered.length) bufferedEnd = audio.buffered.end(audio.buffered.length - 1);
  } catch {
    /* buffered 暂不可读 */
  }
  if (audio.readyState >= 3 || bufferedEnd > watch.bufferedEnd + 0.1) {
    watch.bufferedEnd = Math.max(watch.bufferedEnd, bufferedEnd);
    watch.lastActivity = Date.now();
  }
}

// 按当前播放模式找下一首没连续失败过的歌；找不到返回 -1
function findNextPlayableIndex() {
  const queue = state.playbackQueue;
  const current = state.playbackIndex;
  const ok = (index) => index !== current && !state.failedUids.has(queue[index].uid);
  if (state.playMode === "shuffle") {
    const candidates = queue.map((_, index) => index).filter(ok);
    if (!candidates.length) return -1;
    return candidates[Math.floor(Math.random() * candidates.length)];
  }
  if (state.playMode === "loop") {
    for (let step = 1; step < queue.length; step += 1) {
      const index = (current + step) % queue.length;
      if (ok(index)) return index;
    }
    return -1;
  }
  // 顺序播放 / 单曲循环下坏歌也往后跳，不能死循环重播坏歌
  for (let index = current + 1; index < queue.length; index += 1) {
    if (ok(index)) return index;
  }
  return -1;
}

function handleUnplayable(token) {
  if (token !== state.playbackToken || !state.playing) return;
  if (state.skipHandledToken === token) return; // error 与 play() reject 只处理一次
  state.skipHandledToken = token;
  disarmLoadWatchdog();
  const track = state.playing;
  state.unplayableUids.add(track.uid);
  state.failedUids.add(track.uid);
  const queue = state.playbackQueue;
  const inQueue =
    queue.length > 1 &&
    state.playbackIndex >= 0 &&
    queue[state.playbackIndex]?.uid === track.uid;
  renderPlaybackQueue();
  if (!inQueue) {
    // 单首点播失败只提示，不乱跳
    $("#audio").pause();
    toast(`《${track.title}》无法播放`, "已尝试多个音源都取不到可播放地址，可能是会员/版权独占曲目。", "error");
    return;
  }
  const next = findNextPlayableIndex();
  if (next < 0) {
    $("#audio").pause();
    const allFailed = queue.every((item) => state.failedUids.has(item.uid));
    toast(
      allFailed ? "队列中没有可播放的歌曲" : `《${track.title}》无法播放`,
      allFailed ? "队列里的歌都取不到可播放地址，已停止播放。" : "后面没有可播放的歌曲了，已停止播放。",
      "error",
      5200
    );
    return;
  }
  toast(`《${track.title}》无法播放，已跳过`, "", "info", 2600);
  state.playbackIndex = next;
  playTrack(queue[next]);
}

function cyclePlayMode() {
  const idx = PLAY_MODES.findIndex((mode) => mode.id === state.playMode);
  const mode = PLAY_MODES[(idx + 1) % PLAY_MODES.length];
  state.playMode = mode.id;
  localStorage.setItem("musicdock.playMode", mode.id);
  syncPlayModeButtons();
  toast("播放模式", mode.label, "info", 1600);
}

function syncPlayModeButtons() {
  const mode = PLAY_MODES.find((item) => item.id === state.playMode) || PLAY_MODES[0];
  for (const selector of ["#playerMode", "#playbackModeBtn"]) {
    const button = $(selector);
    if (!button) continue;
    button.replaceChildren(icon(mode.icon));
    button.title = `${mode.label}（点击切换）`;
    button.setAttribute("aria-label", `播放模式：${mode.label}，点击切换`);
    button.classList.toggle("is-on", mode.id !== "sequence");
  }
}

function togglePlaybackQueue() {
  if ($("#playbackDrawer").classList.contains("is-open")) closePlaybackQueue();
  else openPlaybackQueue();
}

function openPlaybackQueue() {
  closeQueue();
  $("#playbackDrawer").classList.add("is-open");
  $("#playbackDrawer").setAttribute("aria-hidden", "false");
  $("#overlay").hidden = false;
  document.body.classList.add("drawer-open");
  $("#playerQueue").classList.add("is-on");
  renderPlaybackQueue(true);
}

function closePlaybackQueue() {
  const drawer = $("#playbackDrawer");
  if (!drawer.classList.contains("is-open")) return;
  drawer.classList.remove("is-open");
  drawer.setAttribute("aria-hidden", "true");
  if (!$("#queueDrawer").classList.contains("is-open")) {
    $("#overlay").hidden = true;
    document.body.classList.remove("drawer-open");
  }
  $("#playerQueue").classList.remove("is-on");
}

function clearPlaybackQueue() {
  if (!state.playbackQueue.length) return;
  state.playbackQueue = [];
  state.playbackIndex = -1;
  state.playbackSource = "";
  state.unplayableUids.clear();
  state.failedUids.clear();
  renderPlaybackQueue();
  toast("播放队列已清空", "当前歌曲会继续播放。", "info", 2000);
}

function removeFromPlaybackQueue(index) {
  if (index < 0 || index >= state.playbackQueue.length) return;
  state.playbackQueue.splice(index, 1);
  if (index < state.playbackIndex) state.playbackIndex -= 1;
  else if (index === state.playbackIndex) {
    // 移除正在播的：当前歌继续放完，队列指针停在原位置（下一首顶上来）
    if (state.playbackIndex >= state.playbackQueue.length) {
      state.playbackIndex = state.playbackQueue.length - 1;
    }
  }
  if (!state.playbackQueue.length) {
    state.playbackIndex = -1;
    state.playbackSource = "";
  }
  renderPlaybackQueue();
}

function handlePlaybackListClick(event) {
  const button = event.target.closest("[data-pq]");
  const row = event.target.closest("[data-pq-index]");
  if (!row) return;
  const index = Number(row.dataset.pqIndex);
  const track = state.playbackQueue[index];
  if (!track) return;
  if (button?.dataset.pq === "remove") {
    removeFromPlaybackQueue(index);
    return;
  }
  if (button?.dataset.pq === "favorite") {
    toggleFavoriteTrack(track);
    return;
  }
  if (index === state.playbackIndex && state.playing?.uid === track.uid) {
    togglePlayback();
    return;
  }
  state.playbackIndex = index;
  playTrack(track);
}

function renderPlaybackQueue(scrollToCurrent = false) {
  const list = $("#playbackList");
  if (!list) return;
  const queue = state.playbackQueue;
  $("#playbackSummary").textContent = queue.length
    ? `共 ${queue.length} 首${state.playbackSource ? ` · 来源：${state.playbackSource}` : ""}`
    : "共 0 首";
  list.replaceChildren();
  if (!queue.length) {
    list.append(
      el(
        "div",
        { class: "playback-empty" },
        el("h3", { text: "队列是空的" }),
        el("p", { text: "从搜索结果、我的收藏、播放列表或曲库点一首歌播放，这里就会出现整个队列。" })
      )
    );
    return;
  }
  queue.forEach((track, index) => {
    const isCurrent = index === state.playbackIndex && state.playing?.uid === track.uid;
    const isUnplayable = state.unplayableUids.has(track.uid);
    const favored = state.favoriteUids.has(track.uid);
    const row = el(
      "div",
      {
        class: `playback-row${isCurrent ? " is-playing" : ""}${isUnplayable ? " is-unplayable" : ""}`,
        dataset: { pqIndex: String(index) },
        role: "button",
        tabindex: "0",
        title: isUnplayable ? "无法播放（点击重试）" : isCurrent ? "点击暂停 / 继续" : "点击播放这首",
      },
      el("span", { class: "pq-index mono", text: isCurrent ? "" : String(index + 1) },
        ...(isCurrent ? [icon("wave")] : [])),
      el(
        "span",
        { class: "pq-main" },
        el(
          "span",
          { class: "pq-title-row" },
          el("span", { class: "pq-title", text: track.title }),
          ...(isUnplayable ? [el("span", { class: "pq-unplayable-badge", text: "无法播放" })] : [])
        ),
        el("span", { class: "pq-artist", text: track.artist_text || (track.artists || []).join(" / ") })
      ),
      el("span", { class: "pq-duration mono", text: track.duration ? fmtDuration(track.duration) : "--:--" }),
      el(
        "span",
        { class: "pq-actions" },
        el(
          "button",
          {
            class: `icon-btn pq-btn${favored ? " is-fav" : ""}`,
            type: "button",
            dataset: { pq: "favorite" },
            title: favored ? "取消收藏" : "收藏",
            "aria-label": favored ? "取消收藏" : "收藏",
          },
          icon(favored ? "heart-fill" : "heart")
        ),
        el(
          "button",
          {
            class: "icon-btn pq-btn",
            type: "button",
            dataset: { pq: "remove" },
            title: "从队列移除",
            "aria-label": "从队列移除",
          },
          icon("close")
        )
      )
    );
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        row.click();
      }
    });
    list.append(row);
  });
  if (scrollToCurrent) {
    requestAnimationFrame(() => {
      $(".playback-row.is-playing", list)?.scrollIntoView({ block: "center" });
    });
  }
}

function refreshPlayingHighlights() {
  const uid = playingAsTrack()?.uid;
  $$("#favoritesList .fav-row, #playlistDetail .fav-row").forEach((row) => {
    row.classList.toggle("is-playing", row.dataset.uid === uid);
  });
}

/* ---------- 歌单 ---------- */

function openPlaylistModal() {
  const form = el(
    "form",
    { class: "playlist-form" },
    el("input", {
      type: "url",
      id: "playlistUrl",
      placeholder: "粘贴网易云 / 酷我 / QQ 音乐歌单链接",
      autocomplete: "off",
      spellcheck: "false",
    }),
    el("button", { class: "btn btn-primary", type: "submit" }, "解析")
  );
  const status = el("p", { class: "fine", text: "支持 music.163.com、kuwo.cn、y.qq.com 的公开歌单。" });
  const result = el("div");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const url = $("#playlistUrl").value.trim();
    if (!url) return;
    status.textContent = "正在解析歌单…";
    result.replaceChildren();
    try {
      const payload = await api("/api/playlist", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      status.textContent = `${payload.title} · ${payload.count} 首`;
      renderPlaylistResult(result, payload, status);
    } catch (error) {
      status.textContent = `解析失败：${error.message}`;
    }
  });

  openModal({ title: "导入歌单", body: el("div", {}, form, status, result) });
  setTimeout(() => $("#playlistUrl")?.focus(), 50);
}

function renderPlaylistResult(container, payload, status) {
  if (!payload.tracks.length) {
    container.append(el("p", { class: "fine", text: "这个歌单没有可下载的曲目。" }));
    return;
  }
  const selected = new Set(payload.tracks.map((track) => track.uid));
  const head = el(
    "div",
    { class: "playlist-result-head" },
    el("span", { text: `${payload.count} 首` }),
    el(
      "label",
      { class: "check", style: "gap:8px;color:var(--muted)" },
      el("input", {
        type: "checkbox",
        checked: true,
        "aria-label": "全选歌单曲目",
        onchange: (event) => {
          selected.clear();
          if (event.target.checked) payload.tracks.forEach((track) => selected.add(track.uid));
          $$(".pl-check", container).forEach((input) => {
            input.checked = event.target.checked;
          });
          $("#modalDownload").textContent = `下载 ${selected.size} 首`;
        },
      }),
      "全选"
    )
  );
  const list = el("div", { class: "playlist-list" });
  for (const track of payload.tracks) {
    const checkbox = el("input", {
      type: "checkbox",
      class: "pl-check",
      checked: true,
      "aria-label": `选择 ${track.title}`,
      onchange: (event) => {
        if (event.target.checked) selected.add(track.uid);
        else selected.delete(track.uid);
        $("#modalDownload").textContent = `下载 ${selected.size} 首`;
      },
    });
    list.append(
      el(
        "div",
        { class: "playlist-item" },
        el("label", { class: "check" }, checkbox),
        el("span", { class: "pl-title", text: track.title, title: track.title }),
        el("span", { class: "pl-artist", text: track.artist_text })
      )
    );
  }

  container.replaceChildren(head, list);
  const foot = $("#modalFoot");
  foot.replaceChildren(
    el("button", { class: "btn btn-ghost", type: "button", onclick: closeModal }, "取消"),
    el(
      "button",
      { class: "btn btn-primary", id: "modalDownload", type: "button" },
      `下载 ${selected.size} 首`,
      el("span", { style: "display:none" })
    )
  );
  $("#modalDownload").addEventListener("click", async () => {
    const tracks = payload.tracks.filter((track) => selected.has(track.uid));
    if (!tracks.length) {
      status.textContent = "至少选一首。";
      return;
    }
    await enqueueTracks(tracks);
    closeModal();
  });
}

/* ---------- 通用弹窗 ---------- */

function openModal({ title, body, footer = null, onClose = null }) {
  $("#modalTitle").textContent = title;
  $("#modalBody").replaceChildren(body);
  const foot = $("#modalFoot");
  foot.replaceChildren();
  if (footer) foot.append(...(Array.isArray(footer) ? footer : [footer]));
  $("#modalLayer").hidden = false;
  document.body.classList.add("modal-open");
  $("#modalLayer").dataset.onClose = "";
  state.modalOnClose = onClose;
}

function closeModal() {
  $("#modalLayer").hidden = true;
  document.body.classList.remove("modal-open");
  const callback = state.modalOnClose;
  state.modalOnClose = null;
  if (typeof callback === "function") callback();
}

function confirmDialog(title, message) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      closeModal();
      resolve(value);
    };
    openModal({
      title,
      body: el("p", { style: "margin:0;color:var(--text-2);font-size:13px;line-height:1.8", text: message }),
      footer: [
        el("button", { class: "btn btn-ghost", type: "button", onclick: () => finish(false) }, "取消"),
        el("button", { class: "btn btn-danger", type: "button", onclick: () => finish(true) }, "确认删除"),
      ],
      onClose: () => finish(false),
    });
  });
}

/* ---------- 视图切换 ---------- */

function switchView(view) {
  if (!["search", "favorites", "playlists", "library", "settings"].includes(view)) view = "search";
  state.view = view;
  $$(".view").forEach((section) => {
    section.hidden = section.id !== `view-${view}`;
  });
  const activeView = $(`#view-${view}`);
  if (activeView) {
    activeView.classList.remove("view-enter");
    void activeView.offsetWidth;
    activeView.classList.add("view-enter");
  }
  $$(".tab").forEach((tab) => {
    tab.classList.toggle("is-active", tab.dataset.view === view);
  });
  if (location.hash !== `#${view}`) {
    const url = new URL(location.href);
    url.hash = view;
    history.replaceState(null, "", url);
  }
  if (view === "library") loadLibrary();
  if (view === "favorites") loadFavorites();
  if (view === "playlists") {
    loadPlaylistsMeta().then(() => {
      if (state.activePlaylistId) selectPlaylist(state.activePlaylistId);
      else if (state.playlists.length) selectPlaylist(state.playlists[0].id);
      else renderPlaylistDetail();
    });
  }
  if (view === "settings") loadSettings();
  window.scrollTo(0, 0);
}

function routeFromHash() {
  const view = location.hash.replace("#", "");
  switchView(["search", "favorites", "playlists", "library", "settings"].includes(view) ? view : "search");
}

/* ---------- 动态背景 ---------- */

let ambientPulse = () => {};

function initAmbient() {
  const canvas = $("#ambient");
  if (!canvas) return;
  const ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) return;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const blobs = [
    { color: "198,122,76", x: 0.16, y: 0.2, r: 0.34, ax: 0.05, ay: 0.05, sx: 0.000085, sy: 0.000065, phase: 0.0, alpha: 0.6 },
    { color: "234,176,118", x: 0.5, y: 0.04, r: 0.2, ax: 0.06, ay: 0.05, sx: 0.00007, sy: 0.00011, phase: 2.1, alpha: 0.35 },
    { color: "110,158,136", x: 0.84, y: 0.42, r: 0.42, ax: 0.05, ay: 0.06, sx: 0.00006, sy: 0.00008, phase: 4.0, alpha: 0.5 },
    { color: "132,68,42", x: 0.2, y: 0.86, r: 0.34, ax: 0.04, ay: 0.05, sx: 0.000045, sy: 0.00006, phase: 1.2, alpha: 0.4 },
    { color: "50,88,82", x: 0.74, y: 0.82, r: 0.38, ax: 0.06, ay: 0.04, sx: 0.00008, sy: 0.00005, phase: 5.4, alpha: 0.42 },
    { color: "243,219,186", x: 0.66, y: 0.5, r: 0.12, ax: 0.04, ay: 0.03, sx: 0.00009, sy: 0.00007, phase: 3.2, alpha: 0.18 },
  ];
  const erasers = [
    { x: 0.42, y: 0.54, r: 0.3, ax: 0.04, ay: 0.05, sx: 0.00006, phase: 2.4, alpha: 0.55 },
    { x: 0.6, y: 0.16, r: 0.2, ax: 0.05, ay: 0.03, sx: 0.00008, phase: 5.0, alpha: 0.35 },
    { x: 0.13, y: 0.64, r: 0.16, ax: 0.04, ay: 0.04, sx: 0.00007, phase: 1.1, alpha: 0.3 },
  ];
  let width = 0;
  let height = 0;
  let energy = 0;
  let pointerTargetX = 0;
  let pointerTargetY = 0;
  let pointerX = 0;
  let pointerY = 0;
  let lastFrame = 0;

  const resize = () => {
    width = window.innerWidth;
    height = window.innerHeight;
    const scale = 0.52;
    canvas.width = Math.max(1, Math.floor(width * scale));
    canvas.height = Math.max(1, Math.floor(height * scale));
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    draw(9000, true);
  };

  const draw = (time, force = false) => {
    if (!force && time - lastFrame < 34) {
      requestAnimationFrame(draw);
      return;
    }
    lastFrame = time;
    pointerX += (pointerTargetX - pointerX) * 0.035;
    pointerY += (pointerTargetY - pointerY) * 0.035;
    energy *= 0.985;
    // 画布铺一层不透明墨底，再叠加光雾，避免透明度合成把颜色压暗
    ctx.globalCompositeOperation = "source-over";
    ctx.fillStyle = "#070908";
    ctx.fillRect(0, 0, width, height);
    ctx.globalCompositeOperation = "lighter";
    for (const blob of blobs) {
      const baseX = (blob.x + Math.sin(time * blob.sx + blob.phase) * blob.ax + pointerX * 0.032) * width;
      const baseY = (blob.y + Math.cos(time * blob.sy + blob.phase) * blob.ay + pointerY * 0.028) * height;
      const baseRadius = blob.r * Math.min(width, height) * (1 + Math.sin(time * blob.sx * 0.7 + blob.phase) * 0.12 + energy * 0.06);
      const lobes = [
        { dx: 0, dy: 0, scale: 1, opacity: 1 },
        { dx: Math.sin(time * blob.sx * 1.6 + blob.phase) * 0.55, dy: Math.cos(time * blob.sy * 1.3 + blob.phase) * 0.45, scale: 0.58, opacity: 0.58 },
        { dx: Math.cos(time * blob.sx * 1.1 + blob.phase + 1.4) * 0.68, dy: Math.sin(time * blob.sy * 1.5 + blob.phase + 0.8) * 0.52, scale: 0.44, opacity: 0.44 },
      ];
      for (const lobe of lobes) {
        const x = baseX + lobe.dx * baseRadius;
        const y = baseY + lobe.dy * baseRadius;
        const radius = baseRadius * lobe.scale * (1 + Math.sin(time * blob.sx + lobe.dx) * 0.08);
        const gradient = ctx.createRadialGradient(x, y, 0, x, y, radius);
        const alpha = blob.alpha * lobe.opacity * (1 + energy * 0.22);
        gradient.addColorStop(0, `rgba(${blob.color},${alpha})`);
        gradient.addColorStop(0.42, `rgba(${blob.color},${alpha * 0.38})`);
        gradient.addColorStop(1, `rgba(${blob.color},0)`);
        ctx.fillStyle = gradient;
        ctx.beginPath();
        ctx.arc(x, y, radius, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    // 用深墨色块压出留白，形成泼墨的“空洞”
    ctx.globalCompositeOperation = "source-over";
    for (const eraser of erasers) {
      const x = (eraser.x + Math.sin(time * eraser.sx + eraser.phase) * eraser.ax) * width;
      const y = (eraser.y + Math.cos(time * eraser.sx * 0.8 + eraser.phase) * eraser.ay) * height;
      const radius = eraser.r * Math.min(width, height) * (1 + Math.sin(time * eraser.sx + eraser.phase) * 0.08);
      const gradient = ctx.createRadialGradient(x, y, 0, x, y, radius);
      gradient.addColorStop(0, `rgba(5,7,6,${eraser.alpha})`);
      gradient.addColorStop(0.6, `rgba(5,7,6,${eraser.alpha * 0.55})`);
      gradient.addColorStop(1, "rgba(5,7,6,0)");
      ctx.fillStyle = gradient;
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.fill();
    }
    if (!reduced) requestAnimationFrame(draw);
  };

  ambientPulse = () => {
    energy = 1;
  };

  window.addEventListener("resize", resize, { passive: true });
  window.addEventListener(
    "pointermove",
    (event) => {
      pointerTargetX = event.clientX / window.innerWidth - 0.5;
      pointerTargetY = event.clientY / window.innerHeight - 0.5;
    },
    { passive: true }
  );
  resize();
  if (!reduced) requestAnimationFrame(draw);
}

function initPlaceholder() {
  const input = $("#searchInput");
  if (!input) return;
  const phrases = ["搜歌名、歌手、专辑…", "试试「晴天 周杰伦」", "试试「lo-fi」", "也可以粘贴歌单链接"];
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  let index = 0;
  let position = phrases[0].length;
  let deleting = true;

  const tick = () => {
    if (document.activeElement === input || input.value.trim()) {
      setTimeout(tick, 1400);
      return;
    }
    const phrase = phrases[index];
    if (deleting) {
      position -= 1;
      input.placeholder = phrase.slice(0, Math.max(0, position)) || " ";
      if (position <= 0) {
        deleting = false;
        index = (index + 1) % phrases.length;
        setTimeout(tick, 420);
        return;
      }
      setTimeout(tick, 26);
    } else {
      position += 1;
      input.placeholder = phrase.slice(0, position);
      if (position >= phrase.length) {
        deleting = true;
        setTimeout(tick, 2100);
        return;
      }
      setTimeout(tick, 62);
    }
  };
  setTimeout(tick, 5200);
}

init();
