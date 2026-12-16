// ========== 酷狗扫码登录（DLK 自研，纯官方接口，不走 MDA） ==========
// 后端用 login-user.kugou.com 出码（直接返回 base64 PNG），前端展示图片 + 轮询状态。
// 与网易云那套 UI 完全同构，只是接口前缀换成 /api/kugou。
//
// 后端接口（server.py）：
//   GET  /api/kugou/login/status      查登录态（+ 流程快照）
//   POST /api/kugou/login/start       启动扫码登录，立即返回
//   POST /api/kugou/login/cancel      取消
//   POST /api/kugou/logout            退出登录
//   GET  /api/kugou/login/qr-image    返回二维码 PNG（<img src> 引用）
(function () {
  'use strict';

  var API = '/api/kugou';
  var pollTimer = null;

  function elLogin() { return document.getElementById('kg-login-btn'); }
  function elLogout() { return document.getElementById('kg-logout-btn'); }
  function elStatus() { return document.getElementById('kg-login-status'); }
  function elBox() { return document.getElementById('kg-login-box'); }
  function elQr() { return document.getElementById('kg-qr-img'); }
  function elQrHint() { return document.getElementById('kg-qr-hint'); }
  function elRefresh() { return document.getElementById('kg-login-refresh'); }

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
    b.style.display = show ? 'block' : 'none';
    if (!show) {
      var q = elQr(); if (q) q.removeAttribute('src');
    }
  }

  function setButtons(phase) {
    var b1 = elLogin(), b2 = elLogout();
    if (b1) {
      b1.disabled = (phase !== 'idle');
      b1.textContent = (phase === 'busy') ? '取消登录' : '扫码登录';
    }
    if (b2) b2.style.display = (phase === 'logged') ? 'inline-block' : 'none';
  }

  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function poll() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        if (d.logged_in) {
          setButtons('logged'); setStatus('已登录', 'var(--success)'); showQr(false); return;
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
      stopPolling();
      showQr(false);
      if (d.status === 'success' || d.logged_in) {
        setButtons('logged'); setStatus('已登录', 'var(--success)'); toast('酷狗登录成功', 'success');
      } else if (d.status === 'timeout') {
        setButtons('idle'); setStatus('登录超时', 'var(--error)');
      } else if (d.status === 'cancelled') {
        setButtons('idle'); setStatus('已取消登录', 'var(--text-secondary)');
      } else if (d.status === 'failed') {
        setButtons('idle'); setStatus('登录失败', 'var(--error)');
      } else {
        setButtons('idle');
        setStatus(d.logged_in ? '已登录' : '未登录',
                  d.logged_in ? 'var(--success)' : 'var(--text-secondary)');
      }
    }).catch(function () {
      stopPolling(); showQr(false); setButtons('idle');
      setStatus('无法连接后端', 'var(--error)');
    });
  }

  function refresh() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) { poll(); return; }
      setButtons(d.logged_in ? 'logged' : 'idle');
      setStatus(d.logged_in ? '已登录' : '未登录',
                d.logged_in ? 'var(--success)' : 'var(--text-secondary)');
    }).catch(function () { setStatus('无法连接后端', 'var(--error)'); });
  }

  function startLogin() {
    api(API + '/login/start', { method: 'POST', body: { timeout: 300 } }).then(function (d) {
      if (d.already_running) { poll(); return; }
      poll();
    }).catch(function (e) {
      setStatus('无法启动登录', 'var(--error)');
      try { if (e && e.message) toast(e.message, 'error'); } catch (_) {}
    });
  }

  function cancelLogin() {
    api(API + '/login/cancel', { method: 'POST' }).then(function () {
      stopPolling(); setButtons('idle'); setStatus('已取消', 'var(--text-secondary)');
    });
  }

  function logout() {
    api(API + '/logout', { method: 'POST' }).then(function (r) {
      if (r.ok) { setButtons('idle'); setStatus('已退出登录', 'var(--text-secondary)'); toast('酷狗已退出登录'); }
      else { setStatus('退出失败', 'var(--error)'); }
    }).catch(function () { setStatus('退出失败', 'var(--error)'); });
  }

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
})();
