// ========== 文件管理 ==========
  // 2026-12-16：不再按类型分组，图标在渲染时按 category/扩展名现算。

  // 选中的文件
  var selectedFiles = {};
  // 键盘焦点行索引（方向键导航用，与多选勾选区分）
  var _filesFocusIdx = -1;
  
  // 上一次渲染的文件集合指纹。
  // refreshFiles 的调用点里有「每首歌下载完成」这条（music.js 轮询回调），
  // 原先每次都整段 innerHTML 重写：.files-list > * 的行入场动画会对全部行
  // 重放一遍，文件多时整页闪一下，勾选态也要重新恢复一遍。
  // 集合本身没变就直接返回，只有增删/改名才重画。
  var _filesRenderKey = null;

  function filesRenderKey(files) {
    // 只比「画出来的东西会不会变」：路径决定图标/行内容，
    // size 与 time 出现在 meta 里（time 还决定排序）。name 和 category 由 path 推出，不比，省开销。
    var parts = new Array(files.length);
    for (var i = 0; i < files.length; i++) {
      var f = files[i];
      parts[i] = f.path + '|' + f.size + '|' + f.time;
    }
    return parts.join(';');
  }

  function refreshFiles() {
    var st = $('#files-status');
    var listEl = $('#files-list');
    var emptyEl = $('#files-empty');
    
    return api('/api/files').then(function(data) {
      state.files = data.files || [];
      
      // 裁剪选中：刷新后已删除/不再存在的文件不许继续留在选中集里，
      // 否则「删除选中 (N)」会一直挂着旧计数（Bug⑤）
      var pruned = {};
      state.files.forEach(function(f) {
        if (selectedFiles[f.path]) pruned[f.path] = true;
      });
      selectedFiles = pruned;
      
      if (state.files.length === 0) {
        _filesRenderKey = null;
        _filesFocusIdx = -1;
        listEl.innerHTML = '';
        // 显隐统一走 hidden，.empty-state 的 flex 居中样式保持不变
        emptyEl.hidden = false;
        st.hidden = true;
        // 空列表也要复位全选框和工具栏计数，不能停在上一次的「删除选中 (N)」
        $('#select-all').checked = false;
        $('#select-all').indeterminate = false;
        updateFilesToolbar();
        return;
      }
      
      // 内容没变就不重画：行入场动画只对真正变化的列表重放。
      var key = filesRenderKey(state.files);
      if (key === _filesRenderKey && listEl.childElementCount > 0) {
        emptyEl.hidden = true;
        st.hidden = true;
        return;
      }
      _filesRenderKey = key;

      emptyEl.hidden = true;
      st.hidden = true;
      
      // 2026-12-19：不按创作者分组，全部文件平铺、按下载时间(mtime)全局倒序。
      // 磁盘上仍按作者目录分类（资源管理器里看得到）；软件里只看「最近下的在最上」。
      // 后端 /api/files 是分段拼的（顶层分类→各作者→散文件），并非全局倒序，
      // 所以这里必须自己按 time 重排，不能依赖后端顺序。
      var sorted = state.files.slice().sort(function(a, b) {
        return (b.time || 0) - (a.time || 0);
      });

      var html = '';
      sorted.forEach(function(f) {
        // 类别图标：优先按 category，再按扩展名兜底
        var icon;
        if (f.category === 'animated') {
          icon = 'sparkles';
        } else if (f.name.endsWith('.mp4') || f.name.endsWith('.webm') || f.name.endsWith('.mov')) {
          icon = 'film';
        } else if (f.name.endsWith('.jpg') || f.name.endsWith('.jpeg') || f.name.endsWith('.png') || f.name.endsWith('.webp') || f.name.endsWith('.gif')) {
          icon = 'image';
        } else {
          icon = 'music';
        }
        var meta = fmtSize(f.size);
        var label = f.category_label || '其他';
        meta += ' · <span class="file-category-tag">' + escHtml(label) + '</span>';
        var date = new Date(f.time * 1000);
        meta += ' · ' + date.toLocaleString();
        if (f.category === 'animated') {
          meta += ' · <span class="file-category-tag file-category-live">实况照片</span>';
        }
        // 作者目录显示在文件名下方（磁盘路径还在，方便知道属于谁，但不分组）
        var parts = String(f.path || '').split('/');
        if (parts.length > 2) {
          meta += ' · ' + escHtml(parts[0]);
        }

        html += '<div class="file-row" data-path="' + escAttr(f.path) + '">';
        html += '<div class="file-checkbox"><input type="checkbox" class="file-select" data-path="' + escAttr(f.path) + '"></div>';
        // 类别图标本身可点击：打开该文件所在目录
        html += '<div class="file-icon file-icon-open" data-path="' + escAttr(f.path) + '" title="打开所在位置"><i data-lucide="' + icon + '"></i></div>';
        html += '<div class="file-info">';
        html += '<div class="file-name" title="' + escAttr(f.name) + '">' + escHtml(f.name) + '</div>';
        html += '<div class="file-meta">' + meta + '</div>';
        html += '</div>';
        html += '<button class="icon-btn file-delete-btn" data-path="' + escAttr(f.path) + '" title="删除"><i data-lucide="trash-2"></i></button>';
        html += '</div>';
      });

      listEl.innerHTML = html;
      
      // 初始化新添加的Lucide图标（收窄到列表容器：全文档会重建 2000+ 图标）
      lucide.createIcons({ root: listEl });
      
      // Windows 式交互：单击选中行（只是高亮+勾选，不打开），双击才打开文件。
      // 单行内按钮（打开位置/删除）不触发选中逻辑。
      $$('.file-row', listEl).forEach(function(row) {
        row.addEventListener('click', function(e) {
          if (e.target.closest('button') || e.target.closest('.file-checkbox') || e.target.closest('.file-icon-open')) return;
          var path = row.dataset.path;
          // 单击：切换该行选中态（与复选框联动），不打开文件
          var cb = row.querySelector('.file-select');
          var nowSelected = !selectedFiles[path];
          if (cb) cb.checked = nowSelected;
          toggleFileSelect(path, nowSelected);
          syncRowSelected(row);
        });
        row.addEventListener('dblclick', function(e) {
          if (e.target.closest('button') || e.target.closest('.file-checkbox') || e.target.closest('.file-icon-open')) return;
          openFilePath(row.dataset.path);
        });
        // 右键菜单（Windows 式）：打开文件 / 所在位置 / 复制路径 / 删除
        row.addEventListener('contextmenu', function(e) {
          var path = row.dataset.path;
          // 右键未选中的行 → 先选中它（Windows 行为）
          if (!selectedFiles[path]) {
            selectedFiles = {};
            selectedFiles[path] = true;
            $$('.file-row', listEl).forEach(function(r) { syncRowSelected(r); });
            $$('.file-select', listEl).forEach(function(cb) {
              cb.checked = !!selectedFiles[cb.dataset.path];
            });
            updateFilesToolbar();
          }
          uiContextMenu(e, [
            { label: '打开文件', icon: 'external-link', onClick: function() { openFilePath(path); } },
            { label: '打开文件所在位置', icon: 'folder-open', onClick: function() { openFileDir(path); } },
            { label: '复制文件路径', icon: 'copy', onClick: function() { copyText(path); } },
            { divider: true },
            { label: '删除', icon: 'trash-2', danger: true, onClick: function() { deleteOneFile(path, row); } }
          ]);
        });
      });
      // 类别图标点击 = 打开该文件所在位置（2026-12-16 用户要的「点图标打开」）
      $$('.file-icon-open', listEl).forEach(function(icon) {
        icon.addEventListener('click', function(e) {
          e.stopPropagation();
          openFileDir(icon.dataset.path);
        });
      });
      // 应用勾选态对应的行高亮（重绘后恢复选中视觉）
      $$('.file-row', listEl).forEach(function(row) {
        syncRowSelected(row);
      });
      
      // 绑定复选框事件
      $$('.file-select', listEl).forEach(function(checkbox) {
        checkbox.addEventListener('change', function(e) {
          e.stopPropagation();
          toggleFileSelect(checkbox.dataset.path, checkbox.checked);
          syncRowSelected(checkbox.closest('.file-row'));
        });
      });
      
      // 恢复仍有效的勾选（重绘出来的框默认全不勾，勾选状态存在 selectedFiles 里）
      var visibleSelected = 0;
      $$('.file-select', listEl).forEach(function(checkbox) {
        if (selectedFiles[checkbox.dataset.path]) {
          checkbox.checked = true;
          visibleSelected++;
        }
      });
      var allBox = $('#select-all');
      allBox.checked = visibleSelected > 0 && visibleSelected === state.files.length;
      allBox.indeterminate = visibleSelected > 0 && visibleSelected < state.files.length;
      updateFilesToolbar();
      
      // 绑定单文件删除按钮事件
      $$('.file-delete-btn', listEl).forEach(function(btn) {
        btn.addEventListener('click', function(e) {
          e.stopPropagation();  // 阻止冒泡，避免触发行选中
          if (btn.disabled) return;
          deleteOneFile(btn.dataset.path, btn);
        });
      });
    }).catch(function(err) {
      st.hidden = false;
      st.className = 'status-msg error';
      st.textContent = '加载文件列表失败：' + ((err && err.message) || err);
    });
  }
  
  // 方向键移动焦点行（Windows 式：单选高亮；Ctrl 叠加多选）
  function focusFileRow(idx, additive) {
    // 平铺列表：所有行都可见，全部参与方向键导航
    var rows = $$('.file-row');
    if (!rows.length) return;
    idx = Math.max(0, Math.min(rows.length - 1, idx));
    _filesFocusIdx = idx;
    if (!additive) selectedFiles = {};
    var path = rows[idx].dataset.path;
    selectedFiles[path] = true;
    rows.forEach(function(r) { syncRowSelected(r); });
    $$('.file-select').forEach(function(cb) { cb.checked = !!selectedFiles[cb.dataset.path]; });
    rows[idx].scrollIntoView({ block: 'nearest' });
    updateFilesToolbar();
  }

  // 行选中态高亮：与复选框 selectedFiles 保持一致
  function syncRowSelected(row) {
    if (!row) return;
    if (selectedFiles[row.dataset.path]) row.classList.add('file-row-selected');
    else row.classList.remove('file-row-selected');
  }

  // 删除单个文件（删除按钮 + 右键菜单共用）
  async function deleteOneFile(filepath, btn) {
    // 右键传入的是整行（div），锁态和恢复要落在真正的删除按钮上
    var trigger = btn && btn.tagName === 'BUTTON' ? btn : (btn && btn.querySelector ? btn.querySelector('.file-delete-btn') : null);
    if (trigger && trigger.disabled) return;
    if (!(await uiConfirm('确定删除此文件？删除后无法从本软件恢复。', {
      title: '删除文件', okText: '删除', danger: true
    }))) return;
    if (trigger) trigger.disabled = true;
    api('/api/files/batch-delete', { method: 'POST', body: { files: [filepath] } })
      .then(function(result) {
        if (result.deleted && result.deleted.length > 0) {
          toast('已删除', 'success');
          delete selectedFiles[filepath];
          updateFilesToolbar();
          refreshFiles();
        } else {
          if (trigger && trigger.isConnected) trigger.disabled = false;
          toast('删除失败', 'error');
        }
      })
      .catch(function(err) {
        if (trigger && trigger.isConnected) trigger.disabled = false;
        toast('删除失败：' + err.message, 'error');
      });
  }

  // 复制文本到剪贴板（右键「复制文件路径」用）
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function() {
        toast('已复制文件路径', 'success');
      }).catch(function() { fallbackCopyText(text); });
    } else {
      fallbackCopyText(text);
    }
  }
  function fallbackCopyText(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.className = 'clipboard-proxy';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); toast('已复制文件路径', 'success'); }
    catch (e) { toast('复制失败，请手动复制', 'error'); }
    document.body.removeChild(ta);
  }

  // 用系统默认程序打开单个文件（双击行触发）
  function openFilePath(filepath) {
    api('/api/open-file', { method: 'POST', body: { path: filepath } })
      .then(function(data) {
        if (data.status === 'headless') {
          showRemotePathDialog(data);
        } else {
          toast('已打开文件', 'success');
        }
      })
      .catch(function(err) {
        toast('打开文件失败：' + err.message, 'error');
      });
  }

  // 打开文件所在目录
  function openFileDir(filepath) {
    api('/api/open-dir', { method: 'POST', body: { path: filepath } })
      .then(function(data) {
        if (data.status === 'headless') {
          showRemotePathDialog(data);
        } else {
          toast('已打开目录', 'info');
        }
      })
      .catch(function(err) {
        toast('打开目录失败：' + err.message, 'error');
      });
  }
  
  // 容器环境下展示路径信息弹窗
  function showRemotePathDialog(info) {
    // 移除已有弹窗
    var old = document.querySelector('.remote-path-overlay');
    if (old) old.remove();
    
    var overlay = document.createElement('div');
    overlay.className = 'remote-path-overlay';
    
    var modal = document.createElement('div');
    modal.className = 'remote-path-modal';
    
    var paths = [];
    if (info.nas_path) {
      paths.push({ label: 'NAS 文件路径', value: info.nas_path, icon: 'hard-drive' });
    }
    if (info.smb_path) {
      paths.push({ label: 'SMB 网络路径 (Windows)', value: info.smb_path, icon: 'network' });
    }
    if (info.path) {
      paths.push({ label: '容器内路径', value: info.path, icon: 'terminal' });
    }
    
    var pathRows = paths.map(function(p) {
      return '<div class="remote-path-row">' +
        '<div class="remote-path-label"><i data-lucide="' + p.icon + '" class="remote-path-icon"></i>' + escHtml(p.label) + '</div>' +
        '<div class="remote-path-value-wrap">' +
          '<code class="remote-path-value" id="rp-value-' + escAttr(p.label) + '">' + escHtml(p.value) + '</code>' +
          '<button class="icon-btn remote-path-copy" data-copy="' + escAttr(p.value) + '" title="复制"><i data-lucide="copy"></i></button>' +
        '</div>' +
      '</div>';
    }).join('');
    
    modal.innerHTML =
      '<div class="remote-path-header">' +
        '<h4 class="remote-path-title"><i data-lucide="folder-open"></i> ' + escHtml(info.title || '目录位置') + '</h4>' +
        '<button class="icon-btn remote-path-close" id="rp-close" title="关闭"><i data-lucide="x"></i></button>' +
      '</div>' +
      '<div class="remote-path-body">' +
        '<p class="remote-path-hint">' + escHtml(info.hint || '该目录在 NAS 上的位置：') + '</p>' +
        pathRows +
      '</div>' +
      '<div class="remote-path-footer">' +
        '<button class="btn btn-secondary" id="rp-close-btn">关闭</button>' +
      '</div>';
    
    overlay.appendChild(modal);
    document.body.appendChild(overlay);
    lucide.createIcons({ root: overlay });
    
    // 关闭
    function closeDialog() { overlay.remove(); }
    $('#rp-close').addEventListener('click', closeDialog);
    $('#rp-close-btn').addEventListener('click', closeDialog);
    overlay.addEventListener('click', function(e) {
      if (e.target === overlay) closeDialog();
    });
    
    // 复制到剪贴板
    $$('.remote-path-copy', modal).forEach(function(btn) {
      btn.addEventListener('click', function() {
        var val = btn.dataset.copy;
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(val).then(function() {
            toast('已复制到剪贴板', 'success');
          }).catch(function() {
            fallbackCopy(val);
          });
        } else {
          fallbackCopy(val);
        }
      });
    });
    
    function fallbackCopy(text) {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.className = 'clipboard-proxy';
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand('copy');
        toast('已复制到剪贴板', 'success');
      } catch (e) {
        toast('复制失败，请手动复制', 'error');
      }
      document.body.removeChild(ta);
    }
  }
  
  // 切换文件选中状态
  function toggleFileSelect(filepath, checked) {
    if (checked) {
      selectedFiles[filepath] = true;
    } else {
      delete selectedFiles[filepath];
    }
    updateFilesToolbar();
  }
  
  // 更新工具栏状态
  function updateFilesToolbar() {
    var count = Object.keys(selectedFiles).length;
    var deleteBtn = $('#files-delete-selected');
    deleteBtn.disabled = count === 0;
    deleteBtn.innerHTML = '<i data-lucide="trash-2"></i> 删除选中' + (count > 0 ? ' (' + count + ')' : '');
    lucide.createIcons({ root: deleteBtn });
  }
  
  // 全选/取消全选
  $('#select-all').addEventListener('change', function() {
    var checked = this.checked;
    $$('.file-select').forEach(function(checkbox) {
      checkbox.checked = checked;
      // 不再逐个 toggleFileSelect（每个都会重建工具栏+全文档扫图标，
      // 上千文件点一次全选会卡住）：这里只改数据，循环外统一更新一次。
      if (checked) selectedFiles[checkbox.dataset.path] = true;
      else delete selectedFiles[checkbox.dataset.path];
      syncRowSelected(checkbox.closest('.file-row'));
    });
    updateFilesToolbar();
  });
  
  // 批量删除选中文件
  $('#files-delete-selected').addEventListener('click', async function() {
    var btn = this;
    var files = Object.keys(selectedFiles);
    if (files.length === 0) return;
    
    if (!(await uiConfirm('确定删除选中的 ' + files.length + ' 个文件？删除后无法从本软件恢复。', {
      title: '删除所选文件', okText: '删除', danger: true
    }))) return;
    
    // 请求期锁按钮：删几百个文件要等一会儿，不锁会连点重复提交，
    // 而且第二次的 selectedFiles 已被清空，删的是个寂寞。
    btn.disabled = true;
    api('/api/files/batch-delete', { method: 'POST', body: { files: files } })
      .then(function(result) {
        toast('已删除 ' + result.deleted.length + ' 个文件', 'success');
        selectedFiles = {};
        $('#select-all').checked = false;
        refreshFiles();
      })
      .catch(function(err) {
        toast('删除失败：' + err.message, 'error');
      })
      .finally(function() {
        // 恢复口径与 updateFilesToolbar 一致：没选中就还是禁用态
        btn.disabled = Object.keys(selectedFiles).length === 0;
      });
  });
  
  // 打开下载目录
  $('#files-open-dir').addEventListener('click', function() {
    openFileDir('');
  });
  // 刷新已完成列表：手动刷新期间锁按钮并标忙碌，失败原因写进行内状态条
  var filesRefreshBtn = $('#files-refresh');
  if (filesRefreshBtn) {
    filesRefreshBtn.addEventListener('click', function() {
      var btn = this;
      if (btn.disabled) return;
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
      Promise.resolve(refreshFiles()).finally(function() {
        btn.disabled = false;
        btn.removeAttribute('aria-busy');
      });
    });
  }

  // 补全元数据：选中文件优先；未选中则扫描下载目录里缺封面/歌词/同名 .lrc 的 MP3
  var filesMetaBtn = $('#files-fill-meta');
  if (filesMetaBtn) {
    filesMetaBtn.addEventListener('click', function() {
      var btn = this;
      if (btn.disabled) return;
      var selected = Object.keys(selectedFiles);
      var payload = selected.length ? { files: selected } : { scope: 'missing' };
      var st = $('#files-status');
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');

      function showMetaStatus(text, cls) {
        if (!st) return;
        st.className = 'status-msg' + (cls ? ' ' + cls : '');
        st.textContent = text;
        st.hidden = false;
      }

      showMetaStatus(selected.length
        ? ('正在补全选中的 ' + selected.length + ' 个文件…')
        : '正在扫描缺失元数据的歌曲…');

      api('/api/files/fill-metadata', { method: 'POST', body: payload, timeout: 60 })
        .then(function(start) {
          if (!start.total) {
            var msg = (start.invalid && start.invalid.length)
              ? '没有可处理的 MP3 文件（仅支持 MP3）'
              : '所有歌曲的封面、歌词和 .lrc 都已齐全';
            showMetaStatus(msg, 'success');
            toast(msg, 'info');
            return null;
          }
          toast('开始补全 ' + start.total + ' 首歌曲', 'info');
          return new Promise(function(resolve) {
            function poll() {
              api('/api/files/fill-metadata/' + start.job_id)
                .then(function(job) {
                  if (job.status !== 'running') {
                    showMetaStatus(
                      '补全完成：成功 ' + job.success + ' 首（匹配到封面/歌词 ' + job.matched + ' 首），失败 ' + job.failed + ' 首',
                      job.failed ? 'warning' : 'success'
                    );
                    toast('元数据补全完成：成功 ' + job.success + ' 首' + (job.failed ? '，失败 ' + job.failed + ' 首' : ''),
                          job.failed ? 'warning' : 'success');
                    refreshFiles();
                    resolve();
                    return;
                  }
                  showMetaStatus('正在补全元数据 ' + job.done + '/' + job.total +
                                 (job.current ? '：' + job.current : ''));
                  setTimeout(poll, 1000);
                })
                .catch(function(err) {
                  showMetaStatus('补全进度查询失败：' + err.message, 'error');
                  resolve();
                });
            }
            poll();
          });
        })
        .catch(function(err) {
          showMetaStatus('补全失败：' + err.message, 'error');
          toast('补全失败：' + err.message, 'error');
        })
        .finally(function() {
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
        });
    });
  }

  // ===== 重复文件只读扫描（只报告，不删除任何文件）=====
  var _dupReportOverlay = null;

  function closeDupReport() {
    if (_dupReportOverlay && _dupReportOverlay.parentNode) {
      _dupReportOverlay.parentNode.removeChild(_dupReportOverlay);
    }
    _dupReportOverlay = null;
    document.removeEventListener('keydown', _onDupReportKey, true);
  }
  function _onDupReportKey(e) {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeDupReport();
    }
  }

  // 纯文本报告（点「复制报告」用）
  function dupReportText(data) {
    var s = data.summary || {};
    var lines = ['重复文件扫描报告（只读，未删除任何文件）'];
    lines.push('扫描文件 ' + (data.scanned || 0) + ' 个，发现内容完全相同的重复 ' +
      (s.duplicate_groups || 0) + ' 组（多余副本 ' + (s.duplicate_files || 0) +
      ' 个，可释放 ' + fmtSize(s.reclaimable_bytes || 0) + '）');
    if (s.same_name_groups) lines.push('另有同名但内容不同 ' + s.same_name_groups + ' 组');
    (data.exact_groups || []).forEach(function(g, i) {
      lines.push('');
      lines.push('【内容完全相同 ' + (i + 1) + '】' + g.count + ' 个文件 · 每个 ' +
        fmtSize(g.size) + ' · 可释放 ' + fmtSize(g.reclaimable));
      (g.files || []).forEach(function(f, idx) {
        lines.push((idx === 0 ? '  [建议保留] ' : '  [重复]     ') + f.path);
      });
    });
    (data.same_name_groups || []).forEach(function(g) {
      lines.push('');
      lines.push('【同名但内容不同】' + g.name + ' · ' + g.count + ' 个文件');
      (g.files || []).forEach(function(f) {
        lines.push('  ' + f.path + '（' + fmtSize(f.size) + '）');
      });
    });
    return lines.join('\n');
  }

  function copyDupReport(text) {
    function legacy() {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.className = 'clipboard-proxy';
      document.body.appendChild(ta);
      ta.select();
      try { document.execCommand('copy'); toast('已复制扫描报告', 'success'); }
      catch (e) { toast('复制失败，请手动复制', 'error'); }
      document.body.removeChild(ta);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function() {
        toast('已复制扫描报告', 'success');
      }).catch(legacy);
    } else {
      legacy();
    }
  }

  function showDupReport(data) {
    closeDupReport();
    var s = data.summary || {};
    var exact = data.exact_groups || [];
    var sameName = data.same_name_groups || [];

    var overlay = document.createElement('div');
    overlay.className = 'dup-report-overlay';
    var modal = document.createElement('div');
    modal.className = 'dup-report-modal';

    function fileRows(group, isExact) {
      var h = '';
      (group.files || []).forEach(function(f, idx) {
        var tag;
        if (isExact) {
          tag = idx === 0
            ? '<span class="dup-tag dup-tag-keep">建议保留</span>'
            : '<span class="dup-tag dup-tag-dup">重复</span>';
        } else {
          tag = '<span class="dup-tag dup-tag-name">同名</span>';
        }
        h += '<div class="dup-file-row">' + tag +
          '<span class="dup-file-path" title="' + escAttr(f.path) + '">' + escHtml(f.path) + '</span>' +
          '<span class="dup-file-meta">' + fmtSize(f.size) + '</span>' +
          '</div>';
      });
      return h;
    }

    var html = '';
    html += '<div class="dup-report-header">' +
      '<h4 class="dup-report-title"><i data-lucide="copy"></i> 重复文件扫描结果</h4>' +
      '<button class="icon-btn dup-report-close" id="dup-report-x" title="关闭"><i data-lucide="x"></i></button>' +
      '</div>';
    html += '<div class="dup-report-body">';
    html += '<p class="dup-report-hint">只读扫描：仅报告结果，不会删除或修改任何文件。</p>';
    html += '<div class="dup-report-summary">';
    html += '扫描 <strong>' + (data.scanned || 0) + '</strong> 个文件 · 耗时 ' +
      ((data.elapsed_ms || 0) / 1000).toFixed(1) + ' 秒';
    if (exact.length) {
      html += ' · 内容完全相同 <strong>' + exact.length + '</strong> 组（多余副本 ' +
        (s.duplicate_files || 0) + ' 个，可释放 <strong>' + fmtSize(s.reclaimable_bytes || 0) + '</strong>）';
    } else {
      html += ' · 未发现内容完全相同的重复文件';
    }
    if (sameName.length) {
      html += ' · 同名但内容不同 <strong>' + sameName.length + '</strong> 组';
    }
    html += '</div>';

    exact.forEach(function(g) {
      var hint = (g.hash ? 'SHA-256 ' + escHtml(String(g.hash).slice(0, 12)) + '…' : '');
      html += '<div class="dup-group">' +
        '<div class="dup-group-head"><span>内容完全相同 · ' + g.count + ' 个文件' +
        (hint ? ' · <span class="dup-group-hash">' + hint + '</span>' : '') + '</span>' +
        '<span class="dup-group-size">可释放 ' + fmtSize(g.reclaimable) + '</span></div>' +
        fileRows(g, true) + '</div>';
    });
    sameName.forEach(function(g) {
      html += '<div class="dup-group dup-group-name">' +
        '<div class="dup-group-head"><span>同名但内容不同 · ' + g.count + ' 个文件</span>' +
        '<span class="dup-group-size">需人工核对</span></div>' +
        fileRows(g, false) + '</div>';
    });
    if (!exact.length && !sameName.length) {
      html += '<div class="dup-report-empty">没有发现重复文件，下载目录很干净。</div>';
    }
    html += '</div>';
    html += '<div class="dup-report-footer">' +
      '<button class="btn btn-secondary" id="dup-report-copy">复制报告</button>' +
      '<button class="btn btn-primary" id="dup-report-close">关闭</button>' +
      '</div>';

    modal.innerHTML = html;
    overlay.appendChild(modal);
    document.body.appendChild(overlay);
    _dupReportOverlay = overlay;
    lucide.createIcons({ root: overlay });

    overlay.addEventListener('click', function(e) { if (e.target === overlay) closeDupReport(); });
    document.addEventListener('keydown', _onDupReportKey, true);
    var closeX = modal.querySelector('#dup-report-x');
    if (closeX) closeX.addEventListener('click', closeDupReport);
    var closeBtn = modal.querySelector('#dup-report-close');
    if (closeBtn) closeBtn.addEventListener('click', closeDupReport);
    var copyBtn = modal.querySelector('#dup-report-copy');
    if (copyBtn) copyBtn.addEventListener('click', function() {
      copyDupReport(dupReportText(data));
    });
  }

  // 查找重复：只读扫描下载目录，结果弹窗展示（不提供删除按钮，避免误删）
  var filesScanDupBtn = $('#files-scan-dup');
  if (filesScanDupBtn) {
    filesScanDupBtn.addEventListener('click', function() {
      var btn = this;
      if (btn.disabled) return;
      var st = $('#files-status');
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');

      function showDupStatus(text, cls) {
        if (!st) return;
        st.className = 'status-msg' + (cls ? ' ' + cls : '');
        st.textContent = text;
        st.hidden = false;
      }

      showDupStatus('正在只读扫描重复文件（不会删除任何文件）…');
      api('/api/files/duplicates', { timeout: 180 })
        .then(function(data) {
          var s = data.summary || {};
          var hasDup = (s.duplicate_groups || 0) > 0 || (s.same_name_groups || 0) > 0;
          var msg;
          if ((s.duplicate_groups || 0) > 0) {
            msg = '扫描完成：内容完全相同的重复 ' + s.duplicate_groups + ' 组（多余副本 ' +
              s.duplicate_files + ' 个，可释放 ' + fmtSize(s.reclaimable_bytes || 0) + '）' +
              (s.same_name_groups ? '，另有同名但内容不同 ' + s.same_name_groups + ' 组' : '');
          } else if ((s.same_name_groups || 0) > 0) {
            msg = '扫描完成：未发现内容完全相同的重复文件，但有同名但内容不同 ' + s.same_name_groups + ' 组';
          } else {
            msg = '扫描完成：没有发现重复文件（共扫描 ' + (data.scanned || 0) + ' 个文件）';
          }
          showDupStatus(msg, hasDup ? 'warning' : 'success');
          if (hasDup) showDupReport(data);
        })
        .catch(function(err) {
          var text = '重复扫描失败：' + ((err && err.message) || err);
          showDupStatus(text, 'error');
          toast(text, 'error');
        })
        .finally(function() {
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
        });
    });
  }

  // ===== 键盘快捷键（仅「已完成」视图可见、且焦点不在输入框时生效）=====
  // Ctrl+A 全选 / Delete·Backspace 删除选中 / Esc 清空选择
  document.addEventListener('keydown', function(e) {
    var view = $('#dl-view-files');
    if (!view || view.hidden) return;   // 已完成视图不在前台时不抢快捷键
    // 有输入焦点的控件里不抢快捷键（搜索框、设置项等）
    var t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.isContentEditable)) return;
    // 有确认弹窗/其他弹层/右键菜单开着时不抢（含旧版 overlay 与远程路径弹窗）
    if (document.querySelector('.ui-modal-mask, .ui-context-menu, .remote-path-overlay, .preview-lightbox, .modal-overlay:not([hidden]), .dup-report-overlay')) return;

    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
      e.preventDefault();
      var all = $('#select-all');
      if (all) { all.checked = true; all.dispatchEvent(new Event('change')); }
    } else if (e.key === 'Delete' || e.key === 'Backspace') {
      var files = Object.keys(selectedFiles);
      if (!files.length) return;
      e.preventDefault();
      $('#files-delete-selected').click();
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      focusFileRow(_filesFocusIdx + (e.key === 'ArrowDown' ? 1 : -1), e.ctrlKey || e.metaKey);
    } else if (e.key === 'Enter') {
      if (t && t.closest && t.closest('button, a, [role="button"], input, textarea, select')) return;
      var rows = $$('.file-row');
      if (_filesFocusIdx >= 0 && _filesFocusIdx < rows.length) {
        e.preventDefault();
        openFilePath(rows[_filesFocusIdx].dataset.path);
      }
    } else if (e.key === 'Escape') {
      var sel = Object.keys(selectedFiles);
      if (!sel.length) return;
      e.preventDefault();
      selectedFiles = {};
      _filesFocusIdx = -1;
      $$('.file-select').forEach(function(cb) { cb.checked = false; });
      $$('.file-row').forEach(function(r) { syncRowSelected(r); });
      var sa = $('#select-all');
      if (sa) { sa.checked = false; sa.indeterminate = false; }
      updateFilesToolbar();
    }
  });
