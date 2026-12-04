// ========== M3 统一入口（智能分流） ==========
// 一个输入框吃下所有下载需求，识别类型后自动切到对应面板、填入内容、
// 触发已有解析链路 —— 不重写解析/预览/下载逻辑，降低风险。
// 依赖：music.js 的 handleMusicInput/isSingleSongUrl/isPlaylistUrl/extractUrl；
//       resource.js 的 handleResourceInput/RESOURCE_TARGET/detectPlatform；
//       app.js 透出的 window.__switchTab。
(function() {
  'use strict';

  var input = $('#unified-input');
  var clear = $('#unified-clear');
  var btn = $('#unified-btn');
  var status = $('#unified-status');
  var hint = $('#unified-hint');

  // 输入框自适应 + 清空按钮显隐
  input.addEventListener('input', function() {
    clear.classList.toggle('show', input.value.length > 0);
  });
  clear.addEventListener('click', function() {
    input.value = '';
    clear.classList.remove('show');
    status.style.display = 'none';
    input.focus();
  });
  input.addEventListener('keydown', function(e) {
    if (e.key === 'Enter') {
      e.preventDefault();
      submitUnified();
    }
  });
  btn.addEventListener('click', submitUnified);

  // 识别输入类型：song-search / song / playlist / video / unknown
  function classify(text) {
    var url = extractUrl(text);
    if (!url) {
      // 无链接：当作歌曲名搜索（音乐链路）
      return { kind: 'song-search', raw: text, target: 'music' };
    }
    // 音乐：歌单 / 单曲
    if (typeof isPlaylistUrl === 'function' && isPlaylistUrl(url)) {
      return { kind: 'playlist', url: url, target: 'music' };
    }
    if (typeof isSingleSongUrl === 'function' && isSingleSongUrl(url)) {
      return { kind: 'song', url: url, target: 'music' };
    }
    // 视频/图文/网页：交给资源解析链路（它内部再细分平台）
    if (typeof detectPlatform === 'function' && detectPlatform(url)) {
      return { kind: 'video', url: url, target: 'resource' };
    }
    // 兜底当歌曲名搜索
    return { kind: 'song-search', raw: text, target: 'music' };
  }

  function submitUnified() {
    var text = input.value.trim();
    if (!text) {
      toast('先粘贴链接或输入歌名', 'error');
      return;
    }

    // 多行 → 批量（资源链路支持多行批量解析）
    var lines = text.split('\n').filter(function(l) { return l.trim(); });
    var info = lines.length > 1
      ? { kind: 'batch', raw: text, target: 'resource' }
      : classify(text);

    // 短暂回显识别结果，让用户知道被分到哪条链路
    var labels = {
      'song-search': '歌曲搜索', song: '音乐单曲', playlist: '歌单',
      video: '视频/图文解析', batch: '批量解析',
    };
    status.style.display = 'block';
    status.className = 'status-msg';
    status.textContent = '识别为「' + (labels[info.kind] || '下载') +
      '」，正在切换到对应面板…';

    // 切到目标面板
    if (typeof window.__switchTab === 'function') {
      window.__switchTab(info.target);
    }

    // 填入目标输入框并触发对应处理
    if (info.target === 'music') {
      $('#music-input').value = info.url || info.raw || text;
      $('#music-clear').classList.add('show');
      // handleMusicInput 内部会自行提取 URL/判断歌单单曲/搜索，全链路复用
      handleMusicInput();
    } else {
      $('#resource-input').value = info.raw || info.url || text;
      $('#resource-clear').classList.add('show');
      // handleResourceInput 支持单条/多行批量，内部走统一解析接口
      handleResourceInput(RESOURCE_TARGET);
    }

    // 1.2s 后清掉分流提示（目标面板自己的状态区会接管显示）
    setTimeout(function() { status.style.display = 'none'; }, 1200);
  }
})();
