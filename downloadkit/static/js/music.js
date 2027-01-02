// ========== 音乐模块（智能识别） ==========
  // 检测是否为URL
  function isUrl(text) {
    return /^https?:\/\//.test(text) || /^www\./.test(text);
  }
  
  // 从文本中提取URL（支持抖音口令等混合文本）
  function extractUrl(text) {
    // 先检查是否是纯URL
    if (isUrl(text)) return text;
    
    // 尝试从文本中提取URL
    var urlPatterns = [
      /https?:\/\/[^\s]+/,  // http/https链接
      /www\.[^\s]+/,         // www链接
      /v\.douyin\.com\/[^\s]+/,  // 抖音短链接
      /douyin\.com\/[^\s]+/,     // 抖音链接
    ];
    
    for (var i = 0; i < urlPatterns.length; i++) {
      var match = text.match(urlPatterns[i]);
      if (match) {
        // 清理URL末尾的标点符号
        return match[0].replace(/[，。！？、；：""''）】》\s]+$/, '');
      }
    }
    
    return null;
  }
  
  // 从多行文本中提取所有URL
  function extractAllUrls(text) {
    var urls = [];
    var lines = text.split('\n');
    
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i].trim();
      if (!line) continue;
      
      // 尝试从每行中提取URL
      var url = extractUrl(line);
      if (url) {
        urls.push(url);
      }
    }
    
    return urls;
  }
  
  // 检测是否为歌单链接
  function isPlaylistUrl(text) {
    return text.includes('music.163.com/playlist') ||
           text.includes('y.qq.com/n/ryqq/playlist') ||
           text.includes('music.163.com/#/playlist') ||
           text.includes('c6.y.qq.com/base/fcgi-bin') ||
           text.includes('qishui.douyin.com/s/') ||
           text.includes('douyin.com/qishui/') ||
           text.includes('t1.kugou.com/') ||
           text.includes('activity.kugou.com/share/');
  }
  
  // 检测是否为单曲链接
  function isSingleSongUrl(text) {
    // 网易云单曲链接
    if (/music\.163\.com\/(song|#\/song|song\/media\/outer\/url)/.test(text)) return true;
    // QQ音乐单曲链接
    if (/y\.qq\.com\/n\/ryqq\/songDetail/.test(text)) return true;
    // 含有 /song?id= 格式的链接
    if (/\/song\?id=\d+/.test(text)) return true;
    return false;
  }
  
  // 统一输入处理
  $('#music-input').addEventListener('keydown', function(e) { 
    if (e.isComposing || e.keyCode === 229) return;  // 输入法选词中的 Enter 不提交
    if (e.key === 'Enter') handleMusicInput(); 
  });
  $('#music-btn').addEventListener('click', handleMusicInput);
  // 键盘导航：搜索框按 ↓ 进入结果列表首张卡片（无结果则不拦截）。
  $('#music-input').addEventListener('keydown', function(e) {
    if (e.key !== 'ArrowDown') return;
    var cards = $$('#music-results .song-card');
    if (!cards.length) return;
    e.preventDefault();
    cards[0].focus();
  });
  
  // 音乐搜索框清空按钮
  var musicInput = $('#music-input');
  var musicClear = $('#music-clear');
  musicInput.addEventListener('input', function() {
    musicClear.classList.toggle('show', musicInput.value.length > 0);
  });
  musicClear.addEventListener('click', function() {
    musicInput.value = '';
    musicClear.classList.remove('show');
    musicInput.focus();
  });

  function handleMusicInput() {
    var input = $('#music-input').value.trim();
    if (!input) return;

    // 统一入口：视频/图文/网页链接（或多行）自动跳资源页解析；
    // 返回 true 表示已接管，歌名/音乐链接则继续走下面的音乐链路。
    if (typeof window.unifyVideoRedirect === 'function' && window.unifyVideoRedirect()) {
      return;
    }
    
    // 先尝试从输入中提取URL（支持含URL的文本）
    var url = extractUrl(input);
    
    if (url) {
      // 提取到URL，判断是单曲还是歌单
      if (isSingleSongUrl(url)) {
        parseSingleSong(url);
      } else {
        parsePlaylist(url);
      }
    } else {
      // 没有URL，走搜索流程
      doSearch(input);
    }
  }
  
  // 搜索歌曲
  function doSearch(keyword) {
    var btn = $('#music-btn');
    btn.disabled = true;
    
    var st = $('#music-status');
    st.hidden = false;
    st.innerHTML = '<span class="spinner"></span> 搜索中…';
    st.className = 'status-msg';
    $('#music-results').innerHTML = '';
    $('#playlist-preview').classList.remove('show');
    hideBulkBar();
    
    api('/api/search?keyword=' + encodeURIComponent(keyword) + '&count=30').then(function(data) {
      state.songs = data.songs || [];
      // 空结果由 renderResults 渲染空状态卡片；这里把行内状态收掉
      st.hidden = true;
      renderResults();
    }).catch(function(err) {
      st.innerHTML = '搜索失败：' + escHtml(err.message);
      st.className = 'status-msg error';
    }).finally(function() { 
      btn.disabled = false; 
    });
  }
  
  // 解析歌单
  function parsePlaylist(url) {
    state.lastPlaylistUrl = url;
    var btn = $('#music-btn');
    btn.disabled = true;
    
    var st = $('#music-status');
    st.hidden = false;
    st.innerHTML = '<span class="spinner"></span> 正在解析歌单…';
    st.className = 'status-msg';
    $('#music-results').innerHTML = '';
    $('#playlist-preview').classList.remove('show');
    hideBulkBar();
    
    api('/api/playlist', { method: 'POST', body: { url: url } }).then(function(data) {
      state.playlistSongs = data.songs;
      st.hidden = true;
      showPlaylistPreview(data);
    }).catch(function(err) {
      st.innerHTML = '解析失败：' + escHtml(err.message);
      st.className = 'status-msg error';
    }).finally(function() { 
      btn.disabled = false; 
    });
  }
  
  // 解析单曲链接
  function parseSingleSong(url) {
    var btn = $('#music-btn');
    btn.disabled = true;
    
    var st = $('#music-status');
    st.hidden = false;
    st.innerHTML = '<span class="spinner"></span> 正在解析单曲…';
    st.className = 'status-msg';
    $('#music-results').innerHTML = '';
    $('#playlist-preview').classList.remove('show');
    hideBulkBar();
    
    api('/api/song-info', { method: 'POST', body: { url: url } }).then(function(data) {
      st.hidden = true;
      // 平台明确标记不支持（如 QQ 音乐单曲链接无详情接口）：
      // 别渲染成可下载结果，如实提示改用搜索框，避免假成功。
      if (data.song && data.song.unsupported) {
        state.songs = [];
        renderResults();
        toast(data.song.title || '该链接暂不支持解析，请用搜索框输入歌名', 'error');
        return;
      }
      // 将单曲信息渲染为搜索结果，用户可以点击下载
      state.songs = [data.song];
      renderResults();
      toast('解析成功，点击下载按钮下载', 'success');
    }).catch(function(err) {
      st.innerHTML = '解析失败：' + escHtml(err.message);
      st.className = 'status-msg error';
    }).finally(function() { 
      btn.disabled = false; 
    });
  }
  
  // P0-4：按 song_id 找下载按钮。原先批量下载是「每首歌做一次
  // document.querySelector('.dl-btn[data-id=...]')」——1000 首就是 1000 次
  // 全表扫描（实测 19ms，且随列表规模平方增长）。改成 renderResults 时建一张
  // id→按钮 的索引，之后 O(1) 查表（实测 2.4ms）。
  // 按钮若已被别的流程移出 DOM，isConnected 兜住并回退到直接查，不会拿死引用。
  var _dlBtnCache = null;

  function findDlBtn(id) {
    var box = document.getElementById('music-results');
    if (!_dlBtnCache) {
      _dlBtnCache = Object.create(null);
      if (box) {
        box.querySelectorAll('.dl-btn').forEach(function (b) {
          _dlBtnCache[b.dataset.id] = b;
        });
      }
    }
    var cached = _dlBtnCache[id];
    if (cached && !cached.isConnected) {
      cached = null;
      _dlBtnCache[id] = null;
    }
    if (cached) return cached;
    return box ? box.querySelector('.dl-btn[data-id="' + id + '"]') : null;
  }

  // ========== 渲染搜索结果 ==========
  function renderResults() {
    var container = $('#music-results');
    _dlBtnCache = null;   // 容器马上要整段重写，索引作废，首次查时再重建
    
    if (state.songs.length === 0) {
      container.innerHTML =
        '<div class="empty-state">' +
          '<div class="empty-icon"><i data-lucide="music"></i></div>' +
          '<div class="empty-title">未找到相关结果</div>' +
          '<div class="empty-text">换个关键词试试，或检查网络后重新搜索</div>' +
        '</div>';
      lucide.createIcons({ root: container });
      return;
    }
    
    var platLabels = {
      netease: '网易云', qq: 'QQ音乐', qqmusic: 'QQ音乐',
      kugou: '酷狗', migu: '咪咕', kuwo: '酷我', soda: '汽水'
    };

    container.innerHTML = state.songs.map(function(s, i) {
      // 跨平台合并后，一条结果可能对应多个源。这里的 song_id/platform
      // 是「首条来源」，下载就走它；其余来源只作信息展示 + 换源入口。
      var sources = s.sources || [];
      var platList = s.platforms || [s.platform];
      var platText = platList.map(function(p) {
        return platLabels[p] || p;
      }).join(' / ');
      // 同一平台偶尔会返回两条重复结果；对用户有意义的「源」是平台，
      // 所以徽标只按去重后的平台数显示，避免出现「QQ音乐」却写「2 源」。
      var srcBtn = platList.length > 1
        ? '<button class="src-btn" data-action="sources" title="这首歌在 ' +
            platList.length + ' 个平台都有，点这里换源">' + platList.length + ' 源</button>'
        : '';
      return '<div class="song-card" data-id="' + s.song_id + '" data-platform="' + s.platform + '">' +
        '<span class="song-idx">' + (i + 1) + '</span>' +
        '<div class="song-info">' +
          '<div class="song-title" title="' + escAttr(s.title) + '">' + escHtml(s.title) + '</div>' +
          '<div class="song-meta">' + escHtml(s.artist) + (s.album ? ' · ' + escHtml(s.album) : '') + '</div>' +
        '</div>' +
        '<span class="song-plat" title="' + escAttr(platText) + '">' + escHtml(platText) + '</span>' +
        '<div class="song-actions">' +
          srcBtn +
          '<button class="dl-btn" data-action="download" data-id="' + s.song_id + '" data-title="' + escAttr(s.title) + '" data-artist="' + escAttr(s.artist) + '" data-platform="' + s.platform + '" data-duration="' + (s.duration || 0) + '" title="下载"><i data-lucide="download"></i></button>' +
        '</div>' +
      '</div>';
    }).join('');
    
    // 初始化新添加的Lucide图标（收窄到结果容器，避免全文档重建）
    lucide.createIcons({ root: container });
    
    // 绑定卡片点击事件（批量选择）
    $$('.song-card').forEach(function(card) {
      // 键盘导航：↑↓ 在结果卡片间移动，Enter 下载，Space 切换选中，Esc 回搜索框。
      // tabIndex 让卡片可聚焦；焦点环样式见 main.css 的 .song-card:focus-visible。
      card.tabIndex = 0;
      card.addEventListener('keydown', function(e) {
        var cards = $$('#music-results .song-card');
        var idx = cards.indexOf(card);
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          if (idx < cards.length - 1) cards[idx + 1].focus();
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          if (idx > 0) cards[idx - 1].focus();
          else $('#music-input').focus();
        } else if (e.key === 'Enter') {
          e.preventDefault();
          var btn = card.querySelector('.dl-btn');
          if (btn) btn.click();
        } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'a') {
          // 与文件列表一致：Ctrl+A 全选当前结果
          e.preventDefault();
          cards.forEach(function(c) {
            state.selectedSongs[c.dataset.id] = true;
            c.classList.add('selected');
          });
          updateBulkBar();
        } else if (e.key === ' ' || e.key === 'Spacebar') {
          e.preventDefault();
          card.click();
        } else if (e.key === 'Escape') {
          e.preventDefault();
          if (Object.keys(state.selectedSongs).length) hideBulkBar();
          cards.forEach(function(c) { c.classList.remove('selected'); });
          $('#music-input').focus();
        }
      });
      card.addEventListener('click', function(e) {
        if (e.target.closest('.dl-btn')) return;
        var id = card.dataset.id;
        if (state.selectedSongs[id]) { 
          delete state.selectedSongs[id]; 
          card.classList.remove('selected'); 
        } else { 
          state.selectedSongs[id] = true; 
          card.classList.add('selected'); 
        }
        updateBulkBar();
      });
      
      if (state.selectedSongs[card.dataset.id]) {
        card.classList.add('selected');
      }
      
      // 恢复下载状态（仅对音乐面板内的卡片）
      var dlBtn = card.querySelector('.dl-btn');
      if (dlBtn) {
        var task = state.downloading[dlBtn.dataset.id];
        if (task) updateDlBtn(dlBtn, task);
      }
    });
    
    // 绑定下载按钮
    $$('.dl-btn').forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        e.stopPropagation();
        // 下载完成后绿勾就是「打开所在文件夹」的入口，不再重复触发下载。
        if (btn.classList.contains('dl-ok') && btn.dataset.filename
            && typeof openFileDir === 'function') {
          openFileDir(btn.dataset.filename);
          return;
        }
        handleDownload(btn);
      });
    });

    // 绑定「N 源」：弹出来源列表，点哪条就用哪个平台下载
    $$('.src-btn').forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        e.stopPropagation();
        var card = btn.closest('.song-card');
        var id = card && card.dataset.id;
        var song = state.songs.filter(function(x) { return x.song_id === id; })[0];
        if (song) showSourcePicker(song);
      });
    });
  }

  // ========== 换源选择（跨平台合并后的一条结果有多个来源） ==========
  function showSourcePicker(song) {
    var sources = song.sources || [];
    var platLabels = {
      netease: '网易云', qq: 'QQ音乐', qqmusic: 'QQ音乐',
      kugou: '酷狗', migu: '咪咕', kuwo: '酷我', soda: '汽水'
    };
    // 每个平台取第一条来源：同一平台内的重复条目对用户不可区分，不重复列出。
    var choices = [];
    var seenPlatform = {};
    sources.forEach(function(src) {
      if (!src || !src.platform || seenPlatform[src.platform]) return;
      seenPlatform[src.platform] = true;
      choices.push(src);
    });
    if (choices.length <= 1) return;

    var mask = document.createElement('div');
    mask.className = 'ui-modal-mask';
    var box = document.createElement('div');
    box.className = 'ui-modal source-picker';
    box.setAttribute('role', 'dialog');
    box.setAttribute('aria-modal', 'true');
    box.setAttribute('aria-label', '选择下载来源');

    var title = document.createElement('div');
    title.className = 'ui-modal-title';
    title.textContent = '选择下载来源';
    var songLine = document.createElement('div');
    songLine.className = 'source-picker-song';
    songLine.textContent = '《' + song.title + '》' + (song.artist ? ' · ' + song.artist : '');
    var hint = document.createElement('div');
    hint.className = 'source-picker-hint';
    hint.textContent = '同一首歌在这些平台都有，选一个来源开始下载：';
    var list = document.createElement('div');
    list.className = 'source-picker-list';

    var focusables = [];
    choices.forEach(function(src, i) {
      var opt = document.createElement('button');
      opt.type = 'button';
      opt.className = 'source-option';
      opt.dataset.platform = src.platform;
      opt.dataset.songId = src.song_id;
      var main = document.createElement('span');
      main.className = 'source-option-main';
      var name = document.createElement('span');
      name.className = 'source-option-name';
      name.textContent = platLabels[src.platform] || src.platform;
      main.appendChild(name);
      if (i === 0) {
        var badge = document.createElement('span');
        badge.className = 'source-option-default';
        badge.textContent = '默认';
        main.appendChild(badge);
      }
      opt.appendChild(main);
      var metaBits = [];
      if (src.duration) metaBits.push(fmtDuration(src.duration));
      if (src.album) metaBits.push(src.album);
      if (metaBits.length) {
        var meta = document.createElement('span');
        meta.className = 'source-option-meta';
        meta.textContent = metaBits.join(' · ');
        opt.appendChild(meta);
      }
      opt.addEventListener('click', function() { close(src); });
      list.appendChild(opt);
      focusables.push(opt);
    });

    var actions = document.createElement('div');
    actions.className = 'ui-modal-actions';
    var cancelBtn = document.createElement('button');
    cancelBtn.type = 'button';
    cancelBtn.className = 'btn btn-secondary ui-modal-btn';
    cancelBtn.textContent = '取消';
    cancelBtn.addEventListener('click', function() { close(null); });
    actions.appendChild(cancelBtn);
    focusables.push(cancelBtn);
    box.appendChild(title);
    box.appendChild(songLine);
    box.appendChild(hint);
    box.appendChild(list);
    box.appendChild(actions);
    mask.appendChild(box);

    var done = false;
    function onKey(e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(null); }
      else if (e.key === 'Tab') {
        e.preventDefault();
        var at = focusables.indexOf(document.activeElement);
        var next = e.shiftKey ? (at <= 0 ? focusables.length - 1 : at - 1)
                              : (at + 1) % focusables.length;
        focusables[next].focus();
      }
    }
    function close(picked) {
      if (done) return;
      done = true;
      document.removeEventListener('keydown', onKey, true);
      if (mask.parentNode) mask.parentNode.removeChild(mask);
      if (!picked) return;
      var btn = findDlBtn(song.song_id);
      if (btn) handleDownload(btn, picked);
    }
    mask.addEventListener('click', function(e) { if (e.target === mask) close(null); });
    document.addEventListener('keydown', onKey, true);
    document.body.appendChild(mask);
    focusables[0].focus();
  }

  function fmtDuration(sec) {
    if (!sec) return '';
    var m = Math.floor(sec / 60);
    var s = sec % 60;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }
  
  // ========== 下载处理 ==========
  function handleDownload(btn, source) {
    var id = btn.dataset.id;
    if (state.downloading[id] && state.downloading[id].status === 'downloading') return;
    
    btn.disabled = true;
    btn.classList.remove('dl-ok', 'dl-fail', 'dl-progress');
    btn.removeAttribute('data-progress');
    btn.removeAttribute('data-filename');
    btn.classList.add('dl-spin');
    btn.title = '下载中';   // 图标按钮没有可见文案，title 是它唯一的「状态词」
    var card = btn.closest('.song-card');
    if (card) card.classList.add('downloading');
    
    api('/api/download', {
      method: 'POST',
      body: {
        title: btn.dataset.title,
        artist: btn.dataset.artist,
        // 默认用卡片首条来源；在来源弹窗里选了其它平台就带所选平台的 song_id。
        platform: source ? source.platform : btn.dataset.platform,
        song_id: source ? source.song_id : id,
        duration: (source && source.duration) ? source.duration : (parseInt(btn.dataset.duration, 10) || 0)
      }
    }).then(function(data) {
      state.downloading[id] = { status: 'downloading', task_id: data.task_id };
      pollDownload(id, btn);
    }).catch(function(err) {
      btn.classList.remove('dl-spin');
      btn.classList.add('dl-fail');
      btn.disabled = false;
      if (card) { card.classList.remove('downloading'); card.classList.add('failed'); }
      toast('下载失败：' + err.message, 'error');
    });
  }
  
  function pollDownload(id, btn, failCount) {
    var task = state.downloading[id];
    if (!task) return;
    failCount = failCount || 0;
    // 连续失败 10 次（~15s）判定网络中断：解锁按钮并提示，别永久转圈（第四轮 F3）
    if (failCount >= 10) {
      btn.disabled = false;
      btn.classList.remove('dl-spin');
      delete state.downloading[id];
      toast('网络中断或服务重启，请重试下载', 'error');
      return;
    }
    
    var card = btn.closest('.song-card');
    
    api('/api/download/' + task.task_id).then(function(info) {
      task.status = info.status;
      task.filename = info.filename;
      task.progress = Number(info.progress) || 0;
      updateDlBtn(btn, task);
      
      if (card) {
        if (info.status === 'downloading') {
          card.classList.add('downloading');
        } else {
          card.classList.remove('downloading');
          if (info.status === 'done') card.classList.add('done');
          if (info.status === 'failed') card.classList.add('failed');
        }
      }
      
      if (info.status === 'done') {
        toast('下载完成：' + info.filename, 'success');
        if (state.activeTab === 'downloads' && state.downloadView === 'files') refreshFiles();
      } else if (info.status === 'failed') {
        toast('下载失败：' + (info.error || '未知错误'), 'error');
      } else if (info.status === 'cancelled') {
        // 在队列页点了取消：按钮必须解锁，不能一直转圈
        if (card) card.classList.remove('downloading');
        toast('已取消下载' + (info.filename ? '：' + info.filename : ''), 'info');
      } else if (info.status === 'downloading') {
        setTimeout(function() { pollDownload(id, btn, failCount + 1); }, 1500);
      } else {
        // 未知终态兜底：别把按钮永久锁死在下载中
        if (card) card.classList.remove('downloading');
        btn.disabled = false;
        btn.classList.remove('dl-spin', 'dl-progress');
        btn.removeAttribute('data-progress');
        btn.title = '下载未完成';
      }
    }).catch(function() {
      setTimeout(function() { pollDownload(id, btn, failCount + 1); }, 1500);
    });
  }
  
  function updateDlBtn(btn, task) {
    btn.classList.remove('dl-spin', 'dl-progress');
    btn.removeAttribute('data-progress');
    btn.disabled = false;
    if (task.status === 'done') { 
      btn.classList.add('dl-ok'); 
      btn.dataset.filename = task.filename || '';
      btn.title = '已下载，点击打开所在文件夹';
    } else if (task.status === 'failed') { 
      btn.classList.add('dl-fail');
      btn.title = '下载失败';
    } else if (task.status === 'cancelled') {
      // 队列页取消了任务：解锁按钮，允许重新点
      btn.disabled = false;
      btn.title = '已取消';
    } else { 
      btn.disabled = true;
      var pct = Math.floor(task.progress * 100);
      if (pct > 0) {
        // 有 Content-Length 时显示真实百分比；圆钮内直接读数，不必去下载页找进度。
        pct = Math.min(99, pct);
        btn.classList.add('dl-progress');
        btn.dataset.progress = pct + '%';
        btn.title = '下载中 ' + pct + '%';
      } else {
        // 服务器没给总大小时进度为 0，继续用旋转图标表示「下载中」，不假装 0%。
        btn.classList.add('dl-spin');
        btn.title = '下载中';
      }
    }
  }
  
  // ========== 批量操作 ==========
  function hideBulkBar() { 
    state.selectedSongs = {}; 
    $('#bulk-bar').classList.remove('show'); 
  }
  
  function updateBulkBar() {
    var bar = $('#bulk-bar');
    var count = Object.keys(state.selectedSongs).length;
    if (count === 0) { 
      bar.classList.remove('show'); 
      return; 
    }
    bar.classList.add('show');
    $('#bulk-count').textContent = '已选 ' + count + ' 首';
  }
  
  $('#bulk-clear').addEventListener('click', hideBulkBar);
  
  $('#bulk-download').addEventListener('click', function() {
    var toDownload = state.songs.filter(function(s) { return state.selectedSongs[s.song_id]; });
    hideBulkBar();
    toDownload.forEach(function(s) {
      var btn = findDlBtn(s.song_id);
      if (btn && !(state.downloading[s.song_id] && state.downloading[s.song_id].status === 'downloading')) {
        handleDownload(btn);
      }
    });
  });
  
  // ========== 歌单预览 ==========
  $('#pl-clear').addEventListener('click', function() {
    $('#playlist-preview').classList.remove('show');
    state.playlistSongs = null;
  });

  // P0-1：一键停止当前批任务（未起跑的直接取消，在跑的下个数据块边界收尾）
  $('#pl-batch-cancel').onclick = function() {
    var bt = state.batchTask;
    if (!bt || !bt.task_id || bt.cancelling) return;
    uiConfirm('停止本批下载？未起跑的曲目将直接取消，正在下载的会在当前数据块后收尾。已完成的不受影响。',
              { title: '停止批量下载', okText: '停止', danger: true })
      .then(function(ok) {
        if (!ok) return;
        bt.cancelling = true;
        var btn = $('#pl-batch-cancel');
        btn.disabled = true;
        btn.textContent = '停止中…';
        api('/api/playlist/batch/' + bt.task_id + '/cancel', { method: 'POST' })
          .then(function(r) {
            toast('已停止：取消 ' + (r.cancelled || 0) + ' 首，剩余完成后自动收尾', 'info');
          })
          .catch(function(err) {
            bt.cancelling = false;
            btn.disabled = false;
            btn.textContent = '停止下载';
            toast('停止失败：' + (err && err.message || '未知错误'), 'error');
          });
      });
  };
  
  function showPlaylistPreview(data) {
    var preview = $('#playlist-preview');
    preview.classList.add('show');

    $('#pl-name').textContent = data.name;
    $('#pl-name').title = data.name;   // 长歌单名被省略号截断时，hover 看全名
    var plLabels = {
      netease: '网易云', qq: 'QQ音乐', qqmusic: 'QQ音乐',
      kugou: '酷狗', migu: '咪咕', kuwo: '酷我', soda: '汽水'
    };
    $('#pl-meta').textContent = data.song_count + ' 首 · ' + (plLabels[data.platform] || data.platform);

    var list = $('#pl-songs');
    list.innerHTML = data.songs.map(function(s, i) {
      // data-idx 给批任务的每首状态回写用（后端 songs 的 key 就是这个序号）
      return '<div class="pl-song" data-idx="' + i + '">' +
        '<span class="pl-song-state" data-state="pending" title="等待下载"></span>' +
        '<span class="pl-song-idx">' + (i + 1) + '</span>' +
        '<span class="pl-song-title" title="' + escAttr(s.title) + '">' + escHtml(s.title) + '</span>' +
        '<span class="pl-song-artist" title="' + escAttr(s.artist) + '">' + escHtml(s.artist) + '</span>' +
      '</div>';
    }).join('');

    // 全部下载：逐个入队（串行，适合小歌单）
    $('#pl-download-all').onclick = function() { downloadPlaylistSongs(data.songs); };

    // 后台下载：走批量 API，并发控制，适合大歌单
    $('#pl-download-batch').onclick = function() {
      downloadPlaylistBatch(data.songs, data.platform);
    };
  }
  
  function downloadPlaylistSongs(songs) {
    $('#playlist-preview').classList.remove('show');
    state.playlistSongs = null;
    state.songs = songs;
    renderResults();

    songs.forEach(function(s, i) {
      setTimeout(function() {
        var btn = findDlBtn(s.song_id);
        if (btn && !(state.downloading[s.song_id] && state.downloading[s.song_id].status === 'downloading')) {
          handleDownload(btn);
        }
      }, i * 300);
    });
  }

  // ========== 歌单后台批量下载 ==========
  function downloadPlaylistBatch(songs, platform) {
    // 不再关闭预览：批任务期间要按 data-idx 把每首状态回写到对应行，
    // 否则 368 首跑完只看得到「失败 5」，不知道是哪 5 首。
    var preview = $('#playlist-preview');
    preview.classList.add('show');

    // 找原始 URL（从 state 里取，或者让用户粘贴）
    var url = state.lastPlaylistUrl || '';
    if (!url) {
      toast('请先粘贴歌单链接再点后台下载', 'error');
      return;
    }

    var total = songs.length;
    state.batchTask = { task_id: null, total: total, completed: 0, failed: 0, cancelling: false };

    // 上一批留下的「有 N 首失败」横幅属于旧任务：新批次一开始就收起，
    // 否则下载/停止过程中还挂着旧失败数和补下按钮，看起来像这一批也失败了。
    hideRetryFailed();

    // 所有行重置为待下载
    resetPlaylistStates();

    // 显示进度条；重置停止按钮（上一批可能停在「停止中…」）
    var cancelBtn = $('#pl-batch-cancel');
    cancelBtn.disabled = false;
    cancelBtn.textContent = '停止下载';
    $('#pl-batch-progress').classList.add('show');
    updateBatchProgress(0, total, '提交中…');

    api('/api/playlist/batch-download', {
      method: 'POST',
      body: { url: url, batch_size: 5 },
    }).then(function(data) {
      state.batchTask.task_id = data.task_id;
      updateBatchProgress(0, total, '等待中…');
      pollBatchProgress(data.task_id, total);
    }).catch(function(err) {
      $('#pl-batch-progress').classList.remove('show');
      toast('批量下载启动失败：' + err.message, 'error');
    });
  }

  // ========== 歌单每首状态（P0-1） ==========
  var PL_STATE_TEXT = {
    pending: '等待下载',
    downloading: '下载中',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
    paused: '已暂停'
  };

  function resetPlaylistStates() {
    $$('#pl-songs .pl-song').forEach(function(row) {
      setSongState(row, 'pending', '');
    });
  }

  function setSongState(row, state, detail) {
    if (!row) return;
    var dot = row.querySelector('.pl-song-state');
    if (!dot) return;
    dot.dataset.state = state;
    var text = PL_STATE_TEXT[state] || state;
    dot.title = detail ? (text + '：' + detail) : text;
    row.classList.toggle('pl-song-failed', state === 'failed');
    row.classList.toggle('pl-song-done', state === 'completed');
  }

  /** 把后端 songs{idx: {...}} 的每首状态刷到预览行上 */
  function applySongStates(info) {
    var songs = info && info.songs;
    if (!songs) return;
    var rows = $$('#pl-songs .pl-song');
    if (!rows.length) return;
    Object.keys(songs).forEach(function(idxKey) {
      var idx = parseInt(idxKey, 10);
      if (isNaN(idx) || idx < 0 || idx >= rows.length) return;
      var s = songs[idxKey] || {};
      var state = s.status || 'pending';
      // 后端只区分 completed/failed/cancelled/paused；「没进 songs 表」
      // 就是还在等（_finalize_batch 只在终态才写），前端据此区分。
      setSongState(rows[idx], state, s.error || s.filename || '');
    });
  }

  function pollBatchProgress(task_id, total) {
    if (!task_id) return;
    api('/api/playlist/batch/' + task_id).then(function(info) {
      var completed = info.completed || 0;
      var failed = info.failed || 0;
      var remaining = total - completed - failed;
      var pct = total > 0 ? Math.round(completed / total * 100) : 0;
      var label = '完成 ' + completed + '/' + total + (failed > 0 ? '  失败 ' + failed : '');
      updateBatchProgress(pct, total, label);

      // 每首状态回写到歌单预览
      applySongStates(info);

      // 自动补下（2026-12-27）：批次终态后若安排了下一轮自动补下，
      // 保持轮询并复用补下横幅显示“自动补下中（1/2 次）”
      if (info.auto_retry_pending) {
        var autoRound = parseInt(info.retry_count, 10) || 1;
        var autoMax = parseInt(info.max_retry_count, 10) || 2;
        state.batchTask = { task_id: task_id, total: total,
                            completed: completed, failed: failed,
                            cancelling: false };
        showRetryFailed(failed, info);
        updateBatchProgress(pct, total,
          '自动补下中（' + autoRound + '/' + autoMax + ' 次）…');
        setTimeout(function() { pollBatchProgress(task_id, total); }, 2000);
        return;
      }

      if (info.status === 'done' || info.status === 'cancelled' || info.status === 'failed') {
        $('#pl-batch-progress').classList.remove('show');
        state.lastBatch = { task_id: task_id, total: total };
        if (info.status === 'done') {
          if (failed > 0) {
            showRetryFailed(failed);
            toast('歌单下载完成：成功 ' + completed + ' 首，失败 ' + failed +
                  ' 首（失败行标红，hover 看原因）', 'info');
          } else {
            hideRetryFailed();
            toast('歌单下载完成：' + completed + ' 首', 'success');
          }
        } else if (info.status === 'cancelled') {
          // 取消时失败项也值得补下（用户是主动停的，已完成的仍保留）
          if (failed > 0) showRetryFailed(failed); else hideRetryFailed();
          toast('批量下载已取消', 'info');
        } else {
          hideRetryFailed();
          toast('批量下载失败：' + (info.error || '未知错误'), 'error');
        }
        state.batchTask = null;
        return;
      }
      // 继续轮询
      setTimeout(function() { pollBatchProgress(task_id, total); }, 2000);
    }).catch(function(err) {
      // P0-3：404（任务记录被清理/服务重启后内存态丢失）与 400（task_id
      // 不是批任务）是确定性失败，重试一万次也不会变好——止损并说清楚，
      // 否则进度条对着不存在的任务永远转（此前实测：服务重启后无限空转）。
      // 其余错误（网络抖动/5xx）保持静默重试。
      if (err && (err.status === 404 || err.status === 400)) {
        $('#pl-batch-progress').classList.remove('show');
        state.batchTask = null;
        toast('批量下载任务记录已丢失（服务可能重启过），进度不再刷新', 'error');
        return;
      }
      // 继续轮询
      setTimeout(function() { pollBatchProgress(task_id, total); }, 3000);
    });
  }

  function updateBatchProgress(pct, total, label) {
    $('#pl-batch-bar-fill').style.width = pct + '%';
    $('#pl-batch-label').textContent = label;
  }
  // ========== 补下失败项（P0-2） ==========
  function showRetryFailed(n, autoInfo) {
    var box = $('#pl-batch-retry');
    if (!box) return;
    if (autoInfo && autoInfo.auto_retry_pending) {
      var autoRound = parseInt(autoInfo.retry_count, 10) || 1;
      var autoMax = parseInt(autoInfo.max_retry_count, 10) || 2;
      $('#pl-batch-retry-text').textContent =
        '自动补下中（' + autoRound + '/' + autoMax + ' 次）：有 ' + n +
        ' 首临时失败，稍后自动重试（已完成的不重下）';
    } else {
      $('#pl-batch-retry-text').textContent =
        '有 ' + n + ' 首失败，可以只补下这几首（已完成的不重下）';
    }
    box.hidden = false;
  }

  function hideRetryFailed() {
    var box = $('#pl-batch-retry');
    if (box) box.hidden = true;
  }

  function retryFailed() {
    var batch = state.batchTask || state.lastBatch;
    if (!batch || !batch.task_id) return;
    var btn = $('#pl-batch-retry-btn');
    btn.disabled = true;
    btn.textContent = '提交中…';
    api('/api/playlist/batch/' + batch.task_id + '/retry-failed', {
      method: 'POST',
    }).then(function(r) {
      if (!r || !r.retried) {
        toast(r && r.message ? r.message : '没有需要补下的曲目', 'info');
        hideRetryFailed();
        return;
      }
      hideRetryFailed();
      toast('已重新入队 ' + r.retried + ' 首，开始补下', 'success');
      // 失败行状态重置为「等待」，再重启轮询
      $$('#pl-songs .pl-song').forEach(function(row) {
        if (row.classList.contains('pl-song-failed')) setSongState(row, 'pending', '');
      });
      var total = batch.total || r.total;
      state.batchTask = { task_id: batch.task_id, total: total,
                          completed: 0, failed: 0, cancelling: false };
      $('#pl-batch-progress').classList.add('show');
      var cancelBtn = $('#pl-batch-cancel');
      cancelBtn.disabled = false;
      cancelBtn.textContent = '停止下载';
      updateBatchProgress(0, total, '补下中…');
      pollBatchProgress(batch.task_id, total);
    }).catch(function(err) {
      toast('补下失败：' + (err && err.message || '未知错误'), 'error');
    }).finally(function() {
      btn.disabled = false;
      btn.textContent = '补下失败项';
    });
  }

  $('#pl-batch-retry-btn').addEventListener('click', retryFailed);
