# -*- coding: utf-8 -*-
"""主页「正在播放」识别回归（Node + DOM mock，免抖音登录）。

用户诉求（2026-12-05）：主页正在播放的视频不能识别；原逻辑「鼠标悬停后 5 秒
让路」会把播放识别一直挡住（主页浏览时鼠标常停在卡片上），要改成以「正在播放」
为准识别当前视频。同时明确：鼠标悬停必须 2 秒才加入待下载（DWELL_MS 不动）。

断言：
  H1 主页（feed）刚悬停过（lastHoverAt 很近）→ 仍能识别正在播放的视频（player）并广播
  H2 主页无悬停 → 正常识别正在播放的视频
  H3 作品页（work）刚悬停过 → 仍让路，不抢悬停预览（非主页行为不回退）
  H4 主页播放视频切到新 id → 预览跟着走
  H5 主页无可见视频 → 不误识别（保持空）
  H7 卡片内悬停预览小播放器（带卡片特征类）→ 不算「正在播放」，不识别
  H8 主页主播放器（无卡片特征）→ 正常识别为「正在播放」
  H9 只有 xgplayer、无卡片类的预览播放器 → 仍不算「正在播放」（xgplayer 信号）
  H6 popup 预览卡标题为「正在播放」，不再叫「当前预览」
"""
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "extension" / "content.js"
POPUP_HTML = ROOT / "extension" / "popup.html"
OUT = Path(__file__).resolve().parent / "home_playing_recognize_probe.json"

JS = r'''
const fs = require('fs');
let src = fs.readFileSync(CONTENT_PATH, 'utf8');

function el(opts) {
  const o = Object.assign({
    tagName: 'DIV', className: '', id: '', textContent: '', src: '', currentSrc: '',
    getAttribute: () => null, querySelector: () => null, querySelectorAll: () => [],
    getBoundingClientRect: () => ({width: 0, height: 0}),
    parentElement: null,
  }, opts || {});
  return o;
}

globalThis.__MSGS = [];
globalThis.chrome = { runtime: {
  sendMessage: (m, cb) => { globalThis.__MSGS.push(m); if (cb) cb(); },
  onMessage: { addListener: () => {} }, lastError: null } };
globalThis.setInterval = () => 0;
globalThis.setTimeout = () => 0;

// 可变全局：每个场景自己设置
function setLocation(pathname, search) {
  globalThis.location = {
    pathname: pathname, search: search || '', hostname: 'www.douyin.com',
    href: 'https://www.douyin.com' + pathname + (search || ''),
  };
}
function setDocument(querySelectorAllFn) {
  globalThis.document = {
    querySelector: () => null,
    querySelectorAll: querySelectorAllFn || (() => []),
    title: '', addEventListener: () => {}, body: {},
  };
}
// eval 前先给默认 document / location，供 content.js 底部初始化用
setDocument(() => []);
setLocation('/jingxuan', '');

const close = src.lastIndexOf('})();');
src = src.slice(0, close)
  + '\nglobalThis.__F = { syncPlayingPreview, detectPlayingWork, identifyPage,'
  + ' getLastPreview: () => lastPreview,'
  + ' setLastPreview: (v) => { lastPreview = v; },'
  + ' setLastHoverAt: (v) => { lastHoverAt = v; },'
  + ' getLastUrlKey: () => lastUrlWorkKey, setLastUrlKey: (v) => { lastUrlWorkKey = v; } };\n'
  + src.slice(close);
eval(src);
const F = globalThis.__F;
const results = [];
function check(name, ok, got) { results.push({ name, ok, got }); }

/** 造一个"可见播放器"：video 祖先链 class 带 video_<id>。 */
function setPlaying(id) {
  const holder = el({ className: 'video_' + id + ' sliderVideo',
                      getAttribute: () => null, parentElement: null });
  holder.parentElement = el({ tagName: 'BODY' });
  const video = el({ tagName: 'VIDEO', getBoundingClientRect: () => ({width: 500, height: 400}),
                     parentElement: holder });
  setDocument((sel) => (sel === 'video' ? [video] : []));
}
/** 造一个"卡片内悬停预览小播放器"：祖先链带卡片特征类 + video_<id>。
 *  真实主页悬停结构：video → xg-video-container → xgplayer →
 *  basePlayerContainer(video_<id>) → videoImage → waterfall-videoCardContainer
 *  → discover-video-card-item。 */
function setCardPreview(id) {
  const card = el({ className: 'OeaWUf2h discover-video-card-item wsHpfZHO',
                    id: id,
                    getAttribute: (a) => (a === 'data-aweme-id' ? id : null),
                    parentElement: null });
  card.parentElement = el({ tagName: 'BODY' });
  const holder = el({ className: 'xgpUb0ay basePlayerContainer HsIk8rbj video_' + id + ' NCFy9xCi',
                      getAttribute: () => null, parentElement: card });
  const player = el({ className: 'xgplayer xgplayer-pc xgplayer-playing',
                      getAttribute: () => null, parentElement: holder });
  const container = el({ tagName: 'XG-VIDEO-CONTAINER', className: 'xg-video-container',
                         getAttribute: () => null, parentElement: player });
  const video = el({ tagName: 'VIDEO', getBoundingClientRect: () => ({width: 343, height: 193}),
                     currentSrc: 'blob:https://www.douyin.com/abc', parentElement: container });
  setDocument((sel) => (sel === 'video' ? [video] : []));
}
function noVideo() { setDocument(() => []); }
function msgsSince(n) { return globalThis.__MSGS.slice(n); }

/** 造一个"只有 xgplayer、不带卡片容器类"的预览播放器。
 *  用来验证 xgplayer 信号本身就能区分预览播放——即便卡片类缺失也不会误认。 */
function setXgPreviewOnly(id) {
  const holder = el({ className: 'xgpUb0ay basePlayerContainer HsIk8rbj video_' + id + ' NCFy9xCi',
                      getAttribute: () => null, parentElement: null });
  holder.parentElement = el({ tagName: 'BODY' });
  const player = el({ className: 'xgplayer xgplayer-pc xgplayer-playing',
                      getAttribute: () => null, parentElement: holder });
  const container = el({ tagName: 'XG-VIDEO-CONTAINER', className: 'xg-video-container',
                         getAttribute: () => null, parentElement: player });
  const video = el({ tagName: 'VIDEO', getBoundingClientRect: () => ({width: 343, height: 193}),
                     currentSrc: 'blob:https://www.douyin.com/abc', parentElement: container });
  setDocument((sel) => (sel === 'video' ? [video] : []));
}

const AID1 = '7700000000000000001';
const AID2 = '7700000000000000002';

// ── H1 主页 + 刚悬停过 → 仍识别正在播放（核心回归）──────────────
setLocation('/jingxuan', '');
setPlaying(AID1);
F.setLastPreview(null);
F.setLastHoverAt(Date.now());           // 模拟用户刚在主页悬停过卡片
let n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
let p = F.getLastPreview();
let sent = msgsSince(n0);
check('H1_feed_recent_hover_still_recognizes_playing',
      p && p.awemeId === AID1 && p.fromPage === 'player' &&
      sent.some((m) => m.type === 'pageState' && m.preview && m.preview.fromPage === 'player'),
      {preview: p && {id: p.awemeId, fromPage: p.fromPage}, sent: sent.length});

// ── H2 主页无悬停 → 正常识别 ──────────────────────────────────
setLocation('/jingxuan', '');
setPlaying(AID1);
F.setLastPreview(null);
F.setLastHoverAt(0);
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
p = F.getLastPreview();
check('H2_feed_no_hover_recognizes_playing',
      p && p.awemeId === AID1 && p.fromPage === 'player',
      p && {id: p.awemeId, fromPage: p.fromPage});

// ── H3 作品页 + 刚悬停过 → 让路，不抢悬停预览 ────────────────
setLocation('/video/' + AID1, '');
setPlaying(AID1);
F.setLastPreview({ awemeId: '7700000000000000009', kind: 'video',
                   url: 'https://www.douyin.com/video/7700000000000000009',
                   title: '悬停作品', cover: '', authorSecUid: '', fromPage: 'feed', ts: 0 });
F.setLastHoverAt(Date.now());
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
p = F.getLastPreview();
sent = msgsSince(n0);
check('H3_work_recent_hover_yields',
      p && p.awemeId === '7700000000000000009' && p.fromPage === 'feed' && sent.length === 0,
      {preview: p && {id: p.awemeId, fromPage: p.fromPage}, sent: sent.length});

// ── H4 主页播放切作品 → 预览跟新 id ───────────────────────────
setLocation('/jingxuan', '');
setPlaying(AID1);
F.setLastPreview(null);
F.setLastHoverAt(0);
F.syncPlayingPreview();
setPlaying(AID2);                       // 页面切到新视频，URL 不变
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
p = F.getLastPreview();
check('H4_feed_switch_follows_new_id',
      p && p.awemeId === AID2 && p.fromPage === 'player',
      p && {id: p.awemeId, fromPage: p.fromPage});

// ── H5 主页无可见视频 → 不误识别 ──────────────────────────────
setLocation('/jingxuan', '');
noVideo();
F.setLastPreview(null);
F.setLastHoverAt(0);
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
p = F.getLastPreview();
check('H5_feed_no_video_no_false_positive',
      p === null && msgsSince(n0).length === 0,
      {preview: p, sent: msgsSince(n0).length});

// ── H7 卡片内悬停预览播放器 ≠ 正在播放（核心：不能把预览当主视频）──
setLocation('/jingxuan', '');
setCardPreview(AID1);
F.setLastPreview(null);
F.setLastHoverAt(0);
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
p = F.getLastPreview();
check('H7_card_preview_not_recognized_as_playing',
      p === null && msgsSince(n0).length === 0,
      {preview: p, sent: msgsSince(n0).length});

// ── H8 主页主播放器（无卡片特征）正常识别 ───────────────────────
setLocation('/jingxuan', '');
setPlaying(AID1);
F.setLastPreview(null);
F.setLastHoverAt(0);
F.syncPlayingPreview();
p = F.getLastPreview();
check('H8_main_player_recognized',
      p && p.awemeId === AID1 && p.fromPage === 'player',
      p && {id: p.awemeId, fromPage: p.fromPage});

// ── H9 只有 xgplayer、无卡片类的预览 → 仍不算正在播放（xgplayer 信号）──
setLocation('/jingxuan', '');
setXgPreviewOnly(AID1);
F.setLastPreview(null);
F.setLastHoverAt(0);
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
p = F.getLastPreview();
check('H9_xgplayer_preview_without_card_not_recognized',
      p === null && msgsSince(n0).length === 0,
      {preview: p, sent: msgsSince(n0).length});

console.log('RESULT=' + JSON.stringify(results));
'''


def main():
    checks = []
    # H6 静态文案检查
    html = POPUP_HTML.read_text(encoding="utf-8")
    checks.append({
        "name": "H6_popup_title_is_playing",
        "ok": "正在播放" in html and "当前预览" not in html,
        "got": "正在播放" if "正在播放" in html else "当前预览/缺失",
    })

    with tempfile.TemporaryDirectory(prefix="dlk_home_play_") as td:
        js = Path(td) / "probe.js"
        js.write_text(
            JS.replace("CONTENT_PATH", json.dumps(str(CONTENT).replace("\\", "/"))),
            encoding="utf-8",
        )
        r = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8")
    lines = [l for l in r.stdout.splitlines() if l.startswith("RESULT=")]
    node_checks = []
    if lines:
        node_checks = json.loads(lines[0][len("RESULT="):])
    out = {
        "ok": False,
        "checks": checks + node_checks,
        "nodeError": r.stderr[:500],
    }
    # 必须有 RESULT 行且 node 无报错，否则不算过（防 node 崩了只剩静态检查的假绿）
    out["ok"] = bool(lines) and not r.stderr.strip() and bool(out["checks"]) and all(
        c["ok"] for c in out["checks"])
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
