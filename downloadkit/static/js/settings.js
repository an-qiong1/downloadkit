(function() {
  'use strict';

  // 文本语义色只切 class，不写内联色（明暗主题由 token 自动适配）
  function setTextTone(el, tone) {
    if (!el) return;
    el.classList.remove('text-success', 'text-warning', 'text-error', 'text-muted');
    el.classList.add('text-' + (tone || 'muted'));
  }

  // 系统代理探测值（settings/get 附带），「跟随系统」态回显与测试都用它
  var systemProxyValue = '';

  // ========== 加载构建溯源信息（关于页）==========
  function loadBuildInfo() {
    var el = document.getElementById('about-build-info');
    if (!el) return;
    api('/api/version').then(function(d) {
      el.textContent = '版本 ' + (d.version || '-') + ' · 提交 ' + String(d.commit || '-').slice(0, 8) + ' · 构建 ' + (d.build_time || '-');
    }).catch(function() { el.textContent = ''; });
  }
  document.addEventListener('DOMContentLoaded', loadBuildInfo);


  // ========== 加载设置 ==========
  window.loadSettings = function() {
    loadPluginStatus();
    api('/api/settings/get').then(function(data) {
      var s = data.settings || {};
      
      // General
      var gen = s.general || {};
      $('#setting-download-dir').value = gen.download_dir || 'downloads';
      $('#setting-max-concurrent').value = gen.max_concurrent || 3;
      $('#setting-log-level').value = gen.log_level || 'INFO';

      // Type-specific download dirs
      $('#setting-download-dir-music').value = gen.download_dir_music || '';
      $('#setting-download-dir-video').value = gen.download_dir_video || '';
      $('#setting-download-dir-animated').value = gen.download_dir_animated || '';
      $('#setting-download-dir-images').value = gen.download_dir_images || '';
      
      // Rename strategy
      if ($('#setting-rename-strategy')) {
        $('#setting-rename-strategy').value = gen.rename_strategy || 'skip';
      }
      
      // Motion photo default
      if ($('#setting-motion-photo-default')) {
        $('#setting-motion-photo-default').checked = gen.motion_photo_default !== false;
      }
      
      // History max records
      if ($('#setting-history-max-records')) {
        $('#setting-history-max-records').value = gen.history_max_records || 1000;
      }

      // 关闭窗口是否最小化到托盘（存 config.toml，跟着「保存」一起提交）
      if ($('#setting-close-to-tray')) {
        $('#setting-close-to-tray').checked = gen.close_to_tray === true;
      }
      // 启动时是否自动恢复下载队列（默认开启）
      if ($('#setting-queue-resume-on-start')) {
        $('#setting-queue-resume-on-start').checked = gen.queue_resume_on_start !== false;
      }
      // 启动时是否自动检查更新（默认开启）
      if ($('#setting-auto-check-update')) {
        $('#setting-auto-check-update').checked = gen.auto_check_update !== false;
      }
      // 剪贴板感知 / 系统右键（默认开启）
      if ($('#setting-clipboard-watch')) {
        $('#setting-clipboard-watch').checked = gen.clipboard_watch !== false;
      }
      if ($('#setting-system-context-menu')) {
        $('#setting-system-context-menu').checked = gen.system_context_menu !== false;
      }

      // 开机自启动写的是注册表、不在 config.toml 里，得单独查一次
      loadAutostartStatus();

      // Proxy（三态 P3-1：off / system / manual）
      var proxy = s.proxy || {};
      var proxyMode = proxy.mode;
      if (proxyMode !== 'off' && proxyMode !== 'system' && proxyMode !== 'manual') {
        // 旧配置没有 mode 字段：与服务端 proxy.resolve_mode 同一套推导，
        // 两边不一致会出现「界面显示手动、实际走系统代理」的分裂
        proxyMode = proxy.enabled === false ? 'off'
          : (proxy.global || proxy.youtube || proxy.douyin ||
             proxy.bilibili || proxy.xiaohongshu) ? 'manual'
          : 'system';
      }
      var modeRadio = $('#setting-proxy-mode-' + proxyMode);
      if (modeRadio) modeRadio.checked = true;
      systemProxyValue = data.proxy_system || '';
      $('#setting-proxy-global').value = proxy.global || '';
      $('#setting-proxy-youtube').value = proxy.youtube || '';
      $('#setting-proxy-douyin').value = proxy.douyin || '';
      $('#setting-proxy-bilibili').value = proxy.bilibili || '';
      $('#setting-proxy-xiaohongshu').value = proxy.xiaohongshu || '';

      // Cookie 不再在界面上暴露文件路径：登录统一走「登录并获取」，
      // 由后端把读到的 Cookie 写进 config。老配置里的
      // cookie.douyin_path / bilibili_path 仍然有效（后端照常读），
      // 只是这里不再回读、保存时也不覆盖 —— 见 saveSettings 的说明。

      // Update proxy field disabled state
      updateProxyFields();

      // Update download dir display: show actual resolved absolute path + status
      updateDownloadDirDisplay(gen.download_dir || './downloads');

      // 分类路径只读预览跟着填一次
      renderDirPreview();

      // 异步回填后同步 MD3 控件（原生控件的值刚被改过）
      if (typeof syncChips === 'function') {
        ['setting-rename-strategy', 'setting-log-level'].forEach(function (id) {
          var n = document.getElementById(id);
          if (n) syncChips(n);
        });
        ['setting-max-concurrent', 'setting-history-max-records'].forEach(function (id) {
          var n = document.getElementById(id);
          if (n && n.parentNode && n.parentNode.classList.contains('is-stepper')) {
            var shown = n.parentNode.querySelector('.step-value');
            if (shown) shown.textContent = n.value;
          }
        });
      }

      // 异步填完根目录后同步「已知根目录」，否则首次改目录时分类不会跟着走
      lastDirRoot = String($('#setting-download-dir').value || '').trim();
    }).catch(function(err) {
      toast('加载设置失败: ' + err.message, 'error');
    });
  };

  // ========== 显示下载目录的实际路径和状态 ==========
  function updateDownloadDirDisplay(rawPath) {
    var actualEl = $('#setting-download-dir-actual');
    var statusEl = $('#setting-download-dir-status');
    if (!actualEl) return;

    api('/api/settings/download-dir-info?path=' + encodeURIComponent(rawPath || ''))
      .then(function(info) {
        actualEl.textContent = info.absolute || '(未解析)';
        actualEl.title = info.absolute || '';
        if (info.ok) {
          statusEl.innerHTML = '<span class="dir-ok"><i data-lucide="circle-check"></i>可用</span>';
        } else {
          var msg = (typeof info.message === 'string') ? info.message : (info.message && (info.message.error || info.message.detail)) || '不可用';
          var tip = (typeof info.message === 'string') ? info.message : JSON.stringify(info.message || '');
          statusEl.innerHTML = '<span class="dir-bad" title="' + escAttr(tip) + '"><i data-lucide="circle-x"></i>' + escHtml(msg) + '</span>';
        }
        if (window.lucide) lucide.createIcons({ root: statusEl });
      })
      .catch(function(err) {
        actualEl.textContent = '(检查失败)';
        var errMsg = (err && err.message) ? err.message : String(err);
        statusEl.innerHTML = '<span class="dir-bad"><i data-lucide="circle-x"></i>' + escHtml(errMsg) + '</span>';
        if (window.lucide) lucide.createIcons({ root: statusEl });
      });
  }

  // ========== 分类路径只读预览（P1-3：主界面只留总目录）==========
  // input 后缀 → 实际文件夹名（video 那一栏的文件夹叫 videos）
  var DIR_PREVIEW_CATS = { music: 'music', video: 'videos', animated: 'animated', images: 'images' };

  // 根目录的「上一次已知值」。放模块级：loadSettings 异步填值时也要刷新，
  // 否则 change 事件里闭包捕获的还是初始化时的空串，syncCategoryDirs 会提前 return，
  // 分类目录就不同步了（2026-09-27 走查时发现）。
  var lastDirRoot = '';

  function renderDirPreview() {
    var rootEl = $('#setting-download-dir');
    var root = String(rootEl ? rootEl.value : '').replace(/[\\/]+$/, '');
    if (!root) return;
    Object.keys(DIR_PREVIEW_CATS).forEach(function(key) {
      var code = $('#dir-preview-' + key);
      if (!code) return;
      var catEl = $('#setting-download-dir-' + key);
      var v = String(catEl && catEl.value || '').trim();
      // 分类没被单独改过（空值 / 等于根目录派生值）就展示派生路径
      code.textContent = v ? v : (root + '/' + DIR_PREVIEW_CATS[key]);
      code.title = code.textContent;
    });
  }

  // ========== Windows 原生目录选择 ==========
  function pickDirectory(inputId) {
    var input = $('#' + inputId);
    if (!input) return;
    var initial = input.value || '';

    // 按钮置灰
    var btn = document.querySelector('[id^="setting-browse-dir"][id$="' + inputId.replace('setting-download-dir-', '').replace('setting-download-dir', '') + '"]');
    // 简单方案：直接 disable 所有 browse 按钮中跟当前 inputId 匹配的
    var allBrowse = document.querySelectorAll('[id^="setting-browse-"]');
    allBrowse.forEach(function(b) { b.disabled = true; });

    api('/api/utils/pick-directory', {
      method: 'POST',
      body: { initial: initial }
    })
    .then(function(res) {
      allBrowse.forEach(function(b) { b.disabled = false; });
      if (!res || !res.ok) {
        if (res && res.cancelled) {
          // 用户取消，静默
          return;
        }
        toast('选择目录失败: ' + (res && res.error || '未知错误'), 'error');
        return;
      }
      input.value = res.path;
      // 触发 input 事件让"实际路径"和"状态"实时刷新
      input.dispatchEvent(new Event('input', { bubbles: true }));
      // 程序赋值不会自己发 change，手动补一个 —— 根目录的 change 监听靠它
      // 把分类目录一起带过去（见 syncCategoryDirs）
      input.dispatchEvent(new Event('change', { bubbles: true }));
      toast('已选择：' + res.path, 'success');
    })
    .catch(function(err) {
      allBrowse.forEach(function(b) { b.disabled = false; });
      toast('请求失败: ' + err.message, 'error');
    });
  }

  // ========== Update proxy field state ==========
  function currentProxyMode() {
    var el = document.querySelector('input[name="setting-proxy-mode"]:checked');
    return el ? el.value : 'system';
  }

  function updateProxyFields() {
    var mode = currentProxyMode();
    var fields = [
      'setting-proxy-global', 'setting-proxy-youtube',
      'setting-proxy-douyin', 'setting-proxy-bilibili', 'setting-proxy-xiaohongshu'
    ];
    fields.forEach(function(id) {
      // 只有手动模式才让编辑：关闭/跟随系统下填的地址不生效，
      // 留着可编辑会让人以为改了就有效
      $('#' + id).disabled = (mode !== 'manual');
    });
    updateProxySystemHint();
  }

  // 「跟随系统」态回显系统代理探测值，否则这一态就是个黑盒
  function updateProxySystemHint() {
    var hint = $('#proxy-system-hint');
    if (!hint) return;
    if (currentProxyMode() === 'system') {
      hint.hidden = false;
      hint.textContent = systemProxyValue
        ? '当前系统代理：' + systemProxyValue
        : '未检测到系统代理设置（当前等于直连）';
    } else {
      hint.hidden = true;
    }
  }

  // ========== 代理测试（P3-1）==========
  // 测「当前模式实际会用的出口」：关闭→直连、跟随系统→系统代理、
  // 手动→全局地址。端点永远 200，可用性看 body.ok。
  function testProxy() {
    var mode = currentProxyMode();
    var out = $('#proxy-test-result');
    var proxy = '';
    if (mode === 'system') {
      proxy = systemProxyValue;
      if (!proxy) {
        out.textContent = '未检测到系统代理设置';
        setTextTone(out, 'error');
        return;
      }
    } else if (mode === 'manual') {
      proxy = ($('#setting-proxy-global').value || '').trim();
      if (!proxy) {
        out.textContent = '请先填写全局代理地址';
        setTextTone(out, 'error');
        return;
      }
    }
    // off / 空值 = 测直连，验证网络本身通不通

    var btn = $('#proxy-test-btn');
    btn.disabled = true;
    btn.textContent = '测试中…';
    out.textContent = '';
    setTextTone(out, 'muted');
    api('/api/proxy/test', { method: 'POST', body: { proxy: proxy } })
      .then(function(r) {
        out.textContent = r.message || (r.ok ? '连接成功' : '连接失败');
        setTextTone(out, r.ok ? 'success' : 'error');
      })
      .catch(function(err) {
        out.textContent = '测试失败: ' + err.message;
        setTextTone(out, 'error');
      })
      .finally(function() {
        btn.disabled = false;
        btn.textContent = '测试连接';
      });
  }

  // ========== 开机自启动 ==========
  // 与其它设置分开处理的两个原因：
  //   1. 它写的是注册表（系统状态），不是 config.toml；
  //   2. 勾完必须立即生效 —— 攒到「保存」再提交，用户会以为开关坏了。
  function loadAutostartStatus() {
    var box = $('#setting-autostart');
    var hint = $('#setting-autostart-hint');
    if (!box) return;
    api('/api/settings/autostart').then(function(st) {
      box.disabled = !st.available;
      box.checked = !!st.enabled;
      if (hint) {
        // 不可用时把原因亮出来（例如「源码运行没有可自启的程序」），
        // 否则用户点不动只会觉得程序有 bug
        hint.textContent = st.available ? '' : (st.reason || '当前环境不支持');
        setTextTone(hint, st.available ? 'muted' : 'warning');
      }
    }).catch(function(err) {
      if (hint) { hint.textContent = '查询失败: ' + err.message; setTextTone(hint, 'error'); }
    });
  }

  function toggleAutostart(enabled) {
    var box = $('#setting-autostart');
    var hint = $('#setting-autostart-hint');
    if (box) box.disabled = true;
    if (hint) { hint.textContent = '处理中…'; setTextTone(hint, 'muted'); }

    api('/api/settings/autostart', { method: 'POST', body: { enabled: enabled } })
      .then(function(st) {
        if (box) { box.checked = !!st.enabled; box.disabled = !st.available; }
        if (hint) { hint.textContent = st.message || ''; setTextTone(hint, 'success'); }
        toast(st.message || '已更新', 'success');
      })
      .catch(function(err) {
        // 失败要把勾还原，不能停在「看起来已开启」的假状态上
        if (box) { box.checked = !enabled; box.disabled = false; }
        if (hint) { hint.textContent = err.message; setTextTone(hint, 'error'); }
        toast('设置失败: ' + err.message, 'error');
      });
  }

  // ========== 保存设置 ==========
  function saveSettings() {
    var data = {};
    
    // General
    data.general = {
      download_dir: $('#setting-download-dir').value || 'downloads',
      download_dir_music: $('#setting-download-dir-music').value || '',
      download_dir_video: $('#setting-download-dir-video').value || '',
      download_dir_animated: $('#setting-download-dir-animated').value || '',
      download_dir_images: $('#setting-download-dir-images').value || '',
      max_concurrent: parseInt($('#setting-max-concurrent').value) || 3,
      log_level: $('#setting-log-level').value,
      rename_strategy: $('#setting-rename-strategy').value || 'skip',
      motion_photo_default: $('#setting-motion-photo-default').checked,
      history_max_records: parseInt($('#setting-history-max-records').value) || 1000,
      close_to_tray: $('#setting-close-to-tray') ? $('#setting-close-to-tray').checked : false,
      queue_resume_on_start: $('#setting-queue-resume-on-start') ? $('#setting-queue-resume-on-start').checked : true,
      auto_check_update: $('#setting-auto-check-update') ? $('#setting-auto-check-update').checked : true,
      clipboard_watch: $('#setting-clipboard-watch') ? $('#setting-clipboard-watch').checked : true,
      system_context_menu: $('#setting-system-context-menu') ? $('#setting-system-context-menu').checked : true
    };
    
    // Proxy（三态：mode 是唯一真值；旧 enabled 字段不再写入，
    // 服务端 resolve_mode 先读 mode，残留的旧值不会被读到）
    data.proxy = {
      mode: currentProxyMode(),
      global: $('#setting-proxy-global').value || '',
      youtube: $('#setting-proxy-youtube').value || '',
      douyin: $('#setting-proxy-douyin').value || '',
      bilibili: $('#setting-proxy-bilibili').value || '',
      xiaohongshu: $('#setting-proxy-xiaohongshu').value || ''
    };
    
    // 注意：不再提交 data.cookie。
    // 界面上已经没有 Cookie 路径输入框了，如果照旧提交空字符串，
    // 会把「登录并获取」写进 config 的 cookie.douyin_path /
    // bilibili_path 直接抹掉 —— 保存一次设置 = 登录态全丢。
    // 段级更新本来就不要求每段都在，省略 cookie 段即「不改」。
    
    $('#settings-save').disabled = true;
    $('#settings-save').textContent = '保存中…';
    
    api('/api/settings/update', {
      method: 'POST',
      body: data
    }).then(function() {
      toast('设置已保存', 'success');
      loadSettings();
    }).catch(function(err) {
      toast('保存失败: ' + err.message, 'error');
    }).finally(function() {
      $('#settings-save').disabled = false;
      $('#settings-save').innerHTML = '<i data-lucide="save"></i>保存';
      lucide.createIcons({ root: $('#settings-save') });
    });
  }

  // ========== 恢复默认 ==========
  async function resetDefaults() {
    if (!(await uiConfirm('确定恢复默认设置？当前未保存的设置修改会丢失，登录状态保留。', {
      title: '恢复默认设置', okText: '恢复默认', danger: true
    }))) return;
    
    var defaults = {
      general: { download_dir: 'downloads', download_dir_music: '', download_dir_video: '', download_dir_animated: '', download_dir_images: '', max_concurrent: 3, log_level: 'INFO', rename_strategy: 'skip', motion_photo_default: true, history_max_records: 1000, close_to_tray: false, queue_resume_on_start: true, auto_check_update: true, clipboard_watch: true, system_context_menu: true },
      proxy: { mode: 'system', global: '', youtube: '', douyin: '', bilibili: '', xiaohongshu: '' }
      // 不含 cookie 段：界面已经没有 Cookie 输入框，重置后没法再手动填。
      // 把登录态一起清掉等于「点一下恢复默认就得重新扫码登录」，
      // 不是用户对「恢复默认设置」的预期。
    };
    
    $('#settings-reset').disabled = true;
    
    api('/api/settings/update', {
      method: 'POST',
      body: defaults
    }).then(function() {
      toast('已恢复默认设置', 'success');
      loadSettings();
    }).catch(function(err) {
      toast('恢复失败: ' + err.message, 'error');
    }).finally(function() {
      $('#settings-reset').disabled = false;
    });
  }

  // ========== 设置导出 / 导入（P3-3）==========
  // 导出：现拉一次 /api/settings/get（不拿页面里可能过期的值），
  // 落成带时间戳的 JSON 文件。只含 general/proxy/cookie/subscription
  // 四段 —— cookie 段是文件路径不是 Cookie 内容，导出文件不携带
  // 登录态；subscription 是轮询偏好（开关/周期），换机时也该跟着走。
  function exportSettings() {
    api('/api/settings/get').then(function(data) {
      var s = data.settings || {};
      var payload = {
        app: 'downloadkit',
        exported_at: new Date().toISOString(),
        settings: {
          general: s.general || {},
          proxy: s.proxy || {},
          cookie: s.cookie || {},
          subscription: s.subscription || {}
        }
      };
      var blob = new Blob([JSON.stringify(payload, null, 2)],
                          { type: 'application/json' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      var d = new Date();
      function pad(n) { return (n < 10 ? '0' : '') + n; }
      a.href = url;
      a.download = 'downloadkit-settings-' +
        d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate()) + '.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      toast('设置已导出为 JSON 文件', 'success');
    }).catch(function(err) {
      toast('导出失败: ' + err.message, 'error');
    });
  }

  // 导入：段级白名单（general/proxy/cookie/subscription 且必须是
  // 对象），其它键一律丢掉 —— config.toml 只该有应用认识的段，
  // 脏数据进去了没有地方报错，只会安静地留着。每段都允许缺失，
  // 文件里有哪段就更哪段（settings/update 本来就按段更新）。
  function handleImportFile(e) {
    var file = e.target.files && e.target.files[0];
    e.target.value = '';   // 先清掉，同一个文件改完再导一次才选得动
    if (!file) return;

    var reader = new FileReader();
    reader.onload = async function() {
      var data;
      try {
        data = JSON.parse(reader.result);
      } catch (err) {
        toast('导入失败：不是有效的 JSON 文件', 'error');
        return;
      }
      if (!data || typeof data !== 'object' || Array.isArray(data)) {
        toast('导入失败：文件内容不是设置对象', 'error');
        return;
      }
      // 兼容带壳（{settings:{...}}）与裸（直接三段）两种写法
      var s = (data.settings && typeof data.settings === 'object')
        ? data.settings : data;
      var payload = {};
      ['general', 'proxy', 'cookie', 'subscription'].forEach(function(k) {
        if (s[k] && typeof s[k] === 'object' && !Array.isArray(s[k])) {
          payload[k] = s[k];
        }
      });
      var keys = Object.keys(payload);
      if (keys.length === 0) {
        toast('导入失败：没有可识别的设置段（general / proxy / cookie / subscription）', 'error');
        return;
      }
      if (!(await uiConfirm('导入将覆盖当前的【' + keys.join('、') + '】设置，确定？', {
        title: '导入并覆盖设置', okText: '覆盖导入', danger: true
      }))) {
        return;
      }
      api('/api/settings/update', { method: 'POST', body: payload }).then(function() {
        toast('设置已导入：' + keys.join('、'), 'success');
        loadSettings();
      }).catch(function(err) {
        toast('导入失败: ' + err.message, 'error');
      });
    };
    reader.onerror = function() {
      toast('导入失败：文件读取不出来', 'error');
    };
    reader.readAsText(file, 'utf-8');
  }

  // ========== 少值控件 MD3 化（chip 组 / 数字 stepper）==========
  // 保留原生控件当数据源（loadSettings/saveSettings 全走它们的 value），
  // 视觉隐藏后在前面挂 MD3 控件；点击写回原生并派发 change。
  var ENHANCE = {
    'setting-rename-strategy': 'chips',
    'setting-log-level': 'chips',
    'setting-max-concurrent': { kind: 'stepper', min: 1, max: 10, by: 1 },
    'setting-history-max-records': { kind: 'stepper', min: 100, max: 100000, by: 100 }
  };

  function buildChips(sel) {
    var host = document.createElement('span');
    host.className = 'enhance-host is-chips';
    sel.parentNode.insertBefore(host, sel);
    host.appendChild(sel);
    [].slice.call(sel.options).forEach(function (o) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'seg-chip';
      b.dataset.value = o.value;
      b.textContent = o.textContent;
      b.addEventListener('click', function (e) {
        e.preventDefault();
        if (sel.disabled) return;
        sel.value = o.value;
        sel.dispatchEvent(new Event('change', { bubbles: true }));
        syncChips(sel);
      });
      host.appendChild(b);
    });
    sel.addEventListener('change', function () { syncChips(sel); });
    syncChips(sel);
  }

  function syncChips(sel) {
    var host = sel.parentNode;
    if (!host || !host.classList || !host.classList.contains('is-chips')) return;
    host.querySelectorAll('.seg-chip').forEach(function (b) {
      var on = b.dataset.value === String(sel.value);
      b.classList.toggle('is-active', on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function buildStepper(inp, cfg) {
    var host = document.createElement('span');
    host.className = 'enhance-host is-stepper';
    inp.parentNode.insertBefore(host, inp);
    host.appendChild(inp);
    function mk(cls, text) {
      var e = document.createElement('button');
      e.type = 'button'; e.className = cls; e.textContent = text;
      return e;
    }
    var minus = mk('step-btn', '−'); minus.setAttribute('aria-label', '减少');
    var plus = mk('step-btn', '+'); plus.setAttribute('aria-label', '增加');
    // 原生 input 被视觉隐藏（当数据源），另建一个可见的数值显示
    var shown = document.createElement('span');
    shown.className = 'step-value';
    shown.textContent = inp.value || String(cfg.min);
    host.appendChild(minus); host.appendChild(shown); host.appendChild(inp); host.appendChild(plus);

    function commit(raw) {
      var n = parseInt(raw, 10);
      if (!(n >= cfg.min)) n = cfg.min;
      if (n > cfg.max) n = cfg.max;
      n = Math.round(n / cfg.by) * cfg.by;
      n = Math.min(cfg.max, Math.max(cfg.min, n));
      inp.value = String(n);
      shown.textContent = String(n);
      inp.dispatchEvent(new Event('change', { bubbles: true }));
    }
    minus.addEventListener('click', function (e) { e.preventDefault(); commit((parseInt(inp.value,10)||cfg.min) - cfg.by); });
    plus.addEventListener('click', function (e) { e.preventDefault(); commit((parseInt(inp.value,10)||cfg.min) + cfg.by); });
    inp.addEventListener('change', function () {
      var n = parseInt(inp.value, 10); if (!(n >= cfg.min)) n = cfg.min;
      if (n > cfg.max) n = cfg.max;
      inp.value = String(n);
      shown.textContent = String(n);
    });
  }

  function enhanceSettingsControls() {
    Object.keys(ENHANCE).forEach(function (id) {
      var c = ENHANCE[id];
      var node = document.getElementById(id);
      if (!node || !node.parentNode || node.parentNode.classList.contains('enhance-host')) return;
      if (c === 'chips') {
        node.classList.add('enhanced-native');
        buildChips(node);
      } else {
        node.classList.add('enhanced-native');
        buildStepper(node, c);
      }
    });
  }

  // ========== 浏览器插件（独立分类页）==========
  // 后端 /api/plugin/*：prepare 释放内置扩展 + 安装 Native Host + 写 HKCU；
  // 浏览器不允许静默加载本地 MV3 扩展，最后「加载解压缩的扩展 / 重新加载」必须由用户手动确认。
  var pluginState = null;

  function renderPluginStatus(st) {
    st = st || {};
    pluginState = st;

    var srcEl = $('#plugin-source-version');
    var instEl = $('#plugin-installed-version');
    var hostEl = $('#plugin-host-status');
    var regEl = $('#plugin-registry-status');
    var browsersEl = $('#plugin-browsers');
    var pathEl = $('#plugin-install-path');
    var msgEl = $('#plugin-status-message');

    if (srcEl) {
      srcEl.textContent = st.source_version ? ('v' + st.source_version) : '不可用';
      setTextTone(srcEl, st.source_version ? 'muted' : 'error');
    }
    if (instEl) {
      var installed = st.installed_version;
      instEl.textContent = installed ? ('v' + installed) : '未安装';
      setTextTone(instEl, (installed && installed === st.source_version) ? 'success' : 'warning');
    }
    if (hostEl) {
      var hostOk = !!(st.host_installed && st.host_manifest_ok);
      if (!st.host_source_available && !st.host_installed) {
        hostEl.textContent = '缺少内置 Host';
      } else {
        hostEl.textContent = hostOk ? '已安装，清单有效'
          : (st.host_installed ? '已安装，但清单无效' : '未安装');
      }
      setTextTone(hostEl, hostOk ? 'success' : 'warning');
    }
    if (regEl) {
      var reg = st.registry || {};
      if (reg.available === false) {
        regEl.textContent = '仅 Windows 需要注册';
        setTextTone(regEl, 'muted');
      } else {
        var okCount = (reg.chrome ? 1 : 0) + (reg.edge ? 1 : 0);
        regEl.textContent = 'Chrome ' + (reg.chrome ? '已注册' : '未注册') +
          ' · Edge ' + (reg.edge ? '已注册' : '未注册');
        setTextTone(regEl, okCount === 2 ? 'success' : 'warning');
      }
    }
    var browsers = st.browsers || {};
    if (browsersEl) {
      browsersEl.textContent = 'Edge ' + (browsers.edge ? '可用' : '未检测到') +
        ' · Chrome ' + (browsers.chrome ? '可用' : '未检测到');
      setTextTone(browsersEl, (browsers.edge || browsers.chrome) ? 'muted' : 'warning');
    }
    var edgeBtn = $('#plugin-open-edge-btn');
    var chromeBtn = $('#plugin-open-chrome-btn');
    if (edgeBtn) edgeBtn.disabled = !browsers.edge;
    if (chromeBtn) chromeBtn.disabled = !browsers.chrome;

    if (pathEl) {
      pathEl.textContent = st.extension_dir || '（未知）';
      pathEl.title = st.extension_dir || '';
    }
    if (msgEl) {
      if (st.connected) {
        var browserMap = { edge: 'Edge', chrome: 'Chrome', firefox: 'Firefox', opera: 'Opera', browser: '浏览器' };
        var connNames = Object.keys(st.connections || {}).map(function(k) {
          return browserMap[k] || k;
        }).join('、');
        var connVer = st.connected_version ? (' v' + st.connected_version) : '';
        msgEl.textContent = '已连接：' + (connNames || '浏览器') + connVer + '（插件已在浏览器中启用）';
        setTextTone(msgEl, 'success');
      } else {
        msgEl.textContent = st.message || (st.ready ? '插件与 Native Host 已就绪' : '尚未准备完成');
        setTextTone(msgEl, st.ready ? 'success' : 'warning');
      }
    }
  }

  function loadPluginStatus() {
    return api('/api/plugin/status').then(function(st) {
      renderPluginStatus(st);
      return st;
    }).catch(function(err) {
      var msgEl = $('#plugin-status-message');
      if (msgEl) {
        msgEl.textContent = '检测插件状态失败: ' + err.message;
        setTextTone(msgEl, 'error');
      }
      return null;
    });
  }
  window.dkRefreshPluginCard = loadPluginStatus;

  function fallbackCopyPluginText(text, onOk, onFail) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.className = 'clipboard-proxy';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    if (ok) onOk(); else onFail();
  }

  function copyPluginText(text, onOk, onFail) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(onOk).catch(function() {
        fallbackCopyPluginText(text, onOk, onFail);
      });
    } else {
      fallbackCopyPluginText(text, onOk, onFail);
    }
  }

  function copyPluginPath() {
    var path = (pluginState && pluginState.extension_dir) || '';
    if (path) {
      copyPluginText(path, function() {
        toast('已复制插件路径：' + path, 'success');
      }, function() {
        toast('复制失败，请手动选择插件目录复制', 'error');
      });
      return;
    }
    loadPluginStatus().then(function(st) {
      if (!st || !st.extension_dir) {
        toast('没有可复制的插件路径', 'error');
        return;
      }
      copyPluginText(st.extension_dir, function() {
        toast('已复制插件路径：' + st.extension_dir, 'success');
      }, function() {
        toast('复制失败，请手动选择插件目录复制', 'error');
      });
    });
  }

  function openPluginDir() {
    api('/api/plugin/open-dir', { method: 'POST' }).then(function(r) {
      if (r && r.ok) toast(r.message || '已打开插件目录', 'success');
      else toast((r && r.message) || '打开插件目录失败', 'error');
    }).catch(function(err) {
      toast('打开插件目录失败: ' + err.message, 'error');
    });
  }

  function openPluginExtensions(browser) {
    api('/api/plugin/open-extensions', { method: 'POST', body: { browser: browser } }).then(function(r) {
      if (r && r.ok) toast(r.message || '已打开扩展管理页', 'success');
      else toast((r && r.message) || '打开扩展管理页失败', 'error');
    }).catch(function(err) {
      toast('打开扩展管理页失败: ' + err.message, 'error');
    });
  }

  function preparePlugin() {
    var btn = $('#plugin-prepare-btn');
    var msgEl = $('#plugin-status-message');
    var guideEl = $('#plugin-guide');
    if (btn) { btn.disabled = true; btn.setAttribute('aria-busy', 'true'); }
    if (msgEl) {
      msgEl.textContent = '正在释放插件、安装 Native Host 并写入注册表…';
      setTextTone(msgEl, 'muted');
    }
    if (guideEl) guideEl.classList.remove('is-highlighted');

    api('/api/plugin/prepare', { method: 'POST' }).then(function(st) {
      renderPluginStatus(st);
      if (guideEl) guideEl.classList.add('is-highlighted');
      var path = (st && st.extension_dir) || '';
      if (path) {
        copyPluginText(path, function() {
          toast('插件已准备，插件路径已复制', 'success');
        }, function() {
          toast('插件已准备，请手动复制上面的插件路径', 'warning');
        });
      }
      return api('/api/plugin/open-extensions', { method: 'POST', body: { browser: 'auto' } })
        .then(function(r) {
          if (r && r.ok) toast(r.message || '已打开扩展管理页', 'success');
          else if (r && r.message) toast(r.message, 'warning');
        })
        .catch(function() {});
    }).catch(function(err) {
      if (msgEl) {
        msgEl.textContent = '准备插件失败: ' + err.message;
        setTextTone(msgEl, 'error');
      }
      toast('准备插件失败: ' + err.message, 'error');
    }).finally(function() {
      if (btn) { btn.disabled = false; btn.removeAttribute('aria-busy'); }
    });
  }

  // ========== 事件绑定 ==========
  document.addEventListener('DOMContentLoaded', function() {
    enhanceSettingsControls();
    $('#settings-save').addEventListener('click', saveSettings);
    $('#settings-reset').addEventListener('click', resetDefaults);
    $('#settings-export').addEventListener('click', exportSettings);
    $('#settings-import').addEventListener('click', function() {
      $('#settings-import-file').click();
    });
    $('#settings-import-file').addEventListener('change', handleImportFile);
    // 三态 radio 各绑一次（change 不冒泡到 document 的委托里，直接绑最稳）
    ['off', 'system', 'manual'].forEach(function(m) {
      var el = $('#setting-proxy-mode-' + m);
      if (el) el.addEventListener('change', updateProxyFields);
    });
    $('#proxy-test-btn').addEventListener('click', testProxy);

    // 开机自启动勾完立即写注册表，不等「保存」
    var autostartBox = $('#setting-autostart');
    if (autostartBox) {
      autostartBox.addEventListener('change', function() {
        toggleAutostart(this.checked);
      });
    }

    // 目录浏览按钮 - 调 Windows 原生 FolderBrowserDialog
    var browseMap = {
      'setting-browse-dir': 'setting-download-dir',
      'setting-browse-dir-music': 'setting-download-dir-music',
      'setting-browse-dir-video': 'setting-download-dir-video',
      'setting-browse-dir-animated': 'setting-download-dir-animated',
      'setting-browse-dir-images': 'setting-download-dir-images'
    };
    Object.keys(browseMap).forEach(function(btnId) {
      var btn = document.getElementById(btnId);
      if (btn) {
        btn.addEventListener('click', function() {
          var inputId = browseMap[btnId];
          pickDirectory(inputId);
        });
      }
    });

    // ===== 新增：下载目录相关事件 =====
    // 根目录换了，分类目录跟着走 —— 只改「由根目录派生出来的」，
    // 用户单独自定义过某个分类路径的不动（否则会把人家的手动设置冲掉）。
    function joinDir(root, cat) {
      return String(root || '').replace(/[\\/]+$/, '') + '/' + cat;
    }
    function syncCategoryDirs(oldRoot, newRoot) {
      if (!oldRoot || !newRoot || oldRoot === newRoot) return;
      // input 后缀 → 实际文件夹名（video 那一栏的文件夹叫 videos）
      var cats = { music: 'music', video: 'videos', animated: 'animated', images: 'images' };
      var changed = [];
      Object.keys(cats).forEach(function(key) {
        var el = $('#setting-download-dir-' + key);
        if (!el) return;
        var v = (el.value || '').trim();
        // 空值 / 正好等于「旧根目录/分类名」= 派生值 → 跟着改
        if (!v || v === joinDir(oldRoot, cats[key])) {
          el.value = joinDir(newRoot, cats[key]);
          changed.push(el.value);
        }
      });
      if (changed.length) {
        toast('分类目录已跟随更新：' + changed.length + ' 项', 'success');
      }
      renderDirPreview();
    }

    var dirInput = $('#setting-download-dir');
    if (dirInput) {
      // 根目录失焦 / 被目录对话框改掉时，把分类目录一起带过去
      dirInput.addEventListener('change', function() {
        syncCategoryDirs(lastDirRoot, dirInput.value);
        lastDirRoot = String(dirInput.value || '').trim();
        renderDirPreview();
      });

      // 输入时实时更新"实际路径"显示
      var debounceTimer = null;
      dirInput.addEventListener('input', function() {
        clearTimeout(debounceTimer);
        renderDirPreview();
        debounceTimer = setTimeout(function() {
          updateDownloadDirDisplay(dirInput.value);
        }, 300);
      });
    }

    // 高级折叠里单独改了某个分类 → 预览区跟着变
    Object.keys(DIR_PREVIEW_CATS).forEach(function(key) {
      var el = $('#setting-download-dir-' + key);
      if (el) el.addEventListener('input', renderDirPreview);
    });

    // "打开"按钮 - 在文件管理器中打开当前下载目录
    var openDirBtn = $('#setting-open-dir');
    if (openDirBtn) {
      openDirBtn.addEventListener('click', function() {
        var rawPath = dirInput ? dirInput.value : '';
        api('/api/settings/download-dir-info?path=' + encodeURIComponent(rawPath || ''))
          .then(function(info) {
            if (info.absolute && info.exists) {
              // 复用文件模块统一入口：桌面提示「已打开目录」，容器/NAS 弹远程路径框
              // 失败提示也和其他入口一致，不再各写一套 open-dir 处理。
              if (typeof openFileDir === 'function') openFileDir(info.absolute);
              else toast('打开目录功能尚未就绪', 'error');
            } else {
              toast('目录不存在：' + (info.message || info.absolute), 'error');
            }
          })
          .catch(function(err) { toast('获取路径失败: ' + err.message, 'error'); });
      });
    }

    // 浏览器插件卡片：一键准备/更新 + 复制路径 / 打开目录 / 打开扩展页
    var pluginPrepareBtn = $('#plugin-prepare-btn');
    if (pluginPrepareBtn) pluginPrepareBtn.addEventListener('click', preparePlugin);
    var pluginCopyBtn = $('#plugin-copy-path-btn');
    if (pluginCopyBtn) pluginCopyBtn.addEventListener('click', copyPluginPath);
    var pluginOpenDirBtn = $('#plugin-open-dir-btn');
    if (pluginOpenDirBtn) pluginOpenDirBtn.addEventListener('click', openPluginDir);
    var pluginRefreshBtn = $('#plugin-refresh-btn');
    if (pluginRefreshBtn) pluginRefreshBtn.addEventListener('click', function() {
      loadPluginStatus().then(function(st) {
        if (st) toast(st.ready ? '插件状态已刷新' : '插件状态已刷新（尚需准备）', st.ready ? 'success' : 'info');
      });
    });
    var pluginEdgeBtn = $('#plugin-open-edge-btn');
    if (pluginEdgeBtn) pluginEdgeBtn.addEventListener('click', function() { openPluginExtensions('edge'); });
    var pluginChromeBtn = $('#plugin-open-chrome-btn');
    if (pluginChromeBtn) pluginChromeBtn.addEventListener('click', function() { openPluginExtensions('chrome'); });
    loadPluginStatus();

  });
})();
