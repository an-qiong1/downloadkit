// DownloadKit 下载助手 — 平台识别（全局，先于 generic-adapter / content 加载）
// 只做纯判定。判定两件事：
//   1. 是不是抖音（决定走 content.js 抖音专用逻辑，还是通用适配器）
//   2. siteType：video / music / generic（决定 popup 渲染哪套面板）
"use strict";

(function () {
  // 音乐平台：这类页面永远走客户端（浏览器直下给不了命名/歌词/封面/入库）
  const MUSIC_HOSTS = [
    /music\.163\.com$/,
    /kugou\.com$/,
    /kuwo\.cn$/,
    /y\.qq\.com$/,
    /qqmusic\.com$/,
    /migu\.com$/,
    /5sing\.kugou\.com$/,
  ];

  // 视频/图文平台：有专门语义适配器
  const VIDEO_HOSTS = [
    { platform: "douyin", re: /douyin\.com$/ },
    { platform: "tiktok", re: /tiktok\.com$/ },
    { platform: "bilibili", re: /bilibili\.com$|^b23\.tv$/ },
    { platform: "youtube", re: /youtube\.com$|^youtu\.be$/ },
    { platform: "xiaohongshu", re: /xiaohongshu\.com$|^xhslink\.com$/ },
    { platform: "ixigua", re: /ixigua\.com$/ },
    { platform: "acfun", re: /acfun\.cn$/ },
    { platform: "youku", re: /youku\.com$/ },
    { platform: "iqiyi", re: /iqiyi\.com$/ },
    { platform: "weibo", re: /weibo\.com$|^weibo\.cn$/ },
  ];

  function hostname() {
    try { return (location.hostname || "").toLowerCase(); } catch (_) { return ""; }
  }

  /** 从 hostname 猜平台名。 */
  function platformOf(h) {
    if (!h) return "generic";
    for (const v of VIDEO_HOSTS) if (v.re.test(h)) return v.platform;
    for (const re of MUSIC_HOSTS) if (re.test(h)) {
      if (h.indexOf("163.com") >= 0) return "netease";
      if (h.indexOf("kugou") >= 0) return "kugou";
      if (h.indexOf("kuwo") >= 0) return "kuwo";
      if (h.indexOf("qq.com") >= 0) return "qqmusic";
      if (h.indexOf("migu") >= 0) return "migu";
      return "music";
    }
    return "generic";
  }

  /** 平台 → siteType。 */
  function siteTypeOf(platform) {
    if (platform === "netease" || platform === "kugou" || platform === "kuwo" ||
        platform === "qqmusic" || platform === "migu" || platform === "music") return "music";
    if (platform === "generic") return "generic";
    return "video";
  }

  /**
   * 识别当前页面。
   * @returns {{platform:string, siteType:'video'|'music'|'generic', isDouyin:boolean}}
   */
  function detect() {
    const h = hostname();
    const platform = platformOf(h);
    return { platform, siteType: siteTypeOf(platform), isDouyin: platform === "douyin" };
  }

  window.DLK_DETECT = { detect, hostname, MUSIC_HOSTS, VIDEO_HOSTS, platformOf, siteTypeOf };
})();