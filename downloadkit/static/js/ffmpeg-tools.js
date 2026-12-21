// ========== 媒体工具（ffmpeg）按需下载 + 下载前确认（M4）==========
(function() {
  'use strict';

  var pollTimer = null;
  var ensurePromise = null;
  var sourceLabels = {
    bundled: '随包内置',
    manual: '手动指定',
    managed: '按需下载缓存',
    system: '系统已安装'
  };

  function byId(id) { return document.getElementById(id); }

  function fmtSize(bytes) {
    var n = Number(bytes) || 0;
    if (n <= 0) return '0 B';
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }

  function isBusy(st) {
    var d = (st && st.download) || {};
    return d.status === 'downloading' || d.status === 'extracting';
  }

  function render(st) {
    if (!st) return;
    var statusText = byId('ffmpeg-status-text');
    var pathText = byId('ffmpeg-path-text');
    var progressWrap = byId('ffmpeg-progress');
    var fill = byId('ffmpeg-progress-fill');
    var progressText = byId('ffmpeg-progress-text');
    var downloadBtn = byId('ffmpeg-download-btn');
    var cancelBtn = byId('ffmpeg-cancel-btn');
    var hint = byId('ffmpeg-hint');
    var d = st.download || {};
    var busy = isBusy(st);

    if (statusText) {
      statusText.className = 'ffmpeg-value';
      var text = st.message || '';
      if (st.ready) {
        text = '可用 · ' + (sourceLabels[st.ffmpeg_source] || st.ffmpeg_source || '已找到');
        statusText.classList.add('is-ok');
      } else if (st.ffmpeg_available) {
        text = 'ffmpeg 可用（' + (sourceLabels[st.ffmpeg_source] || st.ffmpeg_source) + '），但缺少 ffprobe；部分检测/转码可能不可用';
        statusText.classList.add('is-warn');
      } else if (d.status === 'error') {
        text = d.error || d.message || '下载失败';
        statusText.classList.add('is-error');
      } else if (busy) {
        text = d.status === 'extracting' ? '正在解压 ffmpeg…' : ('正在下载 ffmpeg… ' + Math.round((Number(d.progress) || 0) * 100) + '%');
        statusText.classList.add('is-warn');
      } else if (d.status === 'cancelled') {
        text = '已取消下载';
        statusText.classList.add('is-warn');
      } else {
        text = st.platform_supported === false ? '未检测到 ffmpeg（非 Windows 请安装到系统 PATH）' : '未检测到 ffmpeg，需要合并/转码时可一键下载';
        statusText.classList.add('is-warn');
      }
      statusText.textContent = text;
    }
    if (pathText) {
      pathText.textContent = st.ffmpeg_path || '未安装';
      pathText.title = st.ffmpeg_path || '';
    }
    if (progressWrap && fill && progressText) {
      progressWrap.hidden = !busy;
      if (busy) {
        var p = d.status === 'extracting' ? 0.99 : Math.max(0, Math.min(1, Number(d.progress) || 0));
        fill.style.width = Math.round(p * 100) + '%';
        var bytesText = fmtSize(d.downloaded_bytes);
        if (d.total_bytes > 0) bytesText += ' / ' + fmtSize(d.total_bytes);
        progressText.textContent = bytesText + ' · ' + Math.round(p * 100) + '%';
      }
    }
    if (downloadBtn) {
      downloadBtn.hidden = busy;
      downloadBtn.disabled = busy || st.platform_supported === false;
      var span = downloadBtn.querySelector('span');
      if (!span) {
        var old = downloadBtn.lastChild;
        if (old && old.nodeType === 3) {
          span = document.createElement('span');
          span.textContent = old.textContent || '';
          downloadBtn.replaceChild(span, old);
        }
      }
      if (span) span.textContent = st.ready ? '重新下载 ffmpeg' : ('一键下载 ffmpeg（约 ' + (st.approx_size_mb || 114) + ' MB）');
      if (st.ready) downloadBtn.classList.remove('btn-primary');
      else downloadBtn.classList.add('btn-primary');
    }
    if (cancelBtn) cancelBtn.hidden = !busy;
    if (hint) {
      if (st.ready && st.ffmpeg_source === 'system') {
        hint.textContent = '正在复用系统已安装的 ffmpeg，无需下载。';
      } else if (st.ready && st.ffmpeg_source === 'bundled') {
        hint.textContent = '完整版已随包内置 ffmpeg，离线可用。';
      } else if (st.manual_ffmpeg_path) {
        hint.textContent = '手动指定路径：' + st.manual_ffmpeg_path;
      } else {
        hint.textContent = '轻量版首次需要合并/转码时才提示下载，不会静默下载大文件。';
      }
    }
  }

  function schedulePoll() {
    pollTimer = null;
    refresh(true).then(function(st) {
      if (st && isBusy(st)) {
        pollTimer = setTimeout(schedulePoll, 800);
      } else if (st && st.download && st.download.status === 'done') {
        if (typeof toast === 'function') toast('ffmpeg 已下载并校验通过', 'success');
      }
    });
  }

  function refresh(silent) {
    return api('/api/tools/ffmpeg/status').then(function(st) {
      render(st);
      return st;
    }).catch(function(err) {
      if (!silent) {
        var statusText = byId('ffmpeg-status-text');
        if (statusText) {
          statusText.className = 'ffmpeg-value is-error';
          statusText.textContent = '读取 ffmpeg 状态失败：' + (err && err.message ? err.message : err);
        }
      }
      return null;
    });
  }

  function startDownload() {
    api('/api/tools/ffmpeg/download', { method: 'POST' }).then(function(st) {
      render(st);
      if (typeof toast === 'function') toast('开始下载 ffmpeg，请稍候…', 'info');
      if (!pollTimer) pollTimer = setTimeout(schedulePoll, 800);
    }).catch(function(err) {
      if (typeof toast === 'function') toast('启动下载失败：' + err.message, 'error');
      refresh(false);
    });
  }

  function cancelDownload() {
    api('/api/tools/ffmpeg/cancel', { method: 'POST' }).then(function(st) {
      render(st);
      if (typeof toast === 'function') toast('正在取消下载…', 'info');
    }).catch(function(err) {
      if (typeof toast === 'function') toast('取消失败：' + err.message, 'error');
    });
  }

  function selectLocal() {
    api('/api/tools/ffmpeg/pick', { method: 'POST', timeout: 130 }).then(function(res) {
      if (res && res.cancelled) return;
      if (!res || !res.ok) {
        if (typeof toast === 'function') toast((res && res.error) || '选择文件失败', 'warning');
        return;
      }
      return api('/api/tools/ffmpeg/select', { method: 'POST', body: { ffmpeg_path: res.path } }).then(function(st) {
        render(st);
        if (typeof toast === 'function') toast(st.message || '已选择本地 ffmpeg', 'success');
      });
    }).catch(function(err) {
      if (typeof toast === 'function') toast('选择本地 ffmpeg 失败：' + err.message, 'error');
    });
  }

  function waitForReady() {
    var tries = 0;
    return new Promise(function(resolve) {
      function step() {
        tries += 1;
        api('/api/tools/ffmpeg/status').then(function(st) {
          render(st);
          if (st && (st.ffmpeg_available || st.ready)) {
            if (typeof toast === 'function') toast('ffmpeg 已就绪，继续下载', 'success');
            resolve(true);
            return;
          }
          var d = (st && st.download) || {};
          if (d.status === 'error') {
            if (typeof toast === 'function') toast(d.error || d.message || 'ffmpeg 下载失败', 'error');
            resolve(false);
            return;
          }
          if (d.status === 'cancelled') {
            resolve(false);
            return;
          }
          if (tries > 900) { // 约 10 分钟
            if (typeof toast === 'function') toast('ffmpeg 下载等待超时，请到设置里查看进度', 'warning');
            resolve(false);
            return;
          }
          setTimeout(step, 800);
        }).catch(function() {
          if (tries > 900) { resolve(false); return; }
          setTimeout(step, 1200);
        });
      }
      step();
    });
  }

  /** 下载前调用：已有 ffmpeg 直接放行；没有则弹确认框（不静默下载大文件）。 */
  function ensureFfmpeg(featureLabel) {
    if (ensurePromise) return ensurePromise;
    ensurePromise = api('/api/tools/ffmpeg/status').then(function(st) {
      // 必须 ffmpeg 和 ffprobe 都就位才放行：后端 ready = ffmpeg_path and
      // ffprobe_path，且明确暴露 ffprobe_available。只看 ffmpeg_available
      // 会在「有 ffmpeg 无 ffprobe」时跳过下载确认，随后时长/码率探测静默失效。
      if (st && (st.ready === true || (st.ffmpeg_available && st.ffprobe_available))) return true;
      var mb = (st && st.approx_size_mb) || 114;
      var label = featureLabel || '此功能';
      var message = label + '需要 ffmpeg（约 ' + mb + ' MB）。完整版便携包本应自带，当前没有找到。\n\n' +
        '确认后会下载并校验官方 essentials 压缩包，只提取 ffmpeg / ffprobe 到软件工具目录，只需一次。\n' +
        '如果电脑上已经装过或自己放了 ffmpeg.exe，也可以取消后把它放到程序同目录再重试。\n\n现在下载吗？';
      var ask;
      if (typeof uiConfirm === 'function') {
        ask = uiConfirm(message, { title: '需要下载媒体工具', okText: '立即下载（约 ' + mb + ' MB）', cancelText: '暂不' });
      } else {
        ask = Promise.resolve(window.confirm(message));
      }
      return ask.then(function(ok) {
        if (!ok) {
          if (typeof toast === 'function') toast('已取消：缺少 ffmpeg，该功能暂时无法继续', 'warning');
          return false;
        }
        return api('/api/tools/ffmpeg/download', { method: 'POST' }).then(function() {
          if (typeof toast === 'function') toast('开始下载 ffmpeg，完成后会自动继续…', 'info');
          return waitForReady();
        });
      });
    }).catch(function(err) {
      if (typeof toast === 'function') toast('检查 ffmpeg 失败：' + err.message, 'error');
      return false;
    }).finally(function() { ensurePromise = null; });
    return ensurePromise;
  }

  window.dkEnsureFfmpeg = ensureFfmpeg;
  window.dkRefreshFFmpegCard = refresh;

  function bind() {
    var dl = byId('ffmpeg-download-btn');
    if (dl) dl.addEventListener('click', startDownload);
    var cancel = byId('ffmpeg-cancel-btn');
    if (cancel) cancel.addEventListener('click', cancelDownload);
    var select = byId('ffmpeg-select-btn');
    if (select) select.addEventListener('click', selectLocal);
    var refreshBtn = byId('ffmpeg-refresh-btn');
    if (refreshBtn) refreshBtn.addEventListener('click', function() {
      refresh(false).then(function(st) {
        if (st && typeof toast === 'function') toast(st.message || 'ffmpeg 状态已刷新', st.ready ? 'success' : 'info');
      });
    });
  }

  function init() {
    if (byId('tools-card')) {
      bind();
      refresh(false).then(function(st) {
        if (st && isBusy(st) && !pollTimer) pollTimer = setTimeout(schedulePoll, 800);
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
