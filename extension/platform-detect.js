// DownloadKit 下载助手 — 平台识别（全局，先于 content.js 加载）
// 只做纯判定，不碰 DOM 逻辑。content.js 顶部据此决定走抖音适配器还是通用适配器。
"use strict";

(function () {
  // 音乐平台：这类页面永远走客户端（浏览器直下给不了命名/歌词/封面/入库）
  const MUSIC_HOSTS = [
    /music\.163\.com$/,
    /kugou\.com$/,
    /kuwo\.cn$/,
    /y\.qq\.com$/,
    /qqmusic\.com$/,
  ];

  // 视频/图文平台：有专门语义适配器
  const VIDEO_HOSTS = [
    { platform: "douyin", re: /douyin\.com$/ },
    { platform: "tiktok", re: /tiktok\.com$/ },
    { platform: "bilibili", re: /bilibili\.com$|^b23\.tv$/ },
    { platform: "youtube", re: /youtube\.com$|^youtu\.be$/ },
    { platform: "xiaohongshu", re: /xiaohongshu\.com$|^xhslink\.com$/ },
  ];

  function hostname() {
    try { return (location.hostname || "").toLowerCase(); } catch (_) { return ""; }
  }

  /**
   * 识别当前页面平台。
   * @returns {{platform:string, kind:'music'|'video'|'generic', isDouyin:boolean}}
   */
  function detect() {
    const h = hostname();
    for (const re of MUSIC_HOSTS) {
      if (re.test(h)) return { platform: musicName(h), kind: "music", isDouyin: false };
    }
    for (const v of VIDEO_HOSTS) {
      if (v.re.test(h)) return { platform: v.platform, kind: "video", isDouyin: v.platform === "douyin" };
    }
    return { platform: "generic", kind: "generic", isDouyin: false };
  }

  function musicName(h) {
    if (h.indexOf("163.com") >= 0) return "netease";
    if (h.indexOf("kugou") >= 0) return "kugou";
    if (h.indexOf("kuwo") >= 0) return "kuwo";
    if (h.indexOf("qq.com") >= 0) return "qqmusic";
    return "music";
  }

  window.DLK_DETECT = { detect, hostname, MUSIC_HOSTS, VIDEO_HOSTS };
})();
