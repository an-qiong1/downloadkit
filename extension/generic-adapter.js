// DownloadKit 下载助手 — 通用页面适配器（非抖音平台）
// 职责：从任意网页提取媒体语义（标题/作者/封面/时长/媒体地址），
//       按 siteType 分流：视频页面走 video 语义，音乐页面走 music 语义，
//       其余走通用嗅探。按统一 MediaInfo 契约上报（content ↔ background ↔ popup）。
// 只做页面内可读信息；流地址嗅探由 background 的 webRequest 负责。
"use strict";

(function () {
  if (!window.DLK_DETECT) return; // platform-detect.js 必须先加载
  const { detect } = window.DLK_DETECT;
  const info = detect();
  if (info.isDouyin) return; // 抖音走原 content.js 专用逻辑

  const MAX_ITEMS = 30;

  function meta(prop) {
    const el = document.querySelector(`meta[property="${prop}"], meta[name="${prop}"]`);
    return el ? (el.getAttribute("content") || "").trim() : "";
  }
  function jsonLd() {
    const nodes = document.querySelectorAll('script[type="application/ld+json"]');
    for (const n of nodes) {
      try {
        const d = JSON.parse(n.textContent || "{}");
        const arr = Array.isArray(d) ? d : [d];
        for (const o of arr) if (o && (o.name || o.headline)) return o;
      } catch (_) { /* ignore */ }
    }
    return {};
  }

  /** 去掉标题里的站点后缀与噪音（适配 _ 与 - 两种分隔）。
   *  酷狗标题形如「歌名_歌手_高音质在线试听_..._歌词|歌曲下载_酷狗音乐」，
   *  网易云形如「歌名 - 歌手 - 网易云音乐」，统一清洗后再用。 */
function cleanTitle(t) {
  return String(t || "").trim()
    .replace(/[\s_|]+(网易云音乐|酷狗音乐|酷我音乐|QQ音乐|咪咕音乐|酷狗|网易云|QQ)\s*$/i, "")
    .replace(/[\s_|]+(歌词|歌曲下载|高音质在线试听|在线试听|歌词下载|试听|下载)\s*[|\-_]?\s*.*$/i, "")
    .replace(/^[|\-_]+|[|\-_]+$/g, "")
    .trim();
}

/** 页面标题：og:title > JSON-LD name > document.title（清洗站点后缀与噪音） */
function pageTitle() {
    const t = meta("og:title") || meta("twitter:title") || jsonLd().name || jsonLd().headline ||
      (document.title || "");
    return cleanTitle(t);
  }
  function pageAuthor() {
    return meta("og:article:author") || meta("author") || meta("og:site_name") ||
      (jsonLd().author && (jsonLd().author.name || jsonLd().author)) || "";
  }
  function pageCover() {
    return meta("og:image") || meta("twitter:image") || "";
  }
  function pageDuration() {
    const d = meta("og:video:duration") || meta("video:duration");
    return d ? parseInt(d, 10) : 0;
  }

  /** 从媒体元素收集当前页面可见的媒体地址（页面内可读部分）。
   *  background 的 webRequest 抓到的请求会与之合并去重。 */
  function collectMedia() {
    const seen = new Set();
    const items = [];
    const push = (url, mediaKind) => {
      if (!url || typeof url !== "string") return;
      if (!/^https?:/.test(url)) return; // 只收 http(s)，排除 blob:/data:
      if (seen.has(url)) return;
      seen.add(url);
      items.push({ url, mediaKind, from: "dom" });
    };
    document.querySelectorAll("video").forEach((v) => {
      push(v.currentSrc || v.src || "", "video");
      v.querySelectorAll("source").forEach((s) => push(s.src || "", "video"));
    });
    document.querySelectorAll("audio").forEach((a) => {
      push(a.currentSrc || a.src || "", "audio");
      a.querySelectorAll("source").forEach((s) => push(s.src || "", "audio"));
    });
    return items.slice(0, MAX_ITEMS);
  }

  /** 音乐页语义：从标题 / JSON-LD 猜歌名歌手（"歌名 - 歌手 - 平台"）。 */
  function extractMusic() {
    const t = cleanTitle(meta("og:title") || meta("twitter:title") || jsonLd().name || (document.title || ""));
    const artists = [];
    const ld = jsonLd();
    if (ld.byArtist) {
      const a = Array.isArray(ld.byArtist) ? ld.byArtist : [ld.byArtist];
      for (const x of a) if (x && x.name) artists.push(x.name);
    }
    let title = t, artist = artists.join(" / ");
    if (!artist) {
      const parts = t.split(/[\-_|]/).map((p) => p.trim()).filter(Boolean);
      if (parts.length >= 2) { title = parts[0].trim(); artist = parts[1].trim(); }
    }
    const ldAlbum = ld.inAlbum && (ld.inAlbum.name || ld.inAlbum);
    let lyrics = "";
    const lyr = document.querySelector('[class*="lrc"], [id*="lrc"], [class*="lyric"]');
    if (lyr && lyr.textContent) lyrics = lyr.textContent.trim().slice(0, 500);
    return {
      title: title || pageTitle(),
      artist: artist || "",
      album: (typeof ldAlbum === "string" ? ldAlbum : "") || meta("og:music:album") || "",
      cover: pageCover(),
      lyrics,
      url: location.href,
    };
  }

  /** 视频页语义。 */
  function extractVideo() {
    return {
      title: pageTitle(),
      author: pageAuthor(),
      cover: pageCover(),
      duration: pageDuration(),
      url: location.href,
    };
  }

  /** 统一 MediaInfo 契约（content ↔ background ↔ popup）。 */
  function buildMediaInfo(reason) {
    const page = {
      platform: info.platform,
      siteType: info.siteType,
      url: location.href,
      title: pageTitle(),
      author: pageAuthor(),
      cover: pageCover(),
      duration: pageDuration(),
    };
    return {
      type: "pageState",
      version: 2,
      platform: info.platform,
      siteType: info.siteType,
      reason: reason || "tick",
      page,
      video: info.siteType === "video" ? extractVideo() : null,
      music: info.siteType === "music" ? extractMusic() : null,
      items: collectMedia(),
      // 兼容 background 现有字段（抖音专用字段留空）
      creator: null,
      preview: null,
      imageUrls: [],
      ts: Date.now(),
    };
  }

  function broadcast(reason) {
    try {
      chrome.runtime.sendMessage(buildMediaInfo(reason), () => { void chrome.runtime.lastError; });
    } catch (_) { /* 扩展上下文失效时忽略 */ }
  }

  // 定时 + 首报 + 查询
  let lastSig = "";
  setInterval(() => {
    const cur = buildMediaInfo("tick");
    const sig = JSON.stringify([cur.page.title, cur.page.author, cur.page.duration, cur.items.map((i) => i.url)]);
    if (sig !== lastSig) { lastSig = sig; broadcast("tick"); }
  }, 2000);
  broadcast("init");

  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "getState") {
      sendResponse(buildMediaInfo("query"));
    }
    return true;
  });
})();