// DownloadKit 下载助手 — popup 逻辑
// 打开时向 background 要当前标签页状态 + 服务状态；
// 渲染「当前作者」和「最近预览」两个区域；点击提交任务并轮询。

"use strict";

const $ = (id) => document.getElementById(id);
const secTasks = $("secTasks");
const taskList = $("taskList");

let currentTaskId = null;   // 正在轮询的任务
let pollTimer = null;
let queueItems = [];        // 待下载清单（内存态，随消息同步）
let lastState = null;       // 最近一次渲染的页面状态
let lastPreviewId = null;   // 上一次预览的作品 id（用于触发清单自动刷新）
let taskRows = [];          // 最近下载任务（用来给清单项标下载状态）

// ── 初始化 ────────────────────────────────────────────────────────

async function init() {
  await refreshServiceStatus();

  // 取当前活动标签页状态
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  const tabId = tabs[0] && tabs[0].id;
  const resp = await chrome.runtime.sendMessage({ type: "getTabState", tabId });
  if (!resp || !resp.ok) {
    showEmpty("无法读取当前页面状态");
    return;
  }
  renderState(resp.state);
  // 先读最近下载任务表（清单项状态要靠它判断），再渲染清单
  await loadTaskRows();
  loadQueueAndRender();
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
    let tried = 0;
    const t = setInterval(async () => {
      tried++;
      const r = await chrome.runtime.sendMessage({ type: "checkService" });
      if (r && r.service) {
        clearInterval(t);
        dot.classList.add("on");
        text.textContent = `已连接 ${r.service.port}`;
      } else if (tried >= 6) {
        clearInterval(t);
        text.textContent = "服务未启动";
      }
    }, 2000);
    return;
  }
  if (resp && resp.ok && resp.service) {
    dot.classList.add("on");
    text.textContent = `已连接 ${resp.service.port}`;
  } else {
    dot.classList.remove("on");
    text.textContent = "服务未启动";
  }
}

// ── 渲染 ──────────────────────────────────────────────────────────

function renderState(state) {
  lastState = state || null;
  const page = (state && state.page) || null;
  const preview = (state && state.preview) || null;
  const creator = (state && state.creator) || null;

  // 作者主页区域
  const secC = $("secCreators");
  const secP = $("secPreview");
  const secN = $("secNone");

  if (page && page.type === "creator" && page.secUid) {
    secC.style.display = "";
    $("creatorName").textContent = (creator && creator.nickname) || "未知作者";
    $("creatorUid").textContent = page.secUid;
    $("btnBatch").disabled = false;
    $("batchResult").textContent = "";
    $("batchProgress").style.display = "none";
  } else {
    secC.style.display = "none";
  }

  // 最近预览区域
  if (preview && preview.awemeId) {
    secP.style.display = "";
    $("previewTitle").textContent =
      preview.title || (preview.kind === "note" ? "图文作品" : "视频作品");
    const kindMap = { video: "视频", note: "图文", live_photo: "实况照片" };
    $("previewMeta").textContent =
      `${kindMap[preview.kind] || "作品"} · ${preview.awemeId}`;
    $("btnDownload").disabled = false;
    $("workResult").textContent = "";
    $("workProgress").style.display = "none";
    // 预览即自动入列，确认勾选状态（不显示说明文字）
    const inQueue = queueItems.some((q) => q.awemeId === preview.awemeId);
    $("autoQueueHint").textContent = inQueue ? "✓" : "";
  } else {
    secP.style.display = "none";
  }

  // 待下载清单区域（放在空态判断之前，防止被空态盖掉）
  const secQ = $("secQueue");
  if (queueItems.length) {
    secQ.style.display = "";
    renderQueueList();
  } else {
    secQ.style.display = "none";
  }

  // 都空 → 空态
  if (secC.style.display === "none" && secP.style.display === "none") {
    secN.style.display = "";
  } else {
    secN.style.display = "none";
  }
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
  // 同步「当前预览」的自动入列状态（只标已入列，不显示说明文字）
  const pv = lastState && lastState.preview;
  if (pv && pv.awemeId) {
    const inQueue = queueItems.some((q) => q.awemeId === pv.awemeId);
    $("autoQueueHint").textContent = inQueue ? "✓" : "";
  }
}

function renderQueueList() {
  $("queueCount").textContent = `${queueItems.length} 个作品`;
  const list = $("queueList");
  const secQ = $("secQueue");
  if (!queueItems.length) {
    secQ.style.display = "none";
    list.textContent = "";
    return;
  }
  secQ.style.display = "";
  list.textContent = "";
  const kindMap = { video: "视频", note: "图文", live_photo: "实况照片" };
  let pending = 0;
  for (const it of queueItems) {
    const item = document.createElement("div");
    item.className = "qitem";
    const label = it.title || (it.kind === "note" ? "图文作品" : "视频作品") || "作品";
    const st = queueItemStatus(it);
    if (st.key === "none" || st.key === "failed") pending += 1;
    item.innerHTML =
      `<img class="qthumb" data-thumb src="${escapeHtml(it.cover || "")}" alt=""${it.cover ? "" : " hidden"}>` +
      `<span class="qt" title="${escapeHtml(label)}">${escapeHtml(label)}</span>` +
      `<span class="qs ${st.key}">${escapeHtml(st.label)}</span>` +
      `<span class="qk">${kindMap[it.kind] || "作品"}</span>` +
      `<button class="qrm" data-id="${escapeHtml(it.awemeId)}">✕</button>`;
    const thumb = item.querySelector("img.qthumb");
    if (thumb) {
      // 加载失败退化成占位（隐藏），不阻塞清单
      thumb.addEventListener("error", () => { thumb.hidden = true; });
    }
    item.querySelector(".qrm").addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      const resp = await chrome.runtime.sendMessage({
        type: "queueRemove", awemeId: btn.dataset.id,
      });
      if (resp && resp.ok) await loadQueueAndRender();
    });
    list.appendChild(item);
  }
  // 全部下载按钮：显示还有几个待下，全下过则禁用
  const allBtn = $("btnQueueAll");
  if (pending > 0) {
    allBtn.textContent = `全部下载 (${pending})`;
    allBtn.disabled = false;
  } else {
    allBtn.textContent = "都下过了";
    allBtn.disabled = true;
  }
}

// ── 最近下载区（任务登记 + 重试） ────────────────────────────────

/** 把「最近下载」列表渲染成任务条：进行中显示进度，终态显示状态+重试。 */
function renderTaskList(tasks) {
  if (!tasks || !tasks.length) { secTasks.style.display = "none"; return; }
  const active = tasks.filter((t) => ["queued", "running"].includes(t.status));
  if (tasks.length) secTasks.style.display = "";
  taskList.textContent = "";
  for (const t of tasks.slice(0, 5)) {
    const item = document.createElement("div");
    item.className = "task-item";
    const label = t.label || "下载任务";
    item.innerHTML =
      `<div class="t2">${escapeHtml(label)}</div>` +
      `<div class="row2">` +
      `<span class="st">${statusLabel(t.status)}${t.summary ? " · " + escapeHtml(String(t.summary).slice(0, 40)) : ""}</span>` +
      ((["failed", "cancelled"].includes(t.status)) && t.input
        ? `<button class="retry ghost" data-task="${t.taskId}">重试</button>`
        : "") +
      `</div>` +
      (["queued", "running"].includes(t.status)
        ? `<div class="mini"><span style="width:${Math.round((t.progress || 0) * 100)}%"></span></div>`
        : t.status === "done"
          ? `<div class="mini ok"><span style="width:100%"></span></div>`
          : `<div class="mini err"><span style="width:100%"></span></div>`);
    // 事件绑定
    item.querySelector(".retry")?.addEventListener("click", async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      const resp = await chrome.runtime.sendMessage({ type: "retryTask", taskId: btn.dataset.task });
      if (resp && resp.ok) {
        btn.textContent = "已提交";
        // 刷新列表
        loadTasksAndRender();
      } else {
        btn.textContent = "失败";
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
  if (latest.status === "done") return { key: "done", label: "已下过 ✓" };
  if (["failed", "cancelled", "error"].includes(latest.status)) {
    return { key: "failed", label: "下载失败" };
  }
  return { key: "none", label: "未下载" };
}

// ── 任务提交与轮询 ────────────────────────────────────────────────

function startPoll(taskId, onUpdate, onDone) {
  currentTaskId = taskId;
  clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    const resp = await chrome.runtime.sendMessage({ type: "queryTask", taskId });
    if (!resp || !resp.ok) {
      clearInterval(pollTimer);
      onDone(null, resp && resp.error);
      return;
    }
    const t = resp.task;
    onUpdate(t);
    if (["done", "failed", "cancelled", "error"].includes(t.status)) {
      clearInterval(pollTimer);
      onDone(t, null);
    }
  }, 2500);
}

function renderProgress(el, task) {
  const pct = Math.round((task.progress || 0) * 100);
  el.querySelector(".bar > span").style.width = `${pct}%`;
  const extra =
    (task.status === "running" && task.summary) ? ` · ${task.summary}` : "";
  el.querySelector(".bar").previousSibling.textContent =
    `${statusLabel(task.status)}${extra}`;
  el.style.display = "";
}

function statusLabel(s) {
  return { queued: "排队中", running: "下载中", done: "完成", failed: "失败",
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
        $("btnBatch").disabled = false;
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
    $("btnBatch").disabled = false;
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
      $("btnDownload").disabled = false;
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
        $("btnDownload").disabled = false;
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
    $("btnDownload").disabled = false;
    showResult($("workResult"), `失败：${e.message}`, "err");
  }
});

// ── 待下载清单事件 ────────────────────────────────────────────────

$("btnQueueAll").addEventListener("click", async () => {
  if (!queueItems.length) return;
  const btn = $("btnQueueAll");
  btn.disabled = true;
  $("queueResult").textContent = "";
  try {
    const resp = await chrome.runtime.sendMessage({ type: "queueDownloadAll" });
    if (!resp || !resp.ok) throw new Error(resp && resp.error || "提交失败");
    const submitted = resp.submitted || [];
    const errN = submitted.filter((s) => s.error).length;
    const directN = submitted.filter((s) => s.direct).length;
    const taskN = submitted.filter((s) => !s.error && !s.direct).length;
    let msg;
    if (directN > 0 && taskN === 0) {
      msg = `服务未启动，已用浏览器直接下载 ${directN} 个`;
      showResult($("queueResult"), msg, "ok");
    } else if (taskN > 0) {
      const directTxt = directN > 0 ? `，${directN} 个已用浏览器直下` : "";
      msg = `已提交 ${taskN} 个下载${directTxt}`;
      if (errN > 0) {
        showResult($("queueResult"), `${msg}，${errN} 个失败`, "err");
      } else {
        showResult($("queueResult"), `${msg}，去「最近下载」看进度`, "ok");
      }
    } else if (errN > 0) {
      showResult($("queueResult"), `${errN} 个失败（服务未启动）`, "err");
    } else {
      showResult($("queueResult"), "没有新的可下载项", "");
    }
    loadTasksAndRender();
    // 全下后自动轮询刷新任务列表，直到这批任务都到终态
    if (taskN > 0) {
      const tids = new Set(submitted.filter((s) => !s.error && !s.direct).map((s) => s.taskId));
      let guard = 0;
      const timer = setInterval(async () => {
        guard += 1;
        if (guard > 100) { clearInterval(timer); return; } // ~4分钟上限
        const tresp = await chrome.runtime.sendMessage({ type: "getTasks" });
        const tasks = tresp && tresp.ok ? (tresp.tasks || []) : [];
        const pending = tasks.filter((t) => tids.has(t.taskId) &&
          ["queued", "running"].includes(t.status));
        loadTasksAndRender();
        if (!pending.length) clearInterval(timer);
      }, 2500);
    }
  } catch (e) {
    showResult($("queueResult"), `失败：${e.message}`, "err");
  } finally {
    btn.disabled = false;
  }
});

$("btnQueueClear").addEventListener("click", async () => {
  const resp = await chrome.runtime.sendMessage({ type: "queueClear" });
  if (resp && resp.ok) await loadQueueAndRender();
});

init();

// ── 实时刷新 ──────────────────────────────────────────────────────
// popup 打开期间，content 每次悬停/切页上报，background 会广播；
// 这里收到就重新渲染，让「最近预览」跟着光标实时变化（不用关掉重开）。
chrome.runtime.onMessage.addListener((msg) => {
  if (msg && msg.type === "tabStateChanged") {
    const tab = msg.state || null;
    if (tab && tab.page) renderState(tab);
    // 停够 3 秒确认入列（hoverdwell）→ 立刻刷新清单
    if (tab && tab.reason === "hoverdwell") {
      loadQueueAndRender();
      return;
    }
    // 预览到新作品也在 background 自动入列（单作品页/弹层）→ 刷新清单
    if (tab && tab.preview && tab.preview.awemeId) {
      const pid = tab.preview.awemeId;
      if (pid !== lastPreviewId) {
        lastPreviewId = pid;
        loadQueueAndRender();
      }
    }
  }
});