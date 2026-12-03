// DownloadKit 下载助手 — popup 逻辑
// 打开时向 background 要当前标签页状态 + 服务状态；
// 渲染「当前作者」和「最近预览」两个区域；点击提交任务并轮询。

"use strict";

const $ = (id) => document.getElementById(id);

let currentTaskId = null;   // 正在轮询的任务
let pollTimer = null;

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
}

async function refreshServiceStatus() {
  const resp = await chrome.runtime.sendMessage({ type: "checkService" });
  const dot = $("svcDot");
  const text = $("svcText");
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
  } else {
    secP.style.display = "none";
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
      type: "submitDownload", input, opts: { skip_existing: true },
    });
    if (!sub || !sub.ok) throw new Error(sub && sub.error || "提交失败");
    const taskId = sub.task.task_id;

    startPoll(
      taskId,
      (t) => renderProgress($("batchProgress"), t),
      (t, err) => {
        $("btnBatch").disabled = false;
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
      opts: { skip_existing: true },
    });
    if (!sub || !sub.ok) throw new Error(sub && sub.error || "提交失败");
    const taskId = sub.task.task_id;

    startPoll(
      taskId,
      (t) => renderProgress($("workProgress"), t),
      (t, err) => {
        $("btnDownload").disabled = false;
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

init();

// ── 实时刷新 ──────────────────────────────────────────────────────
// popup 打开期间，content 每次悬停/切页上报，background 会广播；
// 这里收到就重新渲染，让「最近预览」跟着光标实时变化（不用关掉重开）。
chrome.runtime.onMessage.addListener((msg) => {
  if (msg && msg.type === "tabStateChanged") {
    const tab = msg.state || null;
    if (tab && tab.page) renderState(tab);
  }
});