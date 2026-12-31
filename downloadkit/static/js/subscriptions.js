// ========== 创作者订阅 ==========
// 产品核心能力：订阅抖音创作者，自动发现并下载他的新作品。
//
// 后端接口（server.py）：
//   GET    /api/subscriptions              列表 + 总览
//   POST   /api/subscriptions              添加（传主页链接）
//   POST   /api/subscriptions/preview      预览（不入库）
//   POST   /api/subscriptions/{sec}/toggle 暂停/恢复
//   POST   /api/subscriptions/{sec}/scope  下载范围（P2-1：仅新作品/往回补N/全部）
//   DELETE /api/subscriptions/{sec}        取消订阅
//   GET    /api/subscriptions/{sec}        详情 + 已发现作品
(function () {
  'use strict';

  var API = '/api/subscriptions';

  function el(id) { return document.getElementById(id); }

  // 反馈统一走 .status-msg：error→.error，ok→.success，busy→.warning，
  // JS 只切语义类，不再往元素上写内联配色（A6 反馈体系收尾）。
  function showMsg(text, kind) {
    var m = el('sub-msg');
    if (!m) return;
    var tone = kind === 'error' ? ' error'
      : kind === 'ok' ? ' success'
      : kind === 'busy' ? ' warning' : '';
    m.className = 'status-msg' + tone;
    if (!text) { m.hidden = true; m.textContent = ''; return; }
    m.hidden = false;
    m.textContent = text;
  }

  function setBusy(on) {
    var b1 = el('sub-add-btn'), b2 = el('sub-preview-btn');
    // 禁用外观统一由 .btn-primary/-tonal:disabled 的 token 透明度负责
    if (b1) { b1.disabled = on; }
    if (b2) { b2.disabled = on; }
  }

  // ---------- 渲染 ----------

  function fmtWhen(s) {
    if (!s) return '还没检查过';
    // 后端给的是 'YYYY-MM-DD HH:MM:SS'
    var d = new Date(s.replace(/-/g, '/'));
    if (isNaN(d.getTime())) return s;
    var diff = (Date.now() - d.getTime()) / 1000;   // 正 = 过去，负 = 未来

    // 未来时间（「下次检查」）必须单独处理。
    // 早期没分支，diff 为负直接落到 `diff < 60` 那档，
    // 下次检查时间被显示成「刚刚」，读起来像已经跑过了。
    if (diff < 0) {
      var left = -diff;
      if (left < 60) return '不到 1 分钟后';
      if (left < 3600) return Math.ceil(left / 60) + ' 分钟后';
      if (left < 86400) return Math.ceil(left / 3600) + ' 小时后';
      return Math.ceil(left / 86400) + ' 天后';
    }

    if (diff < 60) return '刚刚';
    if (diff < 3600) return Math.floor(diff / 60) + ' 分钟前';
    if (diff < 86400) return Math.floor(diff / 3600) + ' 小时前';
    if (diff < 86400 * 30) return Math.floor(diff / 86400) + ' 天前';
    return s.slice(0, 10);
  }

  function renderStats(s) {
    var box = el('sub-stats');
    if (!box || !s) return;
    var enabled = s.enabled || 0;
    box.innerHTML = '<div class="sub-stat-group">' +
      '<span class="sub-stat-item"><b>' + (s.creators || 0) + '</b><span>已订阅</span></span>' +
      '<span class="sub-stat-item"><b>' + enabled + '</b><span>启用中</span></span>' +
      '<span class="sub-stat-item"><b>' + (s.works_seen || 0) + '</b><span>已发现作品</span></span></div>' +
      (enabled ? '<button class="btn btn-primary sub-check-all" id="sub-check-all"><i data-lucide="refresh-cw"></i>检查全部更新</button>' : '<span class="sub-stats-disabled">没有启用中的订阅</span>');
    if (window.lucide) lucide.createIcons({ root: box });
  }


  // ---------- 下载范围（P2-1） ----------
  // 一个下拉 + 一个条件出现的数字框，都放在卡片的元信息行里。
  // data-scope 记着「服务端当前的值」，改失败时靠它回滚显示。
  function scopeSelect(c) {
    var scope = c.download_scope || 'only_new';
    var n = parseInt(c.scope_param, 10);
    if (!(n >= 1)) n = 3;
    var opts = [
      ['only_new', '仅新作品'],
      ['backfill_n', '往回补 N 个'],
      ['all', '全部补下']
    ].map(function (o) {
      return '<option value="' + o[0] + '"' + (scope === o[0] ? ' selected' : '') + '>' +
        o[1] + '</option>';
    }).join('');
    return '<select class="sub-scope" data-sec="' + escAttr(c.sec_uid) +
      '" data-scope="' + escAttr(scope) + '" title="下载范围（下次检查生效）">' +
      opts + '</select>' +
      '<input class="sub-scope-n" type="number" min="1" max="9999" step="1" value="' +
      n + '" data-sec="' + escAttr(c.sec_uid) + '" title="往回补几个"' +
      (scope === 'backfill_n' ? '' : ' hidden') + '>';
  }

  // 卡片状态（P2-4）：上次检查的结果或失败原因。
  // 失败由后端统一拼「失败：」前缀，按前缀判色；没有状态就不占位。
  // 时间用 last_attempt（成败都更新），老订阅该列为空时回落 last_checked，
  // 免得升级完满屏「还没检查过」。
  function statusSpan(c) {
    var t = c.last_result || '';
    if (!t) return '';
    var failed = t.indexOf('失败') === 0;
    return '<span class="sub-meta-status' + (failed ? ' is-error' : '') + '" title="' + escAttr(t) + '">' +
      escHtml(t) + '</span>';
  }

  // 头像回退色：按 sec_uid 取一个稳定的 MD3 容器配色，保证同一创作者颜色不变。
  // 用调色板里的 token 角色，深色主题也会跟着走。
  function avatarTone(seed) {
    var PALETTE_SIZE = 5;
    var h = 0;
    seed = seed || '';
    for (var i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) >>> 0;
    return h % PALETTE_SIZE;
  }

  // 头像：有 URL 用 img，加载失败 / 没 URL 时回退到昵称首字圆形头像。
  // 旧版没 URL 时是一个 emoji 👤，既不是头像也不合 MD3。
  function avatarMarkup(c) {
    var nick = c.nickname || '';
    var initial = (Array.from(nick)[0] || '?').toUpperCase();
    var tone = avatarTone(c.sec_uid || nick);
    var hasImg = !!c.avatar;
    return '<span class="sub-avatar tone-' + tone + (hasImg ? '' : ' is-failed') + '" aria-hidden="true">' +
      (hasImg
        ? '<img class="sub-avatar-img" src="' + escAttr(c.avatar) + '" alt="" ' +
          'referrerpolicy="no-referrer" loading="lazy">'
        : '') +
      '<span class="sub-avatar-fallback">' + escHtml(initial) + '</span></span>';
  }

  function creatorCard(c) {
    var paused = !c.enabled;
    var nick = escHtml(c.nickname || '(未获取昵称)');
    var platform = c.platform || 'douyin';
    var platChip = platform === 'bilibili'
      ? '<span class="sub-platform-chip is-bili" title="B站订阅">B站</span>'
      : (platform === 'youtube'
        ? '<span class="sub-platform-chip is-yt" title="YouTube 订阅">YouTube</span>' : '');
    var avatar = avatarMarkup(c);
    var title = c.home_url
      ? '<a class="sub-card-title" href="' + escAttr(c.home_url) + '" target="_blank" rel="noopener" title="打开主页">' + nick + '<i data-lucide="external-link" class="sub-ext-icon"></i></a>'
      : '<span class="sub-card-title">' + nick + '</span>';
    var avatarFix = c.avatar ? '' : '<button class="sub-avatar-fix" data-act="refresh" data-sec="' + escAttr(c.sec_uid) + '" title="抓取头像"><i data-lucide="camera"></i></button>';
    var meta = ['<span class="sub-meta-item"><i data-lucide="film"></i>作品 ' + (c.works_count || 0) + '</span>',
      '<span class="sub-meta-item"><i data-lucide="clock-3"></i>上次检查 ' + escHtml(fmtWhen(c.last_attempt || c.last_checked)) + '</span>', statusSpan(c)].filter(Boolean).join('');
    return '<div class="sub-card' + (paused ? ' is-paused' : '') + '" data-sec="' + escAttr(c.sec_uid) + '" data-platform="' + escAttr(platform) + '" data-enabled="' + (c.enabled ? '1' : '0') + '">' +
      '<div class="sub-card-avatar">' + avatar + avatarFix + '</div><div class="sub-card-body"><div class="sub-card-main">' +
      '<div class="sub-card-head">' + title + platChip + (paused ? '<span class="sub-paused-chip">已暂停</span>' : '') + '</div>' +
      '<div class="sub-card-meta">' + meta + '</div><div class="sub-card-range"><span class="sub-range-label">下载范围</span>' +
      '<span class="sub-scope-cell"><i data-lucide="list-filter"></i>' + scopeSelect(c) + '</span></div></div></div>' +
      '<div class="sub-card-actions">' + (paused ? '' : '<button class="btn btn-tonal btn-xs" data-act="check" data-sec="' + escAttr(c.sec_uid) + '"><i data-lucide="refresh-cw"></i>检查更新</button>') +
      '<details class="sub-more"><summary aria-label="更多操作" title="更多操作"><i data-lucide="ellipsis"></i></summary><div class="sub-more-menu">' +
      '<button class="sub-more-item" data-act="toggle" data-sec="' + escAttr(c.sec_uid) + '" data-enabled="' + (c.enabled ? 1 : 0) + '"><i data-lucide="' + (paused ? 'play' : 'pause') + '"></i>' + (paused ? '恢复订阅' : '暂停订阅') + '</button>' +
      '<button class="sub-more-item" data-act="detail" data-sec="' + escAttr(c.sec_uid) + '"><i data-lucide="list-video"></i>已发现作品</button>' +
      '<button class="sub-more-item is-danger" data-act="remove" data-sec="' + escAttr(c.sec_uid) + '"><i data-lucide="trash-2"></i>删除订阅</button></div></details></div>' +
      // 已发现作品预览面板：点「已发现作品」展开，卡片内直接看，不再弹 ID 列表
      '<div class="sub-works" data-sec="' + escAttr(c.sec_uid) + '" hidden></div></div>';
  }


  function applyCreatorFilters() {
    var box = el('sub-list');
    if (!box) return;
    var input = el('sub-search'), query = input ? (input.value || '').trim().toLocaleLowerCase() : '';
    var group = el('sub-filter-group'), active = group && group.querySelector('[data-sub-filter][aria-pressed="true"]');
    var filter = active ? active.getAttribute('data-sub-filter') : 'all', cards = box.querySelectorAll('.sub-card'), visible = 0;
    cards.forEach(function (card) {
      var title = card.querySelector('.sub-card-title');
      var text = (title ? title.textContent : '').toLocaleLowerCase();
      var uid = (card.getAttribute('data-sec') || '').toLocaleLowerCase();
      var enabled = card.getAttribute('data-enabled') === '1';
      var matchesText = !query || text.indexOf(query) >= 0 || uid.indexOf(query) >= 0;
      var matchesState = filter === 'all' || (filter === 'enabled' && enabled) || (filter === 'paused' && !enabled);
      card.hidden = !(matchesText && matchesState);
      if (!card.hidden) visible++;
    });
    var empty = box.querySelector('.sub-filter-empty');
    if (empty) empty.hidden = !(cards.length && !visible);
  }

  function renderList(creators) {
    var box = el('sub-list');
    if (!box) return;
    var toolbar = el('sub-list-toolbar');
    if (!creators || !creators.length) {
      if (toolbar) toolbar.hidden = true;
      box.innerHTML = '<div class="empty-state"><div class="empty-icon"><i data-lucide="users"></i></div><div class="empty-title">还没有订阅任何创作者</div><div class="empty-text">在上面粘贴创作者主页链接就能订阅</div></div>';
      if (window.lucide) lucide.createIcons({ root: box });
      return;
    }
    if (toolbar) toolbar.hidden = false;
    var count = el('sub-list-count');
    if (count) count.textContent = String(creators.length);
    box.innerHTML = creators.map(creatorCard).join('') + '<div class="sub-filter-empty" role="status" hidden>没有符合条件的创作者</div>';
    box.querySelectorAll('select.sub-scope').forEach(function (s) { enhanceOne(s, 'menu'); });
    box.querySelectorAll('#sub-list .sub-scope-n').forEach(function (inp) { enhanceOne(inp, ENHANCE['sub-scope-n']); });
    box.querySelectorAll('.sub-avatar-img').forEach(function (img) { img.addEventListener('error', function () { img.parentNode.classList.add('is-failed'); }); });
    if (window.lucide) lucide.createIcons({ root: box });
    applyCreatorFilters();
  }


  // ---------- 自动检查（A5） ----------

  var POLLER_API = API + '/poller';

  function fmtInterval(min) {
    if (min >= 120 && min % 60 === 0) return (min / 60) + ' 小时';
    return min + ' 分钟';
  }

  function renderPoller(p) {
    var tog = el('sub-poller-toggle');
    var box = el('sub-poller-status');
    if (!tog || !p) return;

    // 回写前确认没聚焦：否则用户正点着下拉框时列表刷新会把选择弹掉
    if (document.activeElement !== tog) tog.checked = !!p.enabled;
    // L2 常驻频率徽标（不看 enabled，展开与否都能一眼看到当前频率）
    var badge = el('sub-freq-badge');
    if (badge) badge.textContent = p.mode === 'daily_at'
      ? ('每天 ' + (p.daily_at || '09:00'))
      : ('每 ' + fmtInterval(p.interval_minutes));

    var iv = el('sub-poller-interval');
    if (iv && document.activeElement !== iv) iv.value = String(p.interval_minutes);
    var mx = el('sub-poller-maxnew');
    if (mx && document.activeElement !== mx) mx.value = String(p.max_new_per_check);

    // 双模式（P2-2）：方式决定显示「检查间隔」还是「每天时刻」
    var isDaily = p.mode === 'daily_at';
    var md = el('sub-poller-mode');
    if (md && document.activeElement !== md) md.value = isDaily ? 'daily_at' : 'interval';
    var dv = el('sub-poller-daily');
    if (dv && document.activeElement !== dv) dv.value = p.daily_at || '09:00';
    var ivLabel = el('sub-poller-interval-label');
    if (ivLabel) ivLabel.hidden = isDaily;
    var dlLabel = el('sub-poller-daily-label');
    if (dlLabel) dlLabel.hidden = !isDaily;

    // 服务端回写后同步 MD3 控件：必须在上面原生 select 的 value 全部写完之后，
    // 否则 stepper 读到的是上一次的值（间隔会卡在 15 而不是服务端的 60）。
    syncAllEnhance();

    if (typeof window.dkApplySubLoginAlert === 'function') {
      window.dkApplySubLoginAlert(p);
    }

    var blockedN = parseInt(p.login_blocked_count, 10) || 0;
    var loginBlockedHtml = '抖音登录失效：' + blockedN +
      ' 位抖音创作者暂停；B站/YouTube 照常检查。重新扫码后会自动补跑这 ' +
      blockedN + ' 位创作者（自动重试上一轮检查） ' +
      '<button type="button" class="btn btn-tonal btn-sm" data-act="go-login">去重新扫码</button>';

    if (!box) return;
    if (!p.enabled && !p.needs_login) {
      box.hidden = true;
      box.className = 'status-msg';
      box.innerHTML = '';
      return;
    }

    if (!p.enabled && p.needs_login) {
      box.className = 'status-msg error';
      box.hidden = false;
      box.innerHTML = loginBlockedHtml;
      return;
    }

    var bo = p.backoff_until ? new Date(p.backoff_until.replace(/-/g, '/')) : null;
    var inBackoff = !!(bo && bo.getTime() > Date.now());

    // 与 .status-msg 语义态同源：异常=error，其余=中性 info
    var tone = (inBackoff || p.needs_login) ? 'status-msg error' : 'status-msg';

    var lines = [];
    if (isDaily) {
      lines.push('每天 <b>' + escHtml(p.daily_at || '09:00') + '</b> 检查一次' +
                 '（±3 分钟随机浮动）');
    } else {
      lines.push('每 <b>' + fmtInterval(p.interval_minutes) + '</b> 检查一次' +
                 '（±' + p.jitter_percent + '% 随机浮动）');
    }

    if (p.running) {
      lines.push('<span class="status-em-warn">正在检查中…</span>');
    } else if (p.next_run_at) {
      lines.push('下次检查：<b>' + escHtml(p.next_run_at) + '</b>（' +
                 escHtml(fmtWhen(p.next_run_at)) + '）');
    }

    if (p.needs_login) {
      lines.push(loginBlockedHtml);
    }

    if (p.login_retry_pending) {
      lines.push('登录已恢复，正在自动补跑被暂停的 <b>' + blockedN +
                 '</b> 位抖音创作者…');
    }

    if (inBackoff) {
      lines.push('已触发抖音风控，自动暂停到 <b>' + escHtml(p.backoff_until) + '</b>' +
                 '（连续失败 ' + p.consecutive_failures + ' 次，退避是为了避开验证码）');
    }

    if (p.last_run_at) {
      var lr = p.last_result || {};
      var parts = [];
      if (lr.message) parts.push(escHtml(lr.message));
      if (lr.queued) parts.push('入队 ' + lr.queued);
      lines.push('上次检查（' + escHtml(fmtWhen(p.last_run_at)) + '）：' +
                 (parts.join('，') || '—'));
    } else {
      lines.push('还没检查过');
    }

    if (p.creators_enabled === 0) {
      lines.push('当前没有启用中的订阅，检查了也不会有结果');
    }

    box.className = tone;
    box.hidden = false;
    box.innerHTML = lines.join('<br>');
  }

  function loadPoller() {
    return api(POLLER_API).then(renderPoller).catch(function () {
      // 状态读不到不该打断订阅列表本身，静默即可
    });
  }

  function savePoller(patch) {
    return api(POLLER_API, { method: 'POST', body: patch }).then(function (r) {
      renderPoller(r.poller);
      return r;
    });
  }

  function bindPollerField(id, key, labelOf, transform) {
    var sel = el(id);
    if (!sel) return;
    sel.addEventListener('change', function () {
      var patch = {};
      // 默认按数字解析（间隔、上限、抖动都是数）；
      // mode / daily_at 这类字符串字段传恒等 transform 进来
      patch[key] = (transform || function (v) { return parseInt(v, 10); })(sel.value);
      sel.disabled = true;
      savePoller(patch).then(function () {
        showMsg(labelOf(sel), 'ok');
      }).catch(function (e) {
        showMsg('设置失败：' + (e.message || e), 'error');
        return loadPoller();      // 失败回读，把界面恢复成服务端真实值
      }).finally(function () { sel.disabled = false; });
    });
  }

  // ---------- 数据 ----------

  var refreshSeq = 0;
  var initialized = false;

  function refresh() {
    var seq = ++refreshSeq;
    return api(API).then(function (d) {
      // 首次打开可能与切页触发的请求重叠；只接受最后发出的请求，
      // 防止较早的失败/旧响应覆盖更新的数据。
      if (seq !== refreshSeq) return;
      renderStats(d.stats);
      renderList(d.creators);
      loadPoller();          // 顺带把自动检查状态也刷新了
    }).catch(function (e) {
      if (seq !== refreshSeq) return;
      // 瞬时失败不能伪装成「没有订阅」并清空已有卡片；保留当前内容，
      // 只显示错误提示，等再次进入页面时重试。
      showMsg('读取订阅列表失败：' + (e.message || e), 'error');
    });
  }

  // ---------- 动作 ----------

  function addSubscription() {
    var input = el('sub-url');
    var url = (input.value || '').trim();
    if (!url) { showMsg('请先粘贴创作者主页链接', 'error'); return; }

    setBusy(true);
    showMsg('正在解析并抓取主页资料，约需 10~20 秒…', 'busy');
    api(API, { method: 'POST', body: { url: url, fetch_profile: true } })
      .then(function (d) {
        var name = (d.creator && d.creator.nickname) || '该创作者';
        showMsg('已订阅：' + name, 'ok');
        input.value = '';
        toast('订阅成功：' + name, 'success');
        return refresh();
      })
      .catch(function (e) {
        showMsg(e.message || String(e), 'error');
      })
      .finally(function () { setBusy(false); });
  }

  function previewCreator() {
    var input = el('sub-url');
    var url = (input.value || '').trim();
    if (!url) { showMsg('请先粘贴创作者主页链接', 'error'); return; }

    setBusy(true);
    showMsg('正在抓取主页，约需 10~20 秒…', 'busy');
    api(API + '/preview', { method: 'POST', body: { url: url, max_scrolls: 3 } })
      .then(function (d) {
        // showMsg 走 textContent（防注入），这里必须拼纯文本 ——
        // 以前塞 <b>/<span> 进去，标签被字面显示在消息框里
        // （2026-09-27 用户截图实锤）
        var lines = [d.nickname || '(未取到昵称)',
          '共抓到 ' + d.video_count + ' 个作品'];
        if (d.subscribed) lines.push('已经订阅过了');
        if (d.video_count === 0) {
          lines.push('一个作品都没抓到。' +
            '可能是需要登录、主页被限制，或者滚动次数不够。');
        }
        showMsg(lines.join('　'), d.video_count > 0 ? 'ok' : 'error');
      })
      .catch(function (e) {
        showMsg(e.message || String(e), 'error');
      })
      .finally(function () { setBusy(false); });
  }

  // 每次检查最多下载几个新作品。
  // 保守取值：抖音风控敏感，一次只下一个最稳妥。
  // 设成 0 表示不限制（不建议）。
  var MAX_NEW_PER_CHECK = 1;

  function checkOne(btn) {
    var sec = btn.dataset.sec;
    btn.disabled = true;
    var old = btn.innerHTML;
    btn.innerHTML = '检查中…';
    showMsg('正在抓取主页，约需 10~20 秒…', 'busy');

    api(API + '/' + encodeURIComponent(sec) + '/check', {
      method: 'POST',
      body: { download: true, max_new: MAX_NEW_PER_CHECK, max_scrolls: 3 }
    }).then(function (r) {
      if (r.baselined) {
        showMsg((r.nickname || '') + '：' + (r.message || ''), 'ok');
        toast('已建立基线，不下载存量作品', 'success');
      } else if (r.queued > 0 || r.backfilled > 0) {
        // 2026-12-16：补下的历史作品也算「有结果」，不能被 new_count==0
        // 的「没有新作品」吞掉——用户设了补下范围就是想把历史作品下下来。
        showMsg((r.nickname || '') + '：' + (r.message || ''), 'ok');
        toast('已加入下载队列 ' + (r.queued || r.backfilled) + ' 个', 'success');
      } else if (r.new_count === 0) {
        showMsg((r.nickname || '') + '：没有新作品', 'ok');
      } else {
        showMsg((r.nickname || '') + '：' + (r.message || ''), 'ok');
        if (r.queued) toast('已加入下载队列 ' + r.queued + ' 个', 'success');
      }
      return refresh();
    }).catch(function (err) {
      var msg = err.message || String(err);
      // 后端对风控返回 429，错误文案里带「风控」，给出针对性提示
      if (msg.indexOf('风控') >= 0 || msg.indexOf('验证码') >= 0) {
        showMsg('抖音触发了风控验证，本轮未完成：' + msg +
                '\n稍等几分钟再试，自动检查会自行退避。', 'error');
      } else {
        showMsg('检查失败：' + msg, 'error');
      }
    }).finally(function () {
      btn.innerHTML = old;
      btn.disabled = false;
    });
  }

  // ---- 本次检查策略（P2-3）----
  // 控件是静态 HTML，默认值就是原有行为（下载、单轮 1 个、跟随各创作者），
  // 不落库；每次点「检查全部更新」现读现用。
  function readStrategy() {
    var dl = el('strat-download');
    var mx = el('strat-maxnew');
    var sc = el('strat-scope');
    var n = el('strat-n');
    var nVal = 3;
    if (n) {
      nVal = parseInt(n.value, 10);
      if (!(nVal >= 1 && nVal <= 9999)) nVal = 3;
    }
    return {
      download: dl ? !!dl.checked : true,
      max_new: mx ? parseInt(mx.value, 10) : MAX_NEW_PER_CHECK,
      // '' = 跟随各创作者自己设的范围（后端不覆盖）
      scope: sc ? sc.value : '',
      scope_param: String(nVal)
    };
  }

  async function checkAll() {
    var strat = readStrategy();
    if (strat.scope === 'all') {
      // 与卡片上选「全部补下」同一个防呆：可能一次排队几十上百个
      var ok = await uiConfirm(
        '本次检查把所有创作者的历史作品全部补下？\n\n' +
        '水位线之下没下过的作品会按单轮上限分批入队，' +
        '已下载过的不会重复。'
      );
      if (!ok) return;
    }

    var btn = el('sub-check-all');
    if (btn) { btn.disabled = true; btn.innerHTML = '检查中…'; }
    showMsg('正在逐个检查（串行，避免触发抖音限流），创作者多时耗时较长…', 'busy');

    api(API + '/check-all', {
      method: 'POST',
      body: {
        download: strat.download,
        max_new: strat.max_new,
        scope: strat.scope || undefined,   // undefined 会被 JSON 丢掉 = 跟随
        scope_param: strat.scope === 'backfill_n' ? strat.scope_param : ''
      }
    }).then(function (r) {
      if (r.skipped) {
        // 没真正跑：退避中 / 登录窗口开着 / 另一轮还在跑
        showMsg('本轮没执行\n' + (r.message || r.reason || ''), 'busy');
        return refresh();
      }
      var lines = (r.results || []).map(function (x) {
        if (x.error) return '· ' + (x.nickname || x.sec_uid) + '：' + x.error;
        if (x.baselined) {
          var bl = '· ' + (x.nickname || x.sec_uid) + '：建立基线，' + x.marked_as_seen + ' 个存量作品不下载';
          // 首查建基线时若策略选了补下，基线当轮就开始补（P2-1），说清楚
          if (x.backfilled) {
            bl += '，同时补下 ' + x.backfilled + ' 个历史作品';
            if (x.backfill_left) bl += '（还剩 ' + x.backfill_left + ' 个）';
          }
          return bl;
        }
        if (x.skipped) return '· ' + (x.nickname || x.sec_uid) + '：已暂停';
        var line = '· ' + (x.nickname || x.sec_uid) + '：新作品 ' + x.new_count + ' 个，入队 ' + x.queued + ' 个';
        // 按策略补下的历史作品单独说清楚：queued 里混着增量和补下，
        // 只报一个数用户分不清「新发的」还是「翻旧账的」
        if (x.backfilled) {
          line += '，补下历史 ' + x.backfilled + ' 个';
          if (x.backfill_left) line += '（还剩 ' + x.backfill_left + ' 个待补）';
        }
        return line;
      });
      var blockedN = parseInt(r.login_blocked_count, 10) ||
        ((r.login_blocked && r.login_blocked.length) || 0);
      var head = '检查完成';
      if (r.rate_limited) head = '触发抖音风控，已自动退避';
      else if (r.needs_login) {
        head = '抖音登录失效：' + blockedN + ' 位抖音创作者暂停；B站/YouTube 照常检查' +
               (blockedN ? '。重新扫码后会自动补跑这 ' + blockedN + ' 位创作者' : '');
      }
      showMsg(head + '\n' + (lines.join('\n') || '没有可检查的订阅'),
               (r.rate_limited || r.needs_login) ? 'error' : 'ok');
      toast('检查完成：发现 ' + r.new_found + ' 个，入队 ' + r.queued + ' 个',
            (r.rate_limited || r.needs_login) ? 'error' : 'success');
      return refresh();
    }).catch(function (err) {
      showMsg('检查失败：' + (err.message || err), 'error');
    }).finally(function () { refresh(); });
  }

  async function onListClick(e) {
    var btn = e.target.closest ? e.target.closest('button[data-act]') : null;
    if (btn && btn.dataset.act === 'check') { checkOne(btn); return; }

    if (btn && btn.id === 'sub-check-all') { checkAll(); return; }
    if (!btn) return;
    var act = btn.dataset.act;
    var sec = btn.dataset.sec;

    if (act === 'toggle') {
      var enabled = btn.dataset.enabled !== '1';
      btn.disabled = true;
      api(API + '/' + encodeURIComponent(sec) + '/toggle', {
        method: 'POST', body: { enabled: enabled }
      }).then(function () {
        toast(enabled ? '已恢复轮询' : '已暂停轮询', 'success');
        return refresh();
      }).catch(function (err) {
        showMsg(err.message || String(err), 'error');
        btn.disabled = false;
      });
      return;
    }

    if (act === 'remove') {
      if (!(await uiConfirm('取消订阅？\n\n已下载的文件不会被删除。\n已发现的作品记录会保留，重新订阅时不会重复下载。', {
        title: '取消订阅', okText: '取消订阅', cancelText: '保留订阅', danger: true
      }))) return;
      btn.disabled = true;
      api(API + '/' + encodeURIComponent(sec), { method: 'DELETE' })
        .then(function () { toast('已取消订阅', 'success'); return refresh(); })
        .catch(function (err) {
          showMsg(err.message || String(err), 'error');
          btn.disabled = false;
        });
      return;
    }

    if (act === 'refresh') {
      // 补抓头像：后端走一次主页抓取（可能触发风控），只更新头像不下载作品。
      btn.disabled = true;
      showMsg('正在补抓头像，约需 10~20 秒…', 'busy');
      api(API + '/' + encodeURIComponent(sec) + '/refresh', { method: 'POST' })
        .then(function (d) {
          toast(d.avatar ? '头像已更新' : '主页没返回头像，稍后再试',
                d.avatar ? 'success' : 'info');
          return refresh();
        })
        .catch(function (err) {
          showMsg(err.message || String(err), 'error');
          btn.disabled = false;
        });
      return;
    }

    if (act === 'detail') { toggleWorks(sec); return; }

    if (act === 'open-folder') {
      btn.disabled = true;
      api(API + '/' + encodeURIComponent(sec) + '/open-folder', { method: 'POST' })
        .then(function (r) {
          if (r && r.ok) toast(r.message || '已打开下载文件夹', 'success');
          else showMsg((r && r.message) || '打开失败', 'error');
        })
        .catch(function (err) { showMsg(err.message || String(err), 'error'); })
        .finally(function () { btn.disabled = false; });
      return;
    }
  }

  // ---------- 已发现作品：卡片内预览（2026-12-20，替代弹 ID 列表） ----------

  function toggleWorks(sec) {
    var card = document.querySelector('.sub-card[data-sec="' + sec + '"]');
    var panel = card && card.querySelector('.sub-works');
    if (!panel) return;
    if (!panel.hidden) { panel.hidden = true; return; }   // 再点一次收起
    panel.hidden = false;
    var platform = (card.dataset.platform) || 'douyin';
    panel.innerHTML = '<div class="sub-works-loading">正在读取已发现作品…</div>';
    api(API + '/' + encodeURIComponent(sec) + '?limit=30')
      .then(function (d) { renderWorks(panel, d.works || [], platform); })
      .catch(function (err) {
        panel.innerHTML = '<div class="sub-works-loading is-error">' +
          escHtml(err.message || String(err)) + '</div>';
      });
  }

  function workLink(platform, id) {
    return platform === 'bilibili'
      ? 'https://www.bilibili.com/video/' + escAttr(id)
      : (platform === 'youtube'
        ? 'https://www.youtube.com/watch?v=' + escAttr(id)
        : 'https://www.douyin.com/video/' + escAttr(id));
  }

  function renderWorks(panel, works, platform) {
    var head = '<div class="sub-works-head"><span>已发现作品 ' + works.length + ' 个</span>' +
      '<button class="btn btn-secondary btn-xs" data-act="open-folder" data-sec="' +
      escAttr(panel.dataset.sec || '') + '"><i data-lucide="folder-open"></i>打开下载文件夹</button></div>';
    if (!works.length) {
      panel.innerHTML = head +
        '<div class="sub-works-loading">还没有发现过作品。点上面的「检查更新」抓一次主页试试。</div>';
      if (window.lucide) lucide.createIcons({ root: panel });
      return;
    }
    var rows = works.map(function (w) {
      var done = !!(w.task_id);
      var title = w.title || w.aweme_id;
      var day = (w.found_at || '').slice(0, 10);
      return '<a class="sub-work-row" href="' + workLink(platform, w.aweme_id) +
        '" target="_blank" rel="noopener" title="打开作品页">' +
        '<span class="sub-work-title">' + escHtml(title) + '</span>' +
        '<span class="sub-work-date">' + escHtml(day) + '</span>' +
        '<span class="sub-work-state' + (done ? ' is-done' : '') + '">' +
        (done ? '已下载' : '未下载') + '</span></a>';
    }).join('');
    panel.innerHTML = head + '<div class="sub-works-list">' + rows + '</div>';
    if (window.lucide) lucide.createIcons({ root: panel });
  }

  // ---------- 下载范围：保存与回滚（P2-1） ----------

  function saveScope(sec, scope, param) {
    var sel = document.querySelector('.sub-scope[data-sec="' + sec + '"]');
    if (sel) sel.disabled = true;
    api(API + '/' + encodeURIComponent(sec) + '/scope', {
      method: 'POST', body: { scope: scope, param: param || '' }
    }).then(function () {
      if (sel) {
        sel.dataset.scope = scope;      // 服务端认可了，回滚基准跟着走
        sel.value = scope;
        sel.disabled = false;
      }
      toast('下载范围已更新，下次检查生效', 'success');
    }).catch(function (err) {
      showMsg(err.message || String(err), 'error');
      refresh();                         // 失败就按服务端真值重画，别自己拼回滚
    });
  }

  async function onScopeChange(e) {
    var sel = e.target;
    if (!sel || !sel.classList || !sel.classList.contains('sub-scope')) return;
    var scope = sel.value;
    var prev = sel.dataset.scope || 'only_new';
    if (scope === prev) return;

    if (scope === 'all') {
      // 「全部」可能一次排队几十上百个，值得拦一下
      var ok = await uiConfirm(
        '把这个创作者的下载范围设为「全部补下」？\n\n' +
        '水位线之下的历史作品会在此后的检查中分批下载' +
        '（受单轮下载上限约束），已下载过的不会重复。'
      );
      if (!ok) { sel.value = prev; return; }
    }

    var card = sel.closest('div[data-sec]');
    var nInput = card ? card.querySelector('.sub-scope-n') : null;
    if (scope === 'backfill_n') {
      if (nInput) setEnhancedVisible(nInput, true);
    } else if (nInput) {
      setEnhancedVisible(nInput, false);
    }

    var param = '';
    if (scope === 'backfill_n') param = (nInput && nInput.value) || '3';
    saveScope(sel.dataset.sec, scope, param);
  }

  function onScopeNChange(e) {
    var inp = e.target;
    if (!inp || !inp.classList || !inp.classList.contains('sub-scope-n')) return;
    var n = parseInt(inp.value, 10);
    if (!(n >= 1)) n = 1;
    if (n > 9999) n = 9999;
    inp.value = n;
    saveScope(inp.dataset.sec, 'backfill_n', String(n));
  }

  // 策略区的控件是静态 HTML，init 时绑一次即可。
  // data-prev 记「上次确认过的值」，选 all 被取消时靠它回滚。
  // ---------- 少值控件渐进增强：原生 select → MD3 chip 组 / 数字 stepper ----------
  // 原生 select 在 WebView2 里是系统控件：字体不跟随主题、展开是系统菜单，
  // 跟卡片区和 MD3 token 体系割裂（用户反馈「像上世纪老网页」）。
  // 策略：保留 select 在 DOM 当数据源（bindPollerField / readStrategy / bindStrategy
  // 全部零改动），视觉隐藏它，前面挂一层 MD3 控件；用户点 MD3 控件时写回 select
  // 并派发 change，服务端回写（renderPoller）时反向同步 MD3 控件。
  var ENHANCE = {
    'sub-poller-mode': 'chips',
    'sub-poller-maxnew': 'chips',
    'strat-maxnew': 'chips',
    'strat-scope': 'chips',
    'sub-poller-interval': { kind: 'stepper', min: 15, max: 1440, by: 15, unit: 'interval' },
    'strat-n': { kind: 'stepper', min: 1, max: 9999, by: 1, unit: '' },
    'sub-scope-n': { kind: 'stepper', min: 1, max: 9999, by: 1, unit: '' }
  };
  // 卡片里的「下载范围」是动态渲染的多值下拉，chip 太占横向空间，
  // 单独走 MD3 menu select（buildMenu），不放进 ENHANCE 避免与静态控件混挂。
  var MENU_SELECTORS = '#sub-list select.sub-scope';

  function ensureOption(sel, value, label) {
    value = String(value);
    var opts = sel.options, opt = null;
    for (var i = 0; i < opts.length; i++) {
      if (opts[i].value === value) { opt = opts[i]; break; }
    }
    if (!opt) {
      opt = document.createElement('option');
      opt.value = value;
      opt.textContent = label || value;
      sel.appendChild(opt);
    }
    return opt;
  }

  // quiet：只写值不派发 change（服务端回写用，避免触发 savePoller 死循环）
  function setNativeQuiet(sel, value, label) {
    if (sel && sel.tagName === 'SELECT') ensureOption(sel, value, label);
    if (sel) sel.value = String(value);
  }

  // loud：写值 + 派发 change（用户点 MD3 控件用，驱动既有业务逻辑）
  function setNativeLoud(sel, value, label) {
    setNativeQuiet(sel, value, label);
    if (sel) sel.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function unitText(cfg, n) {
    return cfg.unit === 'interval' ? fmtInterval(n) : (cfg.unit || '');
  }

  function syncEnhance(sel, cfg) {
    if (!sel) return;
    var host = sel.parentNode;
    if (!host || !host.classList || !host.classList.contains('enhance-host')) return;
    var val = String(sel.value);
    if (host.classList.contains('is-chips')) {
      host.querySelectorAll('.seg-chip').forEach(function (b) {
        var on = b.dataset.value === val;
        b.classList.toggle('is-active', on);
        b.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
    } else if (host.classList.contains('is-menu')) {
      // trigger 文案跟当前选中项；option 标记选中；disabled 镜像到 trigger
      var opt = null;
      for (var i = 0; i < sel.options.length; i++) {
        if (sel.options[i].value === val) { opt = sel.options[i]; break; }
      }
      var lab = host.querySelector('.menu-label');
      if (lab) lab.textContent = opt ? opt.textContent : val;
      host.querySelectorAll('.menu-option').forEach(function (li) {
        li.classList.toggle('is-selected', li.dataset.value === val);
        li.setAttribute('aria-selected', li.dataset.value === val ? 'true' : 'false');
      });
      var trig = host.querySelector('.menu-trigger');
      if (trig) trig.setAttribute('aria-disabled', sel.disabled ? 'true' : 'false');
      if (sel.disabled) host.classList.remove('is-open');
    } else if (host.classList.contains('is-stepper') && cfg) {
      var inp = host.querySelector('.step-value');
      var unit = host.querySelector('.step-unit');
      var n = parseInt(val, 10); if (!(n >= cfg.min)) n = cfg.min;
      if (inp) inp.value = String(n);
      if (unit) unit.textContent = unitText(cfg, n);
    }
  }

  function syncAllEnhance() {
    Object.keys(ENHANCE).forEach(function (id) {
      var cfg = ENHANCE[id];
      if (cfg && cfg.kind === 'stepper') {
        document.querySelectorAll('#' + id).forEach(function (s) { syncEnhance(s, cfg); });
      } else {
        syncEnhance(el(id), typeof cfg === 'object' ? cfg : null);
      }
    });
  }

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
        e.preventDefault();   // 别让外层 label 把点击转发给隐藏的原生 select
        if (sel.disabled) return;
        setNativeLoud(sel, o.value);
        syncEnhance(sel);
      });
      host.appendChild(b);
    });
    sel.addEventListener('change', function () { syncEnhance(sel); });
  }

  function buildStepper(sel, cfg) {
    var host = document.createElement('span');
    host.className = 'enhance-host is-stepper';
    sel.parentNode.insertBefore(host, sel);
    host.appendChild(sel);

    function mk(tag, cls, text) {
      var e = document.createElement(tag);
      if (cls) e.className = cls;
      if (text != null) e.textContent = text;
      return e;
    }
    var minus = mk('button', 'step-btn', '−');
    minus.type = 'button'; minus.dataset.d = '-1'; minus.setAttribute('aria-label', '减少');
    var wrap = mk('span', 'step-value-wrap');
    var inp = mk('input', 'step-value');
    inp.type = 'number'; inp.min = cfg.min; inp.max = cfg.max; inp.step = cfg.by;
    var unit = mk('span', 'step-unit');
    wrap.appendChild(inp); wrap.appendChild(unit);
    var plus = mk('button', 'step-btn', '+');
    plus.type = 'button'; plus.dataset.d = '1'; plus.setAttribute('aria-label', '增加');
    host.appendChild(minus); host.appendChild(wrap); host.appendChild(plus);

    function commit(raw) {
      var n = parseInt(raw, 10);
      if (!(n >= cfg.min)) n = cfg.min;
      if (n > cfg.max) n = cfg.max;
      n = Math.round(n / cfg.by) * cfg.by;          // 对齐网格（分钟 15、N 为 1）
      n = Math.min(cfg.max, Math.max(cfg.min, n));
      setNativeLoud(sel, n, unitText(cfg, n));
      inp.value = String(n);
      unit.textContent = unitText(cfg, n);
    }
    minus.addEventListener('click', function (e) {
      e.preventDefault();
      var cur = parseInt(sel.value, 10); if (!(cur >= cfg.min)) cur = cfg.min;
      commit(cur - cfg.by);
    });
    plus.addEventListener('click', function (e) {
      e.preventDefault();
      var cur = parseInt(sel.value, 10); if (!(cur >= cfg.min)) cur = cfg.min;
      commit(cur + cfg.by);
    });
    inp.addEventListener('change', function () { commit(inp.value); });
    inp.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); commit(inp.value); }
    });
    sel.addEventListener('change', function () { syncEnhance(sel, cfg); });
  }

  // MD3 menu select：trigger 按钮显示当前项 + chevron，点开是 MD3 菜单浮层。
  // 与 chip 同口径——原生 select 留 DOM 当数据源，点选项时 setNativeLoud 写回并
  // 派发 change，onScopeChange/saveScope 完全不用改；服务端回写 select.value 后
  // 靠 change 监听反向刷新 trigger 文案与选中态。

  // 外部关闭 / Esc / 滚动收起：整份脚本只绑一次。卡片每次 renderList 都
  // innerHTML 重建，若每个 buildMenu 都 document.addEventListener，刷新 N 次就
  // 累积 N×卡片数 个永不回收的监听器（泄漏 + 越点越卡）。菜单内部的 click/option
  // 都已 stopPropagation，到不了 document，所以这里收到的一定是「点了别处」。
  var _menuDocBound = false;
  function ensureMenuDoc() {
    if (_menuDocBound) return;
    _menuDocBound = true;
    function closeAll() {
      document.querySelectorAll('.enhance-host.is-menu.is-open').forEach(function (h) {
        h.classList.remove('is-open');
        var t = h.querySelector('.menu-trigger');
        if (t) t.setAttribute('aria-expanded', 'false');
      });
    }
    document.addEventListener('click', closeAll);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeAll();
    });
    // 滚动时收起（absolute 浮层会跟 trigger 脱节）；scroll 不冒泡，用捕获
    document.addEventListener('scroll', closeAll, true);
  }

  function buildMenu(sel) {
    var host = document.createElement('span');
    host.className = 'enhance-host is-menu';
    sel.parentNode.insertBefore(host, sel);
    host.appendChild(sel);

    var trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'menu-trigger';
    trigger.setAttribute('aria-haspopup', 'listbox');
    trigger.setAttribute('aria-expanded', 'false');
    var label = document.createElement('span');
    label.className = 'menu-label';
    var caret = document.createElement('span');
    caret.className = 'menu-caret';
    caret.innerHTML = '<i data-lucide="chevron-down"></i>';
    trigger.appendChild(label);
    trigger.appendChild(caret);
    host.appendChild(trigger);

    var list = document.createElement('ul');
    list.className = 'menu-list';
    list.setAttribute('role', 'listbox');
    var optionEls = [];
    [].slice.call(sel.options).forEach(function (o) {
      var li = document.createElement('li');
      li.className = 'menu-option';
      li.setAttribute('role', 'option');
      li.tabIndex = -1;
      li.dataset.value = o.value;
      var ck = document.createElement('span');
      ck.className = 'menu-check';
      ck.innerHTML = '<i data-lucide="check"></i>';
      var tx = document.createElement('span');
      tx.textContent = o.textContent;
      li.appendChild(ck);
      li.appendChild(tx);
      li.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        choose(li);
      });
      list.appendChild(li);
      optionEls.push(li);
    });
    host.appendChild(list);

    function choose(li) {
      if (!li || sel.disabled) return;
      var value = li.dataset.value;
      close();
      if (sel.value !== value) setNativeLoud(sel, value);
      syncEnhance(sel, 'menu');
      trigger.focus();
    }

    function open(focusIndex) {
      if (sel.disabled) return;
      // 同时只开一个菜单（trigger 的 click 已 stopPropagation，全局 closeAll
      // 收不到这里，需自己先把别的收起）
      document.querySelectorAll('.enhance-host.is-menu.is-open').forEach(function (h) {
        if (h !== host) {
          h.classList.remove('is-open');
          var t = h.querySelector('.menu-trigger');
          if (t) t.setAttribute('aria-expanded', 'false');
        }
      });
      // 底部空间不够（菜单高约选项数×34+8）就向上翻
      var r = trigger.getBoundingClientRect();
      var need = list.scrollHeight || 120;
      list.classList.toggle('is-up', r.bottom + need + 8 > (window.innerHeight || 800));
      host.classList.add('is-open');
      trigger.setAttribute('aria-expanded', 'true');
      // 打开后焦点移到选项（默认当前值；↑ 打开最后一个），支持全程键盘操作
      var target = null;
      if (typeof focusIndex === 'number') target = optionEls[focusIndex];
      else target = optionEls.filter(function (li) { return li.dataset.value === String(sel.value); })[0] || optionEls[0];
      if (target) target.focus();
    }
    function close() {
      host.classList.remove('is-open');
      trigger.setAttribute('aria-expanded', 'false');
    }
    trigger.addEventListener('click', function (e) {
      e.preventDefault();
      e.stopPropagation();
      if (host.classList.contains('is-open')) close(); else open();
    });
    trigger.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') { e.preventDefault(); open(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); open(optionEls.length - 1); }
      else if (e.key === 'Escape' && host.classList.contains('is-open')) { e.preventDefault(); close(); }
    });
    list.addEventListener('keydown', function (e) {
      var at = optionEls.indexOf(document.activeElement);
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        var next = e.key === 'ArrowDown' ? (at + 1) % optionEls.length : (at <= 0 ? optionEls.length - 1 : at - 1);
        optionEls[next].focus();
      } else if (e.key === 'Home' || e.key === 'End') {
        e.preventDefault();
        optionEls[e.key === 'Home' ? 0 : optionEls.length - 1].focus();
      } else if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        choose(optionEls[at]);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        close();
        trigger.focus();
      } else if (e.key === 'Tab') {
        close();
      }
    });
    // 收起交给全局单次绑定（点别处 / Esc / 滚动），不在此处 addEventListener
    // document —— renderList 每次重建卡片，这里绑一个就会累积泄漏。
    sel.addEventListener('change', function () { syncEnhance(sel); });
    ensureMenuDoc();
    if (window.lucide) lucide.createIcons({ root: host });
  }

  function enhanceOne(sel, cfg) {
    if (!sel || sel.parentNode && sel.parentNode.classList &&
        sel.parentNode.classList.contains('enhance-host')) return;   // 已增强，幂等
    // 增强前先记下原始显隐：原控件 hidden 的（如非 backfill 的 N 框），
    // 增强后要把这个状态转移到外层 host，否则 host 会露出来。
    var wasHidden = !!sel.hidden;
    sel.classList.add('enhanced-native');
    if (cfg === 'chips') buildChips(sel);
    else if (cfg === 'menu') buildMenu(sel);
    else buildStepper(sel, cfg);
    syncEnhance(sel, cfg && cfg.kind === 'stepper' ? cfg : null);
    if (wasHidden) setEnhancedVisible(sel, false);
  }

  // 显隐作用于外层 host（原生控件已被视觉隐藏），没有 host 时回退到自身。
  function setEnhancedVisible(inp, show) {
    var host = inp && inp.parentNode;
    var t = (host && host.classList && host.classList.contains('enhance-host')) ? host : inp;
    if (t) t.hidden = !show;
  }

  function enhanceControls() {
    Object.keys(ENHANCE).forEach(function (id) {
      var cfg = ENHANCE[id];
      if (cfg && cfg.kind === 'stepper') {
        document.querySelectorAll('#' + id).forEach(function (s) { enhanceOne(s, cfg); });
      } else {
        enhanceOne(el(id), cfg);
      }
    });
  }

  function bindStrategy() {
    var sc = el('strat-scope');
    if (sc) {
      sc.dataset.prev = sc.value;
      sc.addEventListener('change', async function () {
        if (sc.value === 'all') {
          var ok = await uiConfirm(
            '本次检查把所有创作者的历史作品全部补下？\n\n' +
            '水位线之下没下过的作品会按单轮上限分批入队，' +
            '已下载过的不会重复。'
          );
          if (!ok) { sc.value = sc.dataset.prev || ''; return; }
        }
        sc.dataset.prev = sc.value;
        var lab = el('strat-n-label');
        if (lab) lab.hidden = sc.value !== 'backfill_n';
        // host 的显隐由 label 控制，但 label 里的 stepper 值要与原生同步
        syncEnhance(el('strat-n'), ENHANCE['strat-n']);
      });
    }
    var n = el('strat-n');
    if (n) {
      // 失焦时把越界值掰回 1-9999（服务端也校验，这里只是别把明显
      // 手滑的值发出去），服务端用的是 validate_scope 同一套规则
      n.addEventListener('change', function () {
        var v = parseInt(n.value, 10);
        if (!(v >= 1)) v = 1;
        if (v > 9999) v = 9999;
        n.value = v;
      });
    }
  }

  // ---------- 绑定 ----------

  function isActive() {
    var p = el('panel-subscriptions');
    return p && p.classList.contains('active');
  }

  function init() {
    if (initialized) return;
    initialized = true;
    var b1 = el('sub-add-btn'), b2 = el('sub-preview-btn');
    var list = el('sub-list'), stats = el('sub-stats');
    if (b1) b1.addEventListener('click', addSubscription);
    if (b2) b2.addEventListener('click', previewCreator);
    if (list) list.addEventListener('click', onListClick);
    var search = el('sub-search');
    if (search) search.addEventListener('input', applyCreatorFilters);
    var filterGroup = el('sub-filter-group');
    if (filterGroup) filterGroup.addEventListener('click', function (e) {
      var button = e.target && e.target.closest ? e.target.closest('[data-sub-filter]') : null;
      if (!button) return;
      filterGroup.querySelectorAll('[data-sub-filter]').forEach(function (item) {
        var selected = item === button;
        item.classList.toggle('is-active', selected);
        item.setAttribute('aria-pressed', selected ? 'true' : 'false');
      });
      applyCreatorFilters();
    });
    // 下载范围的下拉与 N 输入框都是动态渲染的卡片内容，
    // 靠 sub-list 冒泡接住 change（数字框要等失焦/回车才触发 change）
    if (list) list.addEventListener('change', function (e) {
      onScopeChange(e);
      onScopeNChange(e);
    });
    // 「检查全部更新」按钮是 renderStats 动态生成的，
    // 挂在 stats 容器上靠事件冒泡接住，不能在 init 里直接绑
    if (stats) stats.addEventListener('click', function (e) {
      var t = e.target;
      if (t && t.closest && t.closest('#sub-check-all')) checkAll();
    });
    // 检查策略（P2-3）：静态控件，直接绑
    bindStrategy();
    // 少值控件渐进增强：select → MD3 chip / 数字 stepper（业务逻辑零改动）
    enhanceControls();

    var input = el('sub-url');
    if (input) {
      input.addEventListener('keydown', function (e) {
        if (e.isComposing || e.keyCode === 229) return;
        if (e.key === 'Enter') addSubscription();
      });
    }

    var box = el('sub-poller-status');
    if (box) box.addEventListener('click', function (e) {
      var t = e.target && e.target.closest ? e.target.closest('button[data-act="go-login"]') : null;
      if (!t) return;
      if (typeof window.__goToDouyinLogin === 'function') window.__goToDouyinLogin();
    });

    // 自动检查开关
    var pt = el('sub-poller-toggle');
    if (pt) pt.addEventListener('change', function () {
      var on = pt.checked;
      pt.disabled = true;
      savePoller({ enabled: on }).then(function () {
        showMsg(on ? '自动检查已开启，稍后会自动跑第一轮' : '自动检查已关闭', 'ok');
        toast(on ? '自动检查已开启' : '自动检查已关闭', on ? 'success' : 'info');
      }).catch(function (e) {
        pt.checked = !on;              // 失败回滚，别让界面显示成没生效的样子
        showMsg('设置失败：' + (e.message || e), 'error');
      }).finally(function () {
        pt.disabled = false;
        loadPoller();
      });
    });

    bindPollerField('sub-poller-mode', 'mode', function (sel) {
      return sel.value === 'daily_at' ? '已改为每天定时检查' : '已改为按间隔检查';
    }, function (v) { return v; });
    bindPollerField('sub-poller-daily', 'daily_at', function (sel) {
      return '每天 ' + sel.value + ' 自动检查';
    }, function (v) { return v; });
    bindPollerField('sub-poller-interval', 'interval_minutes', function (sel) {
      return '检查间隔已改为 ' + fmtInterval(parseInt(sel.value, 10));
    });
    bindPollerField('sub-poller-maxnew', 'max_new_per_check', function (sel) {
      var v = parseInt(sel.value, 10);
      return v === 0 ? '单轮下载数量已改为不限' : '单轮最多下载 ' + v + ' 个';
    });

    // 如果这一页正好是当前激活页，直接加载。
    // 进入订阅页时在导航项上绑定（而非依赖 click target），这样点图标、
    // 文案或导航空白处都能稳定刷新；事件冒泡顺序保证此时 panel 已激活。
    if (isActive()) refresh();
    $$('.nav-item[data-tab="subscriptions"]').forEach(function (item) {
      item.addEventListener('click', function () {
        if (isActive()) refresh();
      });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
