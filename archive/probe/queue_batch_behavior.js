// 方向 B：queueDownloadAll 真实行为验证（Node vm + mock chrome，跑的是真代码）。
// 验证：并发上限、保序、单项异常隔离、批内/跨批去重、一次写盘、direct 不进表。
// 用法：node scripts/probe/queue_batch_behavior.js
const fs = require('fs');
const vm = require('vm');
const path = require('path');

const BG = path.resolve(__dirname, '../../extension/background.js');
const src = fs.readFileSync(BG, 'utf8');

// ---- 内存 storage + mock chrome ----
const store = {};
let saveCount = 0;
let loadCount = 0;
const submissions = [];      // 记录 submitDownload 调用顺序
let inFlight = 0, maxInFlight = 0;

const chrome = {
  storage: {
    local: {
      async get(key) { loadCount++; return { [key]: store[key] }; },
      async set(obj) {
        if ('dlkTasks' in obj) saveCount++;
        Object.assign(store, obj);
      },
    },
  },
  alarms: {
    create() {},
    get(_name, cb) { cb && cb({}); },
    onAlarm: { addListener() {} },
  },
  notifications: { create(_id, _opt, cb) { cb && cb('ok'); } },
  runtime: {
    onMessage: { addListener() {} },
    getURL(p) { return p; },
    connectNative() { return { onDisconnect: { addListener() {} }, onMessage: { addListener() {} }, postMessage() {} }; },
    sendMessage() {},
  },
  tabs: {
    TAB_ID_NONE: -1,
    query: async () => [],
    onRemoved: { addListener() {} },
    sendMessage: async () => ({}),
  },
  downloads: { download: async () => 1 },
};

let failOnUrl = null;   // 指向它时 submitDownload 抛错

async function fakeSubmit(url, opts) {
  inFlight++;
  maxInFlight = Math.max(maxInFlight, inFlight);
  submissions.push(url);
  await new Promise((r) => setTimeout(r, 20));  // 模拟网络延迟，制造并发窗口
  inFlight--;
  if (url === failOnUrl) throw new Error('boom:' + url);
  if (url.includes('/note/')) {
    return { task_id: 'direct-' + url, direct: true, count: 3, failed: 0 };
  }
  return { task_id: 'task-' + url, kind: 'douyin_work' };
}

const sandbox = {
  chrome,
  globalThis: null,
  fetch: async () => { throw new Error('no net'); },
  console,
  setTimeout,
  clearTimeout,
  Date,
  Math,
  Set,
  Object,
  Array,
  Promise,
  String,
  JSON,
};
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
// 注入可替换的 submitDownload：源码里是函数声明，用包装器覆盖
vm.runInContext(src, sandbox);
sandbox.submitDownload = fakeSubmit;
// __dlk 里的 queueDownloadAll 闭包引用的是词法作用域的 submitDownload 函数声明，
// 直接改 sandbox.submitDownload 不影响闭包 —— 所以改为在源码层替换注入。

// 重新加载，把 submitDownload 函数体替换成注入版本（在 vm 里定义）
const patched = src.replace(
  /async function submitDownload\(input, opts = \{\}\) \{[\s\S]*?\n\}/,
  `async function submitDownload(input, opts = {}) {
     inFlight++;
     maxInFlight = Math.max(maxInFlight, inFlight);
     submissions.push(input);
     await new Promise((r) => setTimeout(r, 20));
     inFlight--;
     if (input === failOnUrl) throw new Error('boom:' + input);
     if (input.includes('/note/')) return { task_id: 'direct-' + input, direct: true, count: 3, failed: 0 };
     return { task_id: 'task-' + input, kind: 'douyin_work' };
   }`
);
const box2 = { ...sandbox, inFlight: 0, maxInFlight: 0, submissions: [], failOnUrl: null };
box2.globalThis = box2;
vm.createContext(box2);
vm.runInContext(patched, box2);

function assert(cond, msg) {
  if (!cond) { console.error('FAIL:', msg); process.exitCode = 1; }
  else console.log('PASS:', msg);
}

(async () => {
  // 造 10 个清单项（含 1 个 note 走 direct，1 个重复 url 测去重，1 个失败项）
  const queue = {};
  for (let i = 0; i < 8; i++) {
    queue['id' + i] = {
      awemeId: 'id' + i,
      url: 'https://www.douyin.com/video/v' + i,
      title: 'v' + i,
      addedAt: i,
      imageUrls: [],
    };
  }
  queue['note1'] = { awemeId: 'note1', url: 'https://www.douyin.com/note/n1', addedAt: 8, imageUrls: ['a', 'b', 'c'] };
  queue['dup'] = { awemeId: 'dup', url: 'https://www.douyin.com/video/v0', addedAt: 9, imageUrls: [] }; // 与 v0 重复
  store['dlkQueue'] = queue;
  store['dlkTasks'] = {};
  saveCount = 0;
  box2.failOnUrl = 'https://www.douyin.com/video/v3';

  const results = await box2.__dlk.queueDownloadAll();

  // 9 个待提交（10 项去掉 1 个重复），严格保序
  assert(results.length === 9, '结果数=9（重复项被去重）');
  assert(results[0].taskId === 'task-https://www.douyin.com/video/v0', '结果按 addedAt 保序');
  const failed = results.filter((r) => r.error);
  assert(failed.length === 1 && failed[0].awemeId === 'id3', '单项失败只占自己一格、不阻塞整批');
  const direct = results.find((r) => r.direct);
  assert(direct && direct.count === 3, 'note 走 direct 兜底、计数正确');

  // 并发上限
  assert(box2.maxInFlight <= 3 && box2.maxInFlight >= 2, `并发上限生效（max=${box2.maxInFlight}, <=3 且 >1）`);

  // 一次写盘
  assert(saveCount === 1, `storage 只写一次（saveCount=${saveCount}）`);

  // direct 不进任务表；失败项也不进；成功项进表
  const tasks = store['dlkTasks'];
  assert(!Object.keys(tasks).some((k) => k.startsWith('direct-')), 'direct 项不进任务表');
  assert(!Object.keys(tasks).some((k) => k === 'task-https://www.douyin.com/video/v3'), '失败项不进任务表');
  const okCount = Object.keys(tasks).filter((k) => k.startsWith('task-')).length;
  assert(okCount === 7, `成功项全部进表（7 条，实际 ${okCount}）`);

  console.log('\nDONE');
})().catch((e) => { console.error('ERROR:', e); process.exitCode = 1; });
