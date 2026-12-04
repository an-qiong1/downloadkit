// ========== 统一入口（聚合到音乐页搜索框） ==========
// 音乐页就是默认首页、也是唯一的搜索框。用户在里面输入歌名或粘链接：
//   - 歌名 / 音乐链接（单曲/歌单）→ 交给 music.js 就地处理
//   - 视频/图文/网页链接（抖音/B站/YT/小红书/generic）→ 自动切到资源页解析
// music.js 的 handleMusicInput 开头调用 unifyVideoRedirect()，返回 true
// 表示已接管（视频链接，跳转资源页），调用方应直接 return。
(function() {
  'use strict';

  // 判断是不是视频/图文/网页链接（音乐链接不算），是则跳资源页处理
  // 返回 true = 已接管；false = 不是视频链接，music.js 继续原流程。
  function unifyVideoRedirect() {
    var text = ($('#music-input').value || '').trim();
    if (!text) return false;

    // 多行 → 批量解析，交给资源链路
    var lines = text.split('\n').filter(function(l) { return l.trim(); });
    if (lines.length > 1) {
      return redirectToResource(text, '批量解析');
    }

    var url = extractUrl(text);
    if (!url) return false;  // 无链接 = 歌名搜索，music.js 原样处理

    // 音乐链接（单曲/歌单）→ 不接管，music.js 本来就会正确解析
    if (typeof isPlaylistUrl === 'function' && isPlaylistUrl(url)) return false;
    if (typeof isSingleSongUrl === 'function' && isSingleSongUrl(url)) return false;

    // 其余 http(s) 链接 = 视频/图文/网页 → 跳资源链路
    if (typeof detectPlatform === 'function' && detectPlatform(url)) {
      return redirectToResource(url, '视频/图文解析');
    }
    return false;
  }

  function redirectToResource(value, label) {
    // 切到资源页 + 填入 + 触发其解析（复用 resource.js 已验证的链路）
    if (typeof window.__switchTab === 'function') {
      window.__switchTab('resource');
    }
    $('#resource-input').value = value;
    if ($('#resource-clear')) $('#resource-clear').classList.add('show');
    handleResourceInput(RESOURCE_TARGET);
    toast('识别为' + label + '，已切到资源解析', 'info');
    return true;  // 已接管，music.js 别再处理
  }

  // 暴露给 music.js 调用（挂在 window 上，跨脚本可见）
  window.unifyVideoRedirect = unifyVideoRedirect;
})();
