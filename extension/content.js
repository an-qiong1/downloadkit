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

  // ── 弹层 / URL 作品形态 ─────────────────────────────────────────

  /** 从 URL query 解析 modal_id（首页/推荐页点开作品后的弹层形态）。
   *  例：https://www.douyin.com/jingxuan?modal_id=<aweme_id>
   */
  function parseModalWork() {
    const m = (location.search || "").match(/[?&]modal_id=(\d{15,20})/);
    return m ? { id: m[1] } : null;
  }

  /** 弹层里判断作品类型：视频 vs 图文（尽力而为，服务端下载时会再校正）。
   *  只看弹层容器内部，避免背景首页卡片的 video/img 干扰。
   *  实测判据（2026-12-03 两轮 DOM 取证）：
   *   - 视频弹层：容器内首个 video 是当前作品的真实视频流（blob:/http，非音乐）；
   *     大图（非头像 douyinpic/byteimg，>200px）只有 0~2 张（推荐卡缩略图）。
   *   - 图文弹层：容器内首个 video 是 BGM 音轨（ies-music/.mp3 src），
   *     大图数量显著更多（5+ 张，图片轮播）。
   */
  function detectModalKind() {
    const box = document.querySelector('[data-e2e="modal-video-container"]');
    const scope = box || document;

    // 容器内第一个 video 的 src（弹层当前作品优先）
    const first = scope.querySelector("video");
    const firstSrc = first ? (first.currentSrc || first.src || "") : "";
    const firstIsBgm = /ies-music|\.mp3|music/i.test(firstSrc);

    // 非头像大面积图片数（图文轮播强信号）
    let bigImgs = 0;
    scope.querySelectorAll('img[src*="douyinpic"], img[src*="byteimg"]').forEach((img) => {
      const src = img.getAttribute("src") || "";
      if (/avatar/.test(src)) return;
      const r = img.getBoundingClientRect();
      if (r.width > 200 && r.height > 200) bigImgs++;
    });

    // 图文：首 video 是 BGM 且有多张大图
    if (firstIsBgm && bigImgs >= 2) return "note";
    // 有真实视频流优先判视频
    const vids = [...scope.querySelectorAll("video")].filter((v) => {
      const src = (v.currentSrc || v.src || "");
      return src && !/ies-music|\.mp3|music/i.test(src);
    });
    if (vids.some((v) => v.readyState >= 2 && (v.duration || 0) > 0)) return "video";
    // 没视频流但有大图 → 图文
    if (bigImgs > 0) return "note";
    return "video";
  }

  /** 从 DOM 提取当前作品标题（弹层/作品页兜底 document.title 为空时用）。
   *  弹层描述元素 [data-e2e="video-desc"]；标题元素 .title.cursorPointer 带「展开」后缀。
   *  优先看弹层容器内部，避免取到背景推荐卡的标题。
   */
  function extractWorkDomTitle() {
    const box = document.querySelector('[data-e2e="modal-video-container"]');
    const scope = box || document;
    const clean = (s) => s.replace(/展开$/, "").trim().slice(0, 120);
    const desc = scope.querySelector('[data-e2e="video-desc"]');
    if (desc && desc.textContent.trim()) return clean(desc.textContent);
    // 容器内标题元素（带「展开」后缀的说明）
    const t = scope.querySelector(".title.cursorPointer");
    if (t && t.textContent.trim()) return clean(t.textContent);
    // 兜底：全局找第一个（弹层没渲染出来时）
    const g = document.querySelector('[data-e2e="video-desc"]');
    if (g && g.textContent.trim()) return clean(g.textContent);
    return "";
  }

  /** 当前 URL 对应的作品键：work:{id} / modal:{id} / 空。
   *  用来识别 SPA 切作品（URL 变了）时把预览切到新作品。
   */
  function currentUrlWorkKey() {
    const page = identifyPage();
    if (page.type === "work" && page.id) return "work:" + page.id;
    const m = parseModalWork();
    if (m) return "modal:" + m.id;
    return "";
  }

  /** 页面级作品同步：单作品页 / modal_id 变化时把预览切到当前作品。
   *  只在 URL 作品键变化时生效，不覆盖用户刚悬停出来的预览。
   */
  let lastUrlWorkKey = "";
  function syncAutoPreview() {
    const key = currentUrlWorkKey();
    if (key === lastUrlWorkKey) return;
    lastUrlWorkKey = key;
    if (!key) return;

    const page = identifyPage();
    let target;
    if (page.type === "work" && page.id) {
      target = {
        awemeId: page.id,
        kind: page.urlPath.startsWith("/note/") ? "note" : "video",
        url: `https://www.douyin.com${page.urlPath}`,
        title: document.title.replace(/ - 抖音$/, "").trim() || extractWorkDomTitle(),
        authorSecUid: "",
        fromPage: "work",
      };
    } else {
      const m = parseModalWork();
      const kind = detectModalKind();
      target = {
        awemeId: m.id,
        kind,
        url: `https://www.douyin.com/${kind === "note" ? "note" : "video"}/${m.id}`,
        title: extractWorkDomTitle(),
        authorSecUid: "",
        fromPage: "modal",
      };
    }
    if (lastPreview && lastPreview.awemeId === target.awemeId) return;
    lastPreview = { ...target, ts: Date.now() };
    broadcastState("auto");
  }

  /** 弹层元数据校正：init 时弹层容器可能还没渲染，
   *  等容器出现后重新判断 kind/标题（仅当预览仍是当前弹层作品时）。
   *  由定时器 syncAutoPreview 之后调用（syncAutoPreview 只在 URL 键变化时生效，
   *  而弹层 kind/标题可能在同 URL 下晚渲染，需要本函数补一次）。
   */
  function refreshModalMeta() {
    const m = parseModalWork();
    if (!m || !lastPreview || lastPreview.awemeId !== m.id) return;
    const kind = detectModalKind();
    const title = extractWorkDomTitle();
    const needUrlFix =
      lastPreview.kind !== kind &&
      lastPreview.url !== `https://www.douyin.com/${kind === "note" ? "note" : "video"}/${m.id}`;
    if (kind === lastPreview.kind && (!title || title === lastPreview.title)) return;
    const target = {
      ...lastPreview,
      kind,
      title: title || lastPreview.title,
      ts: Date.now(),
    };
    if (needUrlFix) {
      target.url = `https://www.douyin.com/${kind === "note" ? "note" : "video"}/${m.id}`;
    }
    lastPreview = target;
    broadcastState("modal-meta");
  }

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

    // 作品页/弹层：停留即视为预览（syncAutoPreview 统一处理，含 SPA 切页）
    syncAutoPreview();
    // 弹层晚渲染：等容器出现后补一次 kind/标题校正（定时器也会持续补，这里是首帧提前量）
    setTimeout(() => refreshModalMeta(), 3000);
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
  // syncAutoPreview 负责把预览切到当前 URL 对应的作品（单作品页/弹层）；
  // 只在 URL 作品键变化时生效，不覆盖用户刚悬停出来的预览。
  setInterval(() => {
    syncAutoPreview();
    refreshModalMeta(); // 弹层晚渲染时补校正 kind/标题/URL
    broadcastState("tick");
  }, 2000);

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