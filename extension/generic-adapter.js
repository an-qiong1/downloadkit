// DownloadKit 下载助手 — 通用页面适配器（非抖音平台）
// 职责：从任意网页提取媒体语义（标题/作者/封面/媒体地址），按统一 MediaInfo 契约上报。
// 只做页面内可读信息；流地址嗅探由 background 的 webRequest 负责。
"use strict";

(function () {
  if (!window.DLK_DETECT) return; // platform-detect.js 必须先加载
  const { detect } = window.DLK_DETECT;
  const info = detect();
  if (info.isDouyin) return; // 抖音走原 content.js 专用逻辑

  const MAX_ITEMS = 30;

  function text(sel) {
    const el = document.querySelector(sel);
    return el && el.textContent ? el.textContent.trim() : "";
  }
  function meta(prop) {
    const el = document.querySelector(`meta[property="${prop}"], meta[name="${prop}"]`);
    return el ? (el.getAttribute("content") || "") : "";
  }
  function jsonLd() {
    const nodes = document.querySelectorAll('script[type="application/ld+json"]');
    for (const n of nodes) {
      try {
        const d = JSON.parse(n.textContent || "{}");
        const arr = Array.isArray(d) ? d : [d];
        for (const o of arr) if (o && o.name) return o;
      } catch (_) { /* ignore */ }
    }
    return {};
  }

  /** 页面标题：og:title > JSON-LD name > document.title */
  function pageTitle() {
    return meta("og:title") || jsonLd().name || (document.title || "").replace(/\s*[-|—]\s*(抖音|B站|哔哩哔哩|YouTube|网易云音乐|酷狗音乐|小红书).*$/, "").trim();
  }
  function pageAuthor() {
    return meta("og:article:author") || meta("author") || jsonLd().author?.name || "";
  }
  function pageCover() {
    return meta("og:image") || meta("twitter:image") || "";
  }

  /** 从媒体元素收集当前页面可见的媒体地址（页面内可读部分）。
   *  background 的 webRequest 抓到的请求会与之合并去重。 */
  function collectMedia() {
    const seen = new Set();
    const items = [];
    const push = (url, mediaKind) => {
      if (!url || typeof url !== "string") return;
      // 只收 http(s)，排除 blob:/data:
      if (!/^https?:/.test(url)) return;
      if (seen.has(url)) return;
      seen.add(url);
      items.push({ url, mediaKind, from: "dom" });
    };
    document.querySelectorAll("video").forEach((v) => {
      push(v.currentSrc || v.src || "", "video");
      const poster = v.getAttribute("poster");
      if (poster && /^https?:/.test(poster)) {
        // 封面不作为媒体项，塞进 item 的 cover 字段由上层处理
      }
      v.querySelectorAll && v.querySelectorAll("source").forEach((s) => push(s.src || "", "video"));
    });
    document.querySelectorAll("audio").forEach((a) => {
      push(a.currentSrc || a.src || "", "audio");
      a.querySelectorAll && a.querySelectorAll("source").forEach((s) => push(s.src || "", "audio"));
    });
    return items.slice(0, MAX_ITEMS);
  }

  /** 音乐页：从标题/JSON-LD 猜歌名歌手（"歌名 - 歌手 - 平台"）。 */
  function musicInfo() {
    if (info.kind !== "music") return null;
    const t = pageTitle();
    const parts = t.split(/\s*[-–—]\s*/).filter(Boolean);
    let title = t, artist = "";
    if (parts.length >= 2) {
      title = parts[0].trim();
      artist = parts[1].trim();
    }
    return { title, artist, album: "", cover: pageCover() };
  }

  /**
   * 统一 MediaInfo 契约（content ↔ background ↔ popup）。
   */
  function buildMediaInfo(reason) {
    const page = {
      platform: info.platform,
      kind: info.kind,
      url: location.href,
      title: pageTitle(),
      author: pageAuthor(),
      cover: pageCover(),
    };
    const items = collectMedia();
    return {
      type: "pageState",
      version: 2,
      platform: info.platform,
      reason: reason || "tick",
      page,
      music: info.kind === "music" ? musicInfo() : null,
      items,
      // 兼容 background 现有字段（抖音专用字段留空）
      creator: null,
      preview: null,
      imageUrls: [],
      ts: Date.now(),
    };
  }

  function broadcast(reason) {
    chrome.runtime.sendMessage(buildMediaInfo(reason), () => { void chrome.runtime.lastError; });
  }

  // 定时 + 首报 + 查询
  let lastSig = "";
  setInterval(() => {
    const cur = buildMediaInfo("tick");
    const sig = JSON.stringify([cur.page.title, cur.page.author, cur.items.map((i) => i.url)]);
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
