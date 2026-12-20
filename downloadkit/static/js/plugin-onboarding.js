// ========== 浏览器插件开机引导 ==========
// 参考 MDM：进入软件时若插件尚未连接、且用户没点过「不再提示」，就弹引导窗口。
// 状态来源 GET /api/plugin/status（ready / host / connected / store）；
// 点击添加会 POST /api/plugin/prepare，再打开浏览器商店页（已上架时）
// 或扩展管理页（未上架时的本地加载兜底）。插件经 Native Host 发过 hello 后
// 后端 connected=true，这里自动刷新成「已连接」并停止轮询。
(function() {
  'use strict';

  var DISMISS_KEY = 'dk_plugin_onboarding_dismissed_v1';
  var POLL_MS = 2000;
  var status = null;
  var pollTimer = null;
  var busy = false;
  var lastConnected = false;

  function byId(id) { return document.getElementById(id); }

  function storageGet(key) {
    try { return window.localStorage.getItem(key); } catch (_) { return null; }
  }
  function storageSet(key, value) {
    try { window.localStorage.setItem(key, value); } catch (_) {}
  }

  function browserNames(st) {
    var map = { edge: 'Edge', chrome: 'Chrome', firefox: 'Firefox', opera: 'Opera', browser: '浏览器' };
    var conns = (st && st.connections) || {};
    return Object.keys(conns).map(function(k) { return map[k] || k; }).join('、');
  }

  function connectionSummary(st) {
    if (!st || !st.connected) return '';
    var names = browserNames(st);
    var ver = st.connected_version ? (' v' + st.connected_version) : '';
    return names ? (names + ver + ' 已连接') : '浏览器插件已连接';
  }

  function isStoreMode(st) {
    return !!(st && st.store_listed);
  }

  function fallbackCopy(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.className = 'clipboard-proxy';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (_) { ok = false; }
    document.body.removeChild(ta);
    return ok;
  }

  function copyText(text, done) {
    if (!text) { if (done) done(false); return; }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function() {
        if (done) done(true);
      }, function() {
        if (done) done(fallbackCopy(text));
      });
      return;
    }
    if (done) done(fallbackCopy(text));
  }

  function render() {
    var st = status || {};
    var statusEl = byId('plugin-onboarding-status');
    var primaryBtn = byId('plugin-onboarding-primary-btn');
    var primaryLabel = byId('plugin-onboarding-primary-label');
    var recheckBtn = byId('plugin-onboarding-recheck-btn');
    var browsersRow = byId('plugin-onboarding-browsers');
    var pathRow = byId('plugin-onboarding-path-row');
    var pathEl = byId('plugin-onboarding-path');
    var guideTitle = byId('plugin-onboarding-guide-title');
    var guideList = byId('plugin-onboarding-guide-list');
    var laterBtn = byId('plugin-onboarding-later-btn');
    var neverBtn = byId('plugin-onboarding-never-btn');

    var connected = !!st.connected;
    var store = isStoreMode(st);
    var edge = !!(st.browsers && st.browsers.edge);
    var chrome = !!(st.browsers && st.browsers.chrome);

    if (statusEl) {
      statusEl.className = 'plugin-onboarding-status';
      if (busy) {
        statusEl.textContent = '正在准备插件与本地助手，请稍候…';
        statusEl.classList.add('is-warning');
      } else if (connected) {
        statusEl.textContent = connectionSummary(st) + '，插件已经可以用了。';
        statusEl.classList.add('is-success');
      } else if (store) {
        statusEl.textContent = '插件已上架商店：点下面按钮后，在浏览器弹窗里确认添加即可。';
        statusEl.classList.add('is-warning');
      } else if (st.ready) {
        statusEl.textContent = '插件文件与本地助手已就绪，还差在浏览器里加载/启用这一步。';
        statusEl.classList.add('is-warning');
      } else {
        statusEl.textContent = '还没有添加浏览器插件，按下面步骤一分钟搞定。';
      }
    }

    if (primaryBtn) {
      primaryBtn.disabled = busy;
    }
    if (primaryLabel) {
      if (connected) primaryLabel.textContent = '已完成，关闭引导';
      else if (busy) primaryLabel.textContent = '正在准备…';
      else if (store) primaryLabel.textContent = '一键添加插件';
      else if (st.ready) primaryLabel.textContent = '打开浏览器完成添加';
      else primaryLabel.textContent = '一键准备并打开浏览器';
    }
    if (recheckBtn) recheckBtn.disabled = busy || connected;
    if (browsersRow) {
      browsersRow.hidden = connected || busy || !(edge || chrome);
      var edgeBtn = byId('plugin-onboarding-edge-btn');
      var chromeBtn = byId('plugin-onboarding-chrome-btn');
      if (edgeBtn) edgeBtn.hidden = !edge;
      if (chromeBtn) chromeBtn.hidden = !chrome;
    }
    if (pathRow && pathEl) {
      var hasPath = !!st.extension_dir && (!!st.extension_exists || !!st.ready);
      pathRow.hidden = !hasPath || connected;
      if (hasPath) pathEl.textContent = st.extension_dir;
    }
    if (guideTitle && guideList) {
      if (connected) {
        guideTitle.textContent = '插件已连接';
        guideList.innerHTML = '<li>浏览器里的 DownloadKit 插件已经启动，并通过本地助手告诉软件了。</li>' +
          '<li>以后打开支持的网页即可使用；更新插件时在扩展管理页点一次「重新加载」。</li>';
      } else if (store) {
        guideTitle.textContent = '在浏览器里确认添加';
        guideList.innerHTML = '<li>点上方按钮，软件会准备好本地助手并打开浏览器商店页。</li>' +
          '<li>点页面上的「添加至 Chrome / 获取」按钮。</li>' +
          '<li>浏览器弹出确认框时点「添加扩展」；装好后这里会自动变成「已连接」。</li>';
      } else {
        guideTitle.textContent = '在浏览器里手动确认（仅首次需要）';
        guideList.innerHTML = '<li>点上方按钮，软件会自动准备插件、复制插件目录并打开扩展页。</li>' +
          '<li>打开页面右上角的「开发人员模式」。</li>' +
          '<li>首次点「加载解压缩的扩展」，选择上方已复制的插件目录；已装过旧版就点「重新加载」。</li>' +
          '<li>插件启用后会自动连接，这里的状态会变成「已连接」。</li>';
      }
    }
    if (laterBtn) laterBtn.hidden = connected;
    if (neverBtn) neverBtn.hidden = connected;
  }

  function refresh(silent) {
    return api('/api/plugin/status').then(function(st) {
      var wasConnected = lastConnected;
      status = st;
      lastConnected = !!(st && st.connected);
      render();
      if (!wasConnected && lastConnected) {
        if (typeof toast === 'function') toast('浏览器插件已连接', 'success');
        if (typeof window.dkRefreshPluginCard === 'function') window.dkRefreshPluginCard();
      }
      return st;
    }).catch(function(err) {
      if (!silent) {
        var el = byId('plugin-onboarding-status');
        if (el) {
          el.textContent = '检测插件状态失败：' + (err && err.message ? err.message : err);
          el.className = 'plugin-onboarding-status is-error';
        }
      }
      return null;
    });
  }

  function startPolling() {
    stopPolling();
    pollTimer = setInterval(function() {
      if (busy) return;
      refresh(true).then(function(st) {
        if (st && st.connected) stopPolling();
      });
    }, POLL_MS);
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function prepareAndOpen(browser) {
    if (busy) return;
    if (status && status.connected) {
      close(false);
      return;
    }
    busy = true;
    render();
    api('/api/plugin/prepare', { method: 'POST' }).then(function(st) {
      status = st;
      lastConnected = !!(st && st.connected);
      var path = (st && st.extension_dir) || '';
      if (path) copyText(path, function() {});
      return api('/api/plugin/open-extensions', {
        method: 'POST',
        body: { browser: browser || 'auto' }
      }).then(function(r) {
        busy = false;
        render();
        if (r && r.ok) {
          if (r.mode === 'store' || isStoreMode(st)) {
            if (typeof toast === 'function') toast(r.message || '已打开浏览器商店页，请在浏览器里确认添加', 'success');
          } else if (path) {
            if (typeof toast === 'function') toast('插件已准备好，插件目录已复制。请在弹出的浏览器页面里加载它', 'success');
          } else if (typeof toast === 'function') {
            toast(r.message || '已打开浏览器扩展页', 'success');
          }
        } else if (typeof toast === 'function') {
          toast((r && r.message) || '打开浏览器失败，请手动打开扩展页', 'warning');
        }
        if (typeof window.dkRefreshPluginCard === 'function') window.dkRefreshPluginCard();
        startPolling();
      });
    }).catch(function(err) {
      busy = false;
      render();
      var msg = (err && err.message) ? err.message : String(err);
      if (typeof toast === 'function') toast('准备插件失败：' + msg, 'error');
      var el = byId('plugin-onboarding-status');
      if (el) {
        el.textContent = '准备插件失败：' + msg;
        el.className = 'plugin-onboarding-status is-error';
      }
    });
  }

  function open(initialStatus) {
    var mask = byId('plugin-onboarding');
    if (!mask) return;
    mask.hidden = false;
    mask.classList.add('is-open');
    document.body.classList.add('plugin-onboarding-open');
    if (initialStatus && typeof initialStatus === 'object') {
      status = initialStatus;
      lastConnected = !!status.connected;
      render();
    } else {
      refresh(true);
    }
    startPolling();
    var primaryBtn = byId('plugin-onboarding-primary-btn');
    if (primaryBtn && !primaryBtn.disabled) {
      setTimeout(function() {
        try { primaryBtn.focus(); } catch (_) {}
      }, 50);
    }
  }

  function close(markNever) {
    var mask = byId('plugin-onboarding');
    if (mask) {
      mask.hidden = true;
      mask.classList.remove('is-open');
    }
    document.body.classList.remove('plugin-onboarding-open');
    stopPolling();
    if (markNever) storageSet(DISMISS_KEY, '1');
  }

  function autoShow() {
    var mask = byId('plugin-onboarding');
    if (!mask) return;
    if (storageGet(DISMISS_KEY) === '1') return;
    api('/api/plugin/status').then(function(st) {
      if (!st || st.connected) return;
      open(st);
    }).catch(function() {});
  }

  function bind() {
    var primaryBtn = byId('plugin-onboarding-primary-btn');
    if (primaryBtn) {
      primaryBtn.addEventListener('click', function() {
        if (status && status.connected) {
          close(false);
          return;
        }
        prepareAndOpen('auto');
      });
    }
    var edgeBtn = byId('plugin-onboarding-edge-btn');
    if (edgeBtn) edgeBtn.addEventListener('click', function() { prepareAndOpen('edge'); });
    var chromeBtn = byId('plugin-onboarding-chrome-btn');
    if (chromeBtn) chromeBtn.addEventListener('click', function() { prepareAndOpen('chrome'); });

    var recheckBtn = byId('plugin-onboarding-recheck-btn');
    if (recheckBtn) {
      recheckBtn.addEventListener('click', function() {
        refresh(false).then(function(st) {
          if (st && st.connected && typeof toast === 'function') {
            toast('已连接：' + connectionSummary(st), 'success');
          } else if (st && !st.connected && typeof toast === 'function') {
            toast('还没有检测到插件连接，请确认浏览器里已启用插件', 'warning');
          }
        });
      });
    }

    var laterBtn = byId('plugin-onboarding-later-btn');
    if (laterBtn) laterBtn.addEventListener('click', function() { close(false); });
    var neverBtn = byId('plugin-onboarding-never-btn');
    if (neverBtn) {
      neverBtn.addEventListener('click', function() {
        close(true);
        if (typeof toast === 'function') toast('以后不再自动弹出，可在「设置 → 浏览器插件」里重新打开', 'info');
      });
    }
    var closeBtn = byId('plugin-onboarding-close-btn');
    if (closeBtn) closeBtn.addEventListener('click', function() { close(false); });

    var mask = byId('plugin-onboarding');
    if (mask) {
      mask.addEventListener('click', function(e) {
        if (e.target === mask) close(false);
      });
    }
    document.addEventListener('keydown', function(e) {
      if (e.key === 'Escape' && mask && !mask.hidden) close(false);
    });

    var reopenBtn = byId('plugin-onboard-btn');
    if (reopenBtn) {
      reopenBtn.addEventListener('click', function() {
        try { window.localStorage.removeItem(DISMISS_KEY); } catch (_) {}
        open();
      });
    }
  }

  window.DKPluginOnboarding = {
    open: open,
    close: close,
    refresh: refresh
  };

  function init() {
    bind();
    autoShow();
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
