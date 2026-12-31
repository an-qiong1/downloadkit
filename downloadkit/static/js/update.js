// ========== 软件更新（M2 自动更新）==========
// 关于页更新面板：GET /api/update/status、POST /api/update/{check,download,cancel,install,open-release}
(function() {
  'use strict';

  var fastTimer = null;
  var heartbeatTimer = null;
  var current = null;
  var acting = false;

  function byId(id) { return document.getElementById(id); }

  function fmtSize(bytes) {
    var n = Number(bytes) || 0;
    if (n <= 0) return '0 B';
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB';
    return (n / 1073741824).toFixed(2) + ' GB';
  }

  function pctText(progress) {
    var p = Math.max(0, Math.min(1, Number(progress) || 0));
    return Math.round(p * 100) + '%';
  }

  function actionLabel(st) {
    if (!st || acting) return '';
    if (st.status === 'downloading') return '取消下载';
    if (st.status === 'downloaded') return '重启并更新';
    if (st.status === 'checking' || st.status === 'installing') return '';
    if (st.update_available) {
      if (st.frozen && st.asset_url) {
        return st.status === 'error' ? '重试下载' : '下载更新';
      }
      return st.release_url ? '打开发布页' : '';
    }
    return '';
  }

  function render(st) {
    st = st || {};
    var currentEl = byId('update-current');
    var statusEl = byId('update-status');
    var checkBtn = byId('update-check-btn');
    var progressWrap = byId('update-progress');
    var fill = byId('update-progress-fill');
    var progressText = byId('update-progress-text');
    var actions = byId('update-actions');
    var actionBtn = byId('update-action-btn');
    var releaseBtn = byId('update-release-btn');
    var notesWrap = byId('update-notes');
    var notesText = byId('update-notes-text');
    var verifyEl = byId('update-verify');

    var edition = st.edition === 'lite' ? '轻量版' : '完整版';
    if (currentEl) {
      currentEl.textContent = st.current_version
        ? ('当前版本 v' + st.current_version + ' · ' + edition + (st.frozen ? '' : ' · 源码模式'))
        : '正在读取版本…';
    }

    if (statusEl) {
      var tone = 'update-status';
      var text = '';
      if (st.status === 'checking') {
        text = st.message || '正在检查更新…';
      } else if (st.status === 'downloading') {
        text = '正在下载新版本 v' + (st.latest_version || '') + '… ' + pctText(st.progress);
      } else if (st.status === 'downloaded') {
        text = '新版本 v' + (st.latest_version || st.downloaded_version || '') + ' 已下载，点击「重启并更新」完成升级（会自动重启）。';
        tone += ' is-success';
      } else if (st.status === 'installing') {
        text = '正在替换程序并重启…';
        tone += ' is-success';
      } else if (st.status === 'error') {
        text = st.error || st.message || '更新失败';
        tone += ' is-error';
      } else if (st.update_available) {
        var published = st.published_at ? (' · 发布于 ' + String(st.published_at).slice(0, 10)) : '';
        text = '发现新版本 v' + st.latest_version + '（当前 v' + (st.current_version || '') + '）' + published;
        if (!st.frozen) text += ' · 源码模式请到发布页手动下载';
        else if (!st.asset_url) text += ' · 发布页未提供 exe 安装包，请到发布页下载';
        tone += ' is-available';
      } else if (st.status === 'up_to_date') {
        text = st.message || '当前已是最新版本';
        tone += ' is-success';
      } else {
        text = '点击「检查更新」看看有没有新版本。';
      }
      if (st.from_cache && st.status !== 'checking' && st.status !== 'downloaded') {
        text += ' · 来自上次检查缓存';
      }
      if (st.status === 'error' && Number(st.retry_after) > 0) {
        text += '（约 ' + Math.ceil(Number(st.retry_after)) + ' 秒后可重试）';
      } else if (st.from_cache && Number(st.retry_after) > 0) {
        text += ' · 更新源限流中，约 ' + Math.ceil(Number(st.retry_after)) + ' 秒后可重新检查';
      }
      statusEl.className = tone;
      statusEl.textContent = text;
    }

    if (verifyEl) {
      var verifyMode = st.verification_mode || (st.asset_sha256 ? 'sha256' : (st.asset_url ? 'size_pe' : ''));
      var showVerify = !!st.asset_url && !!verifyMode
        && (!!st.update_available || st.status === 'downloaded' || st.status === 'available')
        && st.status !== 'error';
      verifyEl.hidden = !showVerify;
      if (showVerify) {
        if (verifyMode === 'sha256') {
          verifyEl.className = 'update-verify is-sha256';
          verifyEl.textContent = '校验方式：文件大小 + SHA256 + PE 头';
        } else {
          verifyEl.className = 'update-verify is-warning';
          verifyEl.textContent = '未获取到 SHA256 校验和：仅校验大小 / PE 头';
        }
      }
    }

    if (checkBtn) {
      var checkBusy = st.status === 'checking' || st.status === 'installing' || st.status === 'downloading';
      checkBtn.disabled = checkBusy || acting;
      var labelSpan = checkBtn.querySelector('span');
      if (labelSpan) labelSpan.textContent = st.status === 'checking' ? '检查中…' : '检查更新';
    }

    if (progressWrap && fill && progressText) {
      var showProgress = st.status === 'downloading' || st.status === 'downloaded';
      progressWrap.hidden = !showProgress;
      if (showProgress) {
        var p = st.status === 'downloaded' ? 1 : Math.max(0, Math.min(1, Number(st.progress) || 0));
        fill.style.width = Math.round(p * 100) + '%';
        var bytesText = fmtSize(st.downloaded_bytes || (st.status === 'downloaded' ? st.asset_size : 0));
        if (st.asset_size > 0) bytesText += ' / ' + fmtSize(st.asset_size);
        progressText.textContent = bytesText + ' · ' + pctText(p);
      }
    }

    var label = actionLabel(st);
    var showAction = !!label;
    var showRelease = !!st.release_url && (!!st.update_available || st.status === 'error') && label !== '打开发布页';
    if (actions) actions.hidden = !(showAction || showRelease);
    if (actionBtn) {
      actionBtn.hidden = !showAction;
      actionBtn.textContent = label || '';
      actionBtn.disabled = !!acting || st.status === 'checking' || st.status === 'installing';
    }
    if (releaseBtn) releaseBtn.hidden = !showRelease;

    var notes = (st.release_notes || '').trim();
    if (notesWrap && notesText) {
      var showNotes = !!notes && (!!st.update_available || st.status === 'downloaded' || st.status === 'available');
      notesWrap.hidden = !showNotes;
      if (showNotes) notesText.textContent = notes;
    }
  }

  function scheduleFastPoll() {
    if (fastTimer) clearTimeout(fastTimer);
    fastTimer = null;
    if (!current) return;
    var busy = current.status === 'checking' || current.status === 'downloading' || current.status === 'installing';
    if (busy) {
      fastTimer = setTimeout(function() {
        refresh(true).then(function(st) {
          if (st && (st.status === 'checking' || st.status === 'downloading' || st.status === 'installing')) {
            scheduleFastPoll();
          }
        });
      }, 700);
    }
  }

  function applyStatus(st) {
    if (!st) return;
    current = st;
    render(st);
    scheduleFastPoll();
  }

  function refresh(silent) {
    return api('/api/update/status').then(function(st) {
      applyStatus(st);
      return st;
    }).catch(function(err) {
      if (!silent) {
        var statusEl = byId('update-status');
        if (statusEl) {
          statusEl.className = 'update-status is-error';
          statusEl.textContent = '读取更新状态失败：' + (err && err.message ? err.message : err);
        }
      }
      return null;
    });
  }

  function openRelease() {
    api('/api/update/open-release', { method: 'POST' }).then(function(r) {
      if (r && r.ok) {
        if (typeof toast === 'function') toast(r.message || '已打开发布页', 'success');
      } else if (typeof toast === 'function') {
        toast((r && r.message) || '无法自动打开浏览器，请手动访问发布页', 'warning');
      }
    }).catch(function(err) {
      if (typeof toast === 'function') toast('打开发布页失败：' + err.message, 'error');
    });
  }

  function checkNow() {
    if (acting) return;
    acting = true;
    render(current || {});
    api('/api/update/check', { method: 'POST' }).then(function(st) {
      acting = false;
      applyStatus(st);
      if (st.update_available) {
        if (typeof toast === 'function') toast('发现新版本 v' + st.latest_version, 'info');
      } else if (st.status === 'error') {
        if (typeof toast === 'function') toast(st.message || st.error || '检查更新失败', 'warning');
      } else if (st.status === 'up_to_date') {
        if (typeof toast === 'function') toast(st.message || '当前已是最新版本', 'success');
      }
    }).catch(function(err) {
      acting = false;
      render(current || {});
      if (typeof toast === 'function') toast('检查更新失败：' + err.message, 'error');
    });
  }

  function startDownload() {
    acting = true;
    render(current || {});
    api('/api/update/download', { method: 'POST' }).then(function(st) {
      acting = false;
      applyStatus(st);
      if (st.status === 'downloading' || st.status === 'downloaded') {
        if (typeof toast === 'function') toast('开始下载新版本 v' + (st.latest_version || ''), 'info');
      } else if (st.status === 'error') {
        if (typeof toast === 'function') toast(st.error || st.message || '下载更新失败', 'error');
      }
    }).catch(function(err) {
      acting = false;
      render(current || {});
      if (typeof toast === 'function') toast('下载更新失败：' + err.message, 'error');
    });
  }

  function doInstall() {
    acting = true;
    render(current || {});
    api('/api/update/install', { method: 'POST' }).then(function(st) {
      acting = false;
      applyStatus(st);
      if (typeof toast === 'function') toast('正在重启并更新，请稍候…', 'success');
    }).catch(function(err) {
      acting = false;
      render(current || {});
      if (typeof toast === 'function') toast('安装更新失败：' + err.message, 'error');
    });
  }

  function confirmAndInstall() {
    if (typeof uiConfirm === 'function') {
      uiConfirm('将自动替换当前程序并重启，下载文件和个人数据不受影响。现在更新？', {
        title: '重启并更新', okText: '立即更新', cancelText: '稍后'
      }).then(function(ok) { if (ok) doInstall(); });
    } else {
      doInstall();
    }
  }

  function onActionClick() {
    if (acting || !current) return;
    var st = current;
    if (st.status === 'downloading') {
      api('/api/update/cancel', { method: 'POST' }).then(function(res) {
        applyStatus(res);
        if (typeof toast === 'function') toast('正在取消下载…', 'info');
      }).catch(function(err) {
        if (typeof toast === 'function') toast('取消失败：' + err.message, 'error');
      });
      return;
    }
    if (st.status === 'downloaded') {
      confirmAndInstall();
      return;
    }
    if (st.status === 'checking' || st.status === 'installing') return;
    if (st.update_available) {
      if (st.frozen && st.asset_url) startDownload();
      else openRelease();
    }
  }

  function bind() {
    var checkBtn = byId('update-check-btn');
    if (checkBtn) {
      // 保留图标节点，标签放进 span 便于切换「检查中…」
      if (!checkBtn.querySelector('span')) {
        var textNode = checkBtn.lastChild;
        if (textNode && textNode.nodeType === 3) {
          var span = document.createElement('span');
          span.textContent = textNode.textContent || '检查更新';
          checkBtn.replaceChild(span, textNode);
        }
      }
      checkBtn.addEventListener('click', checkNow);
    }
    var actionBtn = byId('update-action-btn');
    if (actionBtn) actionBtn.addEventListener('click', onActionClick);
    var releaseBtn = byId('update-release-btn');
    if (releaseBtn) releaseBtn.addEventListener('click', openRelease);
  }

  function init() {
    if (!byId('update-card')) return;
    bind();
    refresh(false);
    if (!heartbeatTimer) {
      heartbeatTimer = setInterval(function() {
        if (document.hidden || acting) return;
        if (current && (current.status === 'checking' || current.status === 'downloading' || current.status === 'installing')) return;
        refresh(true);
      }, 8000);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
