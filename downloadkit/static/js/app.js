(function() {
  'use strict';
  
  // ========== 侧边栏切换 ==========
  function switchTab(tab) {
    var navItem = $('.nav-item[data-tab="' + tab + '"]');
    if (navItem && navItem.classList.contains('disabled')) {
      return;
    }
    
    state.activeTab = tab;
    
    $$('.nav-item').forEach(function(item) {
      item.classList.toggle('active', item.dataset.tab === tab);
    });
    
    $$('.tab-panel').forEach(function(panel) {
      panel.classList.toggle('active', panel.id === 'panel-' + tab);
    });
    
    $('#page-title').textContent = tabTitles[tab] || tab;
    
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
    if (queueView) queueView.style.display = view === 'queue' ? '' : 'none';
    if (filesView) filesView.style.display = view === 'files' ? '' : 'none';
    
    refreshDownloadView();
  }
  
  $$('.dl-subtab').forEach(function(btn) {
    btn.addEventListener('click', function() {
      switchDownloadView(btn.dataset.view);
    });
  });
  
  $$('.nav-item').forEach(function(item) {
    item.addEventListener('click', function() {
      switchTab(item.dataset.tab);
    });
  });
  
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
  
  $('#menu-btn').addEventListener('click', openSidebar);
  $('#sidebar-overlay').addEventListener('click', closeSidebar);
  
  // ========== 初始化 ==========
  lucide.createIcons();
  
  refreshFiles();
  startQueueAutoRefresh();

  // ========== 抖音浏览器内核预检 ==========
  // 缺 Edge/Chromium 时抖音完全用不了，且头几次解析会卡十几秒才报错。
  // 启动时探一次，缺了就在顶部挂一条常驻提示，别让朋友干等。
  api('/api/system/browser-status').then(function(r) {
    if (!r || r.available) return;
    var banner = document.createElement('div');
    banner.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:9999;'
      + 'background:#fde68a;color:#92400e;padding:10px 14px;font-size:13px;'
      + 'border-bottom:1px solid #f59e0b;box-shadow:0 2px 4px rgba(0,0,0,.15);'
      + 'display:flex;align-items:center;gap:8px;';
    var msg = document.createElement('span');
    msg.style.flex = '1';
    msg.innerHTML = '<strong>⚠ 抖音不可用：</strong>' + escHtml(r.detail)
      + ' <span style="opacity:.7">（B站/小红书/音乐/YouTube 不受影响）</span>';
    var close = document.createElement('span');
    close.textContent = '×';
    close.style.cssText = 'cursor:pointer;font-size:18px;font-weight:bold;padding:0 6px;';
    close.onclick = function() { banner.remove(); };
    banner.appendChild(msg);
    banner.appendChild(close);
    document.body.appendChild(banner);
  }).catch(function() {});
})();
