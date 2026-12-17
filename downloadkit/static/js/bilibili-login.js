// ========== B站扫码登录（与抖音同一套交互） ==========
// 后端（server.py）：
//   GET  /api/bilibili/login/status   查登录态
//   POST /api/bilibili/login/start    弹浏览器窗口扫码，立即返回
//   POST /api/bilibili/login/cancel   取消
//   POST /api/bilibili/logout         退出登录
//
// 为什么不再用「从浏览器读 Cookie」：
//   Edge / Chrome 的 App-Bound 加密会让读取直接抛
//   "This operation requires admin"，用户明明登录了却读不到。
//   现在和抖音一样，扫码后 cookie 落在程序自己的 profile 里。
(function () {
  'use strict';

  var API = '/api/bilibili';
  var POLL_MS = 2000;
  var pollTimer = null;

  function elLogin() { return document.getElementById('bili-login-btn'); }
  function elLogout() { return document.getElementById('bili-logout-btn'); }
  function elStatus() { return document.getElementById('bili-login-status'); }
  function elBox() { return document.getElementById('bili-login-box'); }
  function elRefresh() { return document.getElementById('bili-login-refresh'); }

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
    var b1 = elLogin(), b2 = elLogout();
    if (b1) {
      b1.disabled = (phase !== 'idle');
      b1.textContent = (phase === 'busy') ? '登录中…' : '扫码登录';
    }
    if (b2) b2.hidden = phase !== 'logged';   // 显隐走 hidden，.btn 自带 inline-flex 生效
  }

  function loggedInText(detail) {
    return '已登录' + (detail ? '：' + detail : '');
  }

  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  // 与抖音同样的口径：login_running 里若已判定登录成功，直接切「已登录」，
  // 不必等流程收尾（关窗口 + 停 driver 那 1-2 秒）。
  function poll() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        if (d.logged_in) {
          setButtons('logged');
          setStatus(loggedInText(d.detail), 'var(--success)');
          setBox('登录成功，正在收尾…');
          return;
        }
        setButtons('busy');
        setStatus('等待扫码…', 'var(--warning)');
        setBox((d.message || '请在浏览器窗口里扫码登录') +
               '（已用 ' + (d.elapsed || 0) + ' 秒）');
        return;
      }
      stopPolling();
      if (d.status === 'success') {
        setButtons('logged');
        setStatus(loggedInText(d.detail), 'var(--success)');
        setBox('');
        toast('B站登录成功', 'success');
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
    if (d.logged_in || d.status === 'success') {
      setButtons('logged');
      setStatus(loggedInText(d.detail), 'var(--success)');
      setBox('');
    } else {
      setButtons('idle');
      setStatus('未登录', 'var(--text-secondary)');
      if (d.detail) setBox(d.detail);
    }
  }

  function startLogin() {
    setButtons('busy');
    setStatus('正在检查登录状态…', 'var(--warning)');
    setBox('');
    api(API + '/login/start', {
      method: 'POST',
      body: { timeout: 300 }
    }).then(function (d) {
      if (d && d.already_logged) {
        setButtons('logged');
        setStatus(loggedInText(d.detail), 'var(--success)');
        setBox('当前已是登录状态。如需换账号，先点「退出登录」再扫码。');
        toast('当前已登录：' + (d.detail || ''), 'info');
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
    if (!(await uiConfirm('确定要退出 B站登录吗？退出后 1080P 高清要重新登录。', {
      title: '退出 B站登录', okText: '退出登录', danger: true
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
      toast('已退出 B站登录', 'success');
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

  function init() {
    var b1 = elLogin(), b2 = elLogout(), b3 = elRefresh();
    if (b1) {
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
