// DownloadKit 下载助手 — Service Worker
// 职责：
//  1. 发现/探测本机 DownloadKit 服务（127.0.0.1:8765~8800）
//  2. 中转 content.js 的页面状态到 popup（最近预览/作者主页）
//  3. 调统一任务接口：单作品下载、作者全部作品批量下载
//  4. 轮询任务状态，把结果给 popup 展示
//
// MV3 说明：SW 会被浏览器随时回收；任务提交后状态在服务端，
// 每次 popup/消息唤醒时重新拉取，不依赖 SW 常驻（PLAN 1.1-4）。

"use strict";

// ── Native Host 握手（开机引导 / 插件连接状态识别）─────────────────
// MV3 的 service worker 不能直接操作本地文件，只能借已注册的 native host
// 给桌面端留一条「本浏览器已启用插件」的标记：
//   bridge_host 收到 hello 后写 ~/.downloadkit/plugin_connected.json
//   桌面端 GET /api/plugin/status 读到 connected=true，开机引导就不再打扰。
// 每个浏览器会话最多发一次（storage.session 在浏览器关闭后清空），
// host 未安装时静默失败，不影响插件原有下载功能。
const HELLO_SESSION_KEY = "dk_native_hello_sent_at";
const HELLO_INTERVAL_MS = 6 * 60 * 60 * 1000;

function sendNativeHello() {
  try {
    const port = chrome.runtime.connectNative("com.downloadkit.bridge");
    const manifest = (chrome.runtime.getManifest && chrome.runtime.getManifest()) || {};
    const ua = (typeof navigator !== "undefined" && navigator.userAgent) || "";
    const timer = setTimeout(function() {
      try { port.disconnect(); } catch (_) {}
    }, 3000);
    port.onMessage.addListener(function(msg) {
      if (msg && msg.kind === "hello") {
        clearTimeout(timer);
        try { port.disconnect(); } catch (_) {}
      }
    });
    port.onDisconnect.addListener(function() {
      clearTimeout(timer);
      // 读取 lastError，避免 Chrome 控制台报 Unchecked runtime.lastError
      void (chrome.runtime.lastError);
    });
    port.postMessage({ type: "hello", v: String(manifest.version || ""), ua: ua });
  } catch (_) { /* host 未安装时静默 */ }
}

async function notifyNativeHello(force) {
  try {
    if (chrome.storage && chrome.storage.session) {
      const got = await chrome.storage.session.get(HELLO_SESSION_KEY);
      const last = Number(got && got[HELLO_SESSION_KEY]) || 0;
      if (!force && last && Date.now() - last < HELLO_INTERVAL_MS) return;
      await chrome.storage.session.set({ [HELLO_SESSION_KEY]: Date.now() });
    }
  } catch (_) { /* 旧浏览器没有 storage.session 时照常发送 */ }
  sendNativeHello();
}

notifyNativeHello(false);
if (chrome.runtime.onInstalled && chrome.runtime.onInstalled.addListener) {
  chrome.runtime.onInstalled.addListener(function() { notifyNativeHello(true); });
}

// ── 服务发现 ──────────────────────────────────────────────────────

const PORTS = [];
for (let p = 8765; p <= 8800; p++) PORTS.push(p);
const TIMEOUT_MS = 2000;

/** 探测本地 DownloadKit 服务，返回 {url, port} 或 null。
 *  用 /openapi.json 作健康检查（固定存在、无副作用）。
 *  结果缓存 30 秒：避免每次动作都盲扫 36 个端口（服务没开时最坏 72 秒卡顿）。
 */
let _svcCache = null;      // { url, port }
let _svcCacheAt = 0;
const SVC_CACHE_MS = 30000;
function clearServiceCache() { _svcCache = null; _svcCacheAt = 0; }

async function findService() {
  if (_svcCache && Date.now() - _svcCacheAt < SVC_CACHE_MS) return _svcCache;
  for (const port of PORTS) {
    const url = `http://127.0.0.1:${port}`;
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
      const resp = await fetch(`${url}/openapi.json`, { signal: ctrl.signal });
      clearTimeout(timer);
      if (resp.ok) {
        _svcCache = { url, port };
        _svcCacheAt = Date.now();
        return _svcCache;
      }
    } catch (_) { /* 端口没服务，试下一个 */ }
  }
  return null;
}

// ── 后台服务自动启动（native messaging host） ────────────────────────
// 浏览器里跑的是 MV3 service worker，不能直接新建进程，只能找本机注册的
// native host 帮忙：host 是独立小进程，能启动 run.py --headless 后台服务。
// host 未安装/失败时静默降级（UI 保持现状，仍显示「服务未启动」）。

/** 服务不可用时，尝试经 native host 拉起后台服务。返回 true=已拉起/已就绪。 */
let _launching = null; // 进行中的启动 Promise（去重）
async function ensureService() {
  if (await findService()) return true;
  if (_launching) return _launching;
  let port = null;
  try {
    port = await chrome.runtime.connectNative("com.downloadkit.bridge");
  } catch (_) { return false; } // host 未安装
  _launching = new Promise((resolve) => {
    const timer = setTimeout(() => {
      try { port.disconnect(); } catch (_) {}
      resolve(false);
    }, 8000);
    port.onMessage.addListener((msg) => {
      if (msg && msg.ok) {
        clearTimeout(timer);
        try { port.disconnect(); } catch (_) {}
        // host 已把服务拉起，等端口就绪（读服务本身，不依赖 host 结论）
        (async () => {
          for (let i = 0; i < 20; i++) {
            if (await findService()) break;
            await new Promise((r) => setTimeout(r, 500));
          }
          resolve(!!(await findService()));
        })();
      }
    });
    port.onDisconnect.addListener(() => {
      clearTimeout(timer);
      findService().then((s) => resolve(!!s));
    });
    port.postMessage({ type: "launch" });
  }).finally(() => { _launching = null; });
  return _launching;
}

// ── 与 content.js 中转 ────────────────────────────────────────────

// 每个标签页最近一次上报的状态；popup 打开时据此渲染
const tabStates = new Map(); // tabId -> {page, creator, preview, ts}

// ── 媒体嗅探（猫爪式，v0.5.0）─────────────────────────────────────
// MV3 的 webRequest 能观察 URL/响应头（读不到 body，够用）。
// 按 tabId 归集命中的媒体请求；popup/下载时与 content 上报的 DOM 媒体合并去重。
const MEDIA_EXTS = /\.(m3u8|mpd|mp4|m4s|ts|flv|webm|mkv|mp3|m4a|aac|flac|ogg|wav|opus)(\?|$)/i;
const MEDIA_MIMES = /^(video|audio)\//i;
const MAX_SNIFFED = 40;
const SNIFF_TTL_MS = 5 * 60 * 1000; // 5 分钟内的流算新鲜（签名类地址会过期）
const sniffed = new Map(); // tabId -> Map<url, {url, mediaKind, mime, ts, from:'sniff'}>

/** 记录一条媒体请求。 */
function noteMedia(tabId, url, mime) {
  if (tabId == null || tabId < 0 || !url || !/^https?:/.test(url)) return;
  const isSeg = /\.m3u8|\.mpd/i.test(url);
  let isMedia = isSeg || MEDIA_EXTS.test(url) || MEDIA_MIMES.test(mime || "");
  if (!isMedia) return;
  let m = sniffed.get(tabId);
  if (!m) { m = new Map(); sniffed.set(tabId, m); }
  const mediaKind = /^audio\//i.test(mime || "") || /\.(mp3|m4a|aac|flac|ogg|wav|opus)(\?|$)/i.test(url)
    ? "audio" : (isSeg ? "stream" : "video");
  m.set(url, { url, mediaKind, mime: mime || "", ts: Date.now(), from: "sniff" });
  if (m.size > MAX_SNIFFED) {
    const oldest = m.keys().next().value;
    m.delete(oldest);
  }
}

chrome.webRequest.onHeadersReceived.addListener(
  (d) => {
    const ct = (d.responseHeaders || []).find((h) => h.name.toLowerCase() === "content-type");
    noteMedia(d.tabId, d.url, ct ? ct.value : "");
  },
  { urls: ["<all_urls>"] },
  ["responseHeaders"]
);

/** 取某 tab 当前嗅探到的新鲜媒体（给下载/UI 用）。 */
function getSniffed(tabId) {
  const m = sniffed.get(tabId);
  if (!m) return [];
  const now = Date.now();
  const out = [];
  for (const [url, rec] of m) {
    if (now - rec.ts > SNIFF_TTL_MS) { m.delete(url); continue; }
    out.push(rec);
  }
  return out;
}

// 标签页关闭时清理嗅探缓存
chrome.tabs.onRemoved.addListener((tabId) => { sniffed.delete(tabId); });

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!sender.tab || sender.tab.id === undefined) return;
  if (msg && msg.type === "pageState") {
    tabStates.set(sender.tab.id, msg);
    // 只保留最近 50 个标签页状态，防止无限膨胀
    if (tabStates.size > 50) {
      const oldest = tabStates.keys().next().value;
      tabStates.delete(oldest);
    }
    // 入列判定（v0.4.1 收窄）：**只有 hoverdwell 自动入列**。
    //   hoverdwell = content 确认鼠标在主页卡片上停够 2 秒 → 入列（唯一自动入口）
    //   其余 reason 一律只更新预览显示，不动清单：
    //     auto/init/modal-meta = 打开单作品页/切全屏播放/弹层 → 用户是"看"，不是"要存"
    //     preview/tick = 悬停中间态/定时心跳
    //   用户诉求：播放页看过的视频不要自动塞进待下载列表；
    //   想存的话播放页预览卡上有「加入待下载」按钮，走 queueAdd 显式加。
    if (msg.preview && msg.preview.awemeId) {
      if (msg.reason === "hoverdwell") {
        // 带上直链缓存，B 兜底（服务不可用时浏览器直下图片）才拿得到图
        const withImgs = { ...msg.preview, imageUrls: msg.imageUrls || [] };
        queueAutoAdd(withImgs).catch(() => {});
      } else {
        // 已入列项封面迟到时补一次（全屏页封面常晚 1~2 秒渲染，S3）
        backfillQueueCover(msg.preview).catch(() => {});
      }
    }
    // 主动广播新状态给已打开的 popup（悬停/切页实时刷新）
    try {
      chrome.runtime.sendMessage({ type: "tabStateChanged", tabId: sender.tab.id, state: msg })
        .catch(() => {}); // popup 未打开时忽略
    } catch (_) { /* ignore */ }
  }
});

// 标签页关闭时清状态
chrome.tabs.onRemoved.addListener((tabId) => {
  tabStates.delete(tabId);
});

/** popup 查询当前标签页状态。 */
async function getStateForTab(senderTabId) {
  const tabId = senderTabId;
  let fresh = null;
  if (tabId !== undefined) {
    try {
      const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      const active = tabs[0];
      if (active && active.id === tabId) {
        fresh = await requestTabState(tabId);
        if (!fresh) {
          // content script 可能没注入（扩展重载前就开着的旧标签页 / 动态站点）
          // → 动态注入一次再问，避免「完全检测不到」。
          if (await injectContentScripts(tabId)) {
            await new Promise((r) => setTimeout(r, 400));
            fresh = await requestTabState(tabId);
          }
        }
      }
    } catch (_) { /* content 脚本未注入/页面未加载，用缓存 */ }
  }
  // 合并 fresh 与缓存：fresh 优先，缺的字段（如 creator）用缓存补
  const cache = tabStates.get(tabId) || null;
  if (fresh && cache) return { ...cache, ...fresh };
  if (fresh) return fresh;
  return cache || { page: null, creator: null, preview: null };
}

/** 向标签页要当前状态；没注入 content script 时返回 null（不抛）。 */
async function requestTabState(tabId) {
  try {
    const resp = await chrome.tabs.sendMessage(tabId, { type: "getState" });
    return resp || null;
  } catch (_) { return null; }
}

/** 动态注入三个脚本（仅当标签页里还没有时）。返回是否注入成功。 */
async function injectContentScripts(tabId) {
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ["platform-detect.js", "generic-adapter.js", "content.js"],
    });
    return true;
  } catch (_) { return false; }
}

// ── 任务编排 ──────────────────────────────────────────────────────

/**
 * 提交下载任务（单作品 / 作者批量）。
 * @param {string} input 作品 URL 或作者主页 URL 或分享文本
 * @param {object} opts  {skip_existing?, place_music?, merge_motion_photo?}
 * @returns {Promise<{taskId:string, kind:string, status:string}>}
 */
async function submitDownload(input, opts = {}) {
  const body = {
    input,
    kind: "auto",
    options: {
      skip_existing: opts.skip_existing ?? true,
      place_music: opts.place_music ?? false,
    },
  };
  if (opts.merge_motion_photo !== undefined) {
    body.options.merge_motion_photo = opts.merge_motion_photo;
  }

  const got = await fetchServiceApi("/api/agent/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!got) {
    // B 兜底：服务彻底不可用（host 未装/拉起失败）时，图文作品若有直链，
    // 直接在浏览器里下载（chrome.downloads）；视频没有直链必须靠服务。
    if (opts.imageUrls && opts.imageUrls.length) {
      return downloadImagesDirect(opts.imageUrls, opts);
    }
    throw new Error("DownloadKit 服务未启动，请先打开 DownloadKit");
  }
  const resp = got.resp;
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`任务提交失败 HTTP ${resp.status}: ${text.slice(0, 200)}`);
  }
  const data = await resp.json();
  if (!data.task_id) throw new Error("服务未返回任务 ID");
  return data;
}

// ── 自动双模式路由（v0.5.0）─────────────────────────────────────
// 规则（无开关，全自动）：
//   1. 音乐平台 → client（轻量给不了命名/歌词/封面/入库）
//   2. 分片流(m3u8/mpd) → client（浏览器只下到索引文件）
//   3. 完整文件直链(mp4/mp3/m4a/...) → light（浏览器直下，秒下）
//   4. 拿不准 → client（兜底，绝不给用户废文件）
//   5. light 下载失败/异常小 → 自动转 client 重下

const DIRECT_EXTS = /\.(mp4|mp3|m4a|aac|flac|ogg|wav|opus|webm|mkv)(\?|$)/i;
const STREAM_EXTS = /\.(m3u8|mpd)(\?|$)/i;
const MUSIC_PLATFORMS = ["netease", "kugou", "kuwo", "qqmusic", "migu", "music"];
// 有后端专门解析器的视频站：必须传页面地址（BV/VID），传 CDN 流地址会让解析器认不出
const PARSE_PLATFORMS = ["bilibili", "youtube", "xiaohongshu", "ixigua", "acfun", "youku", "iqiyi", "weibo"];

/** 决定下载模式。@returns {{mode:'light'|'client', reason:string, item:object|null}} */
function decideMode(page, items) {
  const p = (page && page.platform) || "generic";
  if (MUSIC_PLATFORMS.includes(p)) {
    return { mode: "client", reason: "music", item: null };
  }
  // 有专门解析器的视频站（B站/YouTube/小红书…）：强制走客户端按页面地址解析，
  // 不走 light（分片/防盗链会让浏览器直下拿到废文件），也不把 CDN 流当解析目标。
  if (PARSE_PLATFORMS.includes(p)) {
    return { mode: "client", reason: "platform-parser", item: null };
  }
  if (!items || !items.length) return { mode: "client", reason: "no-media", item: null };
  // 有分片流优先（选第一个流）；否则找直链
  const stream = items.find((i) => STREAM_EXTS.test(i.url) || i.mediaKind === "stream");
  if (stream) return { mode: "client", reason: "stream", item: stream };
  const direct = items.find((i) => DIRECT_EXTS.test(i.url) || i.mediaKind === "video" || i.mediaKind === "audio");
  if (direct) return { mode: "light", reason: "direct", item: direct };
  return { mode: "client", reason: "unknown", item: items[0] };
}

/** 从搜索结果里挑最像原唱的一条（防下成翻唱/Live/伴奏）。
 *  打分：标题完全一致 +3、歌手一致 +2、标题包含 +1、歌手包含 +1；
 *  带版本标记（原唱/翻唱/cover/live/伴奏/remix/dj…）直接 -5。
 *  全部候选都带版本标记且分数过低时返回 null，宁可报错也不下错版本。 */
function pickBestSong(songs, wantTitle, wantArtist) {
  const norm = (x) => String(x || "").toLowerCase()
    .replace(/[\s\-_()（）\[\]【】·.、,，:：!！?？'"”’*~]/g, "");
  const wt = norm(wantTitle), wa = norm(wantArtist);
  const BAD = /原唱|翻唱|cover|live|现场|演唱会|伴奏|instrumental|karaoke|remix|dj|加速|慢速|童声|女声|男声|钢琴|纯音乐|八音盒/i;
  let best = null, bestScore = -Infinity;
  for (const s of songs) {
    if (!s || !s.song_id) continue;
    let score = 0;
    const st = norm(s.title), sa = norm(s.artist);
    if (wt && st && st === wt) score += 3;
    else if (wt && st && (st.indexOf(wt) >= 0 || wt.indexOf(st) >= 0)) score += 1;
    if (wa && sa && (sa === wa || sa.indexOf(wa) >= 0 || wa.indexOf(sa) >= 0)) score += 2;
    if (BAD.test(String(s.title || ""))) score -= 5;
    if (score > bestScore) { bestScore = score; best = s; }
  }
  // 有标题信息但最佳候选是明显的错版本（负分）→ 放弃，不盲下
  if (wt && bestScore < 0) return null;
  return best;
}

/** 文件名：从页面标题/URL 生成安全名。 */
function safeName(s, fallback) {
  let n = String(s || "").replace(/[\\/:*?"<>|]/g, "_").replace(/\s+/g, " ").trim().slice(0, 80);
  return n || fallback || "download";
}

/** 轻量模式：浏览器直下单个媒体 URL。返回 Promise<{ok, downloadId, url}>。 */
function lightDownload(url, filename) {
  return new Promise((resolve) => {
    chrome.downloads.download({
      url,
      filename: filename || undefined,
      conflictAction: "uniquify",
      saveAs: false,
    }, (id) => {
      if (chrome.runtime.lastError || !id) {
        resolve({ ok: false, error: String((chrome.runtime.lastError && chrome.runtime.lastError.message) || "download failed") });
        return;
      }
      // 监听完成，检查文件大小是否异常小
      const onChanged = (delta) => {
        if (delta.id !== id || !delta.state) return;
        if (delta.state.current === "interrupted") {
          chrome.downloads.onChanged.removeListener(onChanged);
          resolve({ ok: false, error: "下载被中断" });
          return;
        }
        if (delta.state.current === "complete") {
          chrome.downloads.onChanged.removeListener(onChanged);
          chrome.downloads.search({ id }, (rows) => {
            const bytes = rows && rows[0] ? (rows[0].totalBytes || 0) : 0;
            resolve({ ok: true, downloadId: id, bytes });
          });
        }
      };
      chrome.downloads.onChanged.addListener(onChanged);
    });
  });
}

/** 客户端模式：按页面类型走对应后端端点。 */
async function clientDownload(page, item, hint) {
  const platform = (page && page.platform) || "generic";
  const title = (page && page.title) || "";

  if (MUSIC_PLATFORMS.includes(platform) || (page && page.siteType === "music")) {
    // 音乐入库。两步走：
    //   a) 先试 /api/song-info 精确解析（网易云/QQ 支持，酷狗/酷我/咪咕会 400）
    //   b) 失败或该平台不支持 -> 用页面识别到的歌名歌手走 /api/search 搜匹配
    const music = (hint && hint.music) || null;
    let song = null;

    const songUrl = (page && page.url) || "";
    if (songUrl) {
      const got = await fetchServiceApi("/api/song-info", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url: songUrl }),
      });
      if (got && got.resp.ok) {
        const sr = await got.resp.json().catch(() => ({}));
        const s = sr.song || {};
        if (s.unsupported) throw new Error(s.title || "该音乐平台单曲链接暂不支持精确解析");
        if (s.song_id) song = s;
      }
      // got.resp.ok=false（酷狗/酷我 400）-> 不抛，落到下面搜索兜底
    }

    if (!song || !song.song_id) {
      let kw = [
        (music && music.title) || "",
        (music && music.artist) || "",
      ].map((x) => String(x || "").trim()).filter(Boolean).join(" ").trim();
      if (!kw) kw = title;
      kw = String(kw)
        .replace(/[\s_|]+(网易云音乐|酷狗音乐|酷我音乐|QQ音乐|咪咕音乐|酷狗|网易云|QQ)\s*$/i, "")
        .replace(/[\s_|]+(歌词|歌曲下载|高音质在线试听|在线试听|歌词下载|试听|下载)\s*[|\-_]?\s*.*$/i, "")
        .trim();
      if (!kw) throw new Error("没能识别到歌名，无法搜索匹配");
      const srch = await fetchServiceApi("/api/search?keyword=" + encodeURIComponent(kw) + "&count=8");
      if (!srch) throw new Error("DownloadKit 服务未启动");
      if (!srch.resp.ok) throw new Error("搜索失败 HTTP " + srch.resp.status);
      const sj = await srch.resp.json();
      const wantTitle = String((music && music.title) || kw).trim();
      const wantArtist = String((music && music.artist) || "").trim();
      const cand = pickBestSong(sj.songs || [], wantTitle, wantArtist);
      if (!cand || !cand.song_id) throw new Error("没搜到「" + kw + "」的合适版本（搜索结果全是翻唱/伴奏或不匹配）");
      song = cand;
    }

    const d = await fetchServiceApi("/api/download", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: song.title || title,
        artist: song.artist || "",
        platform: song.platform || platform,
        song_id: song.song_id,
      }),
    });
    if (!d) throw new Error("DownloadKit 服务未启动");
    const data = await d.resp.json();
    if (!data.task_id) throw new Error("音乐任务提交失败");
    return { task_id: data.task_id, kind: "music", pollPath: "/api/download/" };
  }

  // 视频/分片/兜底：走 /api/video/download（url + platform + 命名提示 + referer）
  // 有解析器的视频站必须传页面地址（BV/VID）；传 CDN 流地址解析器认不出
  const mediaUrl = PARSE_PLATFORMS.includes(platform)
    ? ((page && page.url) || "")
    : ((item && item.url) || (page && page.url) || "");
  if (!mediaUrl) throw new Error("没有可下载的媒体地址");
  const QUALITY_MAP = { "1080P": "1080", "720P": "720", "480P": "480", "最佳": "best" };
  const quality = QUALITY_MAP[hint && hint.quality] || "best";
  const d = await fetchServiceApi("/api/video/download", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      url: mediaUrl,
      platform: platform === "generic" ? "generic" : platform,
      quality,
      filename_hint: safeName(title || hint, "video"),
      referer: (page && page.url) || "",
    }),
  });
  if (!d) throw new Error("DownloadKit 服务未启动");
  if (!d.resp.ok) {
    const txt = await d.resp.text();
    throw new Error(`视频任务提交失败 HTTP ${d.resp.status}: ${txt.slice(0, 160)}`);
  }
  const data = await d.resp.json();
  if (!data.task_id) throw new Error("视频任务未返回 ID");
  return { task_id: data.task_id, kind: "video", pollPath: "/api/video/" };
}

/** 智能下载总入口：自动选 light/client，light 失败自动转 client。 */
async function downloadSmart(page, items, hint) {
  const decision = decideMode(page, items);
  const label = safeName((page && page.title) || (hint && hint.url) || "下载任务", "下载任务");

  if (decision.mode === "light") {
    const fname = label + extOf(decision.item.url);
    const r = await lightDownload(decision.item.url, fname);
    // 文件异常小（视频<100KB / 音频<50KB）→ 自动转 client
    const tooSmall = r.ok && r.bytes > 0 && r.bytes < ((decision.item.mediaKind === "audio") ? 50 * 1024 : 100 * 1024);
    if (r.ok && !tooSmall) {
      return { task_id: "direct-" + r.downloadId, kind: "direct", status: "done", direct: true, label };
    }
    // 轻量失败/异常小 → client 重下
    const r2 = await clientDownload(page, decision.item, hint);
    r2.fallbackFrom = `轻量${r.ok ? "文件异常小" : "失败"}，已自动转客户端`;
    r2.label = label;
    return r2;
  }

  const r = await clientDownload(page, decision.item, hint);
  r.label = label;
  r.reason = decision.reason;
  return r;
}

function extOf(url) {
  const m = String(url).match(/\.(mp4|mp3|m4a|aac|flac|ogg|wav|opus|webm|mkv)(\?|$)/i);
  return m ? "." + m[1].toLowerCase() : "";
}

/** 查询任务状态（按登记时的 pollPath 选端点）。 */
async function queryTaskByPath(taskId, pollPath) {
  const path = pollPath || "/api/agent/tasks/";
  const got = await fetchServiceApi(`${path}${taskId}`);
  if (!got) throw new Error("DownloadKit 服务未启动");
  if (!got.resp.ok) throw new Error(`查询失败 HTTP ${got.resp.status}`);
  return got.resp.json();
}

/** 查询任务状态。 */
async function queryTask(taskId) {
  const got = await fetchServiceApi(`/api/agent/tasks/${taskId}`);
  if (!got) throw new Error("DownloadKit 服务未启动");
  const resp = got.resp;
  if (!resp.ok) throw new Error(`查询失败 HTTP ${resp.status}`);
  return resp.json();
}

/** 带缓存失效的 fetch：缓存地址若已失效，清缓存重扫/拉起后再试一次。
 *  避免"服务中途关掉后 30 秒内仍打旧地址、B 兜底被绕过"。 */
async function fetchServiceApi(path, init) {
  let svc = (await findService()) || (await ensureService() && await findService());
  if (!svc) return null; // 调用方走 B 兜底
  try {
    return { resp: await fetch(`${svc.url}${path}`, init), svc };
  } catch (_) {
    // 缓存地址打字——清缓存重扫（可能换了端口），必要时拉起，再试一次
    clearServiceCache();
    svc = (await findService()) || (await ensureService() && await findService());
    if (!svc) return null;
    return { resp: await fetch(`${svc.url}${path}`, init), svc };
  }
}

/** 取消任务。 */
async function cancelTask(taskId) {
  const got = await fetchServiceApi(`/api/agent/tasks/${taskId}/cancel`, { method: "POST" });
  if (!got) throw new Error("DownloadKit 服务未启动");
  return got.resp.ok;
}

/** 暂停任务（仅批量）。返回后端状态：paused / unsupported / ... */
async function pauseTask(taskId) {
  const got = await fetchServiceApi(`/api/agent/tasks/${taskId}/pause`, { method: "POST" });
  if (!got) throw new Error("DownloadKit 服务未启动");
  if (!got.resp.ok) throw new Error(`暂停失败 HTTP ${got.resp.status}`);
  const data = await got.resp.json();
  return data.status;
}

/** 恢复被暂停的任务。 */
async function resumeTask(taskId) {
  const got = await fetchServiceApi(`/api/agent/tasks/${taskId}/resume`, { method: "POST" });
  if (!got) throw new Error("DownloadKit 服务未启动");
  if (!got.resp.ok) throw new Error(`恢复失败 HTTP ${got.resp.status}`);
  const data = await got.resp.json();
  return data.status;
}

// ── popup 消息入口 ────────────────────────────────────────────────

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type === "pageState") return; // 上面已处理
  if (msg.type === "getTabState") {
    getStateForTab(msg.tabId ?? chrome.tabs.TAB_ID_NONE)
      .then((st) => sendResponse({ ok: true, state: st }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true; // 异步响应
  }
  if (msg.type === "checkService") {
    (async () => {
      const s = await findService();
      if (s) {
        sendResponse({ ok: true, service: s });
        return;
      }
      // 服务没跑：先告诉弹窗「正在启动」，后台经 native host 拉起，弹窗轮询等就绪
      sendResponse({ ok: true, service: null, launching: true });
      await ensureService();
    })().catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "submitDownload") {
    const opts = msg.opts || {};
    submitDownload(msg.input, opts)
      .then((d) => {
        registerTask(d.task_id, {
          input: msg.input,
          kind: d.kind,
          label: msg.label || trimLabel(msg.input),
          options: opts, // 原样存下载选项，重试时原样复用（含 merge_motion_photo）
        });
        sendResponse({ ok: true, task: d });
      })
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "smartDownload") {
    (async () => {
      // 确保服务可用（音乐/分片需要；直链不需要，但提前拉起不影响直链分支）
      const items = Array.isArray(msg.items) ? msg.items : [];
      const decision = decideMode(msg.page, items);
      if (decision.mode === "client") await ensureService();
      const d = await downloadSmart(msg.page, items, { ...(msg.hint || {}), music: msg.music || null });
      if (d.direct) {
        sendResponse({ ok: true, task: d });
        return;
      }
      registerTask(d.task_id, {
        input: (decision.item && decision.item.url) || (msg.page && msg.page.url) || "",
        kind: d.kind,
        label: d.label || msg.label || trimLabel(msg.page && msg.page.url),
        options: { pollPath: d.pollPath, mode: "smart", reason: d.reason, fallbackFrom: d.fallbackFrom },
      });
      sendResponse({ ok: true, task: d });
    })().catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "getSniffed") {
    sendResponse({ ok: true, items: getSniffed(msg.tabId) });
    return true;
  }
  if (msg.type === "queryTask") {
    (msg.pollPath ? queryTaskByPath(msg.taskId, msg.pollPath) : queryTask(msg.taskId))
      .then((d) => sendResponse({ ok: true, task: d }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "cancelTask") {
    cancelTask(msg.taskId)
      .then((ok) => sendResponse({ ok }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "pauseTask") {
    pauseTask(msg.taskId)
      .then((status) => {
        // 立即同步本地状态，UI 不用等 30s 轮询就能把「暂停」切成「继续」
        if (status === "paused") updateTask(msg.taskId, { status: "paused" });
        sendResponse({ ok: true, status });
      })
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "resumeTask") {
    resumeTask(msg.taskId)
      .then((status) => {
        if (status === "running") updateTask(msg.taskId, { status: "running" });
        sendResponse({ ok: true, status });
      })
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "getTasks") {
    listTasks()
      .then((tasks) => sendResponse({ ok: true, tasks }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "retryTask") {
    retryTask(msg.taskId)
      .then((d) => sendResponse({ ok: true, task: d }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  // ── 待下载清单 ──
  if (msg.type === "queueAdd") {
    queueAdd(msg.item)
      .then((rec) => sendResponse({ ok: true, item: rec }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "queueRemove") {
    queueRemove(msg.awemeId)
      .then(() => sendResponse({ ok: true }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "queueClear") {
    queueClear()
      .then((q) => sendResponse({ ok: true, queue: q }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "queueList") {
    queueList()
      .then((items) => sendResponse({ ok: true, items }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "queueDownloadAll") {
    queueDownloadAll()
      .then((submitted) => sendResponse({ ok: true, submitted }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
});

// ── 任务登记与后台轮询（关掉弹窗也能接着下 + 完成系统通知） ────────

const TASKS_KEY = "dlkTasks";

function trimLabel(s) {
  s = String(s || "").replace(/^https?:\/\//, "");
  return s.length > 40 ? s.slice(0, 40) + "…" : s;
}

async function loadTasks() {
  try {
    const raw = await chrome.storage.local.get(TASKS_KEY);
    return raw[TASKS_KEY] || {};
  } catch (_) { return {}; }
}

async function saveTasks(tasks) {
  try { await chrome.storage.local.set({ [TASKS_KEY]: tasks }); } catch (_) {}
}

async function listTasks() {
  const tasks = await loadTasks();
  return Object.values(tasks)
    .sort((a, b) => (b.createdAt || 0) - (a.createdAt || 0));
}

/** 只保留最近 N 条任务（就地修改传入对象）。抽出来供单条登记与批量共用。 */
function pruneTasks(tasks, max = 20) {
  const ids = Object.keys(tasks);
  if (ids.length <= max) return;
  ids.sort((a, b) => (tasks[a].createdAt || 0) - (tasks[b].createdAt || 0));
  for (const old of ids.slice(0, ids.length - max)) delete tasks[old];
}

/** 构造一条任务登记记录（纯函数，不碰 storage；批量登记靠它避免每项读写）。 */
function makeTaskRecord(taskId, meta) {
  const now = Date.now();
  return {
    taskId,
    input: meta.input || "",
    kind: meta.kind || "",
    label: meta.label || "下载任务",
    options: meta.options || {}, // 原提交选项（skip_existing/merge_motion_photo），重试复用
    status: "queued",
    progress: 0,
    summary: "",
    errors: [],
    paths: [],
    outputDirs: [],
    createdAt: now,
    updatedAt: now,
    notified: false,
  };
}

/** 提交成功后登记任务元数据（label 供 popup 展示；storage 持久化，重开弹窗可恢复）。 */
async function registerTask(taskId, meta) {
  const tasks = await loadTasks();
  tasks[taskId] = makeTaskRecord(taskId, meta);
  pruneTasks(tasks);
  await saveTasks(tasks);
  ensurePollAlarm();
  return tasks[taskId];
}

async function updateTask(taskId, upd) {
  const tasks = await loadTasks();
  if (!tasks[taskId]) return null;
  tasks[taskId] = { ...tasks[taskId], ...upd, updatedAt: Date.now() };
  await saveTasks(tasks);
  return tasks[taskId];
}

/** 重试失败任务：用原 input + 原 options 重新提交（skip_existing 自动跳过已成功的）。 */
async function retryTask(taskId) {
  const tasks = await loadTasks();
  const rec = tasks[taskId];
  if (!rec || !rec.input) throw new Error("找不到可重试的任务");
  // 复用登记时存的原选项（含 merge_motion_photo 等），避免重试丢配置
  const opts = { skip_existing: true, ...(rec.options || {}) };
  const d = await submitDownload(rec.input, opts);
  await registerTask(d.task_id, {
    input: rec.input,
    kind: d.kind || rec.kind,
    label: (rec.label || "下载任务") + "（重试）",
    options: opts,
  });
  return d;
}

// ── 待下载清单（queue）：预览加入 → 攒批 → 全下 ─────────────────────

const QUEUE_KEY = "dlkQueue";
const QUEUE_MAX = 100; // 清单上限（超了淘汰最旧）

/** 淘汰超出上限的最旧项（就地修改传入对象）。 */
function pruneQueue(queue) {
  const keys = Object.keys(queue);
  if (keys.length <= QUEUE_MAX) return;
  keys.sort((a, b) => (queue[a].addedAt || 0) - (queue[b].addedAt || 0));
  for (const old of keys.slice(0, keys.length - QUEUE_MAX)) delete queue[old];
}

async function loadQueue() {
  try {
    const raw = await chrome.storage.local.get(QUEUE_KEY);
    return raw[QUEUE_KEY] || {};
  } catch (_) { return {}; }
}

async function saveQueue(queue) {
  try { await chrome.storage.local.set({ [QUEUE_KEY]: queue }); } catch (_) {}
}

/** 加入清单，按作品 id 去重（同 id 更新为最新预览，不重复加）。 */
async function queueAdd(item) {
  if (!item || !item.awemeId) throw new Error("缺少作品 id");
  const queue = await loadQueue();
  const rec = {
    awemeId: item.awemeId,
    url: item.url || "",
    kind: item.kind || "",
    title: item.title || "",
    cover: item.cover || "",
    authorSecUid: item.authorSecUid || "",
    imageUrls: Array.isArray(item.imageUrls) ? item.imageUrls.slice(0, 50) : [],
    addedAt: Date.now(),
  };
  queue[item.awemeId] = rec; // 同 id 覆盖，天然去重
  // 只保留最近 100 个（合并成唯一列表后入列机会变多，S5）
  pruneQueue(queue);
  await saveQueue(queue);
  return rec;
}

/** 预览自动入列：同 id 已存在则跳过（不改 addedAt，避免每次上报反复重排） */
async function queueAutoAdd(item) {
  if (!item || !item.awemeId) return false;
  const queue = await loadQueue();
  if (queue[item.awemeId]) return false; // 已在清单里，跳过
  const rec = {
    awemeId: item.awemeId,
    url: item.url || "",
    kind: item.kind || "",
    title: item.title || "",
    cover: item.cover || "",
    authorSecUid: item.authorSecUid || "",
    imageUrls: Array.isArray(item.imageUrls) ? item.imageUrls.slice(0, 50) : [],
    addedAt: Date.now(),
    auto: true,
  };
  queue[item.awemeId] = rec;
  pruneQueue(queue);
  await saveQueue(queue);
  return true;
}

/** 已入列作品的封面补写（S3）：播放页封面常晚 1~2 秒才渲染，
 *  首次入列时拿到空封面就会一直空着。
 *  **只补已有项、绝不新增**——所以播放页不会因为这条路被塞进列表。
 *  封面没变则一次 storage 读写都不做（每次 tick 都会调，必须便宜）。
 */
async function backfillQueueCover(preview) {
  if (!preview || !preview.awemeId || !preview.cover) return false;
  const queue = await loadQueue();
  const rec = queue[preview.awemeId];
  if (!rec) return false;              // 不在清单里 → 什么都不做（关键）
  if (rec.cover === preview.cover) return false; // 封面没变 → 不写
  queue[preview.awemeId] = { ...rec, cover: preview.cover };
  await saveQueue(queue);
  return true;
}

/** 从清单移除一个作品 */
async function queueRemove(awemeId) {
  const queue = await loadQueue();
  delete queue[awemeId];
  await saveQueue(queue);
  return queue;
}

/** 清空清单 */
async function queueClear() {
  await saveQueue({});
  return {};
}

/** 清单列表（按加入时间倒序） */
async function queueList() {
  const queue = await loadQueue();
  return Object.values(queue)
    .sort((a, b) => (b.addedAt || 0) - (a.addedAt || 0));
}

/** 全部下载：对清单里还没在下的提交任务，返回与本次提交项一一对应的结果列表。
 *
 * 2026-12-05 方向 B（M4 剩下的另一半）：
 *   旧实现循环里每项都 await registerTask，而 registerTask 每次 loadTasks+saveTasks
 *   （storage 全量读写），N 项 = 2N 次读写；submitDownload 也串行。批量下几百个
 *   作品时慢且长时间占住 Service Worker。
 *   现在：一次 loadQueue + 一次 loadTasks → 筛出待提交项 → 并发上限 3 提交 →
 *   新任务攒进内存对象 → 一次 saveTasks 落盘。storage 读写从 O(N) 降到 O(1)。
 *
 * 守住的既有语义（改的是性能，不是行为）：
 *   · 每项独立终态：results 用固定下标写入，严格对应 pending 顺序，单条异常只占自己那格
 *   · 批内/跨批去重：claimed 集合含持久化未终态任务 + 本批已占位 url，同 input 不重复提交
 *   · B 兜底 direct 项不进任务表，直接记为成功
 *   · 不改变 popup 消费的返回结构（taskId/awemeId/input/direct/count/failed/error）
 */
const QUEUE_CONCURRENCY = 3;  // 并发提交上限：太高会打爆 Service Worker / 服务

async function queueDownloadAll() {
  const [queue, persistedTasks] = await Promise.all([loadQueue(), loadTasks()]);
  const items = Object.values(queue).sort((a, b) => (a.addedAt || 0) - (b.addedAt || 0));

  // 已占用的 input：持久化里未终态的 + 本批即将提交的，避免重复下
  const claimed = new Set(
    Object.values(persistedTasks)
      .filter((t) => ["queued", "running", "paused"].includes(t.status))
      .map((t) => t.input)
  );
  const pending = [];
  for (const it of items) {
    if (!it.url || claimed.has(it.url)) continue;
    claimed.add(it.url);   // 提前占位，批内后续同 url 跳过
    pending.push(it);
  }

  const newTasks = {};                     // 本批新登记任务，最后一次性写盘
  const results = new Array(pending.length); // 固定下标 → 严格保序、每项独立终态
  let cursor = 0;
  async function worker() {
    while (cursor < pending.length) {
      const idx = cursor++;
      const it = pending[idx];
      try {
        const opts = {
          skip_existing: true,
          merge_motion_photo: true,
          imageUrls: it.imageUrls || [],
        };
        const d = await submitDownload(it.url, opts);
        // B 兜底直下：不进任务表（无真实任务 Id），直接记为成功
        if (d && d.direct) {
          results[idx] = { taskId: d.task_id, awemeId: it.awemeId, input: it.url, direct: true, count: d.count || 0, failed: d.failed || 0 };
          continue;
        }
        newTasks[d.task_id] = makeTaskRecord(d.task_id, {
          input: it.url,
          kind: d.kind || it.kind,
          label: it.title || "下载任务",
          options: opts, // 清单批量也带上 merge_motion_photo（实况默认合成）
        });
        results[idx] = { taskId: d.task_id, awemeId: it.awemeId, input: it.url };
      } catch (e) {
        // 单个失败不阻塞整批；只占自己那一格
        results[idx] = { awemeId: it.awemeId, input: it.url, error: String(e) };
      }
    }
  }

  const n = Math.min(QUEUE_CONCURRENCY, pending.length);
  await Promise.all(Array.from({ length: n }, () => worker()));

  // 一次写盘：并发 await 期间其它下载可能也登记了任务，重新读一次再合并，
  // 避免用开头的快照覆盖掉它们的写入（MV3 SW 单线程但 await 点会交错）。
  if (Object.keys(newTasks).length) {
    const latest = await loadTasks();
    const tasks = { ...latest, ...newTasks };
    pruneTasks(tasks);
    await saveTasks(tasks);
    ensurePollAlarm();
  }
  return results;
}

/** B 兜底：服务不可用时，用浏览器下载器直下图文图片。
   *  返回与 submitDownload 同构的结果（kind: "note-direct", taskId）。
   */
async function downloadImagesDirect(urls, opts = {}) {
  const taskId = "direct-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 6);
  const results = [];
  let failed = 0;
  for (let i = 0; i < urls.length; i++) {
    const url = urls[i];
    try {
      const id = await chrome.downloads.download({
        url,
        conflictAction: "uniquify",
        saveAs: false,
      });
      results.push({ url, id });
    } catch (e) {
      failed++;
      results.push({ url, error: String(e) });
    }
  }
  return {
    task_id: taskId,
    kind: "note-direct",
    status: failed === results.length ? "failed" : "done",
    direct: true,
    count: results.length,
    failed,
    results,
  };
}

function ensurePollAlarm() {
  try {
    chrome.alarms.get("dlk-poll", (a) => {
      if (!a) chrome.alarms.create("dlk-poll", { periodInMinutes: 0.5 });
    });
  } catch (_) {}
}

/** 轮询所有未完成任务；到终态时更新登记并发系统通知。 */
async function pollTasks() {
  const tasks = await loadTasks();
  const active = Object.values(tasks).filter(
    (t) => ["queued", "running", "paused"].includes(t.status));
  if (!active.length) return;
  for (const rec of active) {
    try {
      const t = await queryTaskByPath(rec.taskId, rec.options && rec.options.pollPath);
      const done = ["done", "failed", "cancelled", "error"].includes(t.status);
      await updateTask(rec.taskId, {
        status: t.status,
        progress: t.progress,
        summary: t.summary || "",
        errors: t.errors || [],
        paths: t.paths || [],
        outputDirs: t.output_dirs || [],
      });
      if (done && !rec.notified) {
        await notifyTaskDone(rec.taskId, t.status);
        await updateTask(rec.taskId, { notified: true });
      }
    } catch (_) { /* 服务可能未启动，下轮再试 */ }
  }
}

/** 完成后弹一条系统横幅。 */
function notifyTaskDone(taskId, status) {
  return new Promise((resolve) => {
    try {
      const ok = status === "done";
      chrome.notifications.create("dlk-" + taskId, {
        type: "basic",
        iconUrl: chrome.runtime.getURL("icons/icon128.png"),
        title: ok ? "下载完成" : "下载未完成",
        message: ok
          ? "DownloadKit 已完成下载任务，点开扩展图标查看保存位置"
          : "有作品没下成功，点开扩展图标可查看并重试",
        priority: 1,
      }, resolve);
    } catch (_) { resolve(); }
  });
}

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "dlk-poll") pollTasks();
});
// SW 每次被唤醒也立即同步一次；确保轮询闹钟已注册
pollTasks();
ensurePollAlarm();

// ── 自检导出（供验证脚本/调试从 SW 上下文直接调用） ──────────────────
globalThis.__dlk = {
  findService, clearServiceCache, ensureService, submitDownload, queryTask, cancelTask, pauseTask, resumeTask, getStateForTab,
  decideMode, downloadSmart, clientDownload, lightDownload, getSniffed, noteMedia, queryTaskByPath,
  registerTask, listTasks, pollTasks, retryTask, downloadImagesDirect, makeTaskRecord, pruneTasks,
  queueAdd, queueRemove, queueClear, queueList, queueDownloadAll, queueAutoAdd,
  backfillQueueCover,
};
