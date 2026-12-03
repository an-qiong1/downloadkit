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

  /** 尝试从元素或其链接解析作品 ID。
   *  支持 /video/{id} 和 /note/{id} 两种 href，以及二次跳转短链。
   */
  function parseWorkFromElement(el) {
    // 向上找最近的 <a>（作品卡片整体可点）
    let anchor = el.closest ? el.closest("a[href]") : null;
    if (!anchor) return null;
    const href = anchor.getAttribute("href") || "";
    const m = href.match(/\/(video|note)\/(\d{15,20})/);
    if (!m) return null;
    const kind = m[1] === "note" ? "note" : "video";
    const id = m[2];
    // 作者 ID：卡片内可能带，或从当前页拿
    const page = identifyPage();
    return {
      awemeId: id,
      kind,
      url: `https://www.douyin.com/${m[1]}/${id}`,
      title: extractCardTitle(anchor) || "",
      authorSecUid: page.secUid || "",
      fromPage: page.type,
    };
  }

  /** 尽量从卡片里提取标题（图片卡/视频卡的描述文本）。 */
  function extractCardTitle(anchor) {
    // 标题一般在卡片内部带 title 属性的元素，或描述容器
    const t = anchor.querySelector('[title]');
    if (t && t.getAttribute("title")) return t.getAttribute("title");
    // 兜底：页面 title（首屏）
    return "";
  }

  // ── 事件监听 ────────────────────────────────────────────────────

  /** 用事件委托监听卡片悬停：性能好、SPA 新卡片也能命中。 */
  function setupPreviewTracking() {
    document.addEventListener(
      "mouseover",
      (e) => {
        // 只对真正悬停在卡片上时更新预览
        const el = e.target;
        if (!el || !el.closest) return;
        const work = parseWorkFromElement(el);
        if (work) {
          lastPreview = { ...work, ts: Date.now() };
          broadcastState("preview");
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
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg && msg.type === "getState") {
      sendResponse({ page: identifyPage(), preview: lastPreview, ts: Date.now() });
    }
    return true;
  });
})();