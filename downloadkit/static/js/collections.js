// ========== 歌单收藏模块 ==========

(function() {
  'use strict';

  var container, listEl, loadingEl, emptyEl;
  var renderedContainer = null;
  var collectionsCount = null;   // 收藏歌单条数；null=尚未加载
  var acctHasPlaylists = false;  // 账号里是否有可用歌单（收敛收藏空态用）
  var acctLoaded = false;        // 账号歌单是否已出结果；决定空态前要等它，避免先显示再隐藏

  // 初始化；面板隐藏/显示时保留已有 DOM，避免切换 tab 时整块重建闪烁。
  function init() {
    container = $('#collections-app');
    if (!container) return;
    if (container === renderedContainer && container.firstElementChild) return;
    renderedContainer = container;
    render();
  }

  function render() {
    container.innerHTML =
      // ===== 一级视图：列表（收藏歌单 + 账号歌单）=====
      '<div id="coll-view-list">' +
        '<div class="coll-head">' +
          '<h3 class="coll-head-title">收藏歌单</h3>' +
          '<button class="btn btn-primary" id="coll-add-btn"><i data-lucide="plus"></i>添加收藏</button>' +
        '</div>' +
        '<div id="coll-loading" class="status-msg" hidden><span class="spinner"></span> 加载中…</div>' +
        '<div id="coll-empty" class="empty-state" hidden>' +
          '<div class="empty-icon"><i data-lucide="heart"></i></div>' +
          '<div class="empty-title">还没有收藏的歌单</div>' +
          '<div class="empty-text">搜索音乐时把喜欢的歌单收藏到这里，可随时查看曲目、一键下载</div>' +
          '<button type="button" class="btn btn-primary" id="coll-empty-add-btn">添加收藏</button>' +
        '</div>' +
        '<div id="coll-list"></div>' +
        // 添加弹窗
        '<div class="modal-overlay" id="coll-add-modal" hidden>' +
          '<div class="modal-box" role="dialog" aria-modal="true" aria-labelledby="coll-add-title">' +
            '<h3 class="modal-title" id="coll-add-title">添加收藏歌单</h3>' +
            '<input id="coll-add-url" class="search-input modal-input" type="text" placeholder="例如: https://music.163.com/playlist?id=...">' +
            '<div class="modal-footer">' +
              '<button class="btn btn-secondary ui-modal-btn" id="coll-add-cancel">取消</button>' +
              '<button class="btn ui-modal-btn ui-modal-ok" id="coll-add-confirm">添加</button>' +
            '</div>' +
          '</div>' +
        '</div>' +
        // 详情弹窗（手动收藏的歌单；行样式对齐账号歌单详情页）
        '<div class="modal-overlay" id="coll-detail-modal" hidden>' +
          '<div class="modal-box modal-box-wide" role="dialog" aria-modal="true" aria-labelledby="coll-detail-title">' +
            '<h3 class="modal-title" id="coll-detail-title"></h3>' +
            '<div id="coll-detail-info" class="modal-hint"></div>' +
            '<input id="coll-detail-filter" class="search-input" type="text" placeholder="歌单内搜索（歌名 / 歌手 / 专辑）" hidden>' +
            '<div id="coll-detail-tracks" class="modal-tracks"></div>' +
            '<div class="modal-footer">' +
              '<button class="btn btn-secondary ui-modal-btn" id="coll-detail-close">关闭</button>' +
              '<button class="btn btn-secondary ui-modal-btn" id="coll-detail-refresh"><i data-lucide="refresh-cw"></i>刷新</button>' +
              '<button class="btn ui-modal-btn ui-modal-ok" id="coll-detail-download"><i data-lucide="download"></i>下载全部</button>' +
            '</div>' +
          '</div>' +
        '</div>' +
        // ===== 账号歌单区（网易云/酷狗登录后自动出现）=====
        '<div id="acct-section" hidden>' +
          '<div class="coll-head acct-head">' +
            '<h3 class="coll-head-title">账号歌单</h3>' +
            '<span class="acct-head-tools">' +
              '<button class="btn btn-secondary btn-xs" id="acct-hidden-btn" title="管理已隐藏的歌单"><i data-lucide="eye-off"></i>已隐藏</button>' +
              '<button class="btn btn-secondary btn-xs" id="acct-refresh" title="重新拉取账号歌单"><i data-lucide="refresh-cw"></i>刷新</button>' +
            '</span>' +
          '</div>' +
          '<div id="acct-hidden-panel" hidden>' +
            '<div class="acct-hidden-head">已隐藏 ' + '<span id="acct-hidden-n">0</span>' + ' 个歌单（不显示、不下载，点右侧恢复）</div>' +
            '<div id="acct-hidden-list"></div>' +
          '</div>' +
          '<p class="modal-hint acct-intro">登录平台后自动读取你账号里的歌单（只读，不改动你的账号）。点开可看曲目、逐首试听、勾选下载 —— 下载仍守「跳过曲库已有、只下缺的」，产物落暂存夹不直接进曲库。不想看到/下载的歌单点眼睛图标隐藏，顶部「已隐藏」里可恢复。</p>' +
          '<div id="acct-grids"></div>' +
        '</div>' +
      '</div>' +
      // ===== 二级视图：账号歌单详情（占满面板，不再用弹窗）=====
      // 头部两行：topline（返回 + 歌单名 + 平台徽标/曲目数）与吸顶工具栏
      // （搜索过滤 + 选择操作 + 下载选中）分开，不再把按钮塞进信息行。
      '<div id="coll-view-detail" hidden>' +
        '<div class="acct-detail-head">' +
          '<div class="acct-detail-topline">' +
            '<button class="btn btn-secondary btn-sm" id="acct-back"><i data-lucide="arrow-left"></i>返回歌单列表</button>' +
            '<h3 class="coll-head-title" id="acct-detail-title"></h3>' +
            '<div id="acct-detail-info" class="acct-detail-info"></div>' +
          '</div>' +
          '<div class="acct-toolbar">' +
            '<input type="text" id="acct-filter" class="search-input acct-filter-input" placeholder="在歌单里搜歌名 / 歌手…">' +
            '<span class="acct-tools">' +
              '<button class="btn btn-secondary btn-sm" id="acct-sel-page">选本页</button>' +
              '<button class="btn btn-secondary btn-sm" id="acct-sel-missing">只选曲库缺的</button>' +
              '<button class="btn btn-secondary btn-sm" id="acct-sel-clear">清空选择</button>' +
            '</span>' +
            '<button class="btn btn-primary btn-sm" id="acct-dl-btn" disabled>下载选中 (<span id="acct-sel-n">0</span>)</button>' +
          '</div>' +
          '<div id="acct-dl-hint" class="acct-dl-hint"></div>' +
        '</div>' +
        '<div id="acct-detail-tracks" class="modal-tracks"></div>' +
      '</div>';

    lucide.createIcons({ root: container });
    bindEvents();
    loadList();
    loadAcct();
  }

  // 统一弹窗焦点管理：打开记来源、关闭归还；Tab 焦点不出框（与 uiConfirm 同口径）
  var _modalReturnFocus = null;
  function openModal(modal, focusEl) {
    if (!modal) return;
    if (modal.hidden) _modalReturnFocus = document.activeElement;
    modal.hidden = false;
    if (focusEl) focusEl.focus();
  }
  function closeModal(modal) {
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    if (_modalReturnFocus && document.contains(_modalReturnFocus) &&
        typeof _modalReturnFocus.focus === 'function') {
      _modalReturnFocus.focus();
    }
    _modalReturnFocus = null;
  }
  function visibleModal() {
    var modals = $$('#collections-app .modal-overlay');
    for (var i = modals.length - 1; i >= 0; i--) if (!modals[i].hidden) return modals[i];
    return null;
  }
  function trapModalFocus(modal, e) {
    var nodes = modal.querySelectorAll('button, input, select, textarea, a[href], [tabindex]:not([tabindex="-1"])');
    var list = [];
    nodes.forEach(function (n) { if (!n.disabled && n.offsetParent !== null) list.push(n); });
    if (!list.length) return;
    e.preventDefault();
    var at = list.indexOf(document.activeElement);
    var next = e.shiftKey ? (at <= 0 ? list.length - 1 : at - 1) : (at + 1) % list.length;
    list[next].focus();
  }

  function bindEvents() {
    $('#coll-add-btn').addEventListener('click', openAddModal);
    var collEmptyAdd = $('#coll-empty-add-btn');
    if (collEmptyAdd) collEmptyAdd.addEventListener('click', openAddModal);
    function openAddModal() {
      $('#coll-add-url').value = '';
      openModal($('#coll-add-modal'), $('#coll-add-url'));
    }
    $('#coll-add-cancel').addEventListener('click', function() {
      closeModal($('#coll-add-modal'));
    });
    $('#coll-add-confirm').addEventListener('click', addCollection);
    $('#coll-add-url').addEventListener('keydown', function(e) {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === 'Enter') addCollection();
    });
    $('#coll-detail-close').addEventListener('click', function() {
      closeModal($('#coll-detail-modal'));
    });
    $('#coll-detail-refresh').addEventListener('click', function() {
      var id = parseInt(this.dataset.id);
      if (id) refreshOne(id, function() { loadList(); showDetail(id); });
    });
    $('#coll-detail-download').addEventListener('click', function() {
      var id = parseInt(this.dataset.id);
      if (id) downloadCollection(id);
    });
    bindCollDetailFilter();
    var ar = $('#acct-refresh');
    if (ar) ar.addEventListener('click', function () {
      acctPlaylistCache = {};
      acctTrackCache.clear();
      loadAcct();
    });
    var hb = $('#acct-hidden-btn');
    if (hb) hb.addEventListener('click', function () {
      var panel = $('#acct-hidden-panel');
      if (panel) panel.hidden = !panel.hidden;
      renderHiddenPanel();
    });
    // 二级页返回按钮 + Esc；弹窗打开时由弹窗先消化 Esc/Tab
    var ab = $('#acct-back');
    if (ab) ab.addEventListener('click', closeAcctDetail);
    document.addEventListener('keydown', function (e) {
      var modal = visibleModal();
      if (modal) {
        if (e.key === 'Escape') { e.preventDefault(); closeModal(modal); }
        else if (e.key === 'Tab') trapModalFocus(modal, e);
        return;
      }
      if (e.key === 'Escape') {
        var dv = $('#coll-view-detail');
        if (dv && !dv.hidden) {
          // 焦点在搜索框且有关键词时，Esc 先清过滤，再按才退回列表
          var f = $('#acct-filter');
          if (f && document.activeElement === f && f.value) {
            f.value = '';
            applyFilter('');
            f.focus();
            return;
          }
          closeAcctDetail();
        }
      }
    });
    // 点击遮罩关闭弹窗，关闭后焦点归还触发按钮
    $$('#collections-app .modal-overlay').forEach(function(el) {
      el.addEventListener('click', function(e) {
        if (e.target === this) closeModal(this);
      });
    });
  }

  // ========== 加载列表 ==========
  function loadList() {
    var loading = $('#coll-loading');
    var empty = $('#coll-empty');
    var list = $('#coll-list');
    var host = document.querySelector('.content');
    var keepScroll = host ? host.scrollTop : 0;
    loading.hidden = false;
    empty.hidden = true;
    list.innerHTML = '';

    api('/api/collections').then(function(data) {
      loading.hidden = true;
      if (!data || data.length === 0) {
        collectionsCount = 0;
        if (host) host.scrollTop = keepScroll;
        syncCollEmpty();
        return;
      }
      collectionsCount = data.length;
      renderList(data);
      syncCollEmpty();
      if (host) host.scrollTop = keepScroll;
    }).catch(function(err) {
      loading.hidden = true;
      collectionsCount = null;
      syncCollEmpty();
      list.innerHTML = '<div class="status-msg error">加载失败: ' + escHtml(err.message) + '</div>';
      if (host) host.scrollTop = keepScroll;
    });
  }

  // 有账号歌单但没收藏歌单时，把「还没有收藏的歌单」空态提示整块收敛掉，
  // 只留下头部「添加收藏」按钮，让账号歌单不用向下滚动就能看到。
  // 收藏接口和账号歌单接口各自返回，耗时差很多：只有两边都出了结果、且确定
  // 账号里没有歌单时才亮出空态。账号结果未知时先保持隐藏，
  // 否则空态会先显示、等账号歌单回来再被收敛掉，闪一下。
  function syncCollEmpty() {
    var empty = $('#coll-empty');
    if (!empty) return;
    empty.hidden = !(collectionsCount === 0 && acctLoaded && !acctHasPlaylists);
  }

  function renderList(collections) {
    var list = $('#coll-list');
    var platformLabels = { netease: '网易云', qqmusic: 'QQ音乐', spotify: 'Spotify' };

    list.innerHTML = collections.map(function(c) {
      var pl = c.platform || 'unknown';
      var label = platformLabels[pl] || pl;
      var refreshed = c.refreshed_at ? c.refreshed_at : '<span class="text-muted">未刷新</span>';
      // 头像回退：取歌单名首字，配色按平台走 MD3 容器色（不再是 emoji 🎵）
      var initial = (String(c.name || '?')[0] || '?').toUpperCase();
      return '<div class="coll-card">' +
        '<span class="coll-avatar plat-' + escAttr(pl) + '" aria-hidden="true">' + escHtml(initial) + '</span>' +
        '<div class="coll-body">' +
          '<div class="coll-name">' + escHtml(c.name) + '</div>' +
          '<div class="coll-meta">' +
            '<span class="plat-badge plat-' + escAttr(pl) + '">' + escHtml(label) + '</span>' +
            '<span>' + c.song_count + ' 首</span>' +
            '<span>上次: ' + refreshed + '</span>' +
          '</div>' +
        '</div>' +
        '<div class="coll-actions">' +
          '<button class="btn btn-secondary btn-xs coll-refresh" data-id="' + c.id + '" title="刷新"><i data-lucide="refresh-cw"></i></button>' +
          '<button class="btn btn-tonal btn-xs coll-download" data-id="' + c.id + '" title="下载全部"><i data-lucide="download"></i></button>' +
          '<button class="btn btn-danger btn-xs coll-delete" data-id="' + c.id + '" title="删除"><i data-lucide="trash-2"></i></button>' +
        '</div>' +
      '</div>';
    }).join('');

    lucide.createIcons({ root: list });

    // 点击卡片 → 查看详情（修复：渲染的是 .coll-card，之前误写成 .song-card
    // 导致 selector 永远选不中、点收藏歌单卡片没反应）
    list.querySelectorAll('.coll-card').forEach(function(card, idx) {
      card.addEventListener('click', function(e) {
        if (e.target.closest('button')) return;
        var id = collections[idx].id;
        showDetail(id);
      });
      card.addEventListener('contextmenu', function(e) {
        var c = collections[idx];
        uiContextMenu(e, [
          { label: '查看详情', icon: 'eye', onClick: function() { showDetail(c.id); } },
          { label: '刷新', icon: 'refresh-cw', onClick: function() {
            refreshOne(c.id, loadList);
          } },
          { label: '下载全部', icon: 'download', onClick: function() { downloadCollection(c.id); } },
          { divider: true },
          { label: '删除收藏', icon: 'trash-2', danger: true, onClick: function() {
            var delBtn = list.querySelector('.coll-delete[data-id="' + c.id + '"]');
            deleteCollection(c.id, delBtn);
          } }
        ]);
      });
    });

    // 刷新按钮
    list.querySelectorAll('.coll-refresh').forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        e.stopPropagation();
        var id = parseInt(this.dataset.id);
        if (id) refreshOne(id, loadList);
      });
    });

    // 下载按钮
    list.querySelectorAll('.coll-download').forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        e.stopPropagation();
        var id = parseInt(this.dataset.id);
        if (id) downloadCollection(id);
      });
    });

    // 删除按钮
    list.querySelectorAll('.coll-delete').forEach(function(btn) {
      btn.addEventListener('click', async function(e) {
        e.stopPropagation();
        var id = parseInt(this.dataset.id);
        if (id) deleteCollection(id, this);
      });
    });
  }

  // 删除确认统一走危险样式：标题/按钮文案明确、默认聚焦取消、请求期间锁按钮
  function deleteCollection(id, trigger) {
    return uiConfirm('确定删除这个收藏歌单？', {
      title: '删除收藏歌单', okText: '删除', danger: true
    }).then(function(ok) {
      if (!ok) return false;
      if (trigger) trigger.disabled = true;
      return api('/api/collections/' + id, { method: 'DELETE' }).then(function() {
        toast('已删除', 'success');
        loadList();
        return true;
      }).catch(function(err) {
        toast('删除失败: ' + err.message, 'error');
        return false;
      }).finally(function() {
        if (trigger && trigger.isConnected) trigger.disabled = false;
      });
    });
  }

  // ========== 添加收藏 ==========
  function addCollection() {
    var url = $('#coll-add-url').value.trim();
    if (!url) { toast('请输入歌单链接', 'error'); return; }

    var btn = $('#coll-add-confirm');
    btn.disabled = true;
    btn.textContent = '解析中…';

    api('/api/collections', { method: 'POST', body: { url: url } }).then(function() {
      toast('收藏成功', 'success');
      closeModal($('#coll-add-modal'));
      loadList();
    }).catch(function(err) {
      toast('收藏失败: ' + err.message, 'error');
    }).finally(function() {
      btn.disabled = false;
      btn.textContent = '添加';
    });
  }

  // ========== 刷新歌单 ==========
  function refreshOne(id, callback) {
    api('/api/collections/' + id + '/refresh', { method: 'POST' }).then(function(resp) {
      toast(resp.message || '刷新成功', 'success');
      if (callback) callback();
    }).catch(function(err) {
      toast('刷新失败: ' + err.message, 'error');
    });
  }

  // 弹窗内单曲下载：直连 /api/download 进队列，按钮短暂打勾反馈（不切面板）
  function submitOneDownload(song, btn) {
    if (!song || !btn || btn.disabled) return;
    btn.disabled = true;
    btn.title = '提交中…';
    api('/api/download', {
      method: 'POST',
      body: { title: song.title, artist: song.artist || '', platform: song.platform || '',
              song_id: String(song.song_id || ''), duration: song.duration || 0 }
    }).then(function() {
      btn.innerHTML = '<i data-lucide="check"></i>';
      lucide.createIcons({ root: btn.parentElement || btn });
      btn.title = '已加入下载队列';
      btn.disabled = false;
      toast('已加入下载队列：' + (song.title || ''), 'success');
      setTimeout(function() {
        btn.innerHTML = '<i data-lucide="download"></i>';
        lucide.createIcons({ root: btn.parentElement || btn });
        btn.title = '下载这首';
      }, 2000);
    }).catch(function(err) {
      btn.disabled = false;
      btn.title = '下载这首';
      toast('提交失败: ' + ((err && err.message) || ''), 'error');
    });
  }

  // ========== 查看详情 ==========
  var collDetail = { tracks: [] };

  function showDetail(id) {
    api('/api/collections/' + id).then(function(data) {
      if (!data) { toast('歌单不存在', 'error'); return; }

      $('#coll-detail-title').textContent = data.name;
      $('#coll-detail-refresh').dataset.id = id;
      $('#coll-detail-download').dataset.id = id;

      var info = $('#coll-detail-info');
      var plLabels = { netease: '网易云', qqmusic: 'QQ音乐' };
      info.innerHTML =
        '<span class="plat-badge plat-' + escAttr(data.platform) + '">' + escHtml(plLabels[data.platform] || data.platform) + '</span>' +
        '<span>' + data.song_count + ' 首</span>' +
        '<span>创建: ' + data.created_at + '</span>' +
        '<span>刷新: ' + (data.refreshed_at || '未刷新') + '</span>';

      var tracks = $('#coll-detail-tracks');
      var filter = $('#coll-detail-filter');
      filter.hidden = !(data.tracks && data.tracks.length > 8);
      filter.value = '';
      collDetail.tracks = data.tracks || [];

      if (!collDetail.tracks.length) {
        tracks.innerHTML = '<div class="coll-tracks-empty">暂无歌曲，请点击刷新</div>';
      } else {
        tracks.innerHTML = '<div class="ap-list">' +
          collDetail.tracks.map(function(t, i) {
            return '<div class="ap-row" data-idx="' + i + '">' +
              '<span class="ap-idx">' + (i + 1) + '</span>' +
              '<div class="ap-main">' +
                '<span class="ap-t" title="' + escAttr(t.title) + '">' + escHtml(t.title) + '</span>' +
                '<span class="ap-sub">' + escHtml(t.artist || '') + (t.album ? ' · ' + escHtml(t.album) : '') + '</span>' +
              '</div>' +
              '<button class="btn btn-secondary btn-xs ap-play" data-i="' + i + '" title="试听"><i data-lucide="play"></i></button>' +
              '<button class="btn btn-secondary btn-xs ap-dl" data-i="' + i + '" title="下载这首"><i data-lucide="download"></i></button>' +
            '</div>';
          }).join('') + '</div>';
        lucide.createIcons({ root: tracks });
        tracks.querySelectorAll('.ap-play').forEach(function(btn) {
          btn.addEventListener('click', function(e) {
            e.stopPropagation();
            if (window.AudioPlayer) AudioPlayer.playList(collDetail.tracks, parseInt(this.dataset.i, 10));
          });
        });
        tracks.querySelectorAll('.ap-dl').forEach(function(btn) {
          btn.addEventListener('click', function(e) {
            e.stopPropagation();
            submitOneDownload(collDetail.tracks[parseInt(this.dataset.i, 10)], this);
          });
        });
        tracks.querySelectorAll('.ap-row').forEach(function(row) {
          row.addEventListener('dblclick', function() {
            if (window.AudioPlayer) AudioPlayer.playList(collDetail.tracks, parseInt(this.dataset.idx, 10));
          });
        });
      }

      openModal($('#coll-detail-modal'), $('#coll-detail-close'));
    }).catch(function(err) {
      toast('加载失败: ' + err.message, 'error');
    });
  }

  // 歌单内过滤（与账号歌单详情页同交互：Esc 先清词）
  function bindCollDetailFilter() {
    var filter = $('#coll-detail-filter');
    if (!filter) return;
    filter.addEventListener('input', function() {
      var q = this.value.trim().toLowerCase();
      var rows = $('#coll-detail-tracks').querySelectorAll('.ap-row');
      var shown = 0;
      rows.forEach(function(row) {
        var i = parseInt(row.dataset.idx, 10);
        var t = collDetail.tracks[i] || {};
        var hay = (t.title + ' ' + (t.artist || '') + ' ' + (t.album || '')).toLowerCase();
        row.hidden = !!q && hay.indexOf(q) < 0;
        if (!row.hidden) shown++;
      });
      var empty = $('#coll-detail-tracks .coll-tracks-empty');
      if (empty) empty.remove();
      if (q && !shown && rows.length) {
        var el = document.createElement('div');
        el.className = 'coll-tracks-empty';
        el.textContent = '没有匹配「' + this.value.trim() + '」的歌曲';
        $('#coll-detail-tracks').appendChild(el);
      }
    });
    filter.addEventListener('keydown', function(e) {
      if (e.key !== 'Escape' || e.isComposing || e.keyCode === 229) return;
      if (this.value) { this.value = ''; this.dispatchEvent(new Event('input')); e.stopPropagation(); }
    });
  }

  // ========== 下载全部 ==========
  // 直连 POST /api/download 把整单塞进下载队列（并发 5），不再走「切到音乐页渲染卡片
  // 再 setTimeout 逐个模拟点按钮」的老链路——按钮渲染时机不稳，几百首必丢。
  function downloadCollection(id) {
    api('/api/collections/' + id).then(function(data) {
      if (!data.tracks || data.tracks.length === 0) {
        toast('歌单中没有歌曲，请先刷新', 'warning');
        return;
      }

      var tracks = data.tracks;
      var total = tracks.length;
      var btn = $('#coll-detail-download');
      if (btn) { btn.disabled = true; }

      var ok = 0, fail = 0, next = 0;
      var CONCURRENCY = 5;

      function finish() {
        if (btn) { btn.disabled = false; btn.innerHTML = '<i data-lucide="download"></i>下载全部'; lucide.createIcons({ root: btn.parentElement || btn }); }
        toast('已提交 ' + ok + '/' + total + ' 首到下载队列' + (fail ? '（' + fail + ' 首提交失败，可重试）' : ''),
              fail ? 'warning' : 'success');
        closeModal($('#coll-detail-modal'));
        var nav = $('.nav-item[data-tab="downloads"]');
        if (nav) nav.click();   // 下载进度在队列页看
      }

      function worker() {
        if (next >= total) return;
        var t = tracks[next++];
        api('/api/download', {
          method: 'POST',
          body: { title: t.title, artist: t.artist || '', platform: t.platform || '',
                  song_id: String(t.song_id || ''), duration: t.duration || 0 }
        }).then(function() { ok++; })
          .catch(function() { fail++; })
          .finally(function() {
            if (btn && (ok + fail) % 10 === 0) btn.textContent = '提交中 ' + (ok + fail) + '/' + total;
            if (ok + fail >= total) { finish(); } else { worker(); }
          });
      }
      for (var i = 0; i < Math.min(CONCURRENCY, total); i++) worker();
    }).catch(function(err) {
      toast('下载失败: ' + err.message, 'error');
    });
  }

  // ========== 账号歌单（登录后自动出现，只读展示）==========
  // 数据源：GET /api/netease/playlists、GET /api/kugou/playlists（列表不展开曲目）
  //        GET /api/{platform}/playlists/{id}/tracks（点开才拉曲目，避免大歌单卡住）
  // 按 2026-12-06 的约定，这里**不做下载按钮**：批量下缺歌走 scripts/*_account_sync.py。
  var ACCT_PLATFORMS = [
    { key: 'netease', label: '网易云', listApi: '/api/netease/playlists',
      trackApi: '/api/netease/playlists/', script: 'netease_account_sync.py' },
    { key: 'kugou', label: '酷狗', listApi: '/api/kugou/playlists',
      trackApi: '/api/kugou/playlists/', script: 'kugou_account_sync.py' }
  ];

  // ===== 隐藏歌单（点眼睛藏起，不下载；列表顶部「已隐藏」可恢复）=====
  // 键格式「平台:歌单ID」，与后端 /api/playlists/hidden 约定一致。
  var hiddenKeys = [];
  var hiddenLabels = {};   // key -> {name, pf} 供恢复面板显示名字
  var acctPlaylistCache = {}; // 平台 -> 最近一次已取回的完整歌单列表，隐藏/恢复只重绘不重拉接口
  var acctPlaylistError = {}; // 平台 -> 上次读取失败的原因（如酷狗登录态失效），失败时直接展示
  var acctTrackCache = new Map(); // 平台+歌单 ID -> 本次运行期已加载曲目，重复打开直接复用
  var acctLoadSeq = 0;

  function hideKey(pfKey, pl) { return pfKey + ':' + String(pl.id || ''); }

  function loadHidden() {
    return api('/api/playlists/hidden').then(function (d) {
      hiddenKeys = (d && Array.isArray(d.ids)) ? d.ids.slice() : [];
      return hiddenKeys;
    }).catch(function () { hiddenKeys = []; return hiddenKeys; });
  }

  function saveHidden() {
    return api('/api/playlists/hidden', {
      method: 'POST', body: { ids: hiddenKeys }
    }).then(function (d) {
      if (d && Array.isArray(d.ids)) hiddenKeys = d.ids.slice();
    });
  }

  function hideOne(pf, pl) {
    var key = hideKey(pf.key, pl);
    if (hiddenKeys.indexOf(key) < 0) hiddenKeys.push(key);
    hiddenLabels[key] = { name: pl.name || '(未命名)', pf: pf.key, label: pf.label };
    saveHidden().then(function () {
      toast('已隐藏「' + (pl.name || '') + '」，可点列表顶部「已隐藏」恢复', 'success');
      renderAcctFromCache();
    }).catch(function (e) { toast('隐藏失败: ' + (e && e.message || ''), 'error'); });
  }

  function unhideOne(key) {
    hiddenKeys = hiddenKeys.filter(function (k) { return k !== key; });
    saveHidden().then(function () {
      toast('已恢复显示', 'success');
      renderAcctFromCache();
    }).catch(function (e) { toast('恢复失败: ' + (e && e.message || ''), 'error'); });
  }

  function renderHiddenPanel() {
    var list = $('#acct-hidden-list');
    var nEl = $('#acct-hidden-n');
    if (!list) return;
    if (nEl) nEl.textContent = hiddenKeys.length;
    if (!hiddenKeys.length) {
      list.innerHTML = '<div class="status-msg">还没有隐藏任何歌单</div>';
      return;
    }
    list.innerHTML = hiddenKeys.map(function (key, i) {
      var meta = hiddenLabels[key] || {};
      var name = meta.name || key.split(':').slice(1).join(':') || key;
      var label = meta.label || (key.split(':')[0] === 'netease' ? '网易云' :
                                 key.split(':')[0] === 'kugou' ? '酷狗' : key.split(':')[0]);
      return '<div class="acct-hidden-row">' +
        '<span class="plat-badge plat-' + escAttr(meta.pf || key.split(':')[0]) + '">' + escHtml(label) + '</span>' +
        '<span class="acct-hidden-name">' + escHtml(name) + '</span>' +
        '<button class="btn btn-secondary btn-xs acct-unhide" data-idx="' + i + '" title="恢复显示">恢复</button>' +
        '</div>';
    }).join('');
    list.querySelectorAll('.acct-unhide').forEach(function (btn) {
      btn.addEventListener('click', function () {
        unhideOne(hiddenKeys[parseInt(this.dataset.idx, 10)]);
      });
    });
  }

  function loadAcct() {
    var section = $('#acct-section');
    var grids = $('#acct-grids');
    if (!section || !grids) return;
    grids.innerHTML = '';
    // 先读隐藏清单，再并行拉各平台歌单；隐藏面板也同步刷新。
    loadHidden().then(function () { renderHiddenPanel(); loadAcctPlatforms(section, grids); });
  }

  function loadAcctPlatforms(section, grids) {
    var seq = ++acctLoadSeq;
    // 首次打开/手动刷新才请求平台接口；两个平台并发取数，统一渲染，
    // 避免隐藏/恢复时重拉整份歌单，且旧请求不能覆盖更新后的结果。
    var hasResolvedCache = ACCT_PLATFORMS.every(function (pf) {
      return Array.isArray(acctPlaylistCache[pf.key]) || acctPlaylistCache[pf.key] === null;
    });
    if (hasResolvedCache) {
      renderAcctFromCache(section, grids);
      return;
    }
    if (section && grids) {
      section.hidden = false;
      grids.innerHTML = '<div class="status-msg">正在读取账号歌单…</div>';
    }
    Promise.all(ACCT_PLATFORMS.map(function (pf) {
      return api(pf.listApi + '?tracks=false').then(function (d) {
        return { pf: pf, data: d };
      }).catch(function () { return { pf: pf, data: null }; });
    })).then(function (results) {
      if (seq !== acctLoadSeq) return;
      results.forEach(function (r) {
        if (r.data && r.data.success) {
          acctPlaylistCache[r.pf.key] = r.data.playlists || [];
          acctPlaylistError[r.pf.key] = '';
        } else {
          acctPlaylistCache[r.pf.key] = null;
          acctPlaylistError[r.pf.key] = (r.data && (r.data.error || r.data.error_code)) || '';
        }
      });
      renderAcctFromCache(section, grids);
    });
  }

  function renderAcctFromCache(section, grids) {
    section = section || $('#acct-section');
    grids = grids || $('#acct-grids');
    if (!section || !grids) return;
    grids.innerHTML = '';
    var shown = 0;
    var hasPlaylists = false;
    ACCT_PLATFORMS.forEach(function (pf) {
      var list = acctPlaylistCache[pf.key];
      if (list === null) {
        shown++;
        var failedBox = document.createElement('div');
        failedBox.className = 'acct-group';
        failedBox.innerHTML = '<div class="acct-group-head"><span class="plat-badge plat-' +
          pf.key + '">' + escHtml(pf.label) + '</span><span>账号里的歌单</span></div>';
        var failedMsg = document.createElement('div');
        failedMsg.className = 'status-msg';
        var errMsg = acctPlaylistError[pf.key];
        failedMsg.textContent = errMsg
          ? ('读取失败：' + errMsg)
          : '读取失败，点右上角「刷新」重试；多次失败请检查网络或平台登录状态';
        failedBox.appendChild(failedMsg);
        grids.appendChild(failedBox);
        return;
      }
      if (!Array.isArray(list)) return;
      shown++;
      if (list.length > 0) hasPlaylists = true;
      var box = document.createElement('div');
      box.className = 'acct-group';
      box.innerHTML =
        '<div class="acct-group-head"><span class="plat-badge plat-' + pf.key + '">' +
          escHtml(pf.label) + '</span><span>账号里的歌单</span></div>';
      grids.appendChild(box);
      var visible = [];
      list.forEach(function (p) {
        var key = hideKey(pf.key, p);
        hiddenLabels[key] = { name: p.name || '(未命名)', pf: pf.key, label: pf.label };
        if (hiddenKeys.indexOf(key) < 0) visible.push(p);
      });
      if (!list.length || !visible.length) {
        var em = document.createElement('div');
        em.className = 'status-msg';
        em.textContent = !list.length ? '账号里没有歌单' :
          '这个平台的歌单都已隐藏（点列表顶部「已隐藏」恢复）';
        box.appendChild(em);
        return;
      }
      var wrap = document.createElement('div');
      wrap.className = 'acct-list';
      wrap.innerHTML = visible.map(function (p, i) {
        var initial = (String(p.name || '?')[0] || '?').toUpperCase();
        var cnt = p.track_count || (p.songs ? p.songs.length : 0) || 0;
        return '<div class="coll-card acct-card" data-pf="' + pf.key +
          '" data-idx="' + i + '">' +
          '<span class="coll-avatar plat-' + pf.key + '" aria-hidden="true">' + escHtml(initial) + '</span>' +
          '<div class="coll-body"><div class="coll-name">' + escHtml(p.name || '(未命名)') + '</div>' +
          '<div class="coll-meta"><span>' + cnt + ' 首</span>' +
          (p.liked ? '<span class="acct-liked">收藏</span>' : '') + '</div></div>' +
          '<div class="coll-actions">' +
          '<button class="btn btn-secondary btn-xs acct-view" title="查看曲目"><i data-lucide="eye"></i></button>' +
          '<button class="btn btn-secondary btn-xs acct-hide" title="隐藏这个歌单"><i data-lucide="eye-off"></i></button>' +
          '</div></div>';
      }).join('');
      box.appendChild(wrap);
      if (window.lucide) lucide.createIcons({ root: box });
      wrap.querySelectorAll('.acct-card').forEach(function (card) {
        var idx = parseInt(card.dataset.idx, 10);
        card.addEventListener('click', function (e) {
          if (e.target.closest('button')) return;
          openAcctDetail(pf, visible[idx]);
        });
        var vb = card.querySelector('.acct-view');
        if (vb) vb.addEventListener('click', function (e) {
          e.stopPropagation(); openAcctDetail(pf, visible[idx]);
        });
        var hb = card.querySelector('.acct-hide');
        if (hb) hb.addEventListener('click', function (e) {
          e.stopPropagation(); hideOne(pf, visible[idx]);
        });
        card.addEventListener('contextmenu', function (e) {
          var pl = visible[idx];
          uiContextMenu(e, [
            { label: '查看曲目', icon: 'eye', onClick: function() { openAcctDetail(pf, pl); } },
            { label: '隐藏这个歌单', icon: 'eye-off', onClick: function() { hideOne(pf, pl); } }
          ]);
        });
      });
    });
    acctHasPlaylists = hasPlaylists;
    acctLoaded = true;
    section.hidden = !shown;
    renderHiddenPanel();
    syncCollEmpty();
  }

  // 账号歌单详情：曲目列表 + 勾选下载 + 逐首试听
  // 大歌单（实测「我喜欢」2731 首）不能一次渲染完 —— 分块 150 行 +「加载更多」。
  // 勾选状态存内存 Set，不靠 DOM，否则追渲染/翻页会丢选择。
  var ACCT_PAGE = 150;
  var _acctListScroll = 0;
  var acct = { pl: null, pf: null, songs: [], shown: 0, sel: new Set(), task: null, timer: null, trackKey: null, filter: '', view: null };

  function selKey(t, i) {
    return (t.platform || '') + ':' + (t.id || t.song_id || '') + ':' + (t.title || '') + ':' + i;
  }

  function showAcctView(detail) {
    var list = $('#coll-view-list'), dv = $('#coll-view-detail');
    var host = document.querySelector('.content');
    var entering = !!(detail && dv && dv.hidden);
    if (entering && host) _acctListScroll = host.scrollTop;
    if (list) list.hidden = detail;
    if (dv) dv.hidden = !detail;
    // 真正滚动容器是 .content：进详情回顶，返回列表恢复离开前的位置
    if (host) host.scrollTop = detail ? 0 : _acctListScroll;
  }

  function closeAcctDetail() {
    showAcctView(false);
    // 不停止播放：底栏是全局的，返回列表后继续听
    acct.pl = null;
    acct.trackKey = null;
  }

  function openAcctDetail(pf, pl) {
    var dv = $('#coll-view-detail');
    var title = $('#acct-detail-title');
    var info = $('#acct-detail-info');
    var tracks = $('#acct-detail-tracks');
    if (!dv) return;
    title.textContent = pl.name || '(未命名)';
    // topline 只放平台徽标 + 曲目数；工具按钮已移入下方吸顶工具栏
    info.innerHTML = '<span class="plat-badge plat-' + pf.key + '">' + escHtml(pf.label) +
      '</span><span id="acct-count">载入中…</span>';
    var filterEl = $('#acct-filter');
    if (filterEl) filterEl.value = '';
    tracks.innerHTML = '<div class="status-msg"><span class="spinner"></span> 加载曲目中…</div>';
    showAcctView(true);

    acct.pl = pl; acct.pf = pf; acct.songs = []; acct.shown = 0; acct.sel = new Set();
    acct.filter = ''; acct.view = null;
    acct.task = null;
    if (acct.timer) { clearInterval(acct.timer); acct.timer = null; }
    bindAcctDetail();

    var rawId = String(pl.id || '');
    var id = encodeURIComponent(rawId);
    if (!id) {
      tracks.innerHTML = '<div class="coll-tracks-empty">这个歌单没有可用 ID，打不开曲目</div>';
      return;
    }
    var cacheKey = pf.key + ':' + rawId;
    acct.trackKey = cacheKey;
    if (acctTrackCache.has(cacheKey)) {
      acct.songs = acctTrackCache.get(cacheKey).slice();
      setTxtSafe('#acct-count', acct.songs.length + ' 首（歌单报 ' + (pl.track_count || 0) + '）');
      renderMore();   // 空歌单/过滤无匹配的空态都在 renderMore 里统一处理
      return;
    }
    api(pf.trackApi + id + '/tracks').then(function (d) {
      if (!d || !d.success) {
        if (acct.trackKey !== cacheKey) return;
        tracks.innerHTML = '<div class="status-msg error">' +
          escHtml((d && (d.error || d.error_code)) || '读取失败') + '</div>';
        return;
      }
      var raw = d.songs || d.tracks || [];
      // 统一字段名（酷狗给 id/duration_ms，网易云同构），播放器与后端都吃这套
      var songs = raw.map(function (s) {
        return {
          title: s.title || s.name || '',
          artist: s.artist || '',
          album: s.album || '',
          platform: s.platform || pf.key,
          song_id: String(s.id || s.song_id || ''),
          duration: Math.round((s.duration_ms || 0) / 1000)
        };
      });
      if (acct.trackKey !== cacheKey) return;
      acctTrackCache.set(cacheKey, songs);
      acct.songs = songs.slice();
      setTxtSafe('#acct-count', acct.songs.length + ' 首（歌单报 ' + (pl.track_count || 0) + '）');
      renderMore();
    }).catch(function (err) {
      if (acct.trackKey !== cacheKey) return;
      tracks.innerHTML = '<div class="status-msg error">加载失败: ' + escHtml(err.message || '') + '</div>';
    });
  }

  function setTxtSafe(sel, t) { var el = $(sel); if (el) el.textContent = t; }
  function onEl(sel, ev, fn) { var el = $(sel); if (el) el.addEventListener(ev, fn); }

  function bindAcctDetail() {
    onEl('#acct-sel-page', 'click', function () {
      // 「本页」跟随当前视图：有过滤词时选的是过滤后已渲染的行
      var total = acct.view ? acct.view.length : acct.songs.length;
      for (var j = 0; j < Math.min(acct.shown, total); j++) {
        var i = acct.view ? acct.view[j] : j;
        acct.sel.add(selKey(acct.songs[i], i));
      }
      syncChecks(); updateSelCount();
    });
    onEl('#acct-sel-clear', 'click', function () { acct.sel.clear(); syncChecks(); updateSelCount(); });
    onEl('#acct-sel-missing', 'click', selectMissing);
    onEl('#acct-dl-btn', 'click', downloadSelected);
    onEl('#acct-filter', 'input', function () { applyFilter(this.value); });
  }

  // ===== 前端过滤：只筛已加载的曲目，纯本地不打接口 =====
  // acct.view = 过滤后的原下标数组；null 表示不过滤（全量）。
  // 勾选集合 sel 存的仍是「原下标」selKey 键（见 selKey()），过滤只影响展示，
  // 勾选/只选缺的/下载选中三条链路一概不动。
  function applyFilter(q) {
    acct.filter = String(q || '');
    var nq = acct.filter.trim().toLowerCase();
    if (!nq) {
      acct.view = null;
    } else {
      acct.view = [];
      for (var i = 0; i < acct.songs.length; i++) {
        var s = acct.songs[i];
        var hay = (s.title || '') + '\n' + (s.artist || '') + '\n' + (s.album || '');
        if (hay.toLowerCase().indexOf(nq) >= 0) acct.view.push(i);
      }
    }
    acct.shown = 0;
    var tracks = $('#acct-detail-tracks');
    if (tracks) tracks.innerHTML = '';
    renderMore();
  }

  // 「只选曲库缺的」复用后端差集（与三个脚本同一套判据），不在前端再写一遍规则
  function selectMissing() {
    if (!acct.songs.length) return;
    setTxtSafe('#acct-dl-hint', '正在比对曲库…');
    api('/api/account/missing', {
      method: 'POST',
      body: { platform: (acct.pf && acct.pf.key) || '', songs: acct.songs }
    }).then(function (r) {
      // 后端返回的是下标数组；勾选集合里存的是 selKey 键（见 selKey()）。
      // 2026-12-31 修：这里曾直接把下标塞进 Set，导致 syncChecks 全不勾、
      // downloadSelected 也筛不出曲目 → 点「下载选中」静默无反应。
      var idxs = (r && r.missing_indices) || [];
      acct.sel = new Set();
      idxs.forEach(function (i) {
        var s = acct.songs[i];
        if (s) acct.sel.add(selKey(s, i));
      });
      syncChecks(); updateSelCount();
      setTxtSafe('#acct-dl-hint', '曲库缺 ' + acct.sel.size + ' 首，已选中' +
        (r && typeof r.have_count === 'number' ? '（曲库 ' + r.have_count + ' 首）' : ''));
    }).catch(function (e) {
      setTxtSafe('#acct-dl-hint', '比对曲库失败: ' + (e && e.message || ''));
    });
  }

  // 时长统一 mm:ss（原来 Math.round(秒/60)+'分' 会把 3:50 显示成「4分」）
  function fmtMMSS(sec) {
    sec = Math.round(sec || 0);
    if (!sec) return '';
    var m = Math.floor(sec / 60), s = sec % 60;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }

  function renderMore() {
    var tracks = $('#acct-detail-tracks');
    if (!tracks) return;
    var total = acct.view ? acct.view.length : acct.songs.length;
    function idxAt(j) { return acct.view ? acct.view[j] : j; }
    if (!acct.shown) {
      if (!total) {
        tracks.innerHTML = acct.view
          ? '<div class="coll-tracks-empty">没有匹配「' + escHtml(acct.filter) + '」的歌曲</div>'
          : '<div class="coll-tracks-empty">曲目为空</div>';
        return;
      }
      tracks.innerHTML = '<div class="ap-list" id="ap-list"></div>' +
        '<div class="ap-more"><button class="btn btn-secondary btn-sm" id="acct-more"><i data-lucide="chevron-down"></i>继续加载</button></div>';
      lucide.createIcons({ root: tracks });
      onEl('#acct-more', 'click', renderMore);
    }
    var list = $('#ap-list');
    var slice = [];
    for (var j = acct.shown; j < Math.min(acct.shown + ACCT_PAGE, total); j++) {
      slice.push(idxAt(j));
    }
    slice.forEach(function (i) {
      var s = acct.songs[i];
      var row = document.createElement('div');
      row.className = 'ap-row';
      row.dataset.idx = i;   // audio-player.highlightRow 按 data-idx 找正在播的行
      row.innerHTML =
        '<input type="checkbox" class="ap-chk" data-i="' + i + '"' + (acct.sel.has(selKey(s, i)) ? ' checked' : '') + '>' +
        '<span class="ap-idx">' + (i + 1) + '</span>' +
        '<div class="ap-main">' +
          '<span class="ap-t" title="' + escAttr(s.title) + '">' + escHtml(s.title || '(无名)') + '</span>' +
          '<span class="ap-sub">' + escHtml(s.artist || '') + (s.album ? ' · ' + escHtml(s.album) : '') + '</span>' +
        '</div>' +
        '<span class="ap-d">' + fmtMMSS(s.duration) + '</span>' +
        '<button class="btn btn-secondary btn-xs ap-play" data-i="' + i + '" title="试听"><i data-lucide="play"></i></button>';
      list.appendChild(row);
      row.querySelector('.ap-chk').addEventListener('change', function () {
        var k = selKey(acct.songs[i], i);
        if (this.checked) acct.sel.add(k); else acct.sel.delete(k);
        updateSelCount();
      });
      row.querySelector('.ap-play').addEventListener('click', function (e) {
        e.stopPropagation();
        if (window.AudioPlayer) AudioPlayer.playList(acct.songs, i);
      });
      row.addEventListener('dblclick', function () {
        if (window.AudioPlayer) AudioPlayer.playList(acct.songs, i);
      });
    });
    acct.shown += slice.length;
    var more = $('#acct-more');
    if (more) {
      if (acct.shown < total) {
        more.hidden = false;
        more.innerHTML = '<i data-lucide="chevron-down"></i>再加载 ' +
          Math.min(ACCT_PAGE, total - acct.shown) +
          ' 行（已显示 ' + acct.shown + ' / ' + total + '）';
        lucide.createIcons({ root: more.parentNode || more });
      } else {
        more.hidden = true;
      }
    }
    updateSelCount();
  }

  function syncChecks() {
    document.querySelectorAll('.ap-chk').forEach(function (c) {
      var i = parseInt(c.dataset.i, 10);
      c.checked = acct.sel.has(selKey(acct.songs[i], i));
    });
  }

  function updateSelCount() {
    var n = acct.sel.size;
    setTxtSafe('#acct-sel-n', String(n));
    var b = $('#acct-dl-btn');
    if (b) b.disabled = !n;
  }

  function downloadSelected() {
    if (!acct.sel.size) return;
    var picked = [];
    acct.songs.forEach(function (s, i) { if (acct.sel.has(selKey(s, i))) picked.push(s); });
    if (!picked.length) {
      // 不再静默 return：选中数 > 0 却一首没筛出来说明勾选状态和曲目对不上
      setTxtSafe('#acct-dl-hint', '选中的曲目没对上，请重新勾选或再点一次「只选曲库缺的」');
      return;
    }
    setTxtSafe('#acct-dl-hint', '提交 ' + picked.length + ' 首…');
    api('/api/account/download', {
      method: 'POST',
      body: { platform: (acct.pf && acct.pf.key) || '', songs: picked, skip_existing: true, batch_size: 5 }
    }).then(function (r) {
      if (!r.task_id) { setTxtSafe('#acct-dl-hint', r.message || '没有需要下载的'); return; }
      acct.task = r;
      toast('已入队 ' + r.total + ' 首' + (r.skipped ? '，跳过已有 ' + r.skipped + ' 首' : ''), 'success');
      setTxtSafe('#acct-dl-hint', '下载中 0/' + r.total);
      if (acct.timer) clearInterval(acct.timer);
      acct.timer = setInterval(pollAcctBatch, 2000);
      pollAcctBatch();
    }).catch(function (e) {
      setTxtSafe('#acct-dl-hint', '入队失败: ' + (e && e.message || ''));
    });
  }

  function pollAcctBatch() {
    if (!acct.task || !acct.task.task_id) return;
    api('/api/playlist/batch/' + acct.task.task_id).then(function (info) {
      var done = info.completed || 0, fail = info.failed || 0, tot = info.total || 0;
      setTxtSafe('#acct-dl-hint', '下载中 ' + done + '/' + tot + (fail ? '（失败 ' + fail + '）' : ''));
      if (info.status === 'done' || info.status === 'cancelled') {
        clearInterval(acct.timer); acct.timer = null;
        setTxtSafe('#acct-dl-hint', (info.status === 'done' ? '完成 ' : '已停止 ') +
          done + '/' + tot + (fail ? '，失败 ' + fail : ''));
      }
    }).catch(function () { /* 瞬时失败下一轮再试 */ });
  }

  // ========== tab 切换时初始化 ==========
  // 监听 nav 点击，切换到此 tab 时渲染
  document.addEventListener('DOMContentLoaded', function() {
    // 观察侧边栏点击：进入「我的歌单」重建列表；离开时若在二级详情页则复位，
    // 下次进来回到列表页（播放条是全局的，不受影响）
    $$('.nav-item').forEach(function(item) {
      item.addEventListener('click', function() {
        if (item.dataset.tab === 'collections') {
          setTimeout(init, 50);
        } else {
          var dv = $('#coll-view-detail');
          if (dv && !dv.hidden) closeAcctDetail();
        }
      });
    });
  });

  // 外部也可直接调
  window.initCollections = init;

  // 模块加载时自动尝试初始化（如果已经是活跃 tab）
  setTimeout(function() {
    if ($('#panel-collections') && $('#panel-collections').classList.contains('active')) {
      init();
    }
  }, 100);

})();
