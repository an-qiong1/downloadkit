// DownloadKit 下载助手 — popup 逻辑
// 打开时向 background 要当前标签页状态 + 服务状态；
// 渲染「当前作者」和「最近预览」两个区域；点击提交任务并轮询。

"use strict";

const $ = (id) => document.getElementById(id);
const secTasks = $("secTasks");
const taskList = $("taskList");

let serviceOk = false;         // 服务是否已连接（S6：未连接时统一下载按钮禁用）
const pollTimers = new Map();  // taskId -> timer：多个下载同时轮询，互不掐断（S1）
let queueItems = [];           // 已选作品列表（内存态，随消息同步）
let lastState = null;          // 最近一次渲染的页面状态
let lastCreatorUid = "";       // 上一次渲染的作者 secUid（值没变就不碰 DOM，防闪烁）
let lastQueueSig = "";         // 清单内容签名（没变就不重建 DOM，防闪烁）
const queueBusy = new Set();   // 正在提交中的 awemeId（防重复点、按钮转圈）
let taskRows = [];             // 最近下载任务（用来给清单项标下载状态）
let hideDone = true;           // 已下过项默认收起来（M8）

// ── 初始化 ────────────────────────────────────────────────────────

async function init() {
  // background 未就绪（扩展刚重载 / service worker 启动中）时不卡死，继续取页面状态
  try {
    await refreshServiceStatus();
  } catch (_) {
    const text = $("svcText");
    if (text) text.textContent = "服务状态未知";
  }

  try {
    // 取当前活动标签页状态
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const tabId = tabs[0] && tabs[0].id;
    const resp = await chrome.runtime.sendMessage({ type: "getTabState", tabId });
    if (!resp || !resp.ok) {
      showEmpty("无法读取当前页面状态，请刷新页面或重载扩展");
      return;
    }
    renderState(resp.state);
    // 先读最近下载任务表（清单项状态要靠它判断），再渲染清单
    await loadTaskRows();
    await loadQueueAndRender();
    applyServiceGate();
  } catch (e) {
    showEmpty(`读取页面状态失败：${(e && e.message) || e}`);
  }
}

/** 只拉取任务表到 taskRows，不渲染任务区（供清单状态判断用）。 */
async function loadTaskRows() {
  const resp = await chrome.runtime.sendMessage({ type: "getTasks" });
  if (resp && resp.ok) taskRows = resp.tasks || [];
}

async function refreshServiceStatus() {
  const resp = await chrome.runtime.sendMessage({ type: "checkService" });
  const dot = $("svcDot");
  const text = $("svcText");
  if (resp && resp.launching) {
    // 服务不在跑，已让后台拉起：显示启动中，轮询直到就绪（最多 ~12 秒）
    dot.classList.remove("on");
    text.textContent = "正在启动服务…";
    serviceOk = false;
    applyServiceGate();
    let tried = 0;
    const t = setInterval(async () => {
      tried++;
      const r = await chrome.runtime.sendMessage({ type: "checkService" });
      if (r && r.service) {
        clearInterval(t);
        dot.classList.add("on");
        text.textContent = `已连接 ${r.service.port}`;
        serviceOk = true;
        applyServiceGate();
      } else if (tried >= 6) {
        clearInterval(t);
        text.textContent = "服务未启动";
        serviceOk = false;
        applyServiceGate();
      }
    }, 2000);
    return;
  }
  if (resp && resp.ok && resp.service) {
    dot.classList.add("on");
    text.textContent = `已连接 ${resp.service.port}`;
    serviceOk = true;
  } else {
    dot.classList.remove("on");
    text.textContent = "服务未启动";
    serviceOk = false;
  }
  applyServiceGate();
}

/** S6：服务没连上时禁用各下载入口，避免点了才报错。
 *  注意 B 兜底（图文浏览器直下）不需要服务——只在有 imageUrls 时才放行，
 *  这里保守处理：图文作品照常可点，视频作品禁用。 */
function applyServiceGate() {
  const batchBtn = $("btnBatch");
  if (batchBtn) batchBtn.disabled = !serviceOk;

  const dl = $("btnDownload");
  if (dl) {
    const pv = lastState && lastState.preview;
    // 服务不在时，图文的直链浏览器直下仍可用
    const canFallback = !!(pv && pv.kind === "note" && lastState.imageUrls
      && lastState.imageUrls.length);
    dl.disabled = !serviceOk && !canFallback;
  }
  const qAll = $("btnQueueToggleDone");
  if (qAll) qAll.disabled = !queueItems.length;
  // 清单项按钮由渲染/同步函数按 serviceOk 处理
  if (queueItems.length) syncQueueBusyBtns();
}

// ── 渲染 ──────────────────────────────────────────────────────────

// ── 通用平台面板（v0.5.0）────────────────────────────────────────
const PLATFORM_LABELS = {
  netease: "网易云音乐", kugou: "酷狗音乐", kuwo: "酷我音乐", qqmusic: "QQ音乐",
  migu: "咪咕音乐", music: "音乐网站",
  bilibili: "哔哩哔哩", youtube: "YouTube", xiaohongshu: "小红书",
  tiktok: "TikTok", douyin: "抖音", ixigua: "西瓜视频", acfun: "AcFun",
  youku: "优酷", iqiyi: "爱奇艺", weibo: "微博", generic: "网页",
};
let genericItems = []; // 当前 tab 合并后的媒体列表（DOM + 嗅探）
const GENERIC_PANELS = ["secVideo", "secMusic", "secGeneric"];

/** 隐藏抖音专用区。 */
function hideDouyinPanels() {
  $("secCreators").style.display = "none";
  $("secPreview").style.display = "none";
  $("secQueue").style.display = "none";
  $("secNone").style.display = "none";
}

/** 只显示指定的一张通用面板。 */
function showPanel(keep) {
  hideDouyinPanels();
  for (const id of GENERIC_PANELS) {
    const el = $(id);
    if (el) el.style.display = (id === keep) ? "" : "none";
  }
}

function fillImg(img, url) {
  if (url && /^https?:/.test(url)) {
    img.hidden = false;
    img.onerror = () => { img.hidden = true; };
    img.src = url;
  } else {
    img.hidden = true;
  }
}

function fmtDur(sec) {
  if (!sec || sec <= 0) return "";
  const m = Math.floor(sec / 60), s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}
function shortUrl(u) {
  try { const x = new URL(u); return (x.hostname || "") + x.pathname.slice(0, 42); }
  catch (_) { return String(u).slice(0, 64); }
}

/** 合并 DOM 媒体 + webRequest 嗅探流（嗅探按 tab 查）。 */
async function collectItems(state) {
  let items = Array.isArray(state.items) ? state.items.slice() : [];
  try {
    const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
    const tabId = tabs[0] && tabs[0].id;
    if (tabId != null) {
      const sniff = await chrome.runtime.sendMessage({ type: "getSniffed", tabId });
      if (sniff && sniff.ok && Array.isArray(sniff.items)) {
        const seen = new Set(items.map((i) => i.url));
        for (const s of sniff.items) if (!seen.has(s.url)) { items.push(s); seen.add(s.url); }
      }
    }
  } catch (_) { /* 嗅探拿不到不影响 DOM 媒体 */ }
  genericItems = items;
  return items;
}

/** 视频面板：封面 + 标题 + 作者 + 时长 + 清晰度选项 + 模式提示。 */
async function renderVideo(state) {
  lastState = state;
  const page = state.page || {};
  const video = state.video || {};
  showPanel("secVideo");

  $("videoPlatform").textContent = PLATFORM_LABELS[page.platform] || page.platform || "网页";
  const title = page.title || video.title || "未识别到标题";
  $("videoTitle").textContent = title;
  $("videoTitle").title = title;
  $("videoAuthor").textContent = page.author || video.author || "";
  const dur = video.duration || page.duration || 0;
  $("videoDuration").textContent = dur ? "时长 " + fmtDur(dur) : "";
  fillImg($("videoCover"), page.cover || video.cover);

  // 清晰度选项（仅 UI 与传参，实际清晰度由后端/直链决定）
  const row = $("videoQualityRow");
  row.textContent = "";
  for (const q of ["最佳", "1080P", "720P", "480P"]) {
    const b = document.createElement("button");
    b.className = "opt" + (q === "最佳" ? " on" : "");
    b.dataset.q = q;
    b.textContent = q;
    b.addEventListener("click", () => {
      for (const x of row.querySelectorAll(".opt")) x.classList.toggle("on", x === b);
    });
    row.appendChild(b);
  }

  const items = await collectItems(state);
  const d = decideModeLocal(page, items);
  const hint = $("videoMode");
  hint.textContent = d.mode === "light"
    ? "直链视频：浏览器秒下，不启动客户端"
    : `自动调客户端：${reasonText(d.reason)}`;
  hint.className = "mode-hint " + d.mode;
}

/** 音乐面板：专辑封面 + 歌名 + 歌手 + 匹配度 + 歌词预览。 */
async function renderMusic(state) {
  lastState = state;
  const page = state.page || {};
  const m = state.music || {};
  showPanel("secMusic");

  $("musicPlatform").textContent = PLATFORM_LABELS[page.platform] || "音乐网站";
  const title = m.title || page.title || "未识别到歌名";
  $("musicTitle").textContent = title;
  $("musicTitle").title = title;
  const artist = m.artist || page.author || "";
  $("musicArtist").textContent = artist ? "歌手：" + artist : "歌手：下载时自动匹配";
  $("musicAlbum").textContent = m.album ? "专辑：" + m.album : "";

  // 匹配度徽标：识别到歌手=较高，只识别到歌名=待匹配
  const badge = $("musicMatch");
  if (artist) {
    badge.textContent = "已识别";
    badge.className = "music-badge hit";
  } else {
    badge.textContent = "将自动匹配";
    badge.className = "music-badge low";
  }

  fillImg($("musicCover"), page.cover || m.cover);
  const lyric = $("musicLyric");
  if (m.lyrics) { lyric.hidden = false; lyric.textContent = m.lyrics; }
  else lyric.hidden = true;

  await collectItems(state);
  const hint = $("musicMode");
  hint.textContent = "自动调客户端：版本校验 → 匹配歌词/封面 → 写标签入库";
  hint.className = "mode-hint client";
}

/** 通用嗅探面板：标题 + 模式提示 + 流列表。 */
async function renderGeneric(state) {
  lastState = state;
  const page = state.page || {};
  showPanel("secGeneric");

  $("genPlatform").textContent = PLATFORM_LABELS[page.platform] || page.platform || "网页";
  const title = page.title || "未识别到标题";
  $("genTitle").textContent = title;
  $("genTitle").title = title;
  $("genAuthor").textContent = page.author || "";
  fillImg($("genThumb"), page.cover);

  const items = await collectItems(state);
  const d = decideModeLocal(page, items);
  const hint = $("genMode");
  hint.textContent = d.mode === "light"
    ? "直链媒体：浏览器秒下，不启动客户端"
    : `自动调客户端：${reasonText(d.reason)}`;
  hint.className = "mode-hint " + d.mode;

  const list = $("genStreamList");
  list.textContent = "";
  for (const it of items.slice(0, 20)) {
    const row = document.createElement("div");
    row.className = "stream-row";
    const kind = it.mediaKind === "audio" ? "音频" : it.mediaKind === "stream" ? "分片流" : "视频";
    const kindEl = document.createElement("span");
    kindEl.className = "stream-kind";
    kindEl.textContent = kind;
    const urlEl = document.createElement("span");
    urlEl.className = "stream-url";
    urlEl.title = it.url;
    urlEl.textContent = shortUrl(it.url);
    row.appendChild(kindEl);
    row.appendChild(urlEl);
    list.appendChild(row);
  }
}

/** 读视频面板当前选中的清晰度。 */
function readVideoQuality(siteType) {
  if (siteType !== "video") return undefined;
  const row = $("videoQualityRow");
  const on = row && row.querySelector(".opt.on");
  return on ? on.dataset.q : undefined;
}

function reasonText(reason) {
  return {
    music: "音乐平台，需匹配歌词封面并入库",
    stream: "检测到分片流，需客户端合并成完整文件",
    "platform-parser": "该站有专门解析器，需客户端解析页面地址",
    "no-media": "页面暂未暴露直链，交给客户端解析",
    unknown: "媒体类型不确定，客户端兜底保证完整",
  }[reason] || "客户端处理";
}

/** 与 background.decideMode 同规则的展示版（不触发下载）。 */
function decideModeLocal(page, items) {
  const p = (page && page.platform) || "generic";
  const MUSIC = ["netease", "kugou", "kuwo", "qqmusic", "migu", "music"];
  const PARSE = ["bilibili", "youtube", "xiaohongshu", "ixigua", "acfun", "youku", "iqiyi", "weibo"];
  const STREAM = /\.(m3u8|mpd)(\?|$)/i;
  const DIRECT = /\.(mp4|mp3|m4a|aac|flac|ogg|wav|opus|webm|mkv)(\?|$)/i;
  if (MUSIC.includes(p)) return { mode: "client", reason: "music" };
  if (PARSE.includes(p)) return { mode: "client", reason: "platform-parser" };
  if (!items || !items.length) return { mode: "client", reason: "no-media" };
  if (items.find((i) => STREAM.test(i.url) || i.mediaKind === "stream")) return { mode: "client", reason: "stream" };
  if (items.find((i) => DIRECT.test(i.url) || i.mediaKind === "video" || i.mediaKind === "audio")) return { mode: "light", reason: "direct" };
  return { mode: "client", reason: "unknown" };
}

function renderState(state) {
  lastState = state || null;

  // ── 通用平台页（v2 契约）：按 siteType 渲染视频 / 音乐 / 通用三套面板 ──
  if (state && state.version === 2) {
    const siteType = state.siteType || (state.page && state.page.siteType) || "generic";
    if (siteType === "video") renderVideo(state);
    else if (siteType === "music") renderMusic(state);
    else renderGeneric(state);
    return;
  }

  const page = (state && state.page) || null;
  const preview = (state && state.preview) || null;
  const creator = (state && state.creator) || null;

  const secC = $("secCreators");
  const secP = $("secPreview");
  const secN = $("secNone");

  // ── 作者主页区：secUid 没变就只更新昵称文本（不重设 display，不重赋 result），防闪烁 ──
  const isCreator = !!(page && page.type === "creator" && page.secUid);
  if (isCreator) {
    if (page.secUid !== lastCreatorUid) {
      // 换了作者：整块重置一次
      lastCreatorUid = page.secUid;
      secC.style.display = "";
      $("creatorUid").textContent = page.secUid;
      $("batchResult").textContent = "";
      $("batchProgress").style.display = "none";
      $("btnBatch").disabled = !serviceOk;
    }
    const nameEl = $("creatorName");
    const name = (creator && creator.nickname) || "未知作者";
    if (nameEl.textContent !== name) nameEl.textContent = name;
  } else {
    if (lastCreatorUid) lastCreatorUid = "";
    if (secC.style.display !== "none") secC.style.display = "none";
  }

  // ── 预览区：只有「播放器场景」才出（单作品页/全屏播放、主页正在播放）。
  //    主页悬停本身不出预览卡——悬停结果直接进「已选作品」列表（R2/R4）；
  //    但主页「正在播放」的视频会走播放器识别，在这里显示成「正在播放」。
  const inPlayer = preview && preview.awemeId && (
    (page && page.type === "work") ||
    preview.fromPage === "player" ||
    preview.fromPage === "modal"
  );
  if (inPlayer) {
    if (secP.style.display === "none") secP.style.display = "";
    const title = preview.title || (preview.kind === "note" ? "图文作品" : "视频作品");
    const titleEl = $("previewTitle");
    if (titleEl.textContent !== title) titleEl.textContent = title;
    const kindMap = { video: "视频", note: "图文", live_photo: "实况照片" };
    const meta = `${kindMap[preview.kind] || "作品"} · ${preview.awemeId}`;
    const metaEl = $("previewMeta");
    if (metaEl.textContent !== meta) metaEl.textContent = meta;
    // 封面：播放页的封面数据一直是有的，但以前这块从来没有 img 去接它，
    // 所以用户看到「播放页没有预览图」。现在补上（加载失败自动隐藏）。
    syncPreviewThumb(preview);

    // ── 预览卡「加入待下载」联动：已在清单里就显示「已加入」且禁用 ──
    const qBtn = $("btnQueuePreview");
    const already = queueItems.some((q) => q.awemeId === preview.awemeId);
    const wantText = already ? "已加入" : "加入待下载";
    if (qBtn.textContent !== wantText) qBtn.textContent = wantText;
    if (qBtn.disabled !== already) qBtn.disabled = already;
  } else {
    if (secP.style.display !== "none") secP.style.display = "none";
  }

  // ── 已选作品列表（唯一作品列表） ──
  if (queueItems.length) {
    if ($("secQueue").style.display === "none") $("secQueue").style.display = "";
    renderQueueList();
  } else if ($("secQueue").style.display !== "none") {
    $("secQueue").style.display = "none";
    $("queueList").textContent = "";
    lastQueueSig = "";
  }

  // ── 都空 → 空态 ──
  const bothEmpty = secC.style.display === "none" && secP.style.display === "none"
    && !queueItems.length;
  const wantNone = bothEmpty ? "" : "none";
  if (secN.style.display !== wantNone) secN.style.display = wantNone;
}

/** 预览卡封面。
 *  按 **URL 路径** 比较是否同一张图，不按全 URL：抖音图片带签名参数
 *  （x-signature/x-expires），参数变了但图没变，若按全 URL 比会反复重载 → 闪。
 *  实测同一作品连续 8 次 tick 的封面全 URL 完全一致（uniqueFull=1），
 *  这里再按路径兜一层，双保险。 */
let lastPreviewCoverKey = "";
function syncPreviewThumb(preview) {
  const img = $("previewThumb");
  if (!img) return;
  const url = (preview && preview.cover) || "";
  if (!url) { img.hidden = true; lastPreviewCoverKey = ""; return; }
  let key = url;
  try { key = new URL(url).pathname || url; } catch (_) { /* 非法 URL 就比全串 */ }
  if (key === lastPreviewCoverKey) return;   // 同一张图，不碰 DOM
  lastPreviewCoverKey = key;
  img.hidden = false;
  img.addEventListener("error", () => { img.hidden = true; }, { once: true });
  img.src = url;
}

function showEmpty(text) {
  $("secCreators").style.display = "none";
  $("secPreview").style.display = "none";
  $("secNone").style.display = "";
  $("noneText").textContent = text;
}

// ── 待下载清单区（购物车） ────────────────────────────────────────

async function loadQueueAndRender() {
  const resp = await chrome.runtime.sendMessage({ type: "queueList" });
  if (!resp || !resp.ok) return;
  queueItems = resp.items || [];
  renderQueueList();
  const qToggle = $("btnQueueToggleDone");
  if (qToggle) qToggle.disabled = !queueItems.length;
}

function renderQueueList() {
  const doneN = queueItems.filter(it => queueItemStatus(it).key === "done").length;
  const visN = hideDone ? queueItems.length - doneN : queueItems.length;
  $("queueCount").textContent = hideDone && doneN
    ? `${visN} 个作品（已隐藏 ${doneN} 个已下过）`
    : `${queueItems.length} 个作品`;
  const list = $("queueList");
  const secQ = $("secQueue");
  if (!queueItems.length) {
    secQ.style.display = "none";
    list.textContent = "";
    lastQueueSig = "";
    return;
  }
  secQ.style.display = "";

  // ── 内容没变就不重建（每 2s tick 重建整列 = 用户看到的闪烁）──
  const sig = queueSignature();
  if (sig === lastQueueSig && list.children.length) {
    syncQueueBusyBtns();
    return;
  }
  lastQueueSig = sig;

  // 用 DocumentFragment 一次性替换，避免逐个 append 触发多次布局
  const frag = document.createDocumentFragment();
  const kindMap = { video: "视频", note: "图文", live_photo: "实况照片" };
  for (const it of queueItems) {
    const item = document.createElement("div");
    item.className = "qitem" + (hideDone && queueItemStatus(it).key === "done" ? " done-hidden" : "");
    item.dataset.awemeId = it.awemeId;
    const label = it.title || (it.kind === "note" ? "图文作品" : "视频作品") || "作品";
    const st = queueItemStatus(it);
    const busy = queueBusy.has(it.awemeId);
    const canDownload = !busy && st.key !== "running" && itemDownloadable(it);
    item.innerHTML =
      `<img class="qthumb" data-thumb src="${escapeHtml(it.cover || "")}" alt=""${it.cover ? "" : " hidden"}>` +
      `<span class="qt" title="${escapeHtml(label)}">${escapeHtml(label)}</span>` +
      `<span class="qs ${st.key}">${escapeHtml(st.label)}</span>` +
      `<span class="qk">${kindMap[it.kind] || "作品"}</span>` +
      `<button class="qdl" data-id="${escapeHtml(it.awemeId)}"${canDownload ? "" : " disabled"}>` +
        `${busy ? "提交中" : (st.key === "done" ? "重新下载" : "下载")}</button>` +
      `<button class="qrm" data-id="${escapeHtml(it.awemeId)}">✕</button>`;
    const thumb = item.querySelector("img.qthumb");
    if (thumb) {
      // 加载失败退化成占位（隐藏），不阻塞清单
      thumb.addEventListener("error", () => { thumb.hidden = true; });
    }
    item.querySelector(".qdl").addEventListener("click", (ev) => {
      downloadQueueItem(ev.currentTarget.dataset.id);
    });
    item.querySelector(".qrm").addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const resp = await chrome.runtime.sendMessage({
        type: "queueRemove", awemeId: btn.dataset.id,
      });
      if (resp && resp.ok) await loadQueueAndRender();
    });
    frag.appendChild(item);
  }
  list.textContent = "";
  list.appendChild(frag);
}

/** 清单内容签名：任一项的 id/标题/封面/类型/状态变化都会变，用于判断是否要重建 DOM。
 *  hideDone 也必须进签名——行的 done-hidden 类是按它算的。
 *  漏了它的后果（真机问题4，2026-12-05）：点「显示/隐藏已下过」时
 *  queueItems 没变 → sig 没变 → renderQueueList 提前 return → 行的显隐永远不更新，
 *  用户看到的是「按钮点了没反应，某个作品一直挂着已下载」。
 */
function queueSignature() {
  const head = hideDone ? "hide:1" : "hide:0";
  return head + "\n" + queueItems.map((it) => {
    const st = queueItemStatus(it);
    return [it.awemeId, it.title || "", it.cover || "", it.kind || "", st.key].join("|");
  }).join("\n");
}

/** 只同步「提交中/已下过」的按钮态，不重建整列（提交期间用）。 */
function syncQueueBusyBtns() {
  for (const el of $("queueList").querySelectorAll(".qitem")) {
    const id = el.dataset.awemeId;
    const btn = el.querySelector(".qdl");
    if (!btn || !id) continue;
    const busy = queueBusy.has(id);
    const it = queueItems.find((q) => q.awemeId === id);
    const st = it ? queueItemStatus(it) : { key: "none" };
    let wantText = st.key === "done" ? "重新下载" : "下载";
    if (busy) wantText = "提交中";
    const wantDisabled = busy || st.key === "running" || !(it && itemDownloadable(it));
    if (btn.textContent !== wantText) btn.textContent = wantText;
    if (btn.disabled !== wantDisabled) btn.disabled = wantDisabled;
  }
}

/** 该项当前能不能点下载：提交中不能；服务不可用时只有图文（有直链可浏览器直下）能点。 */
function itemDownloadable(it) {
  if (!it) return false;
  if (serviceOk) return true;
  return it.kind === "note" && Array.isArray(it.imageUrls) && it.imageUrls.length > 0;
}

/** 单项下载（清单里每一项各自的「下载」按钮）。
 *  提交后该项独立轮询到终态，不阻塞其他项（S1 + R2）。 */
async function downloadQueueItem(awemeId) {
  const it = queueItems.find((q) => q.awemeId === awemeId);
  if (!it) return;
  if (queueBusy.has(awemeId)) return;
  if (!it.url) {
    showResult($("queueResult"), "这一项缺少作品链接，可能识别不完整，先在页面上重新悬停一下", "err");
    return;
  }
  queueBusy.add(awemeId);
  renderQueueList();
  try {
    const sub = await chrome.runtime.sendMessage({
      type: "submitDownload",
      input: it.url,
      label: it.title || undefined,
      opts: {
        skip_existing: true,
        merge_motion_photo: true,
        imageUrls: it.imageUrls || [],
      },
    });
    if (!sub || !sub.ok) throw new Error(sub && sub.error || "提交失败");
    // B 兜底：服务不可用 → 浏览器直下，无任务可轮询
    if (sub.task && sub.task.direct) {
      const n = sub.task.count || 0;
      const fail = sub.task.failed || 0;
      showResult($("queueResult"),
        fail === 0 ? `已用浏览器下载 ${n} 张图片（服务未启动）`
                   : `已用浏览器下载 ${n - fail} 张，${fail} 张失败`,
        fail === 0 ? "ok" : "err");
      queueBusy.delete(awemeId);
      await refreshTasksAndQueue();
      return;
    }
    const taskId = sub.task.task_id;
    const label = it.title || "作品";
    showResult($("queueResult"), `「${label}」已提交，正在下载…`, "");
    // 该项独立轮询：其他项的轮询不受影响
    startPoll(
      taskId,
      () => { refreshTasksAndQueue(); },
      (t, err) => {
        queueBusy.delete(awemeId);
        if (err) {
          showResult($("queueResult"), `「${label}」失败：${err}`, "err");
        } else if (t && t.status === "done") {
          showResult($("queueResult"), `「${label}」下载完成`, "ok");
        } else if (t) {
          showResult($("queueResult"), `「${label}」${statusLabel(t.status)}`, "");
        }
        refreshTasksAndQueue();
      }
    );
  } catch (e) {
    queueBusy.delete(awemeId);
    showResult($("queueResult"), `提交失败：${e.message}`, "err");
    renderQueueList();
  }
}

/** 任务表 + 清单一起刷新（清单项状态徽标依赖任务表）。 */
async function refreshTasksAndQueue() {
  await loadTaskRows();
  await loadQueueAndRender();
}

// ── 最近下载区（任务登记 + 重试） ────────────────────────────────

/** 把「最近下载」列表渲染成任务条：进行中显示进度+暂停，暂停显示继续，终态显示重试。 */
function renderTaskList(tasks) {
  if (!tasks || !tasks.length) { secTasks.style.display = "none"; return; }
  const active = tasks.filter((t) => ["queued", "running", "paused"].includes(t.status));
  if (tasks.length) secTasks.style.display = "";
  taskList.textContent = "";
  for (const t of tasks.slice(0, 5)) {
    const item = document.createElement("div");
    item.className = "task-item";
    const label = t.label || "下载任务";
    // 暂停/继续只对批量任务有意义（单作品没走 download_queue，暂停是假的）
    const isBatch = t.kind === "douyin_creator";
    const canPause = isBatch && ["queued", "running"].includes(t.status);
    const canResume = isBatch && t.status === "paused";
    const canRetry = ["failed", "cancelled"].includes(t.status) && t.input;
    let actionBtn = "";
    if (canPause) {
      actionBtn = `<button class="retry ghost" data-act="pause" data-task="${t.taskId}">暂停</button>`;
    } else if (canResume) {
      actionBtn = `<button class="retry ghost" data-act="resume" data-task="${t.taskId}">继续</button>`;
    } else if (canRetry) {
      actionBtn = `<button class="retry ghost" data-act="retry" data-task="${t.taskId}">重试</button>`;
    }
    item.innerHTML =
      `<div class="t2">${escapeHtml(label)}</div>` +
      `<div class="row2">` +
      `<span class="st">${statusLabel(t.status)}${t.summary ? " · " + escapeHtml(String(t.summary).slice(0, 40)) : ""}</span>` +
      actionBtn +
      `</div>` +
      (["queued", "running", "paused"].includes(t.status)
        ? `<div class="mini${t.status === "paused" ? " paused" : ""}"><span style="width:${Math.round((t.progress || 0) * 100)}%"></span></div>`
        : t.status === "done"
          ? `<div class="mini ok"><span style="width:100%"></span></div>`
          : `<div class="mini err"><span style="width:100%"></span></div>`);
    // 事件绑定
    const actBtn = item.querySelector(".retry");
    actBtn?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const act = btn.dataset.act;
      btn.disabled = true;
      if (act === "retry") {
        const resp = await chrome.runtime.sendMessage({ type: "retryTask", taskId: btn.dataset.task });
        if (resp && resp.ok) {
          btn.textContent = "已提交";
          loadTasksAndRender();
        } else {
          btn.textContent = "失败";
          btn.disabled = false;
        }
        return;
      }
      const msgType = act === "pause" ? "pauseTask" : "resumeTask";
      const resp = await chrome.runtime.sendMessage({ type: msgType, taskId: btn.dataset.task });
      if (resp && resp.ok && resp.status !== "unsupported") {
        btn.textContent = act === "pause" ? "已暂停" : "已恢复";
        loadTasksAndRender();
      } else {
        // unsupported：单作品不支持暂停，给出明确提示而不是静默失败
        btn.textContent = resp && resp.status === "unsupported" ? "不支持" : "失败";
        btn.disabled = false;
      }
    });
    taskList.appendChild(item);
  }
}

function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

async function loadTasksAndRender() {
  const resp = await chrome.runtime.sendMessage({ type: "getTasks" });
  if (resp && resp.ok) {
    taskRows = resp.tasks || [];
    renderTaskList(taskRows);
    // 任务表变了，清单项状态也要跟着刷新
    if (queueItems.length) renderQueueList();
  }
}

/** 按 URL 在任务表里查某项的最新状态：done/running/failed/未下载 */
function queueItemStatus(it) {
  const matches = taskRows.filter((t) => t.input === it.url);
  if (!matches.length) return { key: "none", label: "未下载" };
  // 任一在跑 → 下载中；否则取最新一条的终态
  if (matches.some((t) => ["queued", "running"].includes(t.status))) {
    return { key: "running", label: "下载中" };
  }
  const latest = matches.sort((a, b) => (b.createdAt || 0) - (a.createdAt || 0))[0];
  if (latest.status === "paused") return { key: "paused", label: "已暂停" };
  if (latest.status === "done") return { key: "done", label: "已下过 ✓" };
  if (["failed", "cancelled", "error"].includes(latest.status)) {
    return { key: "failed", label: "下载失败" };
  }
  return { key: "none", label: "未下载" };
}

// ── 任务提交与轮询 ────────────────────────────────────────────────

/** 轮询一个任务到终态。按 taskId 各自一条定时器——多处同时下载互不干扰（S1）。
 *  同 taskId 重复调用会先停掉旧的，不会叠加。 */
function startPoll(taskId, onUpdate, onDone, pollPath) {
  stopPoll(taskId);
  const timer = setInterval(async () => {
    const resp = await chrome.runtime.sendMessage({ type: "queryTask", taskId, pollPath });
    if (!resp || !resp.ok) {
      stopPoll(taskId);
      onDone(null, resp && resp.error);
      return;
    }
    const t = resp.task;
    onUpdate(t);
    if (["done", "failed", "cancelled", "error"].includes(t.status)) {
      stopPoll(taskId);
      onDone(t, null);
    }
  }, 2500);
  pollTimers.set(taskId, timer);
}

/** 停掉某任务（或全部）的轮询。 */
function stopPoll(taskId) {
  if (taskId === undefined) {
    for (const t of pollTimers.values()) clearInterval(t);
    pollTimers.clear();
    return;
  }
  const t = pollTimers.get(taskId);
  if (t) { clearInterval(t); pollTimers.delete(taskId); }
}

/** 进度容器是空 div，首次用之前先补出文字行 + 进度条骨架。 */
function ensureProgressDom(el) {
  if (!el || el.querySelector(".bar > span")) return;
  el.innerHTML = '<div class="ptext2"></div><div class="bar"><span></span></div>';
}

function renderProgress(el, task) {
  ensureProgressDom(el);
  const pct = Math.round((task.progress || 0) * 100);
  el.querySelector(".bar > span").style.width = `${pct}%`;
  const extra =
    (task.status === "running" && task.summary) ? ` · ${task.summary}` : "";
  el.querySelector(".ptext2").textContent =
    `${statusLabel(task.status)}${extra}`;
  el.style.display = "";
}

function statusLabel(s) {
  return { queued: "排队中", running: "下载中", paused: "已暂停", done: "完成", failed: "失败",
           cancelled: "已取消", error: "出错" }[s] || s;
}

function formatResult(task) {
  if (task.status === "done") {
    // 展示保存位置：优先 outputDirs（批量/单作品都有），再 paths
    const dirs = (task.outputDirs || []).map((d) => d).join("\n");
    if (dirs) {
      const head = task.summary ? task.summary + "\n" : "";
      return { text: `${head}已保存到：\n${dirs}`, cls: "ok" };
    }
    if (task.summary) return { text: task.summary, cls: "ok" };
    if (task.paths && task.paths.length) {
      return { text: `已保存：\n${task.paths.map((p) => "  " + p).join("\n")}`, cls: "ok" };
    }
    return { text: "完成", cls: "ok" };
  }
  if (task.status === "failed" || task.status === "error") {
    const errs = (task.errors || []).map((e) => e.error || JSON.stringify(e)).join("；");
    return { text: `失败：${errs || task.summary || "未知错误"}`, cls: "err" };
  }
  if (task.status === "cancelled") return { text: "已取消", cls: "" };
  return { text: task.summary || "进行中…", cls: "" };
}

// ── 事件绑定 ──────────────────────────────────────────────────────

/** 读取当前活动标签页状态；失败返回 null。 */
async function getActiveState() {
  const tab = (await chrome.tabs.query({ active: true, currentWindow: true }))[0];
  const resp = await chrome.runtime.sendMessage({
    type: "getTabState", tabId: tab && tab.id,
  });
  return (resp && resp.state) || null;
}

function showResult(el, text, cls = "") {
  el.textContent = text;
  el.className = "result " + cls;
}

$("btnBatch").addEventListener("click", async () => {
  const st = await getActiveState();
  const page = st && st.page;
  if (!page || page.type !== "creator" || !page.secUid) {
    showResult($("batchResult"), "未识别到作者主页，请先打开某个作者的抖音主页", "err");
    return;
  }
  const input = `https://www.douyin.com/user/${page.secUid}`;

  $("btnBatch").disabled = true;
  $("batchProgress").style.display = "";
  ensureProgressDom($("batchProgress"));
  $("batchProgress").querySelector(".bar > span").style.width = "0%";
  $("batchResult").textContent = "";

  try {
    const sub = await chrome.runtime.sendMessage({
      type: "submitDownload", input, opts: { skip_existing: true, merge_motion_photo: true },
    });
    if (!sub || !sub.ok) throw new Error(sub && sub.error || "提交失败");
    const taskId = sub.task.task_id;

    startPoll(
      taskId,
      (t) => renderProgress($("batchProgress"), t),
      (t, err) => {
        applyServiceGate();
        loadTasksAndRender();
        if (err) {
          showResult($("batchResult"), `失败：${err}`, "err");
          return;
        }
        const r = formatResult(t);
        showResult($("batchResult"), r.text, r.cls);
      }
    );
  } catch (e) {
    applyServiceGate();
    showResult($("batchResult"), `失败：${e.message}`, "err");
  }
});

$("btnDownload").addEventListener("click", async () => {
  const st = await getActiveState();
  const preview = st && st.preview;
  if (!preview || !preview.awemeId) {
    showResult($("workResult"), "还没有预览到作品，请先把鼠标移到某个作品卡片上", "err");
    return;
  }

  $("btnDownload").disabled = true;
  $("workProgress").style.display = "";
  ensureProgressDom($("workProgress"));
  $("workProgress").querySelector(".bar > span").style.width = "0%";
  $("workResult").textContent = "";

  try {
    const sub = await chrome.runtime.sendMessage({
      type: "submitDownload", input: preview.url,
      opts: { skip_existing: true, merge_motion_photo: true, imageUrls: st.imageUrls || [] },
    });
    if (!sub || !sub.ok) throw new Error(sub && sub.error || "提交失败");
    // B 兜底：服务不可用时浏览器直下（direct），无真实任务可轮询，直接收尾
    if (sub.task && sub.task.direct) {
      applyServiceGate();
      loadTasksAndRender();
      const t = sub.task;
      const n = t.count || 0;
      const fail = t.failed || 0;
      showResult(
        $("workResult"),
        fail === 0
          ? `已用浏览器下载 ${n} 张图片（服务未启动）`
          : `已用浏览器下载 ${n - fail} 张，${fail} 张失败`,
        fail === 0 ? "ok" : "err"
      );
      return;
    }
    const taskId = sub.task.task_id;

    startPoll(
      taskId,
      (t) => renderProgress($("workProgress"), t),
      (t, err) => {
        applyServiceGate();
        loadTasksAndRender();
        if (err) {
          showResult($("workResult"), `失败：${err}`, "err");
          return;
        }
        const r = formatResult(t);
        showResult($("workResult"), r.text, r.cls);
      }
    );
  } catch (e) {
    applyServiceGate();
    showResult($("workResult"), `失败：${e.message}`, "err");
  }
});

/** 「加入待下载」：把当前预览作品显式加入清单（不直接下载）。
 *  只在播放页/弹层预览卡显示；主页悬停不出预览卡，所以此处不碰主页。 */
$("btnQueuePreview").addEventListener("click", async () => {
  const st = await getActiveState();
  const preview = st && st.preview;
  if (!preview || !preview.awemeId) {
    showResult($("workResult"), "还没有预览到作品，请先把鼠标移到某个作品卡片上", "err");
    return;
  }

  const btn = $("btnQueuePreview");
  const wasText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "加入中…";

  try {
    const resp = await chrome.runtime.sendMessage({
      type: "queueAdd",
      item: {
        awemeId: preview.awemeId,
        url: preview.url || "",
        kind: preview.kind || "",
        title: preview.title || "",
        cover: preview.cover || "",
        authorSecUid: preview.authorSecUid || "",
        imageUrls: Array.isArray(st && st.imageUrls) ? st.imageUrls.slice(0, 50) : [],
      },
    });
    if (!resp || !resp.ok) throw new Error(resp && resp.error || "加入失败");
    btn.textContent = "已加入";
    btn.disabled = false;
    setTimeout(() => { btn.textContent = wasText; }, 1500);
    await loadQueueAndRender();
  } catch (e) {
    btn.textContent = wasText;
    btn.disabled = false;
    showResult($("workResult"), `加入失败：${e.message}`, "err");
  }
});

// ── 已选作品列表事件 ──────────────────────────────────────────────

$("btnQueueToggleDone").addEventListener("click", async () => {
  hideDone = !hideDone;
  const btn = $("btnQueueToggleDone");
  btn.textContent = hideDone ? "显示已下过" : "隐藏已下过";
  renderQueueList();
});

$("btnQueueClear").addEventListener("click", async () => {
  const resp = await chrome.runtime.sendMessage({ type: "queueClear" });
  if (resp && resp.ok) await loadQueueAndRender();
});

// ── 通用面板：智能下载按钮 ────────────────────────────────────────
async function handleDownload(btn, resultId, siteType) {
  const st = await getActiveState();
  if (!st || !st.page) {
    showResult($(resultId), "读不到当前页面，请刷新扩展后重试", "err");
    return;
  }
  const result = $(resultId);
  btn.disabled = true;
  const wasText = btn.textContent;
  btn.textContent = "提交中…";
  result.textContent = "";
  result.className = "result";

  try {
    const sub = await chrome.runtime.sendMessage({
      type: "smartDownload",
      page: st.page,
      siteType,
      items: genericItems,
      music: st.music || null,
      hint: { url: st.page.url || "", quality: readVideoQuality(siteType) },
    });
    if (!sub || !sub.ok) throw new Error((sub && sub.error) || "提交失败");
    const t = sub.task || {};
    if (t.direct) {
      showResult(result, "已用浏览器直接下载，无需启动客户端", "ok");
    } else {
      const extra = t.fallbackFrom ? `（${t.fallbackFrom}）` : "";
      showResult(result, `已提交${t.kind === "music" ? "音乐入库" : "下载"}任务，完成后会通知你${extra}`, "ok");
      const taskId = t.task_id;
      if (taskId) {
        startPoll(taskId,
          () => {},
          (task, err) => {
            if (err) showResult(result, `失败：${err}`, "err");
            else showResult(result, t.kind === "music" ? "音乐已入库" : "下载完成", "ok");
          }, t.pollPath);
      }
    }
  } catch (e) {
    showResult(result, `失败：${e.message}`, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = wasText;
  }
}

$("btnVideoDownload").addEventListener("click", (ev) => handleDownload(ev.currentTarget, "videoResult", "video"));
$("btnMusicDownload").addEventListener("click", (ev) => handleDownload(ev.currentTarget, "musicResult", "music"));
$("btnGenDownload").addEventListener("click", (ev) => handleDownload(ev.currentTarget, "genResult", "generic"));

init();

// ── 实时刷新 ──────────────────────────────────────────────────────
// popup 打开期间，content 每次悬停/切页上报，background 会广播；
// 这里收到就重新渲染，让「最近预览」跟着光标实时变化（不用关掉重开）。
chrome.runtime.onMessage.addListener((msg) => {
  if (msg && msg.type === "tabStateChanged") {
    const tab = msg.state || null;
    if (tab && tab.page) renderState(tab);
    // 唯一自动入列入口：主页悬停停够 2 秒（hoverdwell）→ 立刻刷列表。
    // 打开作品页/切全屏播放不再自动入列，所以这里不按 preview 变化刷。
    // cover = 播放页封面迟到补写，若该项已在清单里则刷新缩略图。
    if (tab && (tab.reason === "hoverdwell" || tab.reason === "cover")) {
      loadQueueAndRender();
    }
  }
});