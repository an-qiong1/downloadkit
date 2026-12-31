// ========== 下载队列模块 ==========
  var queueRefreshTimer = null;

  // 任务下载速度追踪 (bytes, time, speed)
  var _taskSpeeds = {};

  // M2：增量渲染状态 —— DOM 节点引用按 task_id 缓存，轮询时只改变化的
  // 字段，不再每 2s 整表 innerHTML 重建（重建会重置进度条 CSS 动画、
  // 让速度/ETA 抖动、按钮焦点丢失 —— 这正是「管不住」的体感来源）。
  var _queueRows = {};        // task_id -> { el, refs, sig }
  var _queueOrderKey = null;  // 当前 DOM 里的 task_id 顺序签名，顺序不变不重挂

  function formatSpeed(bytesPerSec) {
    if (bytesPerSec <= 0) return '--';
    if (bytesPerSec >= 1048576) {
      return (bytesPerSec / 1048576).toFixed(1) + ' MB/s';
    }
    return Math.round(bytesPerSec / 1024) + ' KB/s';
  }

  function formatETA(seconds) {
    if (seconds <= 0 || !isFinite(seconds)) return '--';
    if (seconds >= 60) {
      var m = Math.floor(seconds / 60);
      var s = Math.floor(seconds % 60);
      return m + '分' + s + '秒';
    }
    return Math.floor(seconds) + '秒';
  }

  // M2：失败原因 —— 从 error 里挑一句人话，去掉英文异常前缀
  function readableError(err) {
    if (!err) return '';
    var s = String(err).trim();
    // 去掉 "AbortDownload:" / "RuntimeError:" 这类异常类型前缀
    s = s.replace(/^[A-Za-z][A-Za-z0-9_.]*(Error|Exception):\s*/, '');
    return s || String(err);
  }

  // 失败任务自动补下状态：已排队等待第 N 次自动重试
  function autoRetryText(task) {
    if (!task || task.status !== 'failed') return '';
    var next = Number(task.next_retry_at) || 0;
    if (next <= 0) return '';
    var max = Number(task.max_auto_retries) || 2;
    var count = Number(task.retry_count) || 0;
    return '等待自动重试（' + count + '/' + max + ' 次）';
  }

  // 创建一行任务卡（仅在首次出现或筛选切换后重建时调用）
  function buildQueueRow(task, statusIcon) {
    var el = document.createElement('div');
    el.className = 'queue-item' + (task.status === 'completed' ? ' queue-item-done' : '');
    el.dataset.taskId = task.task_id;
    if (task.status === 'completed') el.title = '双击打开文件';

    el.innerHTML =
      '<div class="queue-item-icon ' + task.status + '"><i data-lucide="' + statusIcon + '"></i></div>' +
      '<div class="queue-item-info">' +
        '<div class="queue-item-title"></div>' +
        '<div class="queue-item-meta"></div>' +
        '<div class="queue-item-progress"><div class="queue-item-progress-bar"></div></div>' +
        '<div class="queue-item-speed"><span class="task-speed"></span><span class="task-eta"></span></div>' +
        '<div class="queue-item-error" hidden></div>' +
      '</div>' +
      '<div class="queue-item-actions"></div>';
    // 图标在行挂载后由 renderQueue 统一 createIcons 一次即可；
    // 这里逐行调用会对全文档扫描 N 次（1000 行=1000 次，第四轮 F1），纯浪费。

    return {
      el: el,
      icon: el.querySelector('.queue-item-icon'),
      iconI: el.querySelector('.queue-item-icon i'),
      title: el.querySelector('.queue-item-title'),
      meta: el.querySelector('.queue-item-meta'),
      progressWrap: el.querySelector('.queue-item-progress'),
      bar: el.querySelector('.queue-item-progress-bar'),
      speedWrap: el.querySelector('.queue-item-speed'),
      speed: el.querySelector('.task-speed'),
      eta: el.querySelector('.task-eta'),
      err: el.querySelector('.queue-item-error'),
      actions: el.querySelector('.queue-item-actions'),
      sig: {},
      actionHandler: null,
    };
  }

  // 绑定/更新一行的操作按钮：按状态给不同按钮；仅当按钮组合变化时重绑事件
  function syncRowActions(row, task) {
    var want = [];
    if (task.status === 'downloading') {
      want = ['pause', 'cancel'];
    } else if (task.status === 'paused') {
      want = ['resume', 'cancel'];
    } else if (task.status === 'failed') {
      // 失败任务：重试 + 删除（删掉这条失败记录，不再让失败卡堆在列表里）
      // 外部执行（插件/agent 链路）的任务没有本队列的 download_func，
      // 点重试只会报「无法重试」，所以只留删除记录。
      want = task.external ? ['remove'] : ['retry', 'remove'];
    } else if (task.status === 'completed' && task.filename) {
      // 已完成任务：给一个「打开文件所在位置」按钮（Windows 式）。
      // 打开文件本身走双击行，不再单击就开。
      want = ['open-dir'];
    }
    var key = want.join(',');
    if (row.sig.actions === key) return;
    row.sig.actions = key;

    var meta = {
      pause: ['pause', '暂停', ''],
      resume: ['play', '恢复', ''],
      cancel: ['x', '取消', ' danger'],
      retry: ['refresh-cw', '重试', ''],
      remove: ['trash-2', '删除记录', ' danger'],
      'open-dir': ['folder-open', '打开文件所在位置', ''],
    };
    var html = '';
    want.forEach(function(a) {
      var m = meta[a];
      html += '<button class="icon-btn' + m[2] + '" data-action="' + a +
              '" data-task-id="' + escAttr(task.task_id) + '" title="' + m[1] + '">' +
              '<i data-lucide="' + m[0] + '"></i></button>';
    });
    row.actions.innerHTML = html;
    // 收窄到本行按钮容器（有 row.sig 守卫，只在组合变化时进这里）
    lucide.createIcons({ root: row.actions });

    if (row.actionHandler) row.actions.removeEventListener('click', row.actionHandler);
    if (!want.length) return;
    row.actionHandler = function(e) {
      var btn = e.target.closest('.icon-btn');
      if (!btn) return;
      handleQueueAction(btn.dataset.action, btn.dataset.taskId);
    };
    row.actions.addEventListener('click', row.actionHandler);
  }

  async function handleQueueAction(action, taskId) {
    if (action === 'pause') {
      api('/api/queue/' + taskId + '/pause', { method: 'POST' }).then(refreshQueue);
    } else if (action === 'resume') {
      api('/api/queue/' + taskId + '/resume', { method: 'POST' }).then(refreshQueue);
    } else if (action === 'cancel') {
      if (await uiConfirm('确定取消此下载？已完成的部分仍保留在磁盘上。', {
        title: '取消下载', okText: '取消下载', cancelText: '继续下载', danger: true
      })) {
        api('/api/queue/' + taskId + '/cancel', { method: 'POST' }).then(refreshQueue);
      }
    } else if (action === 'retry') {
      api('/api/queue/' + taskId + '/retry', { method: 'POST' }).then(function() {
        refreshQueue();
        toast('任务已重新加入队列', 'success');
      }).catch(function(err) {
        toast('重试失败：' + err.message, 'error');
      });
    } else if (action === 'remove') {
      if (!(await uiConfirm('删除这条失败记录？只移除记录，不删除已下载的文件。', {
        title: '删除失败记录', okText: '删除', danger: true
      }))) return;
      api('/api/queue/' + taskId + '/dismiss', { method: 'POST' }).then(function() {
        refreshQueue();
        toast('已删除失败记录', 'success');
      }).catch(function(err) {
        toast('删除失败：' + err.message, 'error');
      });
    } else if (action === 'open-dir') {
      // 打开已完成文件所在位置（Windows 式；taskId 只是占位，路径从行缓存取）
      var rowInfo = _queueRows[taskId];
      var filepath = rowInfo && rowInfo._task && rowInfo._task.filename;
      if (!filepath) { toast('该任务没有记录文件名', 'error'); return; }
      api('/api/open-dir', { method: 'POST', body: { path: filepath } })
        .then(function(data) {
          if (data.status === 'headless') showRemotePathDialog(data);
          else toast('已打开目录', 'info');
        })
        .catch(function(err) {
          toast('打开位置失败：' + err.message, 'error');
        });
    }
  }

  // 更新一行的可见字段（不碰 DOM 结构）
  function updateQueueRow(row, task) {
    var progress = Math.round((task.progress || 0) * 100);
    var isDone = task.status === 'completed';
    // 总大小未知 / 还没收到第一次进度回调时，别显示假的 0%：
    // 有已下字节就显示体积，完全没有就显示「解析链接中」（抖音发起下载前
    // 要用浏览器解析带签名的流地址，实测要十几秒），进度条走流动动画。
    var unknownSize = !isDone && (task.progress === 0 || !task.file_size);

    if (row.sig.status !== task.status) {
      row.sig.status = task.status;
      row.el.className = 'queue-item' + (isDone ? ' queue-item-done' : '');
      row.el.title = isDone ? '双击打开文件' : '';
      row.icon.className = 'queue-item-icon ' + task.status;
      var iconName = {
        downloading: 'download', pending: 'clock', completed: 'check',
        failed: 'alert-circle', paused: 'pause', cancelled: 'x',
      }[task.status] || 'clock';
      // createIcons 会把 <i> 替换成 <svg>，旧引用会脱离 DOM，
      // 所以每次换图标都重建 innerHTML 再重新渲染，别改旧节点属性。
      row.icon.innerHTML = '<i data-lucide="' + iconName + '"></i>';
      lucide.createIcons({ root: row.icon });
    }

    // 标题：视频任务 title 常是「douyin - https://...」占位，真实文件名
    // 在 filename（完成时才写入）。下载中就先用 url 的文件名部分兜底，
    // 完成后优先显示 filename 去掉扩展名 —— 不再只显示链接。
    var title = '';
    if (task.filename) {
      title = task.filename.replace(/\.[^.]+$/, '');
    } else {
      // 没 filename：从 url 取末段；没 url 字段就从 title 里抠 http 链接
      var link = task.url || '';
      if (!link && task.title) {
        var m = task.title.match(/https?:\/\/[^\s]+/);
        link = m ? m[0] : '';
      }
      if (link) {
        try {
          var u = new URL(link.trim().replace(/[，。！？、；："'）】》]+$/, ''));
          var seg = u.pathname.split('/').filter(Boolean).pop() || u.hostname;
          title = decodeURIComponent(seg).slice(0, 60);
        } catch (_) { title = task.title || '下载任务'; }
      } else {
        title = task.title || '下载任务';
      }
    }
    if (row.sig.title !== title) {
      row.sig.title = title;
      row.title.textContent = title;
      row.title.title = title;
    }

    var metaText = (task.platform || '') + ' · ' +
      (unknownSize
        ? (task.downloaded_size > 0 ? '已下 ' + fmtSize(task.downloaded_size) : '解析链接中…')
        : progress + '%');
    if (row.sig.meta !== metaText) {
      row.sig.meta = metaText;
      row.meta.textContent = metaText;
    }

    // 进度条：只在下载中/暂停显示；未知大小给流动条
    var showBar = task.status === 'downloading' || task.status === 'paused';
    if (row.sig.showBar !== showBar) {
      row.sig.showBar = showBar;
      row.progressWrap.hidden = !showBar;
    }
    if (showBar) {
      var barClass = 'queue-item-progress-bar ' + task.status + (unknownSize ? ' pulseBar' : '');
      if (row.sig.barClass !== barClass) {
        row.sig.barClass = barClass;
        row.bar.className = barClass;
      }
      // 只有宽度是实时数值；未知大小的流动动画由 .pulseBar 类负责，不拼 cssText
      var barWidth = unknownSize ? '' : progress + '%';
      if (row.sig.barWidth !== barWidth) {
        row.sig.barWidth = barWidth;
        row.bar.style.width = barWidth;
      }
    }

    // 速度 / ETA
    var showSpeed = task.status === 'downloading';
    if (row.sig.showSpeed !== showSpeed) {
      row.sig.showSpeed = showSpeed;
      row.speedWrap.hidden = !showSpeed;
    }
    if (showSpeed) {
      var prev = _taskSpeeds[task.task_id] || { speed: 0 };
      var speedText = task.downloaded_size > 0 ? formatSpeed(prev.speed) : '--';
      var etaText = '--';
      if (prev.speed > 0 && task.file_size > 0) {
        var remaining = task.file_size - task.downloaded_size;
        if (remaining > 0) etaText = formatETA(remaining / prev.speed);
      }
      if (row.sig.speed !== speedText) { row.sig.speed = speedText; row.speed.textContent = speedText; }
      if (row.sig.eta !== etaText) { row.sig.eta = etaText; row.eta.textContent = etaText; }
    }

    // 失败原因（M2）：失败时显示一句人话，不再只靠红图标；
    // 已安排自动补下时追加“等待自动重试（1/2 次）”
    var errText = task.status === 'failed' ? readableError(task.error) : '';
    var autoText = autoRetryText(task);
    if (autoText) errText = errText ? (errText + ' · ' + autoText) : autoText;
    if (row.sig.err !== errText) {
      row.sig.err = errText;
      row.err.textContent = errText;
      row.err.hidden = !errText;
    }

    syncRowActions(row, task);
  }

  function refreshQueue() {
    return api('/api/queue/status').then(function(data) {
      var st = $('#queue-status');
      if (st) { st.hidden = true; st.textContent = ''; st.className = 'status-msg'; }
      // 更新统计
      $('#queue-downloading').textContent = data.downloading || 0;
      $('#queue-pending').textContent = data.pending || 0;
      $('#queue-completed').textContent = data.completed || 0;
      var failedCount = data.failed || 0;
      $('#queue-failed').textContent = failedCount;
      $('#queue-failed-stat').hidden = !(failedCount > 0);
      $('#queue-retry-failed').hidden = !(failedCount > 0);

      // N3 总进度条：有任务时常驻显示，按完成占比推进
      (function updateOverall() {
        var bar = $('#queue-overall');
        if (!bar) return;
        var dl = data.downloading || 0, pend = data.pending || 0;
        var done = data.completed || 0, fail = failedCount;
        var total = dl + pend + done + fail;
        if (!total) { bar.hidden = true; return; }
        bar.hidden = false;
        var pct = Math.round(done / total * 100);
        var fill = $('#queue-overall-fill');
        if (fill) fill.style.width = pct + '%';
        var txt = $('#queue-overall-text');
        if (txt) txt.textContent = '总进度 ' + pct + '%（' + done + '/' + total + '）';
      })();

      var activeCount = (data.downloading || 0) + (data.pending || 0) + (data.paused || 0);
      $('#queue-cancel-active').hidden = !(activeCount > 0);

      var tasks = data.tasks || [];

      // 计算瞬时速度（增量：沿用 _taskSpeeds）
      var speedNow = Date.now();
      tasks.forEach(function(task) {
        var prev = _taskSpeeds[task.task_id];
        if (!prev) {
          _taskSpeeds[task.task_id] = { bytes: task.downloaded_size || 0, time: speedNow, speed: 0 };
        } else {
          var dt = (speedNow - prev.time) / 1000;
          if (dt > 0 && task.downloaded_size >= prev.bytes) {
            prev.speed = (task.downloaded_size - prev.bytes) / dt;
          } else if (dt > 0 && task.downloaded_size < prev.bytes) {
            prev.speed = 0;
          }
          prev.bytes = task.downloaded_size || 0;
          prev.time = speedNow;
        }
      });
      var activeIds = {};
      tasks.forEach(function(t) { activeIds[t.task_id] = true; });
      Object.keys(_taskSpeeds).forEach(function(id) {
        if (!activeIds[id]) delete _taskSpeeds[id];
      });

      // 2026-12-16：进行中视图只显示活跃任务（下载中/等待/暂停/失败），
      // 已完成任务移出，去「已完成」tab 按时间查找。此前 completed 一直留在
      // 进行中列表，用户反馈「下载完还赖在进行中不走」。
      var _activeStatus = { downloading: 1, pending: 1, paused: 1, failed: 1 };
      var shown = tasks.filter(function(t) { return _activeStatus[t.status]; });
      var listEl = $('#queue-list');
      var emptyEl = $('#queue-empty');

      if (shown.length === 0) {
        listEl.innerHTML = '';
        _queueRows = {};
        _queueOrderKey = null;
        emptyEl.hidden = false;
        return;
      }
      emptyEl.hidden = true;

      // 增量渲染：按任务顺序复用/创建/更新行。
      // 关键：纯进度/速度变化只改字段（updateQueueRow），不 detach/attach，
      // CSS 进度条动画才不会被 2s 轮询重置。只有「显示哪些行、什么顺序」
      // 变化时才重挂 DOM 一次。
      var orderKey = shown.map(function(t) { return t.task_id; }).join('|');
      var orderChanged = _queueOrderKey !== orderKey;
      var frag = orderChanged ? document.createDocumentFragment() : null;
      var keep = {};
      shown.forEach(function(task) {
        var row = _queueRows[task.task_id];
        if (!row) {
          var statusIcon = {
            downloading: 'download', pending: 'clock', completed: 'check',
            failed: 'alert-circle', paused: 'pause', cancelled: 'x',
          }[task.status] || 'clock';
          row = buildQueueRow(task, statusIcon);
          _queueRows[task.task_id] = row;
        }
        updateQueueRow(row, task);
        // 完成行：双击打开文件（Windows 式），单击不再打开（只选中/无动作）。
        // 只绑一次；非完成行不响应。按钮区域不触发（避免和所在位置/删除冲突）。
        if (!row.openHandler) {
          row.openHandler = function(e) {
            if (e.target.closest('.queue-item-actions')) return;
            var cur = _queueRows[task.task_id];
            var latest = cur && cur._task || task;
            // 非完成行不许触发打开文件（Bug⑥ 回归）
            if (latest.status !== 'completed') return;
            openCompletedTask(latest);
          };
          row.el.addEventListener('dblclick', row.openHandler);
        }
        // 右键菜单（Windows 式）：按任务状态给出与行内按钮一致的动作，统一走 handleQueueAction。
        // 只绑一次；按钮区域不触发（避免和行内按钮冲突）。
        if (!row.ctxHandler) {
          row.ctxHandler = function(e) {
            if (e.target.closest('.queue-item-actions')) return;
            var cur = _queueRows[task.task_id];
            var latest = cur && cur._task || task;
            var st = latest.status;
            var items = [];
            if (st === 'downloading') {
              items.push({ label: '暂停', icon: 'pause', onClick: function() { handleQueueAction('pause', task.task_id); } });
              items.push({ label: '取消', icon: 'x', danger: true, onClick: function() { handleQueueAction('cancel', task.task_id); } });
            } else if (st === 'paused') {
              items.push({ label: '恢复', icon: 'play', onClick: function() { handleQueueAction('resume', task.task_id); } });
              items.push({ label: '取消', icon: 'x', danger: true, onClick: function() { handleQueueAction('cancel', task.task_id); } });
            } else if (st === 'failed') {
              // 外部执行任务（插件/agent 链路）没有本队列 download_func，不能重试
              if (!latest.external) {
                items.push({ label: '重试', icon: 'refresh-cw', onClick: function() { handleQueueAction('retry', task.task_id); } });
              }
              items.push({ label: '删除记录', icon: 'trash-2', danger: true, onClick: function() { handleQueueAction('remove', task.task_id); } });
            } else if (st === 'completed') {
              items.push({ label: '打开文件', icon: 'file', onClick: function() { openCompletedTask(latest); } });
              items.push({ label: '打开文件所在位置', icon: 'folder-open', onClick: function() { handleQueueAction('open-dir', task.task_id); } });
            }
            if (!items.length) return;
            uiContextMenu(e, items);
          };
          row.el.addEventListener('contextmenu', row.ctxHandler);
        }
        row._task = task;
        keep[task.task_id] = true;
        if (frag) frag.appendChild(row.el);
      });
      // 清掉不再显示的缓存行
      Object.keys(_queueRows).forEach(function(id) {
        if (!keep[id]) delete _queueRows[id];
      });
      if (orderChanged) {
        _queueOrderKey = orderKey;
        listEl.textContent = '';
        listEl.appendChild(frag);
        // 关键：createIcons 只扫 document 里已挂载的节点。行是在 frag
        // （未挂载）里创建的，之前的调用扫不到 → 按钮只剩空心圆。
        // 挂载后再统一渲染一次（收窄到队列容器，覆盖 frag 里未逐行渲染的行）。
        lucide.createIcons({ root: listEl });
      }
      // M1 队列持久化：启动恢复后轻提示一次（restored_count 为本次启动恢复数）
      if (data.restored_count > 0 && !window._dkQueueRestoredShown) {
        window._dkQueueRestoredShown = true;
        if (typeof toast === 'function') {
          toast('已从上次退出恢复 ' + data.restored_count + ' 个下载任务', 'info');
        }
      }
      return data;  // 供自适应轮询判断是否有活跃任务
    }).catch(function(err) {
      console.error('获取队列状态失败:', err);
      var st = $('#queue-status');
      if (st) {
        st.hidden = false;
        st.className = 'status-msg error';
        st.textContent = '获取队列状态失败：' + ((err && err.message) || err) + '。稍后会自动重试。';
      }
      return null;
    });
  }

  // 打开已完成任务的文件，成功后把它移出「进行中」列表
  function openCompletedTask(task) {
    // 非完成行不许触发打开文件（Bug⑥ 回归）
    if (task.status !== 'completed') return;
    if (!task.filename) {
      toast('该任务没有记录文件名，无法打开', 'error');
      return;
    }
    api('/api/open-file', { method: 'POST', body: { path: task.filename } })
      .then(function(data) {
        if (data.status === 'headless') {
          showRemotePathDialog(data);
        } else {
          toast('已打开文件', 'success');
        }
        return api('/api/queue/' + task.task_id + '/dismiss', { method: 'POST' });
      })
      .then(function() {
        refreshQueue();
      })
      .catch(function(err) {
        toast('打开文件失败：' + err.message, 'error');
      });
  }

  // 刷新队列按钮
  $('#queue-refresh').addEventListener('click', function() {
    var btn = this;
    if (btn.disabled) return;
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    Promise.resolve(refreshQueue()).finally(function() {
      btn.disabled = false;
      btn.removeAttribute('aria-busy');
    });
  });

  // 一键取消所有进行中任务（M2）
  $('#queue-cancel-active').addEventListener('click', async function() {
    if (!(await uiConfirm('取消所有正在下载/等待中的任务？已完成的不受影响。', {
      title: '取消全部活性任务', okText: '全部取消', cancelText: '继续下载', danger: true
    }))) return;
    api('/api/queue/cancel-active', { method: 'POST' }).then(function(r) {
      toast((r.cancelled || 0) > 0 ? ('已取消 ' + r.cancelled + ' 个任务') : '没有可取消的任务');
      refreshQueue();
    }).catch(function(err) {
      toast('取消失败：' + err.message, 'error');
    });
  });

  // 一键重试全部失败（P3-2）
  // orphaned = 失败太久已被清理出队列的任务（见 api_retry_failed 注释），
  // 它们统计得出来但重发不了，必须跟用户说明白，不然点了像没反应
  $('#queue-retry-failed').addEventListener('click', async function() {
    if (!(await uiConfirm('重试所有失败任务？', {
      title: '重试失败任务', okText: '重试', cancelText: '取消'
    }))) return;
    api('/api/queue/retry-failed', { method: 'POST' }).then(function(r) {
      var n = r.retried || 0;
      var msg = n > 0 ? ('已重新加入 ' + n + ' 个任务') : '没有可重试的任务';
      if (r.orphaned > 0) {
        msg += '；' + r.orphaned + ' 个失败任务已过期被自动清理，无法重试';
      }
      toast(msg, n > 0 ? 'success' : 'error');
      refreshQueue();
    }).catch(function(err) {
      toast('重试失败：' + err.message, 'error');
    });
  });

  // 自动刷新队列状态：有下载中任务时 500ms 密集轮询（短视频分块下载
  // 几秒就结束，2 秒轮询会把中间进度点全跳过去，只剩 0% 和 100%），
  // 没有活跃任务时回落到 2 秒省资源。
  var _queueHadActive = false;
  function startQueueAutoRefresh() {
    if (queueRefreshTimer) clearInterval(queueRefreshTimer);
    function tick() {
      // 页面切到后台（document.hidden）时停止轮询，省 CPU/流量；
      // 切回来由 visibilitychange 立即补刷一次（第四轮 F1）。
      if (document.hidden) return;
      // 轮询只在「下载页 + 进行中视图」跑（历史回归断言钉住这个条件）
      if (!(state.activeTab === 'downloads' && state.downloadView === 'queue')) return;
      refreshQueue().then(function(data) {
        var active = data && ((data.downloading || 0) > 0 || (data.pending || 0) > 0);
        if (active !== _queueHadActive) {
          _queueHadActive = active;
          startQueueAutoRefresh();  // 切换轮询频率
        }
      });
    }
    queueRefreshTimer = setInterval(tick, _queueHadActive ? 500 : 2000);
    // 切回前台立即补刷一次（后台期间暂停了轮询）
    if (!window.__dlkVisBound) {
      window.__dlkVisBound = true;
      document.addEventListener('visibilitychange', function() {
        if (!document.hidden && state.activeTab === 'downloads' && state.downloadView === 'queue') {
          refreshQueue();
        }
      });
    }
  }
