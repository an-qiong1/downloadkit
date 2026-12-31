// ========== 酷狗扫码登录（双渠道：普通版 / 概念版，DLK 自研） ==========
// 普通版（appid=1005）与概念版（appid=3116）VIP 权益不互通，所以拆成两个
// 独立登录入口，各自扫码、各自保存 token；视觉与网易云那套 UI 同构。
//
// 后端接口（server.py）：
//   GET  /api/kugou/login/status      查登录态（+ 各渠道状态 + 流程快照）
//   POST /api/kugou/login/start       启动扫码登录（body: {channel, timeout}）
//   POST /api/kugou/login/cancel      取消
//   POST /api/kugou/logout            退出登录（body: {channel}，空=全退）
//   GET  /api/kugou/login/qr-image    返回二维码 PNG（<img src> 引用）
(function () {
  'use strict';

  var API = '/api/kugou';
  var pollTimer = null;
  var POLL_MS = 2000;
  var activeChannel = null;

  var CHANNELS = {
    standard: {
      key: 'standard', label: '酷狗音乐',
      loginBtn: 'kg-login-btn', logoutBtn: 'kg-logout-btn',
      status: 'kg-login-status', hint: '请用酷狗音乐 App 扫码'
    },
    concept: {
      key: 'concept', label: '酷狗概念版',
      loginBtn: 'kg-concept-login-btn', logoutBtn: 'kg-concept-logout-btn',
      status: 'kg-concept-login-status', hint: '请用酷狗概念版 App 扫码'
    }
  };
  var KEYS = ['standard', 'concept'];

  function el(id) { return document.getElementById(id); }
  function elBox() { return el('kg-login-box'); }
  function elQr() { return el('kg-qr-img'); }
  function elQrHint() { return el('kg-qr-hint'); }
  function elRefresh() { return el('kg-login-refresh'); }

  // 登录状态共用 .login-status 语义类，不再写内联色
  function setStatus(key, text, color) {
    var s = el(CHANNELS[key].status);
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

  // phase: idle | busy（可点击取消） | locked（另一渠道登录中，禁用） | logged
  function setChannelButtons(key, phase) {
    var cfg = CHANNELS[key];
    var b1 = el(cfg.loginBtn), b2 = el(cfg.logoutBtn);
    if (b1) {
      b1.disabled = (phase === 'locked');
      b1.textContent = (phase === 'busy') ? '取消登录' : '扫码登录';
    }
    if (b2) b2.hidden = phase !== 'logged';
  }

  function stopPolling() {
    if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
  }

  function renderChannels(d) {
    var chs = (d && d.channels) || {};
    var running = !!(d && d.login_running);
    var runningKey = (d && d.channel) || activeChannel;
    KEYS.forEach(function (key) {
      var info = chs[key] || {};
      if (running && runningKey === key) {
        if (info.logged_in) {
          setChannelButtons(key, 'logged');
          setStatus(key, '已登录', 'var(--success)');
        } else {
          setChannelButtons(key, 'busy');
          setStatus(key, '等待扫码…', 'var(--warning)');
        }
      } else if (info.logged_in) {
        setChannelButtons(key, 'logged');
        setStatus(key, '已登录', 'var(--success)');
      } else if (running) {
        setChannelButtons(key, 'locked');
        setStatus(key, '未登录', 'var(--text-secondary)');
      } else {
        setChannelButtons(key, 'idle');
        setStatus(key, '未登录', 'var(--text-secondary)');
      }
    });
  }

  function renderOthers(d, skipKey) {
    var chs = (d && d.channels) || {};
    KEYS.forEach(function (key) {
      if (key === skipKey) return;
      var info = chs[key] || {};
      if (info.logged_in) {
        setChannelButtons(key, 'logged');
        setStatus(key, '已登录', 'var(--success)');
      } else {
        setChannelButtons(key, 'idle');
        setStatus(key, '未登录', 'var(--text-secondary)');
      }
    });
  }

  function renderTerminal(key, d) {
    var info = ((d && d.channels) || {})[key] || {};
    if (info.logged_in) {
      setChannelButtons(key, 'logged');
      setStatus(key, '已登录', 'var(--success)');
      if (d.status === 'success') toast(CHANNELS[key].label + '登录成功', 'success');
    } else if (d.status === 'timeout') {
      setChannelButtons(key, 'idle');
      setStatus(key, '登录超时', 'var(--error)');
    } else if (d.status === 'cancelled') {
      setChannelButtons(key, 'idle');
      setStatus(key, '已取消登录', 'var(--text-secondary)');
    } else if (d.status === 'failed') {
      setChannelButtons(key, 'idle');
      setStatus(key, '登录失败', 'var(--error)');
    } else {
      setChannelButtons(key, 'idle');
      setStatus(key, '未登录', 'var(--text-secondary)');
    }
  }

  function poll() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        var rc = d.channel || activeChannel || 'standard';
        activeChannel = rc;
        renderChannels(d);
        var info = (d.channels || {})[rc] || {};
        if (info.logged_in) {
          setChannelButtons(rc, 'logged');
          setStatus(rc, '已登录', 'var(--success)');
          showQr(false);
          return;
        }
        if (d.qr_ready) {
          showQr(true);
          var q = elQr();
          if (q && !q.getAttribute('src')) q.setAttribute('src', API + '/login/qr-image?t=' + Date.now());
        } else {
          showQr(false);
        }
        var hint = elQrHint();
        if (hint) {
          var cfg = CHANNELS[rc] || CHANNELS.standard;
          hint.textContent = (d.message || cfg.hint) + '（已用 ' + (d.elapsed || 0) + ' 秒）';
        }
        return;
      }
      stopPolling();
      showQr(false);
      var finished = activeChannel;
      if (finished) renderTerminal(finished, d);
      renderOthers(d, finished);
    }).catch(function () {
      stopPolling(); showQr(false);
      if (activeChannel) {
        setChannelButtons(activeChannel, 'idle');
        setStatus(activeChannel, '无法连接后端', 'var(--error)');
      }
    });
  }

  function refresh() {
    api(API + '/login/status').then(function (d) {
      if (d.login_running) {
        // 页面刷新/重进时流程还在跑：恢复轮询，否则二维码生成后永远不会显示
        activeChannel = d.channel || activeChannel;
        if (!pollTimer) pollTimer = setInterval(poll, POLL_MS);
        poll();
        return;
      }
      renderChannels(d);
    }).catch(function () {
      KEYS.forEach(function (key) { setStatus(key, '无法连接后端', 'var(--error)'); });
    });
  }

  function startLogin(key) {
    activeChannel = key;
    showQr(false);
    KEYS.forEach(function (k) { setChannelButtons(k, k === key ? 'busy' : 'locked'); });
    setStatus(key, '正在生成二维码…', 'var(--warning)');
    api(API + '/login/start', {
      method: 'POST',
      body: { timeout: 300, channel: key }
    }).then(function (d) {
      if (d && d.ok === false) {
        setChannelButtons(key, 'idle');
        setStatus(key, '无法启动登录', 'var(--error)');
        try { if (d.error) toast(d.error, 'error'); } catch (_) {}
        return;
      }
      if (d && d.channel && d.channel !== key) activeChannel = d.channel;
      stopPolling();
      pollTimer = setInterval(poll, POLL_MS);
      poll();
    }).catch(function (e) {
      setChannelButtons(key, 'idle');
      setStatus(key, '无法启动登录', 'var(--error)');
      try { if (e && e.message) toast(e.message, 'error'); } catch (_) {}
    });
  }

  function cancelLogin() {
    var key = activeChannel;
    api(API + '/login/cancel', { method: 'POST' }).then(function () {
      stopPolling(); showQr(false);
      if (key) {
        setChannelButtons(key, 'idle');
        setStatus(key, '已取消', 'var(--text-secondary)');
      }
      refresh();
    });
  }

  function logout(key) {
    api(API + '/logout', {
      method: 'POST',
      body: { channel: key }
    }).then(function (r) {
      if (r.ok) {
        toast(CHANNELS[key].label + '已退出登录');
        refresh();
      } else {
        setStatus(key, '退出失败', 'var(--error)');
      }
    }).catch(function () { setStatus(key, '退出失败', 'var(--error)'); });
  }

  function bindChannel(key) {
    var cfg = CHANNELS[key];
    var b1 = el(cfg.loginBtn), b2 = el(cfg.logoutBtn);
    if (b1) b1.addEventListener('click', function () {
      if (activeChannel === key && pollTimer) { cancelLogin(); return; }
      if (b1.disabled) return;
      startLogin(key);
    });
    if (b2) b2.addEventListener('click', function () { logout(key); });
  }

  function init() {
    bindChannel('standard');
    bindChannel('concept');
    var b3 = elRefresh();
    if (b3) b3.addEventListener('click', function () { stopPolling(); refresh(); });
    refresh();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // 真正进入「设置 → 账号登录」时刷新一次（与抖音/B站/网易云同一入口）
  document.addEventListener('dk:account-login-shown', function () {
    if (elRefresh()) setTimeout(refresh, 200);
  });
})();
