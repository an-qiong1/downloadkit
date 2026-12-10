const test = require('node:test');
const assert = require('node:assert/strict');
const { CACHE_KEY, summarize } = require('../downloadkit/static/js/login-summary-cache.js');

function memoryStorage(seed) {
  const values = new Map();
  if (seed !== undefined) values.set(CACHE_KEY, JSON.stringify(seed));
  return {
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); },
    read() { return values.has(CACHE_KEY) ? JSON.parse(values.get(CACHE_KEY)) : null; }
  };
}

test('shows the last-known account while startup checks are pending', () => {
  const storage = memoryStorage({ version: 1, platforms: ['netease'], updatedAt: 1 });
  const result = summarize([{ id: 'netease', name: '网易云', text: '正在检查登录状态…' }], storage);
  assert.equal(result.state, 'stale-checking');
  assert.match(result.text, /上次已登录：网易云/);
});

test('keeps cached state on backend/network errors without claiming logged out', () => {
  const storage = memoryStorage({ version: 1, platforms: ['netease'], updatedAt: 1 });
  const result = summarize([{ id: 'netease', name: '网易云', text: '无法连接后端' }], storage);
  assert.equal(result.state, 'stale-unavailable');
  assert.match(result.text, /暂无法确认/);
  assert.deepEqual(storage.read().platforms, ['netease']);
});

test('clears only the platform explicitly reported as logged out', () => {
  const storage = memoryStorage({ version: 1, platforms: ['netease', 'kugou'], updatedAt: 1 });
  const result = summarize([
    { id: 'netease', name: '网易云', text: '未登录' },
    { id: 'kugou', name: '酷狗', text: '无法连接后端' }
  ], storage);
  assert.equal(result.state, 'stale-unavailable');
  assert.deepEqual(storage.read().platforms, ['kugou']);
});

test('does not translate an unknown/error state into a false logout', () => {
  const result = summarize([{ id: 'douyin', name: '抖音', text: '登录状态未知' }], memoryStorage());
  assert.equal(result.state, 'unavailable');
  assert.equal(result.text, '登录状态暂不可确认');
});

test('confirmed logout removes the last-known cache', () => {
  const storage = memoryStorage({ version: 1, platforms: ['netease'], updatedAt: 1 });
  const result = summarize([{ id: 'netease', name: '网易云', text: '未登录' }], storage);
  assert.equal(result.state, 'signed-out');
  assert.equal(storage.read(), null);
});
