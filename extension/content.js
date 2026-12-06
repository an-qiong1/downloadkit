// DownloadKit 下载助手 — 内容脚本
// 职责：
//  1. 识别当前页面：作者主页 / 单作品页 / 其他
//  2. 作者主页：提取作者昵称 + sec_uid，广播给 background
//  3. 最近预览：监听作品卡片的鼠标悬停，记住最后一次预览的作品
//     预览记录按标签页保存，hover 结束、菜单开关都不清除
// 本脚本不插入任何可见按钮、不改变页面布局（PLAN 0.2-2）。

(() => {
  "use strict";

  // ── 平台分流（v0.5.0）──────────────────────────────────────────
  // 抖音继续走本文件的专用逻辑；其它平台由 generic-adapter.js 处理，
  // 这里直接退出，避免抖音 DOM 选择器污染通用页。
  if (window.DLK_DETECT && !window.DLK_DETECT.detect().isDouyin) return;

  // ── 页面识别 ────────────────────────────────────────────────────

  /** 从当前 URL 识别页面类型。
   *  @returns {{type:string, id?:string, secUid?:string}}
   *    type: "creator" | "work" | "other"
   */
  function identifyPage() {
    const path = location.pathname; // 如 /video/123 /note/123 /user/xxx
    const segments = path.split("/").filter(Boolean);
    const host = location.hostname || "";
    // 分享短链 / 移动域名：脚本已注入（manifest 补了域名），但落地页未必是 www
    // 这类页本身没有可用作品 DOM，交给后续跳转；先如实标记类型，别落空态误导。
    if (host === "v.douyin.com" || host === "m.douyin.com" || host === "www.iesdouyin.com") {
      return { type: "shortlink", url: location.href };
    }
    // 作者主页: /user/{sec_uid}
    if (segments[0] === "user" && segments[1]) {
      return { type: "creator", secUid: segments[1] };
    }
    // 单作品页: /video/{id} 或 /note/{id}
    if ((segments[0] === "video" || segments[0] === "note") && segments[1]) {
      return { type: "work", id: segments[1], urlPath: path };
    }
    // 浏览/播放页形态：首页精选、推荐流、关注、搜索、直播。
    // 这些页没有 URL 里的作品 id，靠 detectPlayingWork / hover 识别当前作品。
    const FEED_SEGMENTS = ["jingxuan", "recommend", "follow", "search", "live"];
    if (segments.length && FEED_SEGMENTS.includes(segments[0])) {
      return { type: "feed", feed: segments[0], url: location.href };
    }
    // 根路径「/」也是浏览态
    if (!segments.length) {
      return { type: "feed", feed: "home", url: location.href };
    }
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
  /** 用户最后一次"主动悬停卡片"的时刻。
   *  syncPlayingPreview 会从播放器 DOM 读当前在播作品并覆盖预览；
   *  但在作品页/推荐流里，用户悬停侧栏卡片时页面主视频仍可见，
   *  它会立刻把预览抢回页面视频（表现为"悬停 A 却读到页面视频"）。
   *  用它做「谁更新不让步」判断：悬停比播放器同步更近 → 播放器让路。 */
  let lastHoverAt = 0;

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
          cover: extractCover(anchor),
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
          cover: extractCover(card),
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
          cover: extractCover(holder),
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

  /** 从卡片/容器里提取封面图 URL（清单缩略图用）。
   *  优先级：播放器 poster（全屏/沉浸播放器最稳）→ 卡片主图 img[alt]（过滤头像）→
   *  douyinpic / byteimg 大图（过滤头像尺寸）→ 行内背景图 url() 兜底。
   *  拿不到返回空串，popup 里就不显示缩略图（不阻塞入列）。
   */
  function extractCover(card) {
    if (!card || !card.querySelector) return "";
    // 0. 播放器 poster（全屏/沉浸播放器封面最稳，优先检查，避免被头像抢先）
    const v = card.querySelector("video[poster]");
    if (v && v.getAttribute("poster")) return v.getAttribute("poster");
    // 1. 卡片主图（img[alt] 的 src 就是封面）
    const img = card.querySelector("img[alt]");
    if (img) {
      const src = img.getAttribute("src") || "";
      // 头像特征：~crop / 100x100 / aweme-avatar / avatar | icon 都排除
      if (src && !/avatar|icon|aweme-avatar|100x100|~crop/i.test(src) && /^https?:/.test(src)) return src;
    }
    // 3. 兜底：douyinpic / byteimg 大图（排除头像小图）
    const big = card.querySelector('img[src*="douyinpic"], img[src*="byteimg"]');
    if (big) {
      const src = big.getAttribute("src") || "";
      if (src && !/avatar|icon|aweme-avatar|100x100|~crop/i.test(src) && /^https?:/.test(src)) return src;
    }
    // 4. 行内背景图 url() 兜底
    const bg = card.querySelector('[style*="background"]');
    if (bg) {
      const m = (bg.getAttribute("style") || "").match(/url\(["']?([^"']+)["']?\)/);
      if (m && m[1] && !/avatar|icon|aweme-avatar|100x100|~crop/i.test(m[1]) && /^https?:/.test(m[1])) return m[1];
    }
    return "";
  }

  /** 从当前作品 DOM 提取图文大图直链（B 兜底：服务不可用时浏览器直下）。
   *  只收 douyinpic/byteimg 非头像大图（轮播图片），去重、去 blob/data。
   *  拿不到返回空数组（不影响正常流程）。
   */
  function extractImageUrls() {
    const box = modalBox();
    const scope = box || document;
    const seen = new Set();
    const urls = [];
    scope.querySelectorAll('img[src*="douyinpic"], img[src*="byteimg"]').forEach((img) => {
      const src = img.getAttribute("src") || img.src || "";
      if (!/^https?:/.test(src)) return;
      if (/avatar|icon/i.test(src)) return;
      if (seen.has(src)) return;
      // 只收明显是正文大图（widthLarge 等 CDN 参数或足够大的 rect）
      const r = img.getBoundingClientRect ? img.getBoundingClientRect() : null;
      if (!r || (r.width < 200 && r.height < 200)) {
        // 未渲染进视口的轮播图 rect 可能是 0，但还是正文候选；保留（服务端会再过滤）
        if (r && r.width === 0 && r.height === 0) {
          seen.add(src);
          urls.push(src);
        }
        return;
      }
      seen.add(src);
      urls.push(src);
    });
    return urls.slice(0, 50); // 上限 50 张，防刷屏
  }

  // ── 事件监听 ────────────────────────────────────────────────────

  /** 防抖：同一作品短时间内不重复广播（快速扫过卡片也不刷屏）。 */
  let lastBroadcast = { awemeId: null, ts: 0 };
  // tick 广播去重：同一 preview id + 同一 creator secUid，连续两 tick 内容没变就不广播，
  // 避免 popup 收到无意义的 tabStateChanged 而重复重建 DOM（作者主页闪烁）。
  let lastBroadcastSig = null;
  const DEBOUNCE_MS = 800;

  // ── 弹层 / URL 作品形态 ─────────────────────────────────────────

  /** 弹层播放容器（全站唯一入口）。
   *  抖音真实 DOM（2026-12-05 真机取证）：
   *    <div id="dy-modal-video-container-waterFall" class="... modal-video-container ...">
   *  即 data-e2e 属性**不存在**，只有 id/class 里带 modal-video-container。
   *  以前 5 处调用点各自写死 `[data-e2e="modal-video-container"]`，全站取到 null，
   *  导致封面/kind/图文直链静默失效（只有 parseModalWork 一处带了 fallback）。
   *  现在统一走这里，改版只需要改一个字符串。
   */
  function modalBox() {
    return document.querySelector(
      '[data-e2e="modal-video-container"], [id*="modal-video-container"], [class*="modal-video-container"]'
    );
  }

  /** 解析弹层作品 id：先 URL query，再弹层容器 DOM 兜底。
   *  例：https://www.douyin.com/jingxuan?modal_id=<aweme_id>
   *  真实点击有时不写 modal_id，改为从 modal-video-container 里读
   *  data-aweme-id / 关联 /video|/note 链接（去掉 URL 唯一依赖）。
   */
  function parseModalWork() {
    const m = (location.search || "").match(/[?&]modal_id=(\d{15,20})/);
    if (m) return { id: m[1] };
    const box = modalBox();
    const domId = box ? findWorkIdIn(box) : "";
    return domId ? { id: domId } : null;
  }

  /** 弹层里判断作品类型：视频 vs 图文（尽力而为，服务端下载时会再校正）。
   *  只看弹层容器内部，避免背景首页卡片的 video/img 干扰。
   *  实测判据（2026-12-03 两轮 DOM 取证 + 弹层真下载回归）：
   *   - 视频弹层：容器内首个 video 是真实视频流（blob:/http 非音乐），
   *     src 在弹层打开的瞬间就是 blob:，不依赖 readyState。
   *   - 图文弹层：容器内首个 video 是 BGM 音轨（ies-music/.mp3 src）。
   *   - 大图（非头像 douyinpic/byteimg >200px）只作无视频时的兜底：
   *     视频弹层容器也有 2 张推荐卡缩略图，必须 >=2 才敢判 note。
   *   拿不准时返回 null，由 refreshModalMeta 下轮补判，绝不武断。
   */
  function detectModalKind() {
    const box = modalBox();
    if (!box) return null; // 容器还没渲染，等

    const first = box.querySelector("video");
    if (first) {
      const src = first.currentSrc || first.src || "";
      if (/ies-music|\.mp3|\/music/i.test(src)) return "note"; // BGM 音轨 → 图文
      if (src) return "video"; // blob:/真实视频流 → 视频
    }

    // 无 video 或 src 还没挂：图片轮播信号
    let bigImgs = 0;
    box.querySelectorAll('img[src*="douyinpic"], img[src*="byteimg"]').forEach((img) => {
      const src = img.getAttribute("src") || "";
      if (/avatar/.test(src)) return;
      const r = img.getBoundingClientRect();
      if (r.width > 200 && r.height > 200) bigImgs++;
    });
    if (bigImgs >= 2) return "note";
    return null; // 拿不准，下轮 refreshModalMeta 再判
  }

  /** 从 DOM 提取当前作品标题（弹层/作品页兜底 document.title 为空时用）。
   *  弹层描述元素 [data-e2e="video-desc"]；标题元素 .title.cursorPointer 带「展开」后缀。
   *  优先看弹层容器内部，避免取到背景推荐卡的标题。
   */
  function extractWorkDomTitle() {
    const box = modalBox();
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
    // 播放页（/video/<id>）用的是另一套 DOM，没有 modal-video-container。
    // 这里补播放页专用的标题来源，否则预览卡只能退化显示「视频作品」。
    const page = identifyPage();
    if (page.type === "work") {
      const sels = [
        '[data-e2e="video-desc"]',
        'h1[data-e2e="video-title"]',
        '.video-info-detail h1',
        'h1',
      ];
      for (const sel of sels) {
        const el = document.querySelector(sel);
        if (el && el.textContent.trim()) {
          const t2 = clean(el.textContent);
          if (t2) return t2;
        }
      }
      // 最后兜底：页面 title（形如「标题 - 抖音」）
      const docTitle = (document.title || "").replace(/\s*-\s*抖音\s*$/, "").trim();
      if (docTitle && docTitle !== "抖音") return docTitle.slice(0, 120);
    }
    return "";
  }

  /** 判断 video 是否属于「作品卡片内的悬停预览小播放器」（预览播放）。
   *  主页悬停卡片时，卡片内会冒出预览小播放器（带 video_<id>），
   *  但它只是悬停预览，不是页面真正在播的主视频——把它当「正在播放」会把
   *  真正的主视频挤掉（用户实测：悬停预览被识别成正在播放，真正在播识别不到）。
   *
   *  ⚠️ 不能用 xgplayer 做区分信号：主页主播放器真播放时**同样用 xgplayer**
   *  （真机取证 home_main_chain_diag：主播放器链是 video → xgplayer →
   *  basePlayerContainer → slider-video → video_<id> sliderVideo，与悬停预览
   *  的 xgplayer 完全相同）。所以只认**卡片容器特征类**——预览播放器一定在
   *  卡片里，主播放器不在：
   *    discover-video-card-item / waterfall-videoCardContainer /
   *    jingxuanVideoCard / isSmallCard。 */
  function isCardPreviewVideo(v) {
    let n = v;
    for (let i = 0; i < 14 && n && n.tagName !== "BODY"; i++) {
      const cls = (n.className || "").toString();
      if (/discover-video-card-item|waterfall-videoCardContainer|jingxuanVideoCard|isSmallCard/.test(cls)) {
        return true;
      }
      n = n.parentElement;
    }
    return false;
  }

  /** 从页面 DOM 读当前正在播放/浏览的作品 id。
   *  信号按可靠性排序（只认「可见视频 + 它的祖先链」，绝不用弹层容器里第一个
   *  data-aweme-id——那个常是推荐卡/相邻视频，会把预览抢成上一条）：
   *   1. 可见 video 祖先链上的 video_<id> class（弹层/作品页有效）
   *   2. 可见 video 祖先链上的 data-aweme-id 属性（前端改版后 class 可能变）
   *   3. 可见 video 的 src 含 aweme_id 参数（feed 小窗自动播放兜底）
   *  卡片内的悬停预览小播放器（isCardPreviewVideo）直接跳过，不算「正在播放」。
   *  只在「有可见 video」时启用，首页静态卡（无 video）不会误触发。
   *  @returns {{id:string,kind:string,title:string}|null}
   */
  function detectPlayingWork() {
    const vids = document.querySelectorAll("video");
    for (const v of vids) {
      const r = v.getBoundingClientRect();
      // feed 里的小窗播放器可能只有 120px 高，放宽到「宽>=120 且高>=80」
      if (r.width < 120 || r.height < 80) continue;
      // 卡片内的悬停预览小播放器不算「正在播放」——它是预览，不是主视频
      if (isCardPreviewVideo(v)) continue;
      let n = v;
      for (let i = 0; i < 14 && n && n.tagName !== "BODY"; i++) {
        const cls = (n.className || "").toString();
        const m = cls.match(/(?:^|\s)video_(\d{15,20})(?:\s|$)/);
        if (m) {
          return {
            id: m[1],
            kind: detectModalKind() === "note" ? "note" : "video",
            title: extractWorkDomTitle(),
            cover: extractCover(n) || (v.getAttribute("poster") || ""),
          };
        }
        // data-aweme-id 兜底（class 改版后仍可能保留 data 属性）
        const dataId = n.getAttribute && n.getAttribute("data-aweme-id");
        if (dataId && /^\d{15,20}$/.test(dataId)) {
          return {
            id: dataId,
            kind: detectModalKind() === "note" ? "note" : "video",
            title: extractWorkDomTitle(),
            cover: extractCover(n) || (v.getAttribute("poster") || ""),
          };
        }
        n = n.parentElement;
      }
      // video src 参数兜底（feed 自动播有时在 src 里带 aweme_id）
      const src = v.currentSrc || v.src || "";
      const sm = src.match(/[?&]aweme_id=(\d{15,20})/);
      if (sm) {
        return {
          id: sm[1],
          kind: "video",
          title: extractWorkDomTitle(),
          cover: v.getAttribute("poster") || "",
        };
      }
    }
    return null;
  }

  /** 在容器内找作品 id：优先 video_<id> class（当前播放），
   *  再退 data-aweme-id / 关联 /video|/note 链接（可能是推荐卡，故殿后）。 */
  function findWorkIdIn(root) {
    if (!root || !root.querySelector) return "";
    // 1. video_<id> class —— 挂在当前播放作品容器上，最可靠
    const withClass = root.querySelector('[class*="video_"]');
    if (withClass) {
      const m = (withClass.className || "").toString().match(/(?:^|\s)video_(\d{15,20})(?:\s|$)/);
      if (m) return m[1];
    }
    // 2. data-aweme-id 属性
    const withData = root.querySelector("[data-aweme-id]");
    if (withData) {
      const id = withData.getAttribute("data-aweme-id") || "";
      if (/^\d{15,20}$/.test(id)) return id;
    }
    // 3. 关联链接
    const a = root.querySelector('a[href*="/video/"], a[href*="/note/"]');
    if (a) {
      const m = (a.getAttribute("href") || "").match(/\/(video|note)\/(\d{15,20})/);
      if (m) return m[2];
    }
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

  // ── 预览来源权威度 ──────────────────────────────────────────────
  // 真机问题（2026-12-05）：从「精选」点开卡片 → 弹层 → 进全屏，URL 一直是
  // ?modal_id=xxx（"进入全屏"只是把同一个弹层放大，不改 URL、不改 DOM 结构），
  // 而预览的 fromPage 一直停在点卡片那一刻的 "feed"/"other"。
  // popup 的预览卡白名单只认 work/player/modal，于是：
  //   问题2 播放页对在播视频完全没反应（预览卡不出）
  //   问题3 「加入待下载」按钮根本看不到（它就在预览卡里）
  // 三处"同一作品"分支以前都只补封面/标题，从不升级来源 → 这里统一收口。
  const FROM_PAGE_RANK = { other: 1, feed: 1, creator: 1, work: 2, modal: 3, player: 4 };

  /** 只在权威度提升时改写 lastPreview.fromPage。
   *  @returns {boolean} 真的升级了才返回 true —— 调用方据此决定是否广播，
   *    否则 2s tick 每轮都会广播一次（只有 tick 自己的 sig 去重，挡不住别的 reason）。
   */
  function upgradeFromPage(next) {
    if (!lastPreview || !next) return false;
    const cur = FROM_PAGE_RANK[lastPreview.fromPage] || 0;
    const want = FROM_PAGE_RANK[next] || 0;
    if (want <= cur) return false;
    lastPreview = { ...lastPreview, fromPage: next, ts: Date.now() };
    return true;
  }

  /** 弹层是否真的开着（防止背景里残留的隐藏容器把来源误升级）。
   *  判据：URL 带 modal_id（点卡片就会有）或容器实测占到了可观面积。
   */
  function isModalOpen() {
    if (/[?&]modal_id=\d{15,20}/.test(location.search || "")) return true;
    const box = modalBox();
    if (!box) return false;
    if (typeof box.getBoundingClientRect !== "function") return true;
    const r = box.getBoundingClientRect();
    return r.width >= 200 && r.height >= 200;
  }

  /** 页面级作品同步：单作品页 / modal_id 变化时把预览切到当前作品。
   *  只在 URL 作品键变化时生效，不覆盖用户刚悬停出来的预览。
   */
  let lastUrlWorkKey = "";
  function syncAutoPreview() {
    // 实时播放器预览优先：URL 往往滞后（切作品后 modal_id/video id 才更新），
    // 若放任 URL 分支覆盖，会把刚切到的新视频抢回「上一条」。
    // 但离开播放页后（detectPlayingWork 检测不到视频）必须解锁，让 URL 接管，
    // 否则预览永久卡在上一个 player 作品 —— SPA 无刷新切页时尤其会发生。
    if (lastPreview && lastPreview.fromPage === "player") {
      if (detectPlayingWork()) return;
      // 已不在播放器：放弃 player 标记，交给下面的 URL 分支
      lastPreview = null;
    }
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
        cover: extractCover(document) || "",
        authorSecUid: "",
        fromPage: "work",
      };
    } else {
      const m = parseModalWork();
      // detectModalKind 拿不准时返回 null：先按 video 占位建预览，
      // refreshModalMeta 拿到确定 kind 后会修正 kind/URL。
      const kind = detectModalKind() || "video";
      const box = modalBox();
      target = {
        awemeId: m.id,
        kind,
        url: `https://www.douyin.com/${kind === "note" ? "note" : "video"}/${m.id}`,
        title: extractWorkDomTitle(),
        cover: extractCover(box || document) || "",
        authorSecUid: "",
        fromPage: "modal",
      };
    }
    if (lastPreview && lastPreview.awemeId === target.awemeId) {
      // 同一作品：只升级来源（feed/other → work/modal），不再重复建预览。
      // 以前这里直接 return，用户从精选卡点进弹层时 fromPage 永远停在 "feed"。
      const wantFrom = page.type === "work" && page.id
        ? "work"
        : (isModalOpen() ? "modal" : "");
      if (upgradeFromPage(wantFrom)) broadcastState("auto");
      return;
    }
    lastPreview = { ...target, ts: Date.now() };
    broadcastState("auto");
  }

  /** 从播放器 DOM 同步当前播放作品（主页 feed 与全屏/沉浸播放页都走这里）。
   *  独立于 URL key——切作品时 URL 的 modal_id 可能不变，必须靠 DOM 信号。
   *  只在检测到可见播放器的 video_<id> 时生效；首页静态卡无可见 video，不会误触发。
   *  主页不做悬停让路，保证「正在播放」的视频能被识别。 */
  function syncPlayingPreview() {
    // 主页（feed）：以「正在播放」为准识别当前视频。主页浏览时鼠标常停在卡片上，
    //   若沿用旧逻辑「刚悬停过就 5 秒让路」，播放识别会被悬停一直挡住，
    //   主页在播的视频永远识别不到。所以主页不做悬停让路，直接认正在播的这条。
    // 作品页/弹层（work/modal）：保留悬停让路，避免「悬停 A 却读到页面视频」。
    const page = identifyPage();
    if (page.type !== "feed" && lastHoverAt && Date.now() - lastHoverAt < 5000) return;
    const playing = detectPlayingWork();
    if (!playing) return;
    if (lastPreview && lastPreview.awemeId === playing.id) {
      // 同一作品：封面/标题可能晚渲染（全屏页封面常晚 1~2 秒），补一次。
      // reason 用 "cover"——background 只认 hoverdwell 入列，
      // 这条路绝不会把播放页作品塞进清单，只会给已在清单的项补封面。
      const changed = {};
      if (playing.cover && playing.cover !== lastPreview.cover) changed.cover = playing.cover;
      if (playing.title && playing.title !== lastPreview.title) changed.title = playing.title;
      // 播放器 DOM 认得出来 = 确实在播，来源权威度最高（player）。
      // 三处"同一作品"分支里只有这一处能把 modal/feed/other 升到 player。
      if (Object.keys(changed).length) {
        lastPreview = { ...lastPreview, ...changed, ts: Date.now() };
      }
      const upgraded = upgradeFromPage("player");
      if (upgraded) {
        broadcastState("auto"); // 来源变了必须广播，否则 popup 的预览卡永远不出来
      } else if (Object.keys(changed).length) {
        broadcastState("cover");
      }
      return;
    }
    lastUrlWorkKey = "player:" + playing.id; // 防止 syncAutoPreview 用旧 URL 键抢回去
    lastPreview = {
      awemeId: playing.id,
      kind: playing.kind,
      url: `https://www.douyin.com/${playing.kind === "note" ? "note" : "video"}/${playing.id}`,
      title: playing.title,
      cover: playing.cover || "",
      authorSecUid: "",
      fromPage: "player",
      ts: Date.now(),
    };
    broadcastState("auto");
  }

  /** 弹层元数据校正：init 时弹层容器可能还没渲染，
   *  等容器出现后重新判断 kind/标题（仅当预览仍是当前弹层作品时）。
   *  由定时器 syncAutoPreview 之后调用（syncAutoPreview 只在 URL 键变化时生效，
   *  而弹层 kind/标题可能在同 URL 下晚渲染，需要本函数补一次）。
   */
  function refreshModalMeta() {
    if (lastPreview && lastPreview.fromPage === "player") {
      if (detectPlayingWork()) return;
      lastPreview = null; // 离开播放器，解锁让 URL/弹层分支接管
    }
    const m = parseModalWork();
    if (!m || !lastPreview || lastPreview.awemeId !== m.id) return;
    // 弹层还开着、里面就是这条作品 → 来源至少是 modal。
    // 这条是问题2/3 的主修复点：从精选卡点开弹层后走的是 "auto" 分支，
    // 若用户又进全屏（URL/DOM 都不变），这里负责把 feed/other 升到 modal。
    // isModalOpen 兜一层：抖音关闭弹层后容器不一定卸载，残留的隐藏容器
    // 不能让一个"悬停预览"被误判成弹层作品。
    const upgraded = isModalOpen() && upgradeFromPage("modal");
    const kind = detectModalKind();
    const title = extractWorkDomTitle();
    const changed = {};

    // 只有拿到确定 kind 才覆盖（null = 拿不准，下轮再试）
    if (kind && kind !== lastPreview.kind) {
      changed.kind = kind;
      const wantUrl = `https://www.douyin.com/${kind === "note" ? "note" : "video"}/${m.id}`;
      if (lastPreview.url !== wantUrl) changed.url = wantUrl;
    }
    // 标题非空且和当前不同才覆盖
    if (title && title !== lastPreview.title) changed.title = title;
    // 封面：弹层渲染完成后重取（此时大图/播放器已挂上）
    const box = modalBox();
    const cover = extractCover(box || document) || "";
    if (cover && cover !== lastPreview.cover) changed.cover = cover;
    if (Object.keys(changed).length) {
      lastPreview = { ...lastPreview, ...changed, ts: Date.now() };
    }
    if (upgraded) broadcastState("auto");        // 来源升级必须让 popup 知道
    else if (Object.keys(changed).length) broadcastState("modal-meta");
  }

  /** 用事件委托监听卡片悬停：性能好、SPA 新卡片也能命中。 */
  function setupPreviewTracking() {
    // 悬停停留判定：记录候选卡片的「屏幕矩形 + 鼠标物理坐标」，只靠坐标判断停留。
    // 不用 mouseout/elementFromPoint —— 抖音卡片浮层/动画会让 DOM 命中抖动，
    // 误判「划走」反复取消计时，导致停着也加不上（用户实测偶发漏加）。
    let hoverCandidate = null;          // { work, since, rect, el }
    let mousePos = { x: -1, y: -1 };

    document.addEventListener("mousemove", (e) => {
      mousePos.x = e.clientX;
      mousePos.y = e.clientY;
    }, { passive: true });

    // 取作品卡片的可视矩形（向上找带 href/data-aweme-id 的卡片容器）
    function cardRectOf(el) {
      let node = el;
      while (node && node !== document.body) {
        if (node.getAttribute && (node.getAttribute("data-aweme-id") ||
            /\/video\/|\/note\//.test(node.getAttribute("href") || ""))) {
          const r = node.getBoundingClientRect();
          if (r.width > 40 && r.height > 40) {
            return { x: r.x, y: r.y, w: r.width, h: r.height };
          }
        }
        node = node.parentElement;
      }
      return null;
    }
    const inRect = (p, r, pad) => r && p.x >= r.x - pad && p.x <= r.x + r.w + pad &&
                                  p.y >= r.y - pad && p.y <= r.y + r.h + pad;
    // 判定前从锚点元素实时重取矩形：抖音卡片浮层/滚动会移动卡片，
    // 缓存的旧矩形和鼠标坐标对不上会让停留判定反复清空重来（实测微动/滚动偶发加不上）。
    // 元素失效（SPA 切页/虚拟列表回收）时仍退回缓存矩形。
    function freshRectOf(cand) {
      if (cand.el && cand.el.isConnected) {
        const r = cardRectOf(cand.el);
        if (r) return r;
      }
      return cand.rect;
    }

    document.addEventListener(
      "mouseover",
      (e) => {
        // 只对真正悬停在卡片上时更新预览
        const el = e.target;
        if (!el || !el.closest) return;
        const work = parseWorkFromElement(el);
        if (!work || !work.awemeId) return;
        const rect = cardRectOf(el);
        if (!rect) return;
        const now = Date.now();
        // 同一作品：限频（首次立即广播，之后 800ms 内不再重复）
        if (lastBroadcast.awemeId === work.awemeId &&
            now - lastBroadcast.ts < DEBOUNCE_MS) return;
        lastBroadcast = { awemeId: work.awemeId, ts: now };
        if (work.awemeId !== (lastPreview && lastPreview.awemeId)) {
          lastPreview = { ...work, ts: now };
          hoverCandidate = { work: { ...work, ts: now }, since: now, rect, el };
          lastHoverAt = now;
          broadcastState("preview"); // 只更新「最近预览」显示，不入列
        } else if (hoverCandidate && hoverCandidate.work.awemeId === work.awemeId) {
          // 同一卡片内微动，刷新锚点元素（矩形在计时判定时实时重取），不动计时起点
          hoverCandidate.el = el;
          hoverCandidate.rect = rect;
        }
      },
      { passive: true }
    );

    // 停留检查：每 250ms 看一次——鼠标物理坐标仍在候选卡片内且够 2 秒 → 确认入列。
    // 矩形实时重取（freshRectOf）+ 8px 容差，抗浮层/滚动漂移；轮询加密降耗时抖动。
    const DWELL_MS = 2000;
    const RECT_PAD = 8;
    setInterval(() => {
      if (!hoverCandidate) return;
      if (Date.now() - hoverCandidate.since < DWELL_MS) return;
      if (inRect(mousePos, freshRectOf(hoverCandidate), RECT_PAD)) {
        lastPreview = { ...hoverCandidate.work, ts: Date.now() };
        lastHoverAt = Date.now();
        broadcastState("hoverdwell"); // background 收到直接入列
        hoverCandidate = null;
      } else {
        hoverCandidate = null; // 鼠标已离开卡片区域
      }
    }, 250);

    // 作品页/弹层：停留即视为预览（syncAutoPreview 统一处理，含 SPA 切页）
    syncAutoPreview();
    // 弹层晚渲染：等容器出现后补一次 kind/标题校正 + 播放器 DOM 识别（首帧提前量）
    setTimeout(() => { syncPlayingPreview(); refreshModalMeta(); }, 3000);
  }

  // ── 状态广播 ────────────────────────────────────────────────────

  /** 把当前页面状态发给 background（预约定时 + 事件触发双保险）。 */
  function broadcastState(reason) {
    const page = identifyPage();
    let creator = null;
    if (page.type === "creator" && page.secUid) {
      creator = { secUid: page.secUid, ...extractCreatorInfo() };
    }
    // tick 去重：同一 preview id + 同一 creator secUid，内容没变就不广播，
    // 避免 popup 收到无意义 tabStateChanged 而重复重建 DOM（作者主页闪烁）。
    const sig = `${page.type}|${page.secUid || ""}|${
      lastPreview && lastPreview.awemeId || ""}|${
      lastPreview && lastPreview.fromPage || ""}`;
    if (reason === "tick" && sig === lastBroadcastSig) return;
    lastBroadcastSig = sig;
    chrome.runtime.sendMessage(
      {
        type: "pageState",
        page,
        creator,
        preview: lastPreview,
        imageUrls: lastPreview && lastPreview.kind === "note" ? extractImageUrls() : [],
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
    syncPlayingPreview(); // 全屏/沉浸播放页：从 DOM 读当前作品（URL 不变也能跟上）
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
      sendResponse({
        page,
        creator,
        preview: lastPreview,
        imageUrls: lastPreview && lastPreview.kind === "note" ? extractImageUrls() : [],
        ts: Date.now(),
      });
    }
    return true;
  });
})();