# -*- coding: utf-8 -*-
"""问题2/3 回归：预览来源 fromPage 必须能从 feed/other 升级到 modal / player。

真机复现路径（2026-12-05）：「精选」点开卡片 → 弹层 → 进全屏，
URL 始终是 ?modal_id=xxx（进全屏只是放大同一个弹层，URL/DOM 都不变），
而 fromPage 一直停在点卡片那一刻的 feed/other → popup 预览卡白名单不认
→ 预览卡不出、「加入待下载」按钮也看不到。
本 probe 用 Node + DOM mock 直接跑 content.js，不依赖抖音登录。

  P1 modalBox() 能认出真实 DOM：只有 id/class 带 modal-video-container，没有 data-e2e
  P2 弹层场景：fromPage=feed → refreshModalMeta 升到 modal，且有广播
  P3 已升级后再次 refreshModalMeta：不得重复广播（防 2s 广播风暴）
  P4 弹层关掉（无 modal_id 且容器不可见）：不得把悬停预览误升成 modal
  P5 全屏场景：fromPage=modal → syncPlayingPreview 升到 player，且有广播
  P6 已是 player 再跑：不得重复广播
  P7 作者页悬停预览（creator）在无弹层时保持原样
"""
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "extension" / "content.js"
OUT = Path(__file__).resolve().parent / "from_page_upgrade_probe.json"

JS = r'''
const fs = require('fs');
let src = fs.readFileSync(CONTENT_PATH, 'utf8');

// ── 通用元素 mock ────────────────────────────────────────────────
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
globalThis.location = { pathname: '/jingxuan', search: '', hostname: 'www.douyin.com',
                        href: 'https://www.douyin.com/jingxuan' };
globalThis.document = { querySelector: () => null, querySelectorAll: () => [],
                        title: '', addEventListener: () => {}, body: {} };

const close = src.lastIndexOf('})();');
src = src.slice(0, close)
  + '\nglobalThis.__F = { syncAutoPreview, syncPlayingPreview, refreshModalMeta, modalBox,'
  + ' isModalOpen, detectPlayingWork, getLastPreview: () => lastPreview,'
  + ' setLastPreview: (v) => { lastPreview = v; },'
  + ' getLastUrlKey: () => lastUrlWorkKey, setLastUrlKey: (v) => { lastUrlWorkKey = v; } };\n'
  + src.slice(close);
eval(src);
const F = globalThis.__F;
const results = [];
function check(name, ok, got) { results.push({ name, ok, got }); }

const AID = '7700000000000000001';

/** 造一个真实形态的弹层容器：无 data-e2e，只有 id 带 modal-video-container。 */
function makeModalBox(visible) {
  const video = el({ tagName: 'VIDEO', currentSrc: 'blob:https://www.douyin.com/abc',
                     getBoundingClientRect: () => ({width: 720, height: 960}) });
  const desc = el({ textContent: '测试作品标题' });
  return el({
    id: 'dy-modal-video-container-waterFall',
    className: 'container modal-video-container waterfall',
    getBoundingClientRect: () => (visible ? {width: 1280, height: 800} : {width: 0, height: 0}),
    querySelector: (sel) => {
      if (sel === 'video') return video;
      if (sel === '[data-e2e="video-desc"]') return desc;
      if (sel === 'img[alt]') return null;
      return null;
    },
    querySelectorAll: () => [],
  });
}

function setModal(open) {
  const box = makeModalBox(open);
  globalThis.location = { pathname: '/jingxuan', search: open ? `?modal_id=${AID}` : '',
                          hostname: 'www.douyin.com',
                          href: 'https://www.douyin.com/jingxuan' + (open ? `?modal_id=${AID}` : '') };
  globalThis.document = {
    querySelector: (sel) => (String(sel).includes('modal-video-container') ? box : null),
    querySelectorAll: () => [], title: '', addEventListener: () => {}, body: {},
  };
  return box;
}

function setNoModal() {
  globalThis.location = { pathname: '/jingxuan', search: '', hostname: 'www.douyin.com',
                          href: 'https://www.douyin.com/jingxuan' };
  globalThis.document = { querySelector: () => null, querySelectorAll: () => [],
                          title: '', addEventListener: () => {}, body: {} };
}

/** 造一个"可见播放器"：video 祖先链的 class 里带 video_<id>。 */
function setPlaying(id) {
  const holder = el({ className: 'video_' + id + ' sliderVideo',
                      getAttribute: () => null, parentElement: null });
  holder.parentElement = el({ tagName: 'BODY' });
  const video = el({ tagName: 'VIDEO', getBoundingClientRect: () => ({width: 500, height: 400}),
                     parentElement: holder });
  globalThis.document = { querySelector: () => null,
                          querySelectorAll: (sel) => (sel === 'video' ? [video] : []),
                          title: '', addEventListener: () => {}, body: {} };
}

function msgsSince(n) { return globalThis.__MSGS.slice(n); }

// ── P1 选择器能认出真实 DOM（data-e2e 已不存在）──────────────────
setModal(true);
const box1 = F.modalBox();
check('P1_modalBox_by_id', !!box1 && box1.id === 'dy-modal-video-container-waterFall',
      box1 && box1.id);

// ── P2 弹层：feed → modal（并广播）──────────────────────────────
setModal(true);
F.setLastPreview({ awemeId: AID, kind: 'video', url: 'https://www.douyin.com/video/' + AID,
                   title: '', cover: '', authorSecUid: '', fromPage: 'feed', ts: 0 });
let n0 = globalThis.__MSGS.length;
F.refreshModalMeta();
let p = F.getLastPreview();
let sent = msgsSince(n0);
check('P2_feed_to_modal',
      p && p.fromPage === 'modal' && sent.some((m) => m.type === 'pageState'
        && m.preview && m.preview.fromPage === 'modal'),
      {fromPage: p && p.fromPage, sent: sent.length});

// ── P3 已升级后不重复广播 ───────────────────────────────────────
n0 = globalThis.__MSGS.length;
F.refreshModalMeta();
F.refreshModalMeta();
sent = msgsSince(n0);
check('P3_no_broadcast_storm', sent.length === 0, {sent: sent.length});

// ── P4 弹层已关闭：不得误升级 ───────────────────────────────────
setNoModal();
F.setLastPreview({ awemeId: AID, kind: 'video', url: 'https://www.douyin.com/video/' + AID,
                   title: '', cover: '', authorSecUid: '', fromPage: 'feed', ts: 0 });
n0 = globalThis.__MSGS.length;
F.refreshModalMeta();
p = F.getLastPreview();
check('P4_no_upgrade_when_closed', p && p.fromPage === 'feed',
      {fromPage: p && p.fromPage, isOpen: F.isModalOpen()});

// ── P5 全屏：modal → player（并广播）────────────────────────────
setPlaying(AID);
F.setLastPreview({ awemeId: AID, kind: 'video', url: 'https://www.douyin.com/video/' + AID,
                   title: '', cover: '', authorSecUid: '', fromPage: 'modal', ts: 0 });
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
p = F.getLastPreview();
sent = msgsSince(n0);
check('P5_modal_to_player',
      p && p.fromPage === 'player' && sent.some((m) => m.type === 'pageState'
        && m.preview && m.preview.fromPage === 'player'),
      {fromPage: p && p.fromPage, sent: sent.length});

// ── P6 已是 player：不重复广播 ─────────────────────────────────
n0 = globalThis.__MSGS.length;
F.syncPlayingPreview();
F.syncPlayingPreview();
sent = msgsSince(n0);
check('P6_no_repeat_player', sent.length === 0, {sent: sent.length});

// ── P7 作者页悬停预览不被弹层逻辑污染 ──────────────────────────
setNoModal();
F.setLastPreview({ awemeId: '7700000000000000009', kind: 'video',
                   url: 'https://www.douyin.com/video/7700000000000000009',
                   title: '悬停作品', cover: '', authorSecUid: 'SEC_X', fromPage: 'creator', ts: 0 });
F.refreshModalMeta();
p = F.getLastPreview();
check('P7_creator_untouched', p && p.fromPage === 'creator' && p.awemeId === '7700000000000000009',
      p && {fromPage: p.fromPage, awemeId: p.awemeId});

console.log('RESULT=' + JSON.stringify(results));
'''

def main():
    with tempfile.TemporaryDirectory(prefix="dlk_fp_") as td:
        js = Path(td) / "probe.js"
        js.write_text(
            JS.replace("CONTENT_PATH", json.dumps(str(CONTENT).replace("\\", "/"))),
            encoding="utf-8",
        )
        r = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8")
    lines = [l for l in r.stdout.splitlines() if l.startswith("RESULT=")]
    out = {"ok": False, "checks": [], "nodeError": r.stderr[:800]}
    if lines:
        out["checks"] = json.loads(lines[0][len("RESULT="):])
        out["ok"] = all(c["ok"] for c in out["checks"])
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
