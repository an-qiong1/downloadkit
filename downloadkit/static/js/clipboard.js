// ========== 剪贴板感知（M3）==========
// 轮询 /api/clipboard/pending 显示右下角轻提示（不自动下载，点「立即下载」才解析）。
(function() {
  'use strict';

  var POLL_MS = 1200;
  var currentSuggestion = null;
  var promptEl = null;
  var promptTimer = null;
  var accepting = false;

  function byId(id) { return document.getElementById(id); }

  function ensurePrompt() {
    if (promptEl && document.body.contains(promptEl)) return promptEl;
    promptEl = document.createElement('div');
    promptEl.className = 'clipboard-prompt';
    promptEl.id = 'clipboard-prompt';
    promptEl.hidden = true;
    promptEl.setAttribute('role', 'status');
    promptEl.setAttribute('aria-live', 'polite');
    promptEl.innerHTML =
      '<div class="clipboard-prompt-icon" aria-hidden="true"><i data-lucide="clipboard"></i></div>' +
      '<div class="clipboard-prompt-body">' +
        '<div class="clipboard-prompt-title" id="clipboard-prompt-title">识别到链接</div>' +
        '<div class="clipboard-prompt-url" id="clipboard-prompt-url"></div>' +
      '</div>' +
      '<div class="clipboard-prompt-actions">' +
        '<button type="button" class="btn btn-primary btn-sm" id="clipboard-prompt-accept">立即下载</button>' +
        '<button type="button" class="btn btn-secondary btn-sm" id="clipboard-prompt-dismiss">忽略</button>' +
      '</div>';
    document.body.appendChild(promptEl);
    if (window.lucide && lucide.createIcons) lucide.createIcons({ root: promptEl });
    byId('clipboard-prompt-accept').addEventListener('click', onAccept);
    byId('clipboard-prompt-dismiss').addEventListener('click', onDismiss);
    return promptEl;
  }

  function showSuggestion(sug) {
    ensurePrompt();
    currentSuggestion = sug;
    var title = byId('clipboard-prompt-title');
    var urlEl = byId('clipboard-prompt-url');
    if (title) title.textContent = '识别到' + (sug.title || (sug.platform_label || '') + '链接') + '，要现在解析吗？';
    if (urlEl) {
      urlEl.textContent = sug.url || '';
      urlEl.title = sug.url || '';
    }
    promptEl.hidden = false;
    // 120 秒后自动收起（与后端建议 TTL 对齐）
    if (promptTimer) clearTimeout(promptTimer);
    promptTimer = setTimeout(function() {
      if (currentSuggestion && currentSuggestion.id === sug.id) hidePrompt();
    }, 120000);
  }

  function hidePrompt() {
    if (promptTimer) { clearTimeout(promptTimer); promptTimer = null; }
    if (promptEl) promptEl.hidden = true;
    currentSuggestion = null;
  }

  function fillAndRun(tab, inputSel, btnSel, value) {
    if (typeof window.__switchTab === 'function') {
      window.__switchTab(tab);
    } else {
      var nav = document.querySelector('.nav-item[data-tab="' + tab + '"]');
      if (nav) nav.click();
    }
    var input = document.querySelector(inputSel);
    if (!input) return;
    input.value = value;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    var btn = document.querySelector(btnSel);
    if (btn && !btn.disabled) btn.click();
  }

  function triggerSuggestion(sug) {
    if (!sug || !sug.url) return;
    if (sug.kind === 'music') {
      fillAndRun('music', '#music-input', '#music-btn', sug.url);
      if (typeof toast === 'function') toast('已填入' + (sug.title || '音乐链接') + '，正在解析…', 'info');
    } else {
      fillAndRun('resource', '#resource-input', '#resource-btn', sug.url);
      if (typeof toast === 'function') toast('已填入' + (sug.title || '媒体链接') + '，正在解析…', 'info');
    }
  }

  function onAccept() {
    if (!currentSuggestion || accepting) return;
    var id = currentSuggestion.id;
    accepting = true;
    api('/api/clipboard/' + encodeURIComponent(id) + '/accept', { method: 'POST' }).then(function(res) {
      accepting = false;
      hidePrompt();
      if (res && res.suggestion) triggerSuggestion(res.suggestion);
    }).catch(function(err) {
      accepting = false;
      hidePrompt();
      if (typeof toast === 'function') toast((err && err.message) || '剪贴板建议已失效', 'warning');
    });
  }

  function onDismiss() {
    if (!currentSuggestion) return;
    var id = currentSuggestion.id;
    hidePrompt();
    api('/api/clipboard/' + encodeURIComponent(id) + '/dismiss', { method: 'POST' }).catch(function() {});
  }

  function pollClipboard() {
    if (document.hidden) return;
    api('/api/clipboard/pending').then(function(res) {
      var sug = res && res.suggestion;
      if (!sug) {
        if (currentSuggestion) hidePrompt();
        return;
      }
      if (!currentSuggestion || currentSuggestion.id !== sug.id) showSuggestion(sug);
    }).catch(function() {});
  }

  function init() {
    // 仅当页面包含 DownloadKit 主界面时启动（静态预览/其它页面不打扰）
    if (!document.querySelector('.app')) return;
    pollClipboard();
    setInterval(pollClipboard, POLL_MS);
    document.addEventListener('visibilitychange', function() {
      if (!document.hidden) pollClipboard();
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
