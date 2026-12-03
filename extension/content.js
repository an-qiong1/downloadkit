// DownloadKit 下载助手 — 内容脚本
// 职责：
//  1. 识别当前页面：作者主页 / 单作品页 / 其他
//  2. 作者主页：提取作者昵称 + sec_uid，广播给 background
//  3. 最近预览：监听作品卡片的鼠标悬停，记住最后一次预览的作品
//     预览记录按标签页保存，hover 结束、菜单开关都不清除
// 本脚本不插入任何可见按钮、不改变页面布局（PLAN 0.2-2）。

(() => {
  "use strict";

  // ── 页面识别 ────────────────────────────────────────────────────

  /** 从当前 URL 识别页面类型。
   *  @returns {{type:string, id?:string, secUid?:string}}
   *    type: "creator" | "work" | "other"
   */
  function identifyPage() {
    const path = location.pathname; // 如 /video/123 /note/123 /user/xxx
    const segments = path.split("/").filter(Boolean);
    // 作者主页: /user/{sec_uid}
    if (segments[0] === "user" && segments[1]) {
      return { type: "creator", secUid: segments[1] };
    }
    // 单作品页: /video/{id} 或 /note/{id}
    if ((segments[0] === "video" || segments[0] === "note") && segments[1]) {
      return { type: "work", id: segments[1], urlPath: path };
    }
    // 可能还有 /share/ 等
    return { type: "other", url: location.href };
  }

  // ── 作者信息提取（创作者主页） ──────────────────────────────────

  /** 从创作者主页 DOM 提取作者信息。
   *  抖音作者名通常在 h1[title] 或带特定 class 的节点里。
   */
  function extractCreatorInfo() {
    // 常见选择器（抖音前端多次改版，尽力而为 + 结构化数据兜底）
    const selectors = [
      'h1[title]',
      'h1',
      '[data-e2e="user-title"]',
      '.wC4ZkVvq', // 老版作者名 class
    ];
    let nickname = "";
    for (const sel of selectors) {
      const el = document.querySelector(sel);
      if (el && el.textContent.trim()) {
        nickname = el.textContent.trim();
        break;
      }
    }
    // 兜底：页面 JSON-LD / __NEXT_DATA__ 里找作者名
    if (!nickname) {
      const jsonLd = document.querySelector('script[type="application/ld+json"]');
      if (jsonLd) {
        try {
          const data = JSON.parse(jsonLd.textContent || "{}");
          if (data.name) nickname = data.name;
        } catch (_) { /* ignore */ }
      }
    }
    return { nickname: nickname || "" };
  }

  // ── 最近预览采集 ────────────────────────────────────────────────

  /** 最近一次预览到的作品（内存 + 广播）。 */
  let lastPreview = null;

  /** 尝试从元素或其所在卡片解析作品 ID。
   *  支持三种卡片形态：
   *   A. 作者页 / 搜索页：<a href="//www.douyin.com/video/xxx" / note/xxx>
   *   B. 首页精选（/jingxuan）：<div ... data-aweme-id="xxx" href="//www.douyin.com/video/xxx">
   *      （div 带 href 属性，不是 <a> 标签，且常有 data-aweme-id 直给 ID）
   *   C. 其他带 data-aweme-id 的容器（悬停兜底）
   */
  function parseWorkFromElement(el) {
    // 1. 向上找 <a>（作者页卡片形态）
    let anchor = el.closest ? el.closest("a[href]") : null;
    if (anchor) {
      const href = anchor.getAttribute("href") || "";
      const m = href.match(/\/(video|note)\/(\d{15,20})/);
      if (m) {
        const kind = m[1] === "note" ? "note" : "video";
        const id = m[2];
        const page = identifyPage();
        return {
          awemeId: id,
          kind,
          url: `https://www.douyin.com/${m[1]}/${id}`,
          title: extractCardTitle(anchor) || "",
          authorSecUid: page.secUid || extractAuthorFromCard(anchor),
          fromPage: page.type,
        };
      }
    }

    // 2. 首页等 div 卡片：data-aweme-id 直给 or href 属性
    let card = el.closest ? el.closest("[data-aweme-id]") : null;
    if (card) {
      const id = card.getAttribute("data-aweme-id");
      if (id && /^\d{15,20}$/.test(id)) {
        const href = card.getAttribute("href") || "";
        const m = href.match(/\/(video|note)\//);
        const kind = (m && m[1] === "note") ? "note" : "video";
        const page = identifyPage();
        return {
          awemeId: id,
          kind,
          url: `https://www.douyin.com/${kind}/${id}`,
          title: extractCardTitle(card) || "",
          authorSecUid: page.secUid || extractAuthorFromCard(card),
          fromPage: page.type,
        };
      }
    }

    // 3. 兜底：href 属性带作品（div 形态，如精选卡片）
    let holder = el.closest ? el.closest('[href*="/video/"], [href*="/note/"]') : null;
    if (holder && holder.tagName !== "A") {
      const href = holder.getAttribute("href") || "";
      const m = href.match(/\/(video|note)\/(\d{15,20})/);
      if (m) {
        const kind = m[1] === "note" ? "note" : "video";
        const id = m[2];
        const page = identifyPage();
        return {
          awemeId: id,
          kind,
          url: `https://www.douyin.com/${m[1]}/${id}`,
          title: extractCardTitle(holder) || "",
          authorSecUid: page.secUid || "",
          fromPage: page.type,
        };
      }
    }
    return null;
  }

  /** 从卡片里提取作者 sec_uid（首页卡片无作者页上下文时兜底）。 */
  function extractAuthorFromCard(card) {
    const a = card.querySelector ? card.querySelector("a[href*='/user/']") : null;
    if (!a) return "";
    const m = (a.getAttribute("href") || "").match(/\/user\/([^/?]+)/);
    return m ? m[1] : "";
  }

  /** 尽量从卡片里提取标题。
   *  首页精选卡片的标题在 img[alt]（完整、可读），
   *  作者页卡片标题在 [title] 属性或页面 title。
   */
  function extractCardTitle(card) {
    // 1. 卡片内 img alt（首页精选卡片标题最全）
    const img = card.querySelector ? card.querySelector("img[alt]") : null;
    if (img) {
      const alt = img.getAttribute("alt") || "";
      if (alt.trim() && alt.trim() !== "icon") return alt.trim().slice(0, 80);
    }
    // 2. 带 title 属性的元素
    const t = card.querySelector ? card.querySelector("[title]") : null;
    if (t && t.getAttribute("title")) return t.getAttribute("title").trim();
    // 3. 视频元素 title
    const v = card.querySelector ? card.querySelector("video[title]") : null;
    if (v && v.getAttribute("title")) return v.getAttribute("title").trim();
    return "";
  }

  // ── 事件监听 ────────────────────────────────────────────────────

  /** 防抖：同一作品短时间内不重复广播（快速扫过卡片也不刷屏）。 */
  let lastBroadcast = { awemeId: null, ts: 0 };
  const DEBOUNCE_MS = 800;

  /** 用事件委托监听卡片悬停：性能好、SPA 新卡片也能命中。 */
  function setupPreviewTracking() {
    document.addEventListener(
      "mouseover",
      (e) => {
        // 只对真正悬停在卡片上时更新预览
        const el = e.target;
        if (!el || !el.closest) return;
        const work = parseWorkFromElement(el);
        if (work && work.awemeId) {
          const now = Date.now();
          // 同一作品：限频（首次立即广播，之后 800ms 内不再重复）
          if (lastBroadcast.awemeId === work.awemeId &&
              now - lastBroadcast.ts < DEBOUNCE_MS) return;
          lastBroadcast = { awemeId: work.awemeId, ts: now };
          if (work.awemeId !== (lastPreview && lastPreview.awemeId)) {
            lastPreview = { ...work, ts: now };
            broadcastState("preview");
          }
        }
      },
      { passive: true }
    );

    // 单作品页：停留即视为预览
    const page = identifyPage();
    if (page.type === "work" && page.id) {
      lastPreview = {
        awemeId: page.id,
        kind: page.urlPath.startsWith("/note/") ? "note" : "video",
        url: `https://www.douyin.com${page.urlPath}`,
        title: document.title.replace(/ - 抖音$/, "").trim() || "",
        authorSecUid: "",
        fromPage: "work",
        ts: Date.now(),
      };
      broadcastState("preview");
    }
  }

  // ── 状态广播 ────────────────────────────────────────────────────

  /** 把当前页面状态发给 background（预约定时 + 事件触发双保险）。 */
  function broadcastState(reason) {
    const page = identifyPage();
    let creator = null;
    if (page.type === "creator" && page.secUid) {
      creator = { secUid: page.secUid, ...extractCreatorInfo() };
    }
    chrome.runtime.sendMessage(
      {
        type: "pageState",
        page,
        creator,
        preview: lastPreview,
        reason: reason || "tick",
      },
      () => { chrome.runtime.lastError; /* popup 没开时忽略 */ }
    );
  }

  // 定时广播（SPA 切页后不用靠事件也能收敛到正确状态）
  setInterval(() => broadcastState("tick"), 2000);

  // 初次上报
  setupPreviewTracking();
  broadcastState("init");

  // 收到 background 查询时立即回当前状态（popup 打开用）
  // 注意：必须带上 creator（作者主页区渲染依赖它），否则 popup 会显示"未知作者"
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "getState") {
      const page = identifyPage();
      let creator = null;
      if (page.type === "creator" && page.secUid) {
        creator = { secUid: page.secUid, ...extractCreatorInfo() };
      }
      sendResponse({ page, creator, preview: lastPreview, ts: Date.now() });
    }
    return true;
  });
})();