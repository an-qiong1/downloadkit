// ========== 歌单收藏模块 ==========

(function() {
  'use strict';

  var container, listEl, loadingEl, emptyEl;

  // 初始化
  function init() {
    container = $('#collections-app');
    if (!container) return;
    render();
  }

  function render() {
    container.innerHTML =
      '<div class="coll-head">' +
        '<h3 class="coll-head-title">收藏歌单</h3>' +
        '<button class="btn btn-primary" id="coll-add-btn"><i data-lucide="plus"></i>添加收藏</button>' +
      '</div>' +
      '<div id="coll-loading" class="status-msg" style="display:none"><span class="spinner"></span> 加载中…</div>' +
      '<div id="coll-empty" class="status-msg" style="display:none">还没有收藏的歌单，点击右上角添加</div>' +
      '<div id="coll-list"></div>' +
      // 添加弹窗
      '<div class="modal-overlay" id="coll-add-modal" style="display:none">' +
        '<div class="modal-box">' +
          '<h3 class="modal-title">添加收藏歌单</h3>' +
          '<p class="modal-hint">粘贴歌单链接，系统将自动解析并获取名称</p>' +
          '<input id="coll-add-url" class="search-input modal-input" type="text" placeholder="例如: https://music.163.com/playlist?id=...">' +
          '<div class="modal-footer">' +
            '<button class="btn btn-secondary" id="coll-add-cancel">取消</button>' +
            '<button class="btn btn-primary" id="coll-add-confirm">添加</button>' +
          '</div>' +
        '</div>' +
      '</div>' +
      // 详情弹窗
      '<div class="modal-overlay" id="coll-detail-modal" style="display:none">' +
        '<div class="modal-box">' +
          '<h3 class="modal-title" id="coll-detail-title"></h3>' +
          '<div id="coll-detail-info" class="modal-hint"></div>' +
          '<div id="coll-detail-tracks" class="modal-tracks"></div>' +
          '<div class="modal-footer">' +
            '<button class="btn btn-secondary" id="coll-detail-refresh"><i data-lucide="refresh-cw"></i>刷新</button>' +
            '<button class="btn btn-primary" id="coll-detail-download"><i data-lucide="download"></i>下载全部</button>' +
            '<button class="btn btn-secondary" id="coll-detail-close">关闭</button>' +
          '</div>' +
        '</div>' +
      '</div>';

    lucide.createIcons({ root: container });
    bindEvents();
    loadList();
  }

  function bindEvents() {
    $('#coll-add-btn').addEventListener('click', function() {
      $('#coll-add-url').value = '';
      $('#coll-add-modal').style.display = 'flex';
      $('#coll-add-url').focus();
    });
    $('#coll-add-cancel').addEventListener('click', function() {
      $('#coll-add-modal').style.display = 'none';
    });
    $('#coll-add-confirm').addEventListener('click', addCollection);
    $('#coll-add-url').addEventListener('keydown', function(e) {
      if (e.key === 'Enter') addCollection();
    });
    $('#coll-detail-close').addEventListener('click', function() {
      $('#coll-detail-modal').style.display = 'none';
    });
    $('#coll-detail-refresh').addEventListener('click', function() {
      var id = parseInt(this.dataset.id);
      if (id) refreshOne(id, function() { loadList(); showDetail(id); });
    });
    $('#coll-detail-download').addEventListener('click', function() {
      var id = parseInt(this.dataset.id);
      if (id) downloadCollection(id);
    });
    // 点击遮罩关闭弹窗
    $$('.modal-overlay').forEach(function(el) {
      el.addEventListener('click', function(e) {
        if (e.target === this) this.style.display = 'none';
      });
    });
  }

  // ========== 加载列表 ==========
  function loadList() {
    var loading = $('#coll-loading');
    var empty = $('#coll-empty');
    var list = $('#coll-list');
    loading.style.display = 'block';
    empty.style.display = 'none';
    list.innerHTML = '';

    api('/api/collections').then(function(data) {
      loading.style.display = 'none';
      if (!data || data.length === 0) {
        empty.style.display = 'block';
        return;
      }
      renderList(data);
    }).catch(function(err) {
      loading.style.display = 'none';
      list.innerHTML = '<div class="status-msg error">加载失败: ' + escHtml(err.message) + '</div>';
    });
  }

  function renderList(collections) {
    var list = $('#coll-list');
    var platformLabels = { netease: '网易云', qqmusic: 'QQ音乐', spotify: 'Spotify' };

    list.innerHTML = collections.map(function(c) {
      var pl = c.platform || 'unknown';
      var label = platformLabels[pl] || pl;
      var refreshed = c.refreshed_at ? c.refreshed_at : '<span style="color:var(--text-secondary)">未刷新</span>';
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

    // 点击卡片 → 查看详情
    list.querySelectorAll('.song-card').forEach(function(card, idx) {
      card.addEventListener('click', function(e) {
        if (e.target.closest('button')) return;
        var id = collections[idx].id;
        showDetail(id);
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
        if (id && await uiConfirm('确定删除这个收藏歌单？')) {
          api('/api/collections/' + id, { method: 'DELETE' }).then(function() {
            toast('已删除', 'success');
            loadList();
          }).catch(function(err) {
            toast('删除失败: ' + err.message, 'error');
          });
        }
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
      $('#coll-add-modal').style.display = 'none';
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

  // ========== 查看详情 ==========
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
      if (!data.tracks || data.tracks.length === 0) {
        tracks.innerHTML = '<div class="coll-tracks-empty">暂无歌曲，请点击刷新</div>';
      } else {
        tracks.innerHTML = '<div class="coll-tracks-title">歌曲列表 (' + data.tracks.length + ' 首)</div>' +
          '<div class="coll-tracks">' +
          data.tracks.map(function(t, i) {
            return '<div class="coll-track">' +
              '<span class="coll-track-idx">' + (i + 1) + '</span>' +
              '<span class="coll-track-title">' + escHtml(t.title) + '</span>' +
              '<span class="coll-track-artist">' + (t.artist ? escHtml(t.artist) : '') + '</span>' +
            '</div>';
          }).join('') + '</div>';
      }

      $('#coll-detail-modal').style.display = 'flex';
    }).catch(function(err) {
      toast('加载失败: ' + err.message, 'error');
    });
  }

  // ========== 下载全部 ==========
  function downloadCollection(id) {
    api('/api/collections/' + id).then(function(data) {
      if (!data.tracks || data.tracks.length === 0) {
        toast('歌单中没有歌曲，请先刷新', 'warning');
        return;
      }

      // 用现有 music 模块的批量下载功能
      // 先把状态设为歌单歌曲
      var songs = data.tracks.map(function(t) {
        return {
          title: t.title,
          artist: t.artist,
          platform: t.platform,
          song_id: t.song_id,
          album: t.album || ''
        };
      });

      state.playlistSongs = null;
      state.songs = songs;

      // 切换到音乐下载面板渲染歌曲列表
      var musicNav = $('.nav-item[data-tab="music"]');
      if (musicNav) musicNav.click();

      // 渲染歌曲
      if (typeof renderResults === 'function') {
        renderResults();
      }

      // 开始逐一下载
      toast('开始下载 ' + songs.length + ' 首歌曲...', 'info');
      songs.forEach(function(s, i) {
        setTimeout(function() {
          var btn = (typeof findDlBtn === 'function')
            ? findDlBtn(s.song_id)
            : document.querySelector('.dl-btn[data-id="' + s.song_id + '"]');
          if (btn && typeof handleDownload === 'function') {
            handleDownload(btn);
          }
        }, i * 500);
      });

      $('#coll-detail-modal').style.display = 'none';
    }).catch(function(err) {
      toast('下载失败: ' + err.message, 'error');
    });
  }

  // ========== tab 切换时初始化 ==========
  // 监听 nav 点击，切换到此 tab 时渲染
  document.addEventListener('DOMContentLoaded', function() {
    // 观察侧边栏点击
    $$('.nav-item[data-tab="collections"]').forEach(function(item) {
      item.addEventListener('click', function() {
        setTimeout(init, 50);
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
