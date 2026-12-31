// ========== 网易云扫码登录（MDA 子进程方案） ==========
// 与抖音/B站不同：网易云不需要浏览器窗口，后端用 MDA 的 venv 生成二维码，
// 前端直接展示二维码图片 + 轮询状态。
//
// 后端接口（server.py）：
//   GET  /api/netease/login/status      查登录态（+ 流程快照）
//   POST /api/netease/login/start       启动扫码登录，立即返回
//   POST /api/netease/login/cancel      取消
//   POST /api/netease/logout            退出登录
//   GET  /api/netease/login/qr-image    返回二维码 PNG（<img src> 引用）
(function () {
  'use strict';

  var API = '/api/netease';
  var POLL_MS = 2000;
  var pollTimer = null;

  // ---- DOM ----
  function elLogin() { return document.getElementById('ne-login-btn'); }
  function elLogout() { return document.getElementById('ne-logout-btn'); }
  function elStatus() { return document.getElementById('ne-login-status'); }
  function elBox() { return document.getElementById('ne-login-box'); }
  function elQr() { return document.getElementById('ne-qr-img'); }
  function elQrHint() { return document.getElementById('ne-qr-hint'); }
  function elRefresh() { return document.getElementById('ne-login-refresh'); }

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

  function showQr(show) {
    var b = elBox();
    if (!b) return;
    b.hidden = !show;
    if (!show) {
      var q = elQr(); if (q) q.removeAttribute('src');
    }
  }

  function setButtons(phase) {
    // phase: idle | busy | logged
    var b1 = elLogin(), b2 = elLogout();
    if (b1) {
      b1.disabled = (phase !== 'idle');
      b1.textContent = (phase === 'busy') ? '登录中…' : '扫码登录';
      if (b1.disabled) b1.textContent = '取消登录';
    }
    if (b2) b2.hidden = phase !== 'logged';   // 显隐走 hidden，.btn 自带 inline-flex 生效
  }

  // ---- 轮询 ----
  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  var WAITING = { waiting: 1, starting: 1 };

  function poll() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        // 已判定登录成功但流程未收尾：立刻收起二维码并停掉轮询，
        // 不等收尾事件 —— 否则二维码会一直挂在面板上（2026-12-31 修复）。
        if (d.logged_in) {
          stopPolling();
          setButtons('logged');
          setStatus('已登录', 'var(--success)');
          showQr(false);
          return;
        }
        setButtons('busy');
        setStatus('等待扫码…', 'var(--warning)');
        if (d.qr_ready) {
          showQr(true);
          var q = elQr();
          if (q && !q.getAttribute('src')) q.setAttribute('src', API + '/login/qr-image?t=' + Date.now());
        } else {
          showQr(false);
        }
        var hint = elQrHint();
        if (hint) hint.textContent = (d.message || '等待扫码') + '（已用 ' + (d.elapsed || 0) + ' 秒）';
        return;
      }
      // 流程结束
      stopPolling();
      showQr(false);
      if (d.status === 'success' || d.logged_in) {
        setButtons('logged');
        setStatus('已登录', 'var(--success)');
        toast('网易云登录成功', 'success');
      } else if (d.status === 'timeout') {
        setButtons('idle');
        setStatus('登录超时', 'var(--error)');
      } else if (d.status === 'cancelled') {
        setButtons('idle');
        setStatus('已取消登录', 'var(--text-secondary)');
      } else if (d.status === 'failed') {
        setButtons('idle');
        setStatus('登录失败', 'var(--error)');
      } else {
        setButtons('idle');
        setStatus(d.logged_in ? '已登录' : '未登录',
                 d.logged_in ? 'var(--success)' : 'var(--text-secondary)');
      }
    }).catch(function (e) {
      stopPolling();
      showQr(false);
      setButtons('idle');
      setStatus('无法连接后端', 'var(--error)');
    });
  }

  function refresh() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        // 页面刷新/重进时流程还在跑：恢复轮询，否则二维码生成后永远不会显示
        if (!pollTimer) pollTimer = setInterval(poll, POLL_MS);
        poll();
        return;
      }
      // 流程已结束（含刷新后重进）：确保旧二维码与定时器都清干净
      stopPolling();
      showQr(false);
      setButtons(d.logged_in ? 'logged' : 'idle');
      setStatus(d.logged_in ? '已登录' : '未登录',
                d.logged_in ? 'var(--success)' : 'var(--text-secondary)');
    }).catch(function () { setStatus('无法连接后端', 'var(--error)'); });
  }

  function startLogin() {
    api(API + '/login/start', { method: 'POST', body: { timeout: 300 } }).then(function (d) {
      // 后端异步出码：立即返回时 qr_ready=false，必须定时轮询直到二维码就绪
      stopPolling();
      pollTimer = setInterval(poll, POLL_MS);
      poll();
    }).catch(function (e) {
      // api helper 会把后端 409 的 error/detail 拼进 err.message
      setStatus('无法启动登录', 'var(--error)');
      try { if (e && e.message) toast(e.message, 'error'); } catch (_) {}
    });
  }

  function cancelLogin() {
    api(API + '/login/cancel', { method: 'POST' }).then(function () { stopPolling(); setButtons('idle'); setStatus('已取消', 'var(--text-secondary)'); });
  }

  function logout() {
    api(API + '/logout', { method: 'POST' }).then(function (r) {
      if (r.ok) { setButtons('idle'); setStatus('已退出登录', 'var(--text-secondary)'); toast('网易云已退出登录'); }
      else { setStatus('退出失败', 'var(--error)'); }
    }).catch(function () { setStatus('退出失败', 'var(--error)'); });
  }

  // ---- 绑定 ----
  function init() {
    var b1 = elLogin(), b2 = elLogout(), b3 = elRefresh();
    if (b1) b1.addEventListener('click', function () {
      if (b1.disabled) { cancelLogin(); return; }
      startLogin();
    });
    if (b2) b2.addEventListener('click', logout);
    if (b3) b3.addEventListener('click', function () { stopPolling(); refresh(); });
    refresh();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // 真正进入「设置 → 账号登录」时刷新一次（与抖音/B站/酷狗同一入口）
  document.addEventListener('dk:account-login-shown', function () {
    if (elRefresh()) setTimeout(refresh, 200);
  });
})();