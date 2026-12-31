(function() {
  'use strict';
  
  // ========== 侧边栏切换 ==========
  // 真正滚动的是 .content（不是各 panel）；每个 tab 各记各的位置
  var tabScrollPos = {};
  function scrollHost() { return document.querySelector('.content'); }

  function switchTab(tab) {
    var navItem = $('.nav-item[data-tab="' + tab + '"]');
    if (navItem && navItem.classList.contains('disabled')) {
      return;
    }
    
    // 歌单页数据与 DOM 已缓存，切回时不再做入场动画；重复点当前页也不重播。
    var prevTab = state.activeTab;
    var animatePanel = prevTab !== tab && tab !== 'collections';
    var host = scrollHost();
    if (host && prevTab !== tab) tabScrollPos[prevTab] = host.scrollTop;
    state.activeTab = tab;
    
    $$('.nav-item').forEach(function(item) {
      var on = item.dataset.tab === tab;
      item.classList.toggle('active', on);
      if (on) item.setAttribute('aria-current', 'page');
      else item.removeAttribute('aria-current');
    });
    
    $$('.tab-panel').forEach(function(panel) {
      var on = panel.id === 'panel-' + tab;
      panel.classList.toggle('active', on);
      panel.classList.remove('panel-enter');
      if (on && animatePanel) {
        // 强制 reflow 后再加，确保动画只在需要时触发
        void panel.offsetWidth;
        panel.classList.add('panel-enter');
      }
    });
    // 动画结束清理一次性 class
    var activePanel = $('#panel-' + tab);
    if (activePanel && animatePanel) {
      activePanel.addEventListener('animationend', function handler(e) {
        if (e.target === activePanel) {
          activePanel.classList.remove('panel-enter');
          activePanel.removeEventListener('animationend', handler);
        }
      });
    }
    
    $('#page-title').textContent = tabTitles[tab] || tab;
    if (host) host.scrollTop = tabScrollPos[tab] || 0;
    
    if (tab === 'downloads') {
      // 「下载」页有子视图（进行中/已完成），只刷新当前那个
      refreshDownloadView();
    }
    
    if (tab === 'settings') {
      if (typeof loadSettings === 'function') loadSettings();
    }
    
    closeSidebar();
  }
  
  // ========== 「下载」页子视图（进行中 / 已完成）==========
  function refreshDownloadView() {
    if (state.downloadView === 'files') {
      refreshFiles();
    } else {
      refreshQueue();
    }
  }
  
  function switchDownloadView(view) {
    if (view !== 'queue' && view !== 'files') view = 'queue';
    state.downloadView = view;
    
    $$('.dl-subtab').forEach(function(btn) {
      var on = btn.dataset.view === view;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    
    var queueView = $('#dl-view-queue');
    var filesView = $('#dl-view-files');
    if (queueView) queueView.hidden = view !== 'queue';
    if (filesView) filesView.hidden = view !== 'files';
    
    refreshDownloadView();
  }
  
  $$('.dl-subtab').forEach(function(btn) {
    btn.addEventListener('click', function() {
      switchDownloadView(btn.dataset.view);
    });
  });
  
  // ========== 设置页左侧分类导航（通用/账号/代理/关于）==========
  // 纯 UI 切换：只切 .is-active，控件 DOM 全保留，settings.js 的绑定不受影响。
  function switchSettingsSection(section) {
    $$('.settings-nav-item').forEach(function(b) {
      var on = b.dataset.settingsSection === section;
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-current', on ? 'true' : 'false');
    });
    $$('.settings-view').forEach(function(v) {
      v.classList.toggle('is-active', v.dataset.settingsView === section);
    });
    var content = scrollHost();
    if (content) content.scrollTop = 0;
  }
  $$('.settings-nav-item').forEach(function(btn) {
    btn.addEventListener('click', function() {
      switchSettingsSection(btn.dataset.settingsSection);
    });
  });

  $$('.nav-item').forEach(function(item) {
    // <a> 没有 href：补可聚焦 + 键盘触发，aria-current 由 switchTab 维护
    item.setAttribute('tabindex', '0');
    item.setAttribute('role', 'button');
    item.addEventListener('click', function() {
      switchTab(item.dataset.tab);
    });
    item.addEventListener('keydown', function(e) {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); item.click(); }
    });
  });

  // ========== 空状态按钮 S2：一键跳到能做事的地方 ==========
  $$('.empty-action[data-empty-go]').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var tab = btn.dataset.emptyGo;
      switchTab(tab);
      // 目标输入框聚焦（若页面已渲染）
      var input = tab === 'music' ? $('#music-input') : (tab === 'resource' ? $('#resource-input') : null);
      if (input) setTimeout(function() { input.focus(); }, 50);
    });
  });
  $$('.empty-action[data-empty-clear]').forEach(function(btn) {
    btn.addEventListener('click', function() {
      var input = $('#help-search');
      if (input) {
        input.value = '';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.focus();
      }
    });
  });

  // 启动先显示本机记住的上次状态，平台接口在后台确认；缓存只用于显示，不授权下载/订阅。
  (function initLoginSummary() {
    var summary = $('#login-summary');
    var platforms = [
      { id: 'dy-login-status', key: 'douyin', name: '抖音' },
      { id: 'bili-login-status', key: 'bilibili', name: 'B站' },
      { id: 'ne-login-status', key: 'netease', name: '网易云' },
      { id: 'kg-login-status', key: 'kugou', name: '酷狗' }
    ];
    if (!summary || !window.DLKLoginSummaryCache) return;
    function clock() { return window.performance && window.performance.now ? window.performance.now() : Date.now(); }
    var timingStart = clock();
    var statusTimings = Object.create(null);
    var timingReported = false;
    var storage = null;
    try { storage = window.localStorage; } catch (_) {}
    function update() {
      var statuses = platforms.map(function (p) {
        var el = document.getElementById(p.id);
        return { id: p.key, name: p.name, text: el ? (el.textContent || '') : '' };
      });
      statuses.forEach(function (item) {
        var text = String(item.text || '').trim();
        if (text && text.indexOf('正在检查登录状态') !== 0 && !Object.prototype.hasOwnProperty.call(statusTimings, item.id)) {
          statusTimings[item.id] = Math.round(clock() - timingStart);
        }
      });
      if (!timingReported && platforms.every(function (p) { return Object.prototype.hasOwnProperty.call(statusTimings, p.key); })) {
        timingReported = true;
        console.info('[DownloadKit] login-status first response (ms)', statusTimings);
      }
      var state = window.DLKLoginSummaryCache.summarize(statuses, storage);
      summary.textContent = state.text;
      summary.setAttribute('data-login-state', state.state);
      summary.title = state.state.indexOf('stale-') === 0
        ? '这里显示的是上次状态，实际下载和订阅仍会重新验证登录态'
        : '';
    }
    platforms.forEach(function (p) {
      var el = document.getElementById(p.id);
      if (el && window.MutationObserver) {
        new MutationObserver(update).observe(el, { childList: true, characterData: true, subtree: true });
      }
    });
    update();
  })();
  
  // ========== 移动端侧边栏 ==========
  function openSidebar() {
    $('#sidebar').classList.add('open');
    $('#sidebar-overlay').classList.add('show');
  }
  
  function closeSidebar() {
    $('#sidebar').classList.remove('open');
    $('#sidebar-overlay').classList.remove('show');
  }
  
  // ========== 透给 help.js 的内部入口 ==========
  // 解答页不占侧边栏导航，但它要能回到「进来时的那个页面」，
  // 而且进来时得把移动端侧边栏收起 —— 这两个能力只在本 IIFE 里。
  window.__switchTab = switchTab;
  window.__closeSidebar = closeSidebar;

  // 一键跳到「设置 → 账号登录」重新扫码抖音（全局预警条 / 订阅页复用）
  function goToDouyinLogin() {
    switchTab('settings');
    switchSettingsSection('account');
    var btn = document.getElementById('dy-login-btn');
    if (btn && !btn.disabled) setTimeout(function() { btn.focus(); }, 60);
  }
  window.__goToDouyinLogin = goToDouyinLogin;

  // ========== 订阅登录态失效全局预警 ==========
  // 自动轮询在后台跑，若登录态过期用户不在订阅页就看不到失败。
  // 这里定期读 /api/subscriptions/poller，仅在 needs_login 由 false→true 时 toast 一次，
  // 提示条复用现有 .status-msg.error / .btn（不改 main.css）。
  (function initSubLoginAlert() {
    var alertEl = document.getElementById('sub-login-alert');
    var alertText = document.getElementById('sub-login-alert-text');
    var alertBtn = document.getElementById('sub-login-alert-btn');
    var POLL_MS = 30000;
    var lastNeedsLogin = false;

    if (alertBtn) {
      alertBtn.addEventListener('click', goToDouyinLogin);
    }

    function applySubLoginAlert(p) {
      if (!alertEl) return;
      var expired = !!(p && p.needs_login);
      var blockedCount = expired ? (parseInt(p.login_blocked_count, 10) || 0) : 0;
      alertEl.hidden = !expired;
      if (expired) {
        if (alertText) {
          if (blockedCount > 0) {
            alertText.textContent = '抖音登录失效：' + blockedCount +
              ' 位抖音创作者暂停；B站/YouTube 照常检查。重新扫码后会自动补跑这 ' +
              blockedCount + ' 位创作者。';
          } else {
            alertText.textContent = '抖音登录失效：抖音创作者暂停；' +
              'B站/YouTube 照常检查。重新扫码后会自动重试并补跑被挡创作者。';
          }
        }
        if (!lastNeedsLogin && typeof toast === 'function') {
          toast(blockedCount > 0
            ? '抖音登录失效：' + blockedCount + ' 位抖音创作者暂停，重新扫码后自动补跑'
            : '抖音登录已失效，请重新扫码', 'error');
        }
      }
      lastNeedsLogin = expired;
    }

    function refreshSubLoginAlert() {
      if (!alertEl) return Promise.resolve();
      return api('/api/subscriptions/poller').then(applySubLoginAlert).catch(function() {
        // 后端暂不可达时不打扰用户
      });
    }

    window.dkApplySubLoginAlert = applySubLoginAlert;
    window.dkRefreshSubLoginAlert = refreshSubLoginAlert;

    if (alertEl) {
      refreshSubLoginAlert();
      setInterval(refreshSubLoginAlert, POLL_MS);
      document.addEventListener('visibilitychange', function() {
        if (document.visibilityState === 'visible') refreshSubLoginAlert();
      });
    }
  })();
  
  $('#menu-btn').addEventListener('click', openSidebar);
  $('#sidebar-overlay').addEventListener('click', closeSidebar);
  

  // ========== 明暗主题（MD3 令牌，localStorage 持久化）==========
  (function() {
    'use strict';
    var THEME_KEY = 'dk_theme';

    function systemPrefersDark() {
      return window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
    }

    function applyTheme(theme) {
      var root = document.documentElement;
      if (theme === 'dark') root.setAttribute('data-theme', 'dark');
      else if (theme === 'light') root.setAttribute('data-theme', 'light');
      else root.removeAttribute('data-theme');

      var btn = document.getElementById('theme-toggle');
      if (btn) {
        var dark = theme === 'dark' || (theme === null && systemPrefersDark());
        btn.innerHTML = '<i data-lucide="' + (dark ? 'sun' : 'moon') + '"></i>';
        // 只重建按钮自己的图标（PF1 口径：别做全文档 createIcons）
        if (window.lucide && lucide.createIcons) lucide.createIcons({ root: btn });
      }
    }

    function savedTheme() {
      var t = localStorage.getItem(THEME_KEY);
      return (t === 'light' || t === 'dark') ? t : null;
    }

    function effectiveTheme() {
      var t = savedTheme();
      return t || (systemPrefersDark() ? 'dark' : 'light');
    }

    function initTheme() {
      applyTheme(savedTheme());
      var btn = document.getElementById('theme-toggle');
      if (btn) {
        btn.addEventListener('click', function() {
          var next = effectiveTheme() === 'dark' ? 'light' : 'dark';
          localStorage.setItem(THEME_KEY, next);
          applyTheme(next);
        });
      }
      if (window.matchMedia) {
        var mq = window.matchMedia('(prefers-color-scheme: dark)');
        var onChange = function() { if (!savedTheme()) applyTheme(null); };
        if (mq.addEventListener) mq.addEventListener('change', onChange);
        else if (mq.addListener) mq.addListener(onChange);
      }
    }

    initTheme();
  })();

  // ========== 初始化 ==========
  lucide.createIcons();
  
  refreshFiles();
  startQueueAutoRefresh();

  // ========== 抖音浏览器内核预检 ==========
  // 缺 Edge/Chromium 时抖音完全用不了，且头几次解析会卡十几秒才报错。
  // 启动时探一次，缺了就在顶部挂一条常驻提示，别让朋友干等。
  api('/api/system/browser-status').then(function(r) {
    // 顶栏服务状态指示（复用浏览器引擎探测结果）
    var pill = document.getElementById('svc-pill');
    var pillText = document.getElementById('svc-pill-text');
    if (pill && pillText) {
      if (r && r.available) { pill.classList.remove('is-down'); pillText.textContent = '引擎正常'; }
      else { pill.classList.add('is-down'); pillText.textContent = '引擎异常'; }
    }
    if (!r || r.available) return;
    var banner = document.createElement('div');
    banner.className = 'engine-warning';
    banner.innerHTML =
      '<i data-lucide="triangle-alert" class="engine-warning-icon"></i>' +
      '<span class="engine-warning-text"><strong>抖音不可用：</strong>' + escHtml(r.detail) +
      ' <span class="engine-warning-sub">（B站/小红书/音乐/YouTube 不受影响）</span></span>' +
      '<button type="button" class="icon-btn engine-warning-close" aria-label="关闭"><i data-lucide="x"></i></button>';
    banner.querySelector('.engine-warning-close').onclick = function() { banner.remove(); };
    document.body.appendChild(banner);
    if (window.lucide) lucide.createIcons({ root: banner });
  }).catch(function() {});
})();

// ========== 桌面端外壳（方案 A T3：自定义标题栏 + 去 Web 味） ==========
// 只在 pywebview 桌面壳里生效：给 <html> 加 .dk-desktop（CSS 据此显示标题栏），
// 绑定最小化/最大化/关闭按钮，并拦掉网页默认右键菜单。浏览器里什么都不做。
(function() {
  function isDesktopShell() {
    return !!(window.pywebview && window.pywebview.platform === 'edgechromium');
  }
  function callApi(fn) {
    try {
      var api = window.pywebview && window.pywebview.api;
      if (api && typeof api[fn] === 'function') {
        var ret = api[fn]();
        return ret && typeof ret.then === 'function' ? ret : Promise.resolve(ret);
      }
    } catch (e) {}
    return Promise.resolve(null);
  }
  function syncMaxState(maxed) {
    document.documentElement.classList.toggle('is-maximized', !!maxed);
    var btn = document.getElementById('dk-win-max');
    if (btn) {
      var label = maxed ? '还原' : '最大化';
      btn.title = label;
      btn.setAttribute('aria-label', label);
    }
  }
  function initDesktopChrome() {
    if (!isDesktopShell() || document.documentElement.classList.contains('dk-desktop')) return;
    document.documentElement.classList.add('dk-desktop');

    var minBtn = document.getElementById('dk-win-min');
    var maxBtn = document.getElementById('dk-win-max');
    var closeBtn = document.getElementById('dk-win-close');
    if (minBtn) minBtn.addEventListener('click', function() { callApi('minimize'); });
    if (maxBtn) maxBtn.addEventListener('click', function() {
      callApi('toggle_maximize').then(function(maxed) {
        if (typeof maxed === 'boolean') syncMaxState(maxed);
      });
    });
    if (closeBtn) closeBtn.addEventListener('click', function() { callApi('close'); });

    var bar = document.getElementById('dk-titlebar');
    if (bar) bar.addEventListener('dblclick', function(e) {
      if (e.target && e.target.closest && e.target.closest('.dk-titlebar-controls')) return;
      if (maxBtn) maxBtn.click();
    });

    // 禁掉网页默认右键菜单（输入框 / 文本域 / 可编辑区 / 标了 data-native-menu 的放行）
    document.addEventListener('contextmenu', function(e) {
      var t = e.target;
      if (t && t.closest && t.closest('input, textarea, [contenteditable="true"], [data-native-menu]')) return;
      e.preventDefault();
    });
  }
  if (isDesktopShell()) initDesktopChrome();
  window.addEventListener('pywebviewready', initDesktopChrome, { once: true });
})();
