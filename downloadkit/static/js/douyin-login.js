// ========== 抖音登录（Playwright 持久化 profile 方案） ==========
// 与页面里原有的「抖音 Cookie 助手」的区别：
//   旧助手  把 cookie 字符串存进配置文件，Edge 有 App-Bound 加密经常读不出来
//   本模块  直接用程序自带的 Chromium，扫一次码，登录态存在 profile 里长期有效
//
// 后端接口（server.py）：
//   GET  /api/douyin/login/status   查登录态
//   POST /api/douyin/login/start    弹浏览器窗口扫码，立即返回
//   POST /api/douyin/login/cancel   取消
//   POST /api/douyin/logout         退出登录
(function () {
  'use strict';

  var API = '/api/douyin';
  var POLL_MS = 2000;
  var pollTimer = null;

  // ---- DOM ----
  function elLogin() { return document.getElementById('dy-login-btn'); }
  function elLogout() { return document.getElementById('dy-logout-btn'); }
  function elStatus() { return document.getElementById('dy-login-status'); }
  function elBox() { return document.getElementById('dy-login-box'); }
  function elRefresh() { return document.getElementById('dy-login-refresh'); }

  // ---- 渲染 ----
  // 登录状态四平台共用 .login-status 语义类，不再写内联色（A6 反馈体系收尾）
  function setStatus(text, color) {
    var s = elStatus();
    if (!s) return;
    var tone = color === 'var(--success)' ? ' is-success'
      : color === 'var(--warning)' ? ' is-warning'
      : color === 'var(--error)' ? ' is-error' : '';
    s.className = 'login-status' + tone;
    s.textContent = text;
  }

  function setBox(text, color) {
    var b = elBox();
    if (!b) return;
    if (!text) { b.hidden = true; b.textContent = ''; return; }
    b.hidden = false;
    b.textContent = text;
    b.classList.remove('text-success', 'text-warning', 'text-error', 'text-muted');
    b.classList.add(color === 'var(--success)' ? 'text-success'
      : color === 'var(--warning)' ? 'text-warning'
      : color === 'var(--error)' ? 'text-error' : 'text-muted');
  }

  function setButtons(phase) {
    // phase: idle | busy | logged
    var b1 = elLogin(), b2 = elLogout();
    if (b1) {
      b1.disabled = (phase !== 'idle');
      b1.textContent = (phase === 'busy') ? '登录中…' : '扫码登录抖音';
    }
    if (b2) b2.hidden = phase !== 'logged';   // 显隐走 hidden，.btn 自带 inline-flex 生效
  }

  // ---- 轮询 ----
  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  var FINAL = { success: 1, failed: 1, timeout: 1, cancelled: 1 };

  // 后端在扫码流程里也可能已经判定「登录成功」但流程尚未收尾
  // （要关窗口、重拉无头实例，约 2-3 秒）。这时 logged_in 已经是 true，
  // 不该继续显示「等待扫码…」—— 用户会以为没反应。
  function loggedInText(detail) {
    return '已登录' + (detail ? '：' + detail : '');
  }

  function poll() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        // 流程在跑，但若已判定登录成功则直接切到「已登录」态，
        // 不必等 login_running 变 false（收尾还要 2-3 秒）
        if (d.logged_in) {
          setButtons('logged');
          setStatus(loggedInText(d.detail), 'var(--success)');
          setBox('登录成功，正在恢复后台浏览器…');
          return;
        }
        setButtons('busy');
        setStatus('等待扫码…', 'var(--warning)');
        setBox((d.message || '请在浏览器窗口里扫码登录') +
               '（已用 ' + (d.elapsed || 0) + ' 秒）');
        return;
      }
      // 流程结束
      stopPolling();
      if (d.status === 'success') {
        setButtons('logged');
        setStatus(loggedInText(d.detail), 'var(--success)');
        setBox('');
        toast('抖音登录成功', 'success');
        if (typeof window.dkRefreshSubLoginAlert === 'function') {
          window.dkRefreshSubLoginAlert();
          setTimeout(window.dkRefreshSubLoginAlert, 1500);
        }
      } else if (d.status === 'timeout') {
        setButtons('idle');
        setStatus('登录超时', 'var(--error)');
        setBox(d.message || '超时，请重试');
      } else if (d.status === 'cancelled') {
        setButtons('idle');
        setStatus('已取消登录', 'var(--text-secondary)');
        setBox('');
      } else if (d.status === 'failed') {
        setButtons('idle');
        setStatus('登录失败', 'var(--error)');
        setBox(d.message || '登录失败，请重试');
      } else {
        renderIdle(d);
      }
    }).catch(function (e) {
      stopPolling();
      setButtons('idle');
      setStatus('无法连接后端', 'var(--error)');
      setBox(String(e.message || e));
    });
  }

  function renderIdle(d) {
    // 后端拿不到后台浏览器时会用登录流程状态兜底，
    // 这里再兜一层：刚登录成功就别又显示回「未登录」，免得用户以为扫码没生效。
    var logged = d.logged_in || d.status === 'success';
    if (logged) {
      setButtons('logged');
      setStatus('已登录' + (d.detail ? '：' + d.detail : ''), 'var(--success)');
      setBox('');
    } else {
      setButtons('idle');
      setStatus('未登录', 'var(--text-secondary)');
      if (d.detail) setBox(d.detail);
    }
  }

  // ---- 动作 ----
  function startLogin() {
    setButtons('busy');
    setStatus('正在检查登录状态…', 'var(--warning)');
    setBox('');
    api(API + '/login/start', {
      method: 'POST',
      body: { timeout: 300 }
    }).then(function (d) {
      // 已登录：后端直接回 already_logged，不弹窗（否则窗口会闪一下就没，
      // 用户以为坏了）。这里给明确反馈 + 一个「重新登录」的说明。
      if (d && d.already_logged) {
        setButtons('logged');
        setStatus(loggedInText(d.detail), 'var(--success)');
        setBox('当前已是登录状态。如需换账号，先点「退出登录」再扫码。');
        toast('当前已登录：' + (d.detail || ''), 'info');
        if (typeof window.dkRefreshSubLoginAlert === 'function') {
          window.dkRefreshSubLoginAlert();
        }
        return;
      }
      if (!d.ok) {
        setButtons('idle');
        setStatus('无法开始登录', 'var(--error)');
        setBox(d.error || '未知原因');
        toast(d.error || '无法开始登录', 'error');
        return;
      }
      if (d.already_running) {
        toast('登录流程已在进行中', 'info');
      } else {
        toast('请在弹出的浏览器窗口里扫码', 'info');
      }
      stopPolling();
      pollTimer = setInterval(poll, POLL_MS);
      poll();
    }).catch(function (e) {
      setButtons('idle');
      setStatus('无法开始登录', 'var(--error)');
      setBox(String(e.message || e));
    });
  }

  function cancelLogin() {
    stopPolling();
    setButtons('busy');
    setStatus('正在取消…', 'var(--text-secondary)');
    api(API + '/login/cancel', { method: 'POST' }).then(function () {
      setButtons('idle');
      setStatus('已取消登录', 'var(--text-secondary)');
      setBox('');
    }).catch(function (e) {
      setStatus('取消失败', 'var(--error)');
      setBox(String(e.message || e));
    });
  }

  async function logout() {
    if (!(await uiConfirm('确定要退出抖音登录吗？退出后订阅功能会不可用。', {
      title: '退出抖音登录', okText: '退出登录', danger: true
    }))) return;
    setButtons('busy');
    api(API + '/logout', { method: 'POST' }).then(function (d) {
      if (!d.ok) {
        setButtons('logged');
        setStatus('退出失败', 'var(--error)');
        setBox(d.error || '未知原因');
        return;
      }
      setButtons('idle');
      setStatus('已退出登录', 'var(--text-secondary)');
      setBox('');
      toast('已退出抖音登录', 'success');
    }).catch(function (e) {
      setButtons('logged');
      setStatus('退出失败', 'var(--error)');
      setBox(String(e.message || e));
    });
  }

  function refresh() {
    setStatus('正在检查登录状态…', 'var(--text-secondary)');
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        setButtons('busy');
        setStatus('等待扫码…', 'var(--warning)');
        setBox(d.message || '');
        stopPolling();
        pollTimer = setInterval(poll, POLL_MS);
      } else {
        renderIdle(d);
      }
    }).catch(function (e) {
      setButtons('idle');
      setStatus('检查失败', 'var(--error)');
      setBox(String(e.message || e));
    });
  }

  // ---- 绑定 ----
  function init() {
    var b1 = elLogin(), b2 = elLogout(), b3 = elRefresh();
    if (b1) {
      // 登录中时点主按钮 = 取消，省得再点一次
      b1.addEventListener('click', function () {
        if (b1.disabled) { cancelLogin(); return; }
        startLogin();
      });
    }
    if (b2) b2.addEventListener('click', logout);
    if (b3) b3.addEventListener('click', refresh);
    refresh();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // 进设置页 / 在设置页内切到「账号登录」分类时刷新一次，避免状态过期。
  // nav-item 是 <a>、分类按钮里有图标，点击目标常是内部元素，必须 closest 向上找；
  // 2026-12-07 三级菜单重构后登录块挪进 account 分类，切分类也要触发刷新。
  document.addEventListener('click', function (e) {
    var t = e.target;
    if (!t || !t.closest) return;
    var hit = t.closest('[data-tab="settings"]') || t.closest('[data-settings-section="account"]');
    if (hit && elRefresh()) {
      setTimeout(refresh, 200);
    }
  });
})();
