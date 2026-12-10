(function (root, factory) {
  var api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  if (root) root.DLKLoginSummaryCache = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  var CACHE_KEY = 'downloadkit.login-summary.v1';
  var ALLOWED = ['douyin', 'bilibili', 'netease', 'kugou'];

  function read(storage) {
    if (!storage) return [];
    try {
      var value = JSON.parse(storage.getItem(CACHE_KEY) || 'null');
      if (!value || value.version !== 1 || !Array.isArray(value.platforms)) return [];
      return value.platforms.filter(function (id, index, all) {
        return ALLOWED.indexOf(id) >= 0 && all.indexOf(id) === index;
      });
    } catch (_) { return []; }
  }

  function save(storage, ids) {
    if (!storage) return;
    try {
      if (!ids.length) storage.removeItem(CACHE_KEY);
      else storage.setItem(CACHE_KEY, JSON.stringify({
        version: 1,
        platforms: ids,
        updatedAt: Date.now()
      }));
    } catch (_) { /* Storage is an optimization, never a login dependency. */ }
  }

  function summarize(statuses, storage) {
    var cached = read(storage);
    var next = cached.slice();
    var confirmed = [];
    var pending = 0;
    var uncertain = 0;
    var changed = false;

    (statuses || []).forEach(function (item) {
      var text = String(item.text || '').trim();
      var isLoggedIn = text.indexOf('已登录') === 0;
      var isLoggedOut = text.indexOf('未登录') === 0 || text.indexOf('已退出登录') === 0;
      if (isLoggedIn) {
        confirmed.push(item.name);
        if (next.indexOf(item.id) < 0 && ALLOWED.indexOf(item.id) >= 0) {
          next.push(item.id);
          changed = true;
        }
      } else if (isLoggedOut) {
        var index = next.indexOf(item.id);
        if (index >= 0) { next.splice(index, 1); changed = true; }
      } else if (!text || /正在检查|等待扫码|登录中|处理中/.test(text)) {
        pending++;
      } else {
        // Network errors and unfamiliar states must not erase last-known state.
        uncertain++;
      }
    });

    if (changed) save(storage, next);
    var cachedNames = (statuses || []).filter(function (item) {
      return next.indexOf(item.id) >= 0;
    }).map(function (item) { return item.name; });

    if (confirmed.length) {
      var text = '已登录：' + confirmed.join('、');
      if (pending) text += '（其他平台确认中）';
      else if (uncertain) text += '（部分平台暂无法确认）';
      return { state: 'confirmed', text: text, confirmed: confirmed, cached: cachedNames };
    }
    if (cachedNames.length && pending) {
      return { state: 'stale-checking', text: '上次已登录：' + cachedNames.join('、') + '（正在确认）', confirmed: [], cached: cachedNames };
    }
    if (cachedNames.length) {
      return { state: 'stale-unavailable', text: '上次已登录：' + cachedNames.join('、') + '（暂无法确认）', confirmed: [], cached: cachedNames };
    }
    if (pending) return { state: 'checking', text: '正在检查登录状态…', confirmed: [], cached: [] };
    if (uncertain) return { state: 'unavailable', text: '登录状态暂不可确认', confirmed: [], cached: [] };
    return { state: 'signed-out', text: '未登录任何平台', confirmed: [], cached: [] };
  }

  return { CACHE_KEY: CACHE_KEY, summarize: summarize };
});
