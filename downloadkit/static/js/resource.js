// ========== 资源解析模块（智能识别） ==========
  // 影视解析 tab、书签导入与批量探测（含隐藏 GHOST 占位）已随选集弹窗一并
  // 移除：这些功能没有 UI 入口，绑定全挂在不存在的元素上（2026-12-07 清理）。

  // 检测平台
  function detectPlatform(url) {
    if (url.includes('douyin.com') || url.includes('tiktok.com')) return 'douyin';
    if (url.includes('bilibili.com') || url.includes('b23.tv')) return 'bilibili';
    if (url.includes('youtube.com') || url.includes('youtu.be')) return 'youtube';
    if (url.includes('xiaohongshu.com') || url.includes('xhslink.com')) return 'xiaohongshu';
    // X/Twitter 必须按 hostname 判定：'x.com' 是 'netflix.com' 的子串，不能 includes
    var xHost = '';
    try { xHost = (new URL(url)).hostname.toLowerCase(); } catch (e) { xHost = ''; }
    if (/(^|\.)(x\.com|twitter\.com)$/.test(xHost)) return 'x';
    // 兜底：任何 http(s) 链接走 generic（直链 m3u8/mp4 或普通网页）
    if (/^https?:\/\//i.test(url)) return 'generic';
    return null;
  }
  
  // 解析输入区容器组（影视解析 tab 已移除，只留资源解析一套）
  var RESOURCE_TARGET = {
    input: '#resource-input', btn: '#resource-btn', clear: '#resource-clear',
    status: '#resource-status', preview: '#resource-preview'
  };

  function autoResizeInput(el) {
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 6 * 21 + 10) + 'px';
  }

  // 绑定一个解析输入区：单行回车直接解析，多行回车换行继续粘贴
  // （Shift+Enter 恒换行）；输入自适应 1~6 行；清空连带清状态与预览。
  function bindParseInput(tgt) {
    var input = $(tgt.input);
    var clear = $(tgt.clear);
    input.addEventListener('keydown', function(e) {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key !== 'Enter' || e.shiftKey) return;
      var lines = input.value.split('\n').filter(function(l) { return l.trim(); });
      if (lines.length <= 1) {
        e.preventDefault();
        handleResourceInput(tgt);
      }
    });
    $(tgt.btn).addEventListener('click', function() { handleResourceInput(tgt); });
    input.addEventListener('input', function() {
      clear.classList.toggle('show', input.value.length > 0);
      autoResizeInput(input);
    });
    clear.addEventListener('click', function() {
      input.value = '';
      clear.classList.remove('show');
      autoResizeInput(input);
      input.focus();
      $(tgt.preview).hidden = true;
      $(tgt.status).hidden = true;
    });
  }
  bindParseInput(RESOURCE_TARGET);

  function handleResourceInput(tgt) {
    tgt = tgt || RESOURCE_TARGET;
    var input = $(tgt.input).value.trim();
    if (!input) return;
    
    // 检测多行输入 → 批量解析
    var lines = input.split('\n').filter(function(l) { return l.trim(); });
    if (lines.length > 1) {
      handleBatchInput(lines, tgt);
      return;
    }
    
    // 尝试从输入中提取URL（支持抖音口令等混合文本）
    var url = extractUrl(input);
    if (!url) {
      toast('未找到有效链接，请输入URL或抖音口令', 'error');
      return;
    }
    
    
    var platform = detectPlatform(url);
    
    if (!platform) {
      toast('不是有效的 http(s) 链接', 'error');
      return;
    }
    
    // 使用统一解析接口
    parseVideo(url, platform, tgt);
  }
  
  // 统一视频解析
  function parseVideo(url, platform, tgt) {
    tgt = tgt || RESOURCE_TARGET;
    var btn = $(tgt.btn);
    btn.disabled = true;
    
    var st = $(tgt.status);
    st.hidden = false;
    st.innerHTML = '<span class="spinner"></span> 正在解析…';
    st.className = 'status-msg';
    $(tgt.preview).hidden = true;
    
    api('/api/video/parse', { method: 'POST', body: { url: url }, timeout: 120 }).then(function(data) {
      st.hidden = true;
      // 渲染预览是纯前端展示逻辑：它抛错（例如某个未定义变量）属于 UI bug，
      // 绝不能落进下面的 catch 被当成「解析失败」而自动开浏览器深度嗅探 ——
      // 解析其实已成功，用户要的是预览/下载，不是被拉起一个浏览器窗口。
      try {
        showResourcePreview(data, platform, url, tgt);
      } catch (renderErr) {
        if (window.console && console.error) console.error('[resource] 预览渲染失败', renderErr);
        st.hidden = false;
        st.className = 'status-msg error';
        st.innerHTML = '<span class="sniff-l1-err">解析成功但预览失败：' + escHtml(String(renderErr && renderErr.message || renderErr)) + '</span>';
      }
    }).catch(function(err) {
      // L1 失败往往正是该站有 WAF 拦截（468/403）——自动转 L2 深度嗅探，
      // 不用等用户点；按钮保留为手动重试入口（runDeepSniff 完成后回显「重新嗅探」）
      st.className = 'status-msg error';
      st.innerHTML = '<span class="sniff-l1-err">解析失败：' + escHtml(err.message) + '</span>' +
        ' <button class="btn btn-secondary status-sniff-btn">' +
        '<i data-lucide="search"></i>深度嗅探</button>' +
        '<div class="sniff-result" hidden></div>';
      lucide.createIcons();
      var sb = st.querySelector('.status-sniff-btn');
      if (sb) {
        sb.onclick = function() { runDeepSniff(url, { title: '' }, sb, tgt.status); };
      }
      // 自动深度嗅探：直接触发，状态由 runDeepSniff 的 loading 盒子接管
      if (sb) runDeepSniff(url, { title: '' }, sb, tgt.status);
    }).finally(function() { 
      btn.disabled = false; 
    });
  }
  
  // 从单输入框检测多行时的批量处理
  function handleBatchInput(lines, tgt) {
    tgt = tgt || RESOURCE_TARGET;
    var urls = [];
    lines.forEach(function(line) {
      var url = extractUrl(line.trim());
      if (url) urls.push(url);
    });

    if (urls.length === 0) {
      toast('未找到有效链接', 'error');
      return;
    }

    var btn = $(tgt.btn);
    btn.disabled = true;

    var st = $(tgt.status);
    st.hidden = false;
    st.innerHTML = '<span class="spinner"></span> 正在解析 ' + urls.length + ' 个链接…';
    st.className = 'status-msg';
    $(tgt.preview).hidden = true;

    // 批量总时长随条数增长：下限 120s，每条再放宽 30s
    api('/api/video/batch-parse', {
      method: 'POST',
      body: { urls: urls },
      timeout: Math.max(120, urls.length * 30)
    }).then(function(data) {
      st.hidden = true;
      showInlineBatchResults(data.results || [], tgt.preview);
    }).catch(function(err) {
      st.innerHTML = '解析失败：' + escHtml(err.message);
      st.className = 'status-msg error';
    }).finally(function() {
      btn.disabled = false;
    });
  }

  // 显示批量解析结果（写入预览区容器）
  function showInlineBatchResults(results, targetSel) {
    var preview = $(targetSel || '#resource-preview');
    preview.hidden = false;
    preview.className = 'resource-preview-container';

    var platformLabels = {
      'douyin': '抖音', 'bilibili': 'B站', 'youtube': 'YouTube',
      'x': 'X', 'xiaohongshu': '小红书', 'generic': '网页'
    };

    var successCount = results.filter(function(r) { return r.status === 'success'; }).length;
    var failCount = results.length - successCount;

    var html = '';

    // 汇总栏
    html += '<div class="inline-batch-summary">' +
      '<span>解析完成：<strong class="text-success">' + successCount + ' 成功</strong>' +
      (failCount > 0 ? '，<strong class="text-error">' + failCount + ' 失败</strong>' : '') + '</span>';
   if (successCount > 0) {
      html += '<button class="btn btn-primary btn-sm inline-batch-dl-all"><i data-lucide="download"></i>下载全部</button>';
    }
    html += '</div>';

    // 结果列表
    html += '<div class="batch-results-list batch-results-inline">';
    results.forEach(function(item, index) {
      var platClass = platformLabels[item.platform] ? escAttr(item.platform) : 'generic';
      var platLabel = platformLabels[item.platform] || '未知';
      var itemIcon = getContentTypeIcon(item.content_type);

      html += '<div class="batch-item" data-index="' + index + '">';
      html += '<span class="batch-item-idx">' + (index + 1) + '</span>';
      html += '<div class="batch-item-cover plat-' + platClass + '"><i data-lucide="' + itemIcon + '"></i></div>';
      html += '<div class="batch-item-info">';
      html += '<div class="batch-item-title" title="' + escAttr(item.title || '未知标题') + '">' + escHtml(item.title || '未知标题') + '</div>';
      html += '<div class="batch-item-meta">' + escHtml(item.author || '未知作者') + ' · <span class="platform-tag plat-' + platClass + '">' + platLabel + '</span>' +
        (item.suggested_name ? ' · <span class="batch-item-save">保存为 ' + escHtml(item.suggested_name) + '.mp4</span>' : '') + '</div>';
      html += '</div>';

      if (item.status === 'success') {
        html += '<button class="btn btn-tonal btn-sm inline-dl-btn" data-url="' + escAttr(item.url) + '" data-platform="' + escAttr(item.platform) + '"><i data-lucide="download"></i>下载</button>';
      } else {
        html += '<span class="batch-item-status failed" title="' + escAttr(item.error || '') + '">' + escHtml(item.error || '失败') + '</span>';
      }
      html += '</div>';
    });
    html += '</div>';

    preview.innerHTML = html;
    lucide.createIcons();

    // 绑定单个下载按钮（状态落在自己身上，见 downloadResource 的 btn 参数）
    preview.querySelectorAll('.inline-dl-btn').forEach(function(btn) {
      btn.addEventListener('click', function() {
        downloadResource(this.dataset.url, this.dataset.platform, this);
      });
    });

    // 绑定全部下载按钮（class 选择器按容器取，支持预览区/书签结果区两处）
    var dlAll = preview.querySelector('.inline-batch-dl-all');
    if (dlAll) {
      dlAll.addEventListener('click', function() {
        var urls = results.filter(function(r) { return r.status === 'success'; }).map(function(r) { return r.url; });
        if (urls.length > 0) {
          startBatchDownload(urls);
        }
      });
    }
  }

  // 根据内容类型获取图标名
  function getContentTypeIcon(contentType) {
    if (contentType === 'video') return 'film';
    if (contentType === 'image') return 'image';
    if (contentType === 'animated') return 'sparkles';
    return 'file';
  }

  // 图片灯箱
  var lightboxState = { images: [], currentIndex: 0 };
  var _lightboxReturnFocus = null;

  function openLightbox(images, index) {
    if (!$('#preview-lightbox-el')) _lightboxReturnFocus = document.activeElement;
    lightboxState.images = images;
    lightboxState.currentIndex = index;
    renderLightbox();
  }
  function closeLightbox() {
    var box = $('#preview-lightbox-el');
    if (box) box.remove();
    if (_lightboxReturnFocus && document.contains(_lightboxReturnFocus) &&
        typeof _lightboxReturnFocus.focus === 'function') _lightboxReturnFocus.focus();
    _lightboxReturnFocus = null;
  }

  function renderLightbox() {
    var existing = $('#preview-lightbox-el');
    if (existing) existing.remove();

    var overlay = document.createElement('div');
    overlay.className = 'preview-lightbox';
    overlay.id = 'preview-lightbox-el';
    overlay.tabIndex = -1;
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', '图片预览');

    var img = document.createElement('img');
    img.src = lightboxState.images[lightboxState.currentIndex].url || lightboxState.images[lightboxState.currentIndex];
    overlay.appendChild(img);

    if (lightboxState.images.length > 1) {
      var prevBtn = document.createElement('button');
      prevBtn.className = 'preview-lightbox-nav prev';
      prevBtn.title = '上一张（←）';
      prevBtn.setAttribute('aria-label', '上一张');
      prevBtn.innerHTML = '<i data-lucide="chevron-left"></i>';
      prevBtn.onclick = function(e) {
        e.stopPropagation();
        lightboxState.currentIndex = (lightboxState.currentIndex - 1 + lightboxState.images.length) % lightboxState.images.length;
        renderLightbox();
      };
      overlay.appendChild(prevBtn);

      var nextBtn = document.createElement('button');
      nextBtn.className = 'preview-lightbox-nav next';
      nextBtn.title = '下一张（→）';
      nextBtn.setAttribute('aria-label', '下一张');
      nextBtn.innerHTML = '<i data-lucide="chevron-right"></i>';
      nextBtn.onclick = function(e) {
        e.stopPropagation();
        lightboxState.currentIndex = (lightboxState.currentIndex + 1) % lightboxState.images.length;
        renderLightbox();
      };
      overlay.appendChild(nextBtn);
    }

    var closeBtn = document.createElement('button');
    closeBtn.className = 'preview-lightbox-close';
    closeBtn.title = '关闭预览（Esc）';
    closeBtn.setAttribute('aria-label', '关闭预览');
    closeBtn.innerHTML = '<i data-lucide="x"></i>';
    closeBtn.onclick = closeLightbox;
    overlay.appendChild(closeBtn);

    overlay.addEventListener('click', function(e) {
      if (e.target === overlay) closeLightbox();
    });
    overlay.addEventListener('keydown', function(e) {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeLightbox(); }
      else if (e.key === 'ArrowLeft' && lightboxState.images.length > 1) {
        e.preventDefault();
        lightboxState.currentIndex = (lightboxState.currentIndex - 1 + lightboxState.images.length) % lightboxState.images.length;
        renderLightbox();
      } else if (e.key === 'ArrowRight' && lightboxState.images.length > 1) {
        e.preventDefault();
        lightboxState.currentIndex = (lightboxState.currentIndex + 1) % lightboxState.images.length;
        renderLightbox();
      }
    });

    document.body.appendChild(overlay);
    lucide.createIcons();
    overlay.focus();
  }

  // 显示资源预览（tgt 指定渲染到哪个 Tab 的容器）
  function showResourcePreview(data, platform, url, tgt) {
    tgt = tgt || RESOURCE_TARGET;
    var preview = $(tgt.preview);
    preview.hidden = false;
    preview.className = 'resource-preview-container';

    var contentType = data.content_type || 'video';
    var iconName = getContentTypeIcon(contentType);

    var platformLabels = {
      'douyin': '抖音', 'bilibili': 'B站', 'youtube': 'YouTube',
      'x': 'X', 'xiaohongshu': '小红书', 'generic': '网页'
    };
    var plabel = platformLabels[platform] || platformLabels.douyin;
    // footer 的 platform-tag 用到 p.bg/p.color/p.label（批量函数同名局部量），
    // 单条预览这里必须同样定义，否则渲染抛 ReferenceError → 被 parseVideo 的
    // catch 当成「解析失败」→ 误触发深度嗅探开浏览器。2026-12-16 真机 bug。
    var html = '' +
      '<div class="preview-header">' +
        '<div class="preview-header-icon ' + contentType + '"><i data-lucide="' + iconName + '"></i></div>' +
        '<div class="preview-header-info">' +
          '<div class="preview-header-title">' + escHtml(data.title || '无标题') + '</div>' +
          '<div class="preview-header-meta">' + escHtml(data.author || '未知作者') + ' · <span class="platform-tag plat-' + escAttr(platform) + '">' + plabel + '</span></div>' +
        '</div>' +
        '<button class="btn btn-primary preview-download-btn"><i data-lucide="download"></i>下载</button>' +
        (platform === 'generic'
          ? '<button class="btn btn-secondary preview-sniff-btn"><i data-lucide="search"></i>深度嗅探</button>'
          : '') +
      '</div>' +
      // L2 嗅探结果容器（点击「深度嗅探」后填充流列表；class 化避免双 Tab id 冲突）
      (platform === 'generic'
        ? '<div class="sniff-result" hidden></div>'
        : '');

    // 内容预览主体
    if (contentType === 'video' && data.video_url) {
      // 视频预览（通过服务端代理，携带Referer等鉴权头）
      var videoSrc = data.video_url;
      if (platform === 'douyin') {
        // 传原始分享链接和已解析视频URL，代理快速直连（不重解析）
        videoSrc = '/api/media/proxy?url=' + encodeURIComponent(url) + '&video_url=' + encodeURIComponent(data.video_url);
      } else if (platform === 'xiaohongshu') {
        videoSrc = '/api/media/proxy?url=' + encodeURIComponent(data.video_url);
      }
      html += '<div class="preview-body"><div class="preview-player">' +
        '<video controls autoplay muted playsinline preload="metadata">' +
          '<source src="' + escAttr(videoSrc) + '" type="video/mp4">' +
        '</video>' +
      '</div></div>';
    } else if (contentType === 'video' && data.cover) {
      // 无视频URL但有封面 - 显示封面截图
      var unavailableMsg = '该平台暂不支持在线预览';
      if (platform === 'bilibili' && (data.duration || data.quality)) {
        // B站接口返回的清晰度是数字 id，直接拼成「时长 77 · 64」没人看得懂
        var biliQuality = {16: '360P', 32: '480P', 64: '720P', 80: '1080P', 112: '1080P+'};
        var qText = biliQuality[data.quality] || (typeof data.quality === 'string' && !/^\d+$/.test(data.quality) ? data.quality : '');
        unavailableMsg = '暂不支持在线预览' + (data.duration ? ' · 时长 ' + data.duration + ' 秒' : '') + (qText ? ' · ' + qText : '');
      } else if (platform === 'generic') {
        unavailableMsg = '网页视频 · 已解析，点击下载';
        if (data.duration) unavailableMsg += ' · 时长 ' + data.duration + ' 秒';
      } else if (platform === 'x') {
        unavailableMsg = 'X 视频 · 已解析，点击下载';
        if (data.duration) unavailableMsg += ' · 时长 ' + data.duration + ' 秒';
      }
      html += '<div class="preview-unavailable">' +
        '<i data-lucide="film"></i>' +
        '<span class="preview-unavailable-text">' + unavailableMsg + '</span>' +
        (data.cover ? '<img class="preview-unavailable-cover" src="' + escAttr(data.cover) + '" alt="封面">' : '') +
      '</div>';
    } else if (contentType === 'image' && data.images && data.images.length > 0) {
      // 图片画廊 - 网格布局，多图自适应
      var galleryDataKey = '_gallery_' + Date.now();
      window[galleryDataKey] = data.images;
      var gridClass = data.images.length >= 2 ? 'preview-gallery grid-layout' : 'preview-gallery';
      html += '<div class="preview-body"><div class="' + gridClass + '">';
      data.images.forEach(function(img, idx) {
        var imgUrl = img.url || img;
        html += '<div class="preview-gallery-item" data-gallery="' + galleryDataKey + '" data-index="' + idx + '">' +
          '<img src="' + escAttr(imgUrl) + '" alt="图片 ' + (idx + 1) + '" loading="lazy">' +
          (data.images.length > 1 ? '<span class="gallery-index">' + (idx + 1) + '/' + data.images.length + '</span>' : '') +
        '</div>';
      });
      html += '</div></div>';
    } else if (contentType === 'image' && data.cover) {
      // 单图
      var singleKey = '_single_' + Date.now();
      window[singleKey] = [{url: data.cover}];
      html += '<div class="preview-body"><div class="preview-gallery">' +
        '<div class="preview-gallery-item" data-gallery="' + singleKey + '" data-index="0">' +
          '<img src="' + escAttr(data.cover) + '" alt="封面" loading="lazy">' +
        '</div>' +
      '</div></div>';
    } else if (contentType === 'animated') {
      // 实况照片：图片网格展示 + 实况标记，不预览视频
      var liveImages = data.images || [];

      html += '<div class="preview-body">';

      // 实况照片横幅（MD3 token 配色，不再内联 hex）
      // 2026-12-16：轮播里既有实况图也有普通图，全部展示；实况数单独标出，
      // 不再把整组说成「N 张实况」（此前后端只传实况对、前端又见图就打实况标）。
      var liveCount = liveImages.filter(function(img) { return img && img.video_url; }).length;
      html += '<div class="live-banner">' +
        '<span class="live-banner-chip"><i data-lucide="sparkles"></i>实况照片</span>' +
        '<span class="live-banner-count">' + liveImages.length + ' 张' +
          (liveCount ? '（' + liveCount + ' 张实况）' : '') + '</span>' +
      '</div>';

      // 图片网格（同普通图文）；只有真正带 video_url 的才打「实况」角标
      if (liveImages.length > 0) {
        var liveDataKey = '_live_gallery_' + Date.now();
        window[liveDataKey] = liveImages;
        var gridClass = liveImages.length >= 2 ? 'preview-gallery grid-layout' : 'preview-gallery';
        html += '<div class="' + gridClass + '">';
        liveImages.forEach(function(img, idx) {
          var imgUrl = img.url || img;
          var isLive = !!(img && img.video_url);
          html += '<div class="preview-gallery-item" data-gallery="' + liveDataKey + '" data-index="' + idx + '">' +
            '<img src="' + escAttr(imgUrl) + '" alt="' + (isLive ? '实况照片 ' : '图片 ') + (idx + 1) + '" loading="lazy">' +
            '<span class="gallery-index">' + (idx + 1) + '/' + liveImages.length + '</span>' +
            (isLive ? '<span class="live-badge"><i data-lucide="sparkles"></i> 实况</span>' : '') +
          '</div>';
        });
        html += '</div>';
      }

      html += '</div>';
    } else {
      // 兜底：无可用预览
      // generic（网页视频）常常拿不到封面且 m3u8 无法内联播放，
      // 但解析已成功、下载按钮可用 —— 不能显示成"不可用"
      var unavailableText = '暂无可用预览';
      if (platform === 'generic') {
        unavailableText = '网页视频 · 已解析，点击下载';
        if (data.duration) unavailableText += ' · 时长 ' + data.duration + ' 秒';
      }
      html += '<div class="preview-unavailable">' +
        '<i data-lucide="eye-off"></i>' +
        '<span class="preview-unavailable-text">' + unavailableText + '</span>' +
      '</div>';
    }

    // 底部操作栏
    html += '<div class="preview-footer">' +
      '<span class="platform-tag plat-' + escAttr(platform) + '">' + plabel + '</span>' +
      '<span class="preview-footer-type">' +
        (contentType === 'video' ? '视频' : contentType === 'image' ? '图文' : '实况照片') +
      '</span>' +
    '</div>';

    preview.innerHTML = html;
    lucide.createIcons();
    // B站等封面有防盗链，失败时别留破图图标 + 「封面」alt，直接收起只保留说明
    Array.prototype.forEach.call(preview.querySelectorAll('.preview-unavailable img'), function(img) {
      function hideBroken() { if (img.parentNode) img.remove(); }
      img.addEventListener('error', hideBroken);
      if (img.complete && !img.naturalWidth) hideBroken();
    });

    // === 视频错误处理（不销毁video，显示错误浮层带刷新按钮） ===
    function _showVideoError(video, shareUrl) {
      if (!video || !video.parentNode) return;
      // 避免重复创建错误提示
      if (video.parentNode.querySelector('.preview-video-error')) return;
      
      video.hidden = true;
      var errEl = document.createElement('div');
      errEl.className = 'preview-video-error';
      errEl.innerHTML = '<i data-lucide="alert-circle"></i>' +
        '<span class="preview-video-error-text">视频无法播放，可能链接已过期</span>' +
        '<button class="preview-video-refresh-btn" data-share-url="' + escAttr(shareUrl) + '">刷新链接</button>';
      video.parentNode.appendChild(errEl);
      
      // 刷新按钮：重新解析后重试
      errEl.querySelector('.preview-video-refresh-btn').addEventListener('click', function() {
        var sUrl = this.getAttribute('data-share-url');
        // 移除错误浮层
        if (errEl.parentNode) errEl.parentNode.removeChild(errEl);
        // 显示视频，加上loading指示器
        video.hidden = false;
        var player = video.closest('.preview-player');
        if (player) {
          var spinner = document.createElement('div');
          spinner.className = 'preview-video-loading';
          spinner.innerHTML = '<span class="spinner"></span>';
          player.appendChild(spinner);
          // 视频开始播放时自动移除spinner
          video.addEventListener('loadeddata', function() {
            if (spinner.parentNode) spinner.parentNode.removeChild(spinner);
          }, { once: true });
        }
        var refreshSrc = '/api/media/proxy?url=' + encodeURIComponent(sUrl) + '&t=' + Date.now();
        var source = video.querySelector('source');
        if (source) source.src = refreshSrc;
        video.load();
      });
      
      lucide.createIcons();
    }

    preview.querySelectorAll('video').forEach(function(video) {
      video.addEventListener('error', function() {
        _showVideoError(video, url);
      });
    });

    // 预览播放器内的视频增加加载指示器，8秒超时防止黑屏一直转
    preview.querySelectorAll('.preview-player video').forEach(function(video) {
      var loading = document.createElement('div');
      loading.className = 'preview-video-loading';
      loading.innerHTML = '<span class="spinner"></span>';
      var player = video.closest('.preview-player');
      if (player) {
        player.appendChild(loading);
      }
      var loadTimeout = setTimeout(function() {
        // 移除 spinner（超时后不再转圈）
        if (loading.parentNode) loading.parentNode.removeChild(loading);
        if (video.readyState < 2) { // HAVE_CURRENT_DATA = 2 — 还没数据，说明文件大/CDN慢
          // 不是错误，显示"仍在加载"提示，之后继续等待数据到达
          var slowEl = document.createElement('div');
          slowEl.className = 'preview-video-slow';
          slowEl.textContent = '视频较大，加载中（可能需要 10~20 秒）…';
          player.appendChild(slowEl);
        }
        lucide.createIcons();
      }, 8000);
      function _removeSlowHint() {
        var s = player.querySelector('.preview-video-slow');
        if (s) s.remove();
      }
      video.addEventListener('loadeddata', function() {
        clearTimeout(loadTimeout);
        if (loading.parentNode) loading.parentNode.removeChild(loading);
        _removeSlowHint();
      });
      video.addEventListener('error', function() {
        clearTimeout(loadTimeout);
        if (loading.parentNode) loading.parentNode.removeChild(loading);
        _removeSlowHint();
      });
    });

    // 绑定下载按钮
    var dlBtn = preview.querySelector('.preview-download-btn');
    if (dlBtn) {
      dlBtn.onclick = function() {
        downloadResource(url, platform, dlBtn);
      };
    }

    // 绑定深度嗅探按钮（L2：L0/L1 拿不到流时的浏览器嗅探；结果落本预览区的盒子）
    var sniffBtn = preview.querySelector('.preview-sniff-btn');
    if (sniffBtn) {
      sniffBtn.onclick = function() {
        runDeepSniff(url, data, sniffBtn, tgt.preview);
      };
    }

    // 绑定画廊点击事件（灯箱）
    preview.querySelectorAll('.preview-gallery-item').forEach(function(item) {
      item.addEventListener('click', function() {
        var key = item.dataset.gallery;
        var idx = parseInt(item.dataset.index);
        var images = window[key];
        if (images && images.length > 0) {
          openLightbox(images, idx);
        }
      });
    });

  }

  // ========== 深度嗅探（L2：DrissionPage 浏览器嗅探） ==========
  // L0 直链 / L1 静态解析拿不到流时，真实浏览器过 WAF + 监听网络 +
  // 跨域 iframe 播放器提升，抓 m3u8/mp4 并带 Referer 入下载队列。
  function runDeepSniff(pageUrl, data, btn, boxHostSel) {
    // 盒子在调用方容器内（失败态在 status、预览态在 preview），按宿主找
    var host = boxHostSel ? $(boxHostSel) : null;
    var box = host ? host.querySelector('.sniff-result') : null;
    if (!box) return;
    var iconHtml = '<i data-lucide="search"></i>';
    btn.disabled = true;
    btn.innerHTML = iconHtml + '嗅探中…';
    box.hidden = false;
    box.innerHTML = '<div class="sniff-loading"><span class="spinner"></span>' +
      '<span>正在用浏览器抓取播放地址，约需 30~60 秒，请稍候</span></div>';
    lucide.createIcons();

    api('/api/sniff', { method: 'POST', body: { url: pageUrl, timeout: 40 }, timeout: 120 }).then(function(res) {
      btn.disabled = false;
      btn.innerHTML = iconHtml + '重新嗅探';
      lucide.createIcons();
      if (!res.ok || !res.streams || !res.streams.length) {
        box.innerHTML = '<div class="sniff-empty"><i data-lucide="alert-circle"></i>' +
          '<span>嗅探未命中：' + escHtml(res.error || '页面未发现流地址') + '</span></div>';
        lucide.createIcons();
        return;
      }
      // 命中后收敛上方 L1 红字——自动嗅探命中即整体流程成功，
      // 红字「解析失败」一直挂着会被误读为整个流程失败
      var errSpan = host.querySelector('.sniff-l1-err');
      if (errSpan) {
        errSpan.textContent = '直连被拦截，已改用浏览器抓取播放地址，成功命中 ↓';
      }
      host.classList.remove('error');
      var methodLabels = { main: '主页面监听', player: '播放器提升', js: 'JS Hook' };
      // hint 优先级：书签提示 > 解析标题 > 嗅探拿到的页面标题
      // （解析失败场景 data.title 为空，没有 res.title 兜底文件名会退化成 URL 末段）
      var hint = (downloadHints[pageUrl] && downloadHints[pageUrl].title) || data.title || res.title || '';
      var html = '<div class="sniff-meta">命中 ' + res.streams.length + ' 条流 · ' +
        escHtml(methodLabels[res.method] || res.method || '-') + ' · ' + res.elapsed + 's' +
        (res.player_url ? ' · 播放器: ' + escHtml(shortenUrl(res.player_url, 50)) : '') + '</div>';
      res.streams.forEach(function(s, i) {
        html += '<div class="sniff-stream-row">' +
          '<span class="sniff-kind">' + escHtml(s.kind) + '</span>' +
          '<span class="sniff-url" title="' + escAttr(s.url) + '">' + escHtml(shortenUrl(s.url, 90)) + '</span>' +
          '<button class="btn btn-tonal sniff-dl" data-i="' + i + '">下载</button>' +
        '</div>';
      });
      box.innerHTML = html;
      box._sniff = { streams: res.streams, hint: hint };
      box.querySelectorAll('.sniff-dl').forEach(function(b) {
        b.onclick = function() {
          var st = box._sniff;
          var s = st.streams[parseInt(this.dataset.i, 10)];
          if (!s) return;
          this.disabled = true;
          this.textContent = '入队…';
          api('/api/video/download', { method: 'POST', body: {
            url: s.url, platform: 'generic',
            referer: s.referer || '',
            filename_hint: st.hint,
          } }).then(function(r) {
            pollResourceDownload(r.task_id, b, '<i data-lucide="download"></i>');
          }).catch(function(err) {
            b.disabled = false;
            b.textContent = '失败';
            lucide.createIcons();
            toast('入队失败：' + err.message, 'error');
          });
        };
      });
      lucide.createIcons();
    }).catch(function(err) {
      btn.disabled = false;
      btn.innerHTML = iconHtml + '深度嗅探';
      box.innerHTML = '<div class="sniff-empty"><i data-lucide="alert-circle"></i>' +
        '<span>嗅探失败：' + escHtml(err.message) + '</span></div>';
      lucide.createIcons();
    });
  }

  function shortenUrl(u, n) {
    if (!u || u.length <= n) return u;
    return u.slice(0, n - 12) + '…' + u.slice(-10);
  }

  // 下载资源
  // btn = 状态落点：内联列表按钮传自己，详情主按钮不传走默认。
  // 之前内联按钮点完全程写在主按钮上 —— 批量列表视图里主按钮压根
  // 不在 DOM，btn.disabled 直接 null 崩，状态还跑到看不见的地方去。
  // 三态与音乐页对齐：下载中（禁用）/ 已下载 / 下载失败，后两者
  // 都留在按钮上当反馈，不再 2 秒后抹回「下载」。
  function downloadResource(url, platform, btn) {
    // 兜底：调用方没传按钮时取首个可见预览区的下载按钮（class 化，双 Tab 无 id 冲突）
    btn = btn || document.querySelector('.preview-download-btn');
    if (!btn) return;
    // 已下载 => 再点就是打开所在文件夹（与音乐页绿勾同一约定），不再重复下载
    if (btn.classList.contains('is-done') && btn.dataset.doneFile
        && typeof openFileDir === 'function') {
      openFileDir(btn.dataset.doneFile);
      return;
    }
    var iconHtml = '<i data-lucide="download"></i>';
    var idleText = '下载';
    btn.disabled = true;
    btn.classList.remove('is-done');
    btn.removeAttribute('data-done-file');
    btn.removeAttribute('title');
    btn.innerHTML = iconHtml + '下载中…';
    lucide.createIcons();
    
    // 使用统一下载接口（书签场景带命名提示；探测命中项带 Referer 防盗链）
    var h = downloadHints[url] || {};
    var hint = h.title || '';
    function startRequest() {
      api('/api/video/download', { method: 'POST', body: { url: url, platform: platform, filename_hint: hint, referer: h.referer || '', folder: h.folder || '' } }).then(function(result) {
        pollResourceDownload(result.task_id, btn, iconHtml);
      }).catch(function(err) {
        // M4：轻量版缺少 ffmpeg 导致失败时，确认后按需下载再自动重试一次
        if (/ffmpeg/i.test(String((err && err.message) || '')) && typeof window.dkEnsureFfmpeg === 'function') {
          window.dkEnsureFfmpeg('下载此视频').then(function(ok) {
            if (ok) {
              btn.disabled = true;
              btn.innerHTML = iconHtml + '下载中…';
              startRequest();
            } else {
              btn.disabled = false;
              btn.innerHTML = iconHtml + idleText;
              lucide.createIcons();
            }
          });
          return;
        }
        btn.disabled = false;
        btn.innerHTML = iconHtml + '下载失败';
        lucide.createIcons();
        toast('下载失败：' + err.message, 'error');
      });
    }
    if ((platform === 'bilibili' || platform === 'youtube') && typeof window.dkEnsureFfmpeg === 'function') {
      window.dkEnsureFfmpeg(platform === 'bilibili' ? '下载 B站高清视频' : '下载 YouTube 视频').then(function(ok) {
        if (ok) {
          startRequest();
        } else {
          btn.disabled = false;
          btn.innerHTML = iconHtml + idleText;
          lucide.createIcons();
        }
      });
    } else {
      startRequest();
    }
  }
  
  // 轮询下载状态
  function pollResourceDownload(taskId, btn, iconHtml) {
    api('/api/video/' + taskId).then(function(info) {
      if (info.status === 'done') {
        // 完成态保持（对齐音乐页 dl-ok）。抹回「下载」等于把
        // 「下过了」的反馈擦掉，用户还得自己去下载目录确认一遍
        btn.disabled = false;
        btn.innerHTML = iconHtml + '已下载';
        lucide.createIcons();
        btn.classList.add('is-done');
        btn.dataset.doneFile = (info.files && info.files[0]) || info.filename || '';
        btn.title = '已下载，点击打开所在文件夹';
        toast('下载完成' + (info.files ? '：' + info.files.join(', ') : ''), 'success');
        if (state.activeTab === 'downloads' && state.downloadView === 'files') refreshFiles();
      } else if (info.status === 'failed') {
        // 失败态同样保持，按钮留着当反馈、可点重试
        btn.disabled = false;
        btn.classList.remove('is-done');
        btn.innerHTML = iconHtml + '下载失败';
        lucide.createIcons();
        toast('下载失败：' + (info.error || '未知错误'), 'error');
      } else if (info.status === 'cancelled' || info.status === 'paused') {
        // 取消/暂停是终态：必须停止轮询并恢复按钮，否则按钮永远卡在
        // 「下载中 xx%」且每 1.5s 无限请求（后端已返回 cancelled/paused，
        // 但旧逻辑只认 done/failed，其余一律走 else 递归 setTimeout）。
        btn.disabled = false;
        btn.classList.remove('is-done');
        btn.innerHTML = iconHtml + (info.status === 'cancelled' ? '已取消' : '已暂停');
        lucide.createIcons();
        toast(info.status === 'cancelled' ? '下载已取消' : '下载已暂停', 'info');
        return;  // 不再递归轮询
      } else {
        // 后端 GET /api/video/{id} 现在会合并队列任务的实时进度：
        // 有总大小就显示百分比（封顶 99%，100% 留给「已下载」），
        // 拿不到总大小时继续显示「下载中…」，不假装 0%。
        var p = Number(info.progress) || 0;
        if (p > 0) {
          var pct = Math.min(99, Math.floor(p * 100));
          btn.innerHTML = iconHtml + '下载中 ' + pct + '%';
          lucide.createIcons();
        }
        setTimeout(function() { pollResourceDownload(taskId, btn, iconHtml); }, 1500);
      }
    }).catch(function() {
      setTimeout(function() { pollResourceDownload(taskId, btn, iconHtml); }, 1500);
    });
  }
  
  // ========== 批量下载模块 ==========
  // 命名提示：url → {title, folder}（书签模式填充；下载时作为文件名依据）
  var downloadHints = {};
  
  // 开始批量下载（存在书签命名提示时随 items 下发）
  function startBatchDownload(urls) {
    function runBatch() {
      toast('开始批量下载 ' + urls.length + ' 个视频...', 'info');

      var body = { urls: urls };
      if (urls.some(function(u) { return downloadHints[u]; })) {
        // items 必须全量覆盖 urls（后端以 items 为权威工作列表）
        body.items = urls.map(function(u) {
          var h = downloadHints[u] || {};
          return { url: u, title: h.title || '', folder: h.folder || '' };
        });
      }
      api('/api/video/batch-download', { method: 'POST', body: body }).then(function(result) {
        pollBatchDownload(result.task_id);
      }).catch(function(err) {
        toast('批量下载失败：' + err.message, 'error');
      });
    }
    var needsFfmpeg = (urls || []).some(function(u) {
      return /bilibili\.com|b23\.tv|youtube\.com|youtu\.be/i.test(String(u || ''));
    });
    if (needsFfmpeg && typeof window.dkEnsureFfmpeg === 'function') {
      window.dkEnsureFfmpeg('批量下载 B站/YouTube 视频').then(function(ok) {
        if (ok) runBatch();
      });
    } else {
      runBatch();
    }
  }
  
  // 轮询批量下载状态
  function pollBatchDownload(taskId) {
    api('/api/video/batch/' + taskId).then(function(info) {
      if (info.status === 'done') {
        var msg = '批量下载完成！成功: ' + info.completed + ', 失败: ' + info.failed;
        toast(msg, info.failed > 0 ? 'warning' : 'success');
        if (state.activeTab === 'downloads' && state.downloadView === 'files') refreshFiles();
      } else if (info.status === 'failed') {
        toast('批量下载失败', 'error');
      } else if (info.status === 'cancelled' || info.status === 'paused') {
        // 取消/暂停是终态：停止轮询，否则无限请求（同单作品链路）
        toast(info.status === 'cancelled' ? '批量下载已取消' : '批量下载已暂停', 'info');
        return;
      } else {
        // 进度只在变化时提示（原来每 2s 弹一条、存活 3s，进度 toast 刷屏挡界面）
        var progress = info.completed + '/' + info.total;
        if (window.__dlkLastBatchProgress !== progress) {
          window.__dlkLastBatchProgress = progress;
          toast('下载进度: ' + progress, 'info');
        }
        setTimeout(function() { pollBatchDownload(taskId); }, 2000);
      }
    }).catch(function() {
      setTimeout(function() { pollBatchDownload(taskId); }, 2000);
    });
  }
