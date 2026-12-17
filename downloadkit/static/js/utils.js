// ========== 工具函数 ==========
// 命名约定（2026-12-09）：本目录 JS 无构建、全是页面级全局函数，新增全局函数一律加
// `ui`/`dk` 前缀避免撞名；本文件必须先于其它脚本加载（$ / $$ / api / toast / uiContextMenu
// 都在这里定义）。加载顺序见 index.html 底部 script 标签。
var $ = function(sel, ctx) { return (ctx || document).querySelector(sel); };
var $$ = function(sel, ctx) { return [].slice.call((ctx || document).querySelectorAll(sel)); };

function _extractErr(e) {
  // 递归从对象里提取可读的错误字符串（避免显示 [object Object]）
  if (!e) return '';
  if (typeof e === 'string') return e;
  if (typeof e === 'number') return String(e);
  if (e instanceof Error) return _extractErr(e.message);
  if (Array.isArray(e)) return e.map(_extractErr).filter(Boolean).join('; ');
  if (typeof e === 'object') {
    for (var k of ['message', 'detail', 'error', 'msg']) {
      if (e[k]) return _extractErr(e[k]);
    }
    try { return JSON.stringify(e); } catch (_) { return String(e); }
  }
  return String(e);
}

function api(path, opts) {
  opts = opts || {};
  opts.headers = opts.headers || {};
  if (opts.body && typeof opts.body === 'object') {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  } else if (opts.body && typeof opts.body === 'string' && !opts.headers['Content-Type']) {
    // 防御：string body 默认也按 JSON 发。fetch 对字符串 body 兜底是
    // text/plain，FastAPI 0.141+ 见非 application/json 不解析 body，
    // Pydantic 收到裸字符串直接 422「Input should be a valid dictionary」。
    // 本项目的 string body 只会是 JSON.stringify 的产物。
    opts.headers['Content-Type'] = 'application/json';
  }
  // 整体超时（秒）：AbortController 主动失败，避免请求挂起时前端无限转圈。
  // 超时统一转成可读错误走调用方的 catch（兑底按钮等照常出现）。
  var timer = null;
  if (opts.timeout && opts.timeout > 0) {
    var ctl = new AbortController();
    opts.signal = ctl.signal;
    timer = setTimeout(function() { ctl.abort(); }, opts.timeout * 1000);
  }
  var p = fetch(window.location.origin + path, opts).then(function(r) {
    if (!r.ok) return r.json().then(function(e) {
      // 把 HTTP 状态码挂到 Error 上（err.status）：调用方要区分
      // 「资源不存在(404)该止损」还是「瞬时故障可重试」——只有 message
      // 分不出来。批任务轮询靠它停止对已被清理任务的无限重试（P0-3）。
      var err = new Error(_extractErr(e) || r.statusText || '请求失败');
      err.status = r.status;
      throw err;
    }, function() {
      var err = new Error(r.statusText || '请求失败');
      err.status = r.status;
      throw err;
    });
    return r.json();
  });
  if (timer) {
    p = p.then(function(v) {
      clearTimeout(timer);
      return v;
    }, function(e) {
      clearTimeout(timer);
      if (e && e.name === 'AbortError') {
        throw new Error('请求超时（超过 ' + opts.timeout + ' 秒），请重试，或用深度嗅探换个方式');
      }
      throw e;
    });
  }
  return p;
}

// toast 时长：错误要读得完（下载失败原因往往是一整句话），
// 原来写死 3000ms + CSS 2.7s 自动滑走，长错误根本来不及看。
var TOAST_MS = { error: 8000, success: 4500, warning: 6000, info: 3500 };

function toast(msg, type) {
  type = type || 'info';
  var el = document.createElement('div');
  el.className = 'toast ' + type;
  el.textContent = msg;
  el.title = '点击关闭';
  // 错误条自身升为 assertive alert：toast-container 已是 polite status，
  // 嵌套会双读，所以只在 error 上覆盖语义。
  if (type === 'error') { el.setAttribute('role', 'alert'); el.setAttribute('aria-live', 'assertive'); }
  $('#toast-container').appendChild(el);

  var ms = TOAST_MS[type] || TOAST_MS.info;
  var left = ms, t0 = 0, timer = null, leaving = false;

  function kill() { if (el.parentNode) el.parentNode.removeChild(el); }
  // 退场靠 CSS 动画 + animationend 摘节点；prefers-reduced-motion 下
  // 动画被关掉、事件不会派发，这里用定时器兜底，否则 toast 永久滞留。
  function dismiss() {
    if (leaving) return;
    leaving = true;
    if (timer) { clearTimeout(timer); timer = null; }
    el.classList.add('leaving');
    var gone = false;
    function done() { if (!gone) { gone = true; kill(); } }
    el.addEventListener('animationend', done);
    setTimeout(done, 400);
  }
  function arm() { t0 = Date.now(); timer = setTimeout(dismiss, left); }
  function pause() {
    if (leaving || !timer) return;
    clearTimeout(timer); timer = null;
    left = Math.max(0, left - (Date.now() - t0));
  }

  el.addEventListener('mouseenter', pause);
  el.addEventListener('mouseleave', function () { if (!leaving) arm(); });
  el.addEventListener('click', dismiss);
  arm();
}

function fmtSize(bytes) {
  if (!bytes) return '';
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + ' KB';
  return (bytes / 1048576).toFixed(1) + ' MB';
}

function escHtml(s) {
  // 字符映射完整转义 & < > " '，可用于文本节点与带引号的属性值。
  // 旧实现用 div.innerHTML 只转义 & < >，漏掉引号导致属性注入（第三轮审查 P1）。
  return String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

function escAttr(s) {
  return (s || '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

// ========== 状态管理 ==========
var state = {
  activeTab: 'music',
  // 「下载」页的子视图：queue=进行中（原下载队列），files=已完成（原已下载）
  downloadView: 'queue',
  songs: [],
  selectedSongs: {},
  playlistSongs: null,
  downloading: {},
  files: [],
  batchTask: null,
  // 上一批的 {task_id, total}：补下失败项要用它 ——
  // batchTask 在批任务结束时会置 null，而「补下」按钮恰恰那时才出现。
  lastBatch: null,
};

// ========== 页面标题映射 ==========
var tabTitles = {
  'music': '音乐下载',
  'resource': '资源解析',
  'subscriptions': '创作者订阅',
  'downloads': '下载',
  'collections': '我的歌单',
  'settings': '设置',
  'help': '解答',

};

// ========== 确认弹窗（P4-4，替原生 confirm）==========
// 原生 confirm 卡死页面且样式和应用完全不搭；换成返回 Promise 的
// 同款弹窗：Enter=确认、Esc=取消、点遮罩=取消，\n 直接换行。
// 不用 id（静态引用检查只认 index.html 里存在的元素），全部局部引用；
// 用 textContent 塞正文，消息里的尖括号不会被当 HTML 解析。
function uiConfirm(message, options) {
  options = options || {};
  return new Promise(function (resolve) {
    var previousFocus = document.activeElement;
    var mask = document.createElement('div');
    mask.className = 'ui-modal-mask';

    var box = document.createElement('div');
    box.className = 'ui-modal';
    box.setAttribute('role', 'alertdialog');
    box.setAttribute('aria-modal', 'true');

    var title = document.createElement('div');
    title.className = 'ui-modal-title';
    title.textContent = options.title || '请确认';

    var body = document.createElement('div');
    body.className = 'ui-modal-body';
    body.textContent = message || '';

    var actions = document.createElement('div');
    actions.className = 'ui-modal-actions';

    var cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'btn btn-secondary ui-modal-btn';
    cancelBtn.textContent = options.cancelText || '取消';

    var okBtn = document.createElement('button');
    okBtn.type = 'button';
    okBtn.className = 'btn ui-modal-btn ui-modal-ok' + (options.danger ? ' danger' : '');
    okBtn.textContent = options.okText || '确认';

    actions.appendChild(cancelBtn);
    actions.appendChild(okBtn);
    box.appendChild(title);
    box.appendChild(body);
    box.appendChild(actions);
    mask.appendChild(box);

    var done = false;
    function close(v) {
      if (done) return;
      done = true;
      document.removeEventListener('keydown', onKey, true);
      if (mask.parentNode) mask.parentNode.removeChild(mask);
      if (previousFocus && typeof previousFocus.focus === 'function' && document.contains(previousFocus)) {
        previousFocus.focus();
      }
      resolve(v);
    }
    function onKey(e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(false); }
      else if (e.key === 'Enter') {
        // 只触发当前聚焦的按钮：danger 默认聚焦取消，误按 Enter 必须仍然是取消
        e.preventDefault();
        close(document.activeElement === okBtn);
      }
      else if (e.key === 'Tab') {
        // 焦点关在弹窗里：只有两个按钮，Tab 来回切
        e.preventDefault();
        (document.activeElement === okBtn ? cancelBtn : okBtn).focus();
      }
    }
    mask.addEventListener('click', function (e) { if (e.target === mask) close(false); });
    cancelBtn.addEventListener('click', function () { close(false); });
    okBtn.addEventListener('click', function () { close(true); });
    document.addEventListener('keydown', onKey, true);

    document.body.appendChild(mask);
    // Windows 惯例：危险操作（删除/恢复默认）默认聚焦「取消」，
    // 防止误按 Enter 直接执行破坏操作；普通确认才聚焦「确认」。
    (options.danger ? cancelBtn : okBtn).focus();
  });
}

// ========== 通用右键菜单（Windows 式）==========
// 用法：uiContextMenu(e, [{label, icon, danger, divider, onClick}, ...])
// 统一处理：定位（不让菜单溢出视窗）、点外部关闭、Esc 关闭、滚动/缩放时关闭。
var _uiContextMenuEl = null;
function _uiCtxOnOutside(ev) {
  if (_uiContextMenuEl && !_uiContextMenuEl.contains(ev.target)) closeUiContextMenu();
}
function _uiCtxOnKey(ev) {
  if (ev.key === 'Escape') { closeUiContextMenu(); ev.preventDefault(); ev.stopPropagation(); }
}
function uiContextMenu(e, items) {
  e.preventDefault();
  e.stopPropagation();
  closeUiContextMenu();

  var menu = document.createElement('div');
  menu.className = 'ui-context-menu';
  menu.setAttribute('role', 'menu');
  items.forEach(function(it) {
    if (it.divider) {
      var sep = document.createElement('div');
      sep.className = 'ui-context-sep';
      menu.appendChild(sep);
      return;
    }
    var btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ui-context-item' + (it.danger ? ' danger' : '');
    btn.setAttribute('role', 'menuitem');
    if (it.icon) {
      var ico = document.createElement('i');
      ico.setAttribute('data-lucide', it.icon);
      btn.appendChild(ico);
    }
    var lbl = document.createElement('span');
    lbl.textContent = it.label;
    btn.appendChild(lbl);
    btn.addEventListener('click', function() {
      closeUiContextMenu();
      if (it.onClick) it.onClick();
    });
    menu.appendChild(btn);
  });
  document.body.appendChild(menu);
  if (window.lucide) lucide.createIcons({ root: menu });

  // 定位：鼠标位置为左上角，越界时翻到左/上方
  var pad = 4;
  var rect = menu.getBoundingClientRect();
  var x = e.clientX, y = e.clientY;
  if (x + rect.width + pad > window.innerWidth) x = Math.max(pad, x - rect.width);
  if (y + rect.height + pad > window.innerHeight) y = Math.max(pad, y - rect.height);
  menu.style.left = x + 'px';
  menu.style.top = y + 'px';

  _uiContextMenuEl = menu;
  // 下一次点击（菜单项自身除外）关闭
  setTimeout(function() {
    document.addEventListener('mousedown', _uiCtxOnOutside, true);
    document.addEventListener('keydown', _uiCtxOnKey, true);
    window.addEventListener('resize', closeUiContextMenu, true);
    window.addEventListener('scroll', closeUiContextMenu, true);
  }, 0);
}

function closeUiContextMenu() {
  document.removeEventListener('mousedown', _uiCtxOnOutside, true);
  document.removeEventListener('keydown', _uiCtxOnKey, true);
  window.removeEventListener('resize', closeUiContextMenu, true);
  window.removeEventListener('scroll', closeUiContextMenu, true);
  if (_uiContextMenuEl && _uiContextMenuEl.parentNode) {
    _uiContextMenuEl.parentNode.removeChild(_uiContextMenuEl);
  }
  _uiContextMenuEl = null;
}

// Esc 关闭临时浮层（资源页图片灯箱、远程路径弹窗）；收藏弹窗在 collections.js
// 自己管理焦点与 Esc，不再由这里越权改 display。
// uiConfirm 自带 capture 阶段 Esc + 焦点陷阱，会 stopPropagation，不会重复触发；
document.addEventListener('keydown', function (e) {
  if (e.key !== 'Escape') return;
  var nodes = document.querySelectorAll('.preview-lightbox, .remote-path-overlay');
  for (var i = nodes.length - 1; i >= 0; i--) {
    var el = nodes[i];
    if (getComputedStyle(el).display === 'none') continue;
    el.remove();
    e.preventDefault();
    return;
  }
});
