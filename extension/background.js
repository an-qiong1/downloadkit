// DownloadKit 下载助手 — Service Worker
// 职责：
//  1. 发现/探测本机 DownloadKit 服务（127.0.0.1:8765~8800）
//  2. 中转 content.js 的页面状态到 popup（最近预览/作者主页）
//  3. 调统一任务接口：单作品下载、作者全部作品批量下载
//  4. 轮询任务状态，把结果给 popup 展示
//
// MV3 说明：SW 会被浏览器随时回收；任务提交后状态在服务端，
// 每次 popup/消息唤醒时重新拉取，不依赖 SW 常驻（PLAN 1.1-4）。

"use strict";

// ── 服务发现 ──────────────────────────────────────────────────────

const PORTS = [];
for (let p = 8765; p <= 8800; p++) PORTS.push(p);
const TIMEOUT_MS = 2000;

/** 探测本地 DownloadKit 服务，返回 {url, port} 或 null。
 *  用 /openapi.json 作健康检查（固定存在、无副作用）。
 */
async function findService() {
  for (const port of PORTS) {
    const url = `http://127.0.0.1:${port}`;
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
      const resp = await fetch(`${url}/openapi.json`, { signal: ctrl.signal });
      clearTimeout(timer);
      if (resp.ok) return { url, port };
    } catch (_) { /* 端口没服务，试下一个 */ }
  }
  return null;
}

// ── 与 content.js 中转 ────────────────────────────────────────────

// 每个标签页最近一次上报的状态；popup 打开时据此渲染
const tabStates = new Map(); // tabId -> {page, creator, preview, ts}

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!sender.tab || sender.tab.id === undefined) return;
  if (msg && msg.type === "pageState") {
    tabStates.set(sender.tab.id, msg);
    // 只保留最近 50 个标签页状态，防止无限膨胀
    if (tabStates.size > 50) {
      const oldest = tabStates.keys().next().value;
      tabStates.delete(oldest);
    }
    // 主动广播新状态给已打开的 popup（悬停/切页实时刷新）
    try {
      chrome.runtime.sendMessage({ type: "tabStateChanged", tabId: sender.tab.id, state: msg })
        .catch(() => {}); // popup 未打开时忽略
    } catch (_) { /* ignore */ }
  }
});

// 标签页关闭时清状态
chrome.tabs.onRemoved.addListener((tabId) => {
  tabStates.delete(tabId);
});

/** popup 查询当前标签页状态。 */
async function getStateForTab(senderTabId) {
  const tabId = senderTabId;
  let fresh = null;
  if (tabId !== undefined) {
    try {
      const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
      const active = tabs[0];
      if (active && active.id === tabId) {
        const resp = await chrome.tabs.sendMessage(tabId, { type: "getState" });
        if (resp) fresh = resp;
      }
    } catch (_) { /* content 脚本未注入/页面未加载，用缓存 */ }
  }
  // 合并 fresh 与缓存：fresh 优先，缺的字段（如 creator）用缓存补
  const cache = tabStates.get(tabId) || null;
  if (fresh && cache) return { ...cache, ...fresh };
  if (fresh) return fresh;
  return cache || { page: null, creator: null, preview: null };
}

// ── 任务编排 ──────────────────────────────────────────────────────

/**
 * 提交下载任务（单作品 / 作者批量）。
 * @param {string} input 作品 URL 或作者主页 URL 或分享文本
 * @param {object} opts  {skip_existing?, place_music?, merge_motion_photo?}
 * @returns {Promise<{taskId:string, kind:string, status:string}>}
 */
async function submitDownload(input, opts = {}) {
  const svc = await findService();
  if (!svc) throw new Error("DownloadKit 服务未启动，请先打开 DownloadKit");

  const body = {
    input,
    kind: "auto",
    options: {
      skip_existing: opts.skip_existing ?? true,
      place_music: opts.place_music ?? false,
    },
  };
  if (opts.merge_motion_photo !== undefined) {
    body.options.merge_motion_photo = opts.merge_motion_photo;
  }

  const resp = await fetch(`${svc.url}/api/agent/download`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`任务提交失败 HTTP ${resp.status}: ${text.slice(0, 200)}`);
  }
  const data = await resp.json();
  if (!data.task_id) throw new Error("服务未返回任务 ID");
  return data;
}

/** 查询任务状态。 */
async function queryTask(taskId) {
  const svc = await findService();
  if (!svc) throw new Error("DownloadKit 服务未启动");
  const resp = await fetch(`${svc.url}/api/agent/tasks/${taskId}`);
  if (!resp.ok) throw new Error(`查询失败 HTTP ${resp.status}`);
  return resp.json();
}

/** 取消任务。 */
async function cancelTask(taskId) {
  const svc = await findService();
  if (!svc) throw new Error("DownloadKit 服务未启动");
  const resp = await fetch(`${svc.url}/api/agent/tasks/${taskId}/cancel`, {
    method: "POST",
  });
  return resp.ok;
}

// ── popup 消息入口 ────────────────────────────────────────────────

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type === "pageState") return; // 上面已处理
  if (msg.type === "getTabState") {
    getStateForTab(msg.tabId ?? chrome.tabs.TAB_ID_NONE)
      .then((st) => sendResponse({ ok: true, state: st }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true; // 异步响应
  }
  if (msg.type === "checkService") {
    findService()
      .then((s) => sendResponse({ ok: true, service: s }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "submitDownload") {
    submitDownload(msg.input, msg.opts || {})
      .then((d) => {
        registerTask(d.task_id, {
          input: msg.input,
          kind: d.kind,
          label: msg.label || trimLabel(msg.input),
        });
        sendResponse({ ok: true, task: d });
      })
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "queryTask") {
    queryTask(msg.taskId)
      .then((d) => sendResponse({ ok: true, task: d }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "cancelTask") {
    cancelTask(msg.taskId)
      .then((ok) => sendResponse({ ok }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "getTasks") {
    listTasks()
      .then((tasks) => sendResponse({ ok: true, tasks }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  if (msg.type === "retryTask") {
    retryTask(msg.taskId)
      .then((d) => sendResponse({ ok: true, task: d }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
});

// ── 任务登记与后台轮询（关掉弹窗也能接着下 + 完成系统通知） ────────

const TASKS_KEY = "dlkTasks";

function trimLabel(s) {
  s = String(s || "").replace(/^https?:\/\//, "");
  return s.length > 40 ? s.slice(0, 40) + "…" : s;
}

async function loadTasks() {
  try {
    const raw = await chrome.storage.local.get(TASKS_KEY);
    return raw[TASKS_KEY] || {};
  } catch (_) { return {}; }
}

async function saveTasks(tasks) {
  try { await chrome.storage.local.set({ [TASKS_KEY]: tasks }); } catch (_) {}
}

async function listTasks() {
  const tasks = await loadTasks();
  return Object.values(tasks)
    .sort((a, b) => (b.createdAt || 0) - (a.createdAt || 0));
}

/** 提交成功后登记任务元数据（label 供 popup 展示；storage 持久化，重开弹窗可恢复）。 */
async function registerTask(taskId, meta) {
  const tasks = await loadTasks();
  tasks[taskId] = {
    taskId,
    input: meta.input || "",
    kind: meta.kind || "",
    label: meta.label || "下载任务",
    status: "queued",
    progress: 0,
    summary: "",
    errors: [],
    paths: [],
    outputDirs: [],
    createdAt: Date.now(),
    updatedAt: Date.now(),
    notified: false,
  };
  // 只保留最近 20 条
  const ids = Object.keys(tasks);
  if (ids.length > 20) {
    ids.sort((a, b) => (tasks[a].createdAt || 0) - (tasks[b].createdAt || 0));
    for (const old of ids.slice(0, ids.length - 20)) delete tasks[old];
  }
  await saveTasks(tasks);
  ensurePollAlarm();
  return tasks[taskId];
}

async function updateTask(taskId, upd) {
  const tasks = await loadTasks();
  if (!tasks[taskId]) return null;
  tasks[taskId] = { ...tasks[taskId], ...upd, updatedAt: Date.now() };
  await saveTasks(tasks);
  return tasks[taskId];
}

/** 重试失败任务：用原 input 重新提交（skip_existing 自动跳过已成功的）。 */
async function retryTask(taskId) {
  const tasks = await loadTasks();
  const rec = tasks[taskId];
  if (!rec || !rec.input) throw new Error("找不到可重试的任务");
  const d = await submitDownload(rec.input, { skip_existing: true });
  await registerTask(d.task_id, {
    input: rec.input,
    kind: d.kind || rec.kind,
    label: (rec.label || "下载任务") + "（重试）",
  });
  return d;
}

function ensurePollAlarm() {
  try {
    chrome.alarms.get("dlk-poll", (a) => {
      if (!a) chrome.alarms.create("dlk-poll", { periodInMinutes: 0.5 });
    });
  } catch (_) {}
}

/** 轮询所有未完成任务；到终态时更新登记并发系统通知。 */
async function pollTasks() {
  const tasks = await loadTasks();
  const active = Object.values(tasks).filter(
    (t) => ["queued", "running"].includes(t.status));
  if (!active.length) return;
  for (const rec of active) {
    try {
      const t = await queryTask(rec.taskId);
      const done = ["done", "failed", "cancelled", "error"].includes(t.status);
      await updateTask(rec.taskId, {
        status: t.status,
        progress: t.progress,
        summary: t.summary || "",
        errors: t.errors || [],
        paths: t.paths || [],
        outputDirs: t.output_dirs || [],
      });
      if (done && !rec.notified) {
        await notifyTaskDone(rec.taskId, t.status);
        await updateTask(rec.taskId, { notified: true });
      }
    } catch (_) { /* 服务可能未启动，下轮再试 */ }
  }
}

/** 完成后弹一条系统横幅。 */
function notifyTaskDone(taskId, status) {
  return new Promise((resolve) => {
    try {
      const ok = status === "done";
      chrome.notifications.create("dlk-" + taskId, {
        type: "basic",
        iconUrl: chrome.runtime.getURL("icons/icon128.png"),
        title: ok ? "下载完成" : "下载未完成",
        message: ok
          ? "DownloadKit 已完成下载任务，点开扩展图标查看保存位置"
          : "有作品没下成功，点开扩展图标可查看并重试",
        priority: 1,
      }, resolve);
    } catch (_) { resolve(); }
  });
}

chrome.alarms.onAlarm.addListener((alarm) => {
  if (alarm.name === "dlk-poll") pollTasks();
});
// SW 每次被唤醒也立即同步一次；确保轮询闹钟已注册
pollTasks();
ensurePollAlarm();

// ── 自检导出（供验证脚本/调试从 SW 上下文直接调用） ──────────────────
globalThis.__dlk = {
  findService, submitDownload, queryTask, cancelTask, getStateForTab,
  registerTask, listTasks, pollTasks,
};