// ========== 试听播放器（单曲预览 + 底部播放条） ==========
// 为什么后端要多一层 token：解析一条可播直链要 1~25 秒（多源串行试），而
// <audio> 拖进度条每跳一次就发一次 Range 请求；若前端每次拿 URL 自己回源，
// 拖一下进度条就重解一次。后端 /api/music/preview 解析后发 token，
// /api/music/preview/{token} 支持 Range 透传，拖动只回源不重解。
//
// 安全口径：前端只交「歌名/歌手/平台/id」，URL 永远由后端解析，
// 不提供「前端传任意 URL」的入口（否则等于新开一个 SSRF 面，
// 见 tests/test_security_p1.py 对 media/proxy 的白名单要求）。
(function () {
  'use strict';

  var state = { list: [], idx: -1, playing: false, loading: false, token: null };
  var audio = null, bar = null;
  var seekTimer = null;

  var PLATFORM_LABEL = { netease: '网易云', kugou: '酷狗', qqmusic: 'QQ音乐', kuwo: '酷我', soda: '汽水' };

  function ensureBar() {
    if (bar) return bar;
    bar = document.createElement('div');
    bar.id = 'audio-bar';
    bar.innerHTML =
      '<button class="ab-btn" id="ab-prev" title="上一首"><i data-lucide="skip-back"></i></button>' +
      '<button class="ab-btn ab-play" id="ab-toggle" title="播放/暂停"><i data-lucide="play"></i></button>' +
      '<button class="ab-btn" id="ab-next" title="下一首"><i data-lucide="skip-forward"></i></button>' +
      '<div class="ab-main">' +
        '<div class="ab-line"><span class="ab-title" id="ab-title">—</span>' +
          '<span class="ab-artist" id="ab-artist"></span>' +
          '<span class="ab-badge" id="ab-src"></span></div>' +
        '<div class="ab-seek-row">' +
          '<span class="ab-time" id="ab-cur">0:00</span>' +
          '<input type="range" class="ab-seek" id="ab-seek" min="0" max="1000" value="0" step="1">' +
          '<span class="ab-time" id="ab-dur">0:00</span>' +
        '</div>' +
      '</div>' +
      '<button class="ab-btn ab-close" id="ab-close" title="停止"><i data-lucide="x"></i></button>';
    document.body.appendChild(bar);
    if (window.lucide) lucide.createIcons({ root: bar });

    audio = new Audio();
    audio.preload = 'metadata';
    audio.addEventListener('timeupdate', paintSeek);
    audio.addEventListener('loadedmetadata', function () { setTxt('#ab-dur', fmt(audio.duration)); });
    audio.addEventListener('ended', function () { next(); });
    audio.addEventListener('error', onErr);
    audio.addEventListener('play', function () { setPlaying(true); });
    audio.addEventListener('pause', function () { setPlaying(false); });

    on('#ab-toggle', 'click', toggle);
    on('#ab-prev', 'click', function () { step(-1); });
    on('#ab-next', 'click', next);
    on('#ab-close', 'click', stop);
    var seek = $('#ab-seek');
    // 拖动时先停掉轮询刷新，否则值会被 timeupdate 抢回去
    seek.addEventListener('input', function () { paintTimeOnly(parseFloat(seek.value)); });
    seek.addEventListener('change', function () {
      if (audio && audio.duration) audio.currentTime = audio.duration * (parseFloat(seek.value) / 1000);
      paintSeek();
    });
    return bar;
  }

  function $(s) { return document.querySelector(s); }
  function on(s, ev, fn) { var el = $(s); if (el) el.addEventListener(ev, fn); }
  function setTxt(s, t) { var el = $(s); if (el) el.textContent = t; }

  function fmt(sec) {
    if (!sec || !isFinite(sec) || sec < 0) return '0:00';
    var m = Math.floor(sec / 60), s = Math.floor(sec % 60);
    return m + ':' + (s < 10 ? '0' : '') + s;
  }

  function paintSeek() {
    if (!audio || !audio.duration) return;
    var p = (audio.currentTime / audio.duration) * 1000;
    var seek = $('#ab-seek');
    if (seek && document.activeElement !== seek) seek.value = p;
    setTxt('#ab-cur', fmt(audio.currentTime));
    setTxt('#ab-dur', fmt(audio.duration));
  }

  function paintTimeOnly(p) {
    if (audio && audio.duration) setTxt('#ab-cur', fmt(audio.duration * p / 1000));
  }

  function setPlaying(on_) {
    state.playing = !!on_;
    var b = $('#ab-toggle');
    if (!b) return;
    b.innerHTML = on_ ? '<i data-lucide="pause"></i>' : '<i data-lucide="play"></i>';
    if (window.lucide) lucide.createIcons({ root: b });
    highlightRow();
  }

  function onErr() {
    if (!state.loading) return;   // 换源中途的旧错误忽略
    state.loading = false;
    setTxt('#ab-title', '这首暂时不能试听');
    setTxt('#ab-src', '');
    toast('没有可用的试听地址（可能是付费曲或源挂了）', 'warning');
  }

  function show() { ensureBar(); bar.classList.add('show'); document.body.classList.add('has-audio-bar'); }

  function loadInto(song) {
    show();
    setTxt('#ab-title', song.title || '（未知曲名）');
    setTxt('#ab-artist', song.artist || '');
    setTxt('#ab-src', PLATFORM_LABEL[song.platform] || song.platform || '');
    $('#ab-src').className = 'ab-badge plat-' + (song.platform || '');
    bar.classList.add('loading');
    state.loading = true;

    api('/api/music/preview', {
      method: 'POST',
      body: { title: song.title, artist: song.artist || '', album: song.album || '',
              platform: song.platform || '', song_id: String(song.song_id || ''),
              duration: song.duration || song.duration_sec || 0 }
    }).then(function (r) {
      state.token = r.token;
      state.loading = false;
      bar.classList.remove('loading');
      audio.src = r.src;
      return audio.play();
    }).catch(function (e) {
      state.loading = false;
      bar.classList.remove('loading');
      var msg = (e && e.message) || '';
      setTxt('#ab-title', '试听失败');
      setTxt('#ab-src', '');
      toast(msg.indexOf('404') >= 0 || msg.indexOf('没有可用') >= 0
        ? '这首没有可用的试听地址（付费曲或源全挂）' : '试听失败: ' + msg, 'error');
    });
    highlightRow();
  }

  // 播一首（单列表，不带连播上下文）
  function play(song) { state.list = [song]; state.idx = 0; loadInto(song); }

  // 播一个列表的第 i 首（支持上一首/下一首）
  function playList(songs, i) {
    if (!songs || !songs.length) return;
    state.list = songs;
    state.idx = Math.max(0, Math.min(i || 0, songs.length - 1));
    loadInto(state.list[state.idx]);
  }

  function step(d) {
    if (!state.list.length) return;
    var n = state.idx + d;
    if (n < 0) n = 0;
    if (n >= state.list.length) n = state.list.length - 1;
    if (n === state.idx && state.playing) return;
    state.idx = n;
    loadInto(state.list[n]);
  }

  function next() {
    // 列表末尾就停住（酷狗/网易云歌单动辄 2000 首，自动到头继续往下烧流量没意义）
    if (state.idx >= state.list.length - 1) { setPlaying(false); return; }
    step(1);
  }

  function toggle() {
    if (!audio || !audio.src) return;
    if (audio.paused) { var p = audio.play(); if (p && p.catch) p.catch(function () {}); }
    else audio.pause();
  }

  function stop() {
    if (audio) { audio.pause(); audio.removeAttribute('src'); try { audio.load(); } catch (e) {} }
    state.token = null; setPlaying(false);
    if (bar) { bar.classList.remove('show'); }
    document.body.classList.remove('has-audio-bar');
    if (seekTimer) { clearInterval(seekTimer); seekTimer = null; }
    highlightRow();
  }

  // 高亮当前正在播的那一行（列表视图里点歌单时用）
  function highlightRow() {
    var cur = state.playing || state.loading ? state.idx : -1;
    document.querySelectorAll('.ap-row.ap-active').forEach(function (e) { e.classList.remove('ap-active'); });
    if (cur >= 0) {
      var el = document.querySelector('.ap-row[data-idx="' + cur + '"]');
      if (el) el.classList.add('ap-active');
    }
  }

  window.AudioPlayer = { play: play, playList: playList, stop: stop, state: state };
})();
