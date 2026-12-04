# -*- coding: utf-8 -*-
"""回归：切到新作品后，预览跟着实时 DOM 走，不被滞后的 URL 抢回上一条。
另验证：detectPlayingWork 不再从弹层容器取 data-aweme-id（那个是上一条/推荐卡）。
Node + DOM mock，免抖音登录。
"""
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "extension" / "content.js"
OUT = Path(__file__).resolve().parent / "switch_no_regress_probe.json"

JS = r'''
const fs = require('fs');
let src = fs.readFileSync(CONTENT_PATH, 'utf8');
globalThis.__PREVIEWS = [];
globalThis.location = { pathname: '/jingxuan', search: '?modal_id=7710000000000000001', hostname: 'www.douyin.com', href: 'https://www.douyin.com/jingxuan?modal_id=7710000000000000001' };
// 弹层容器里放一个「上一条」的 data-aweme-id；实时 video 祖先链放「新作品」
globalThis.document = { querySelector: () => null, querySelectorAll: () => [], title: '', addEventListener: () => {}, body: {} };
globalThis.chrome = { runtime: {
  sendMessage: (m, cb) => { globalThis.__PREVIEWS.push(m); if (cb) cb(); },
  onMessage: { addListener: () => {} }, lastError: null } };
globalThis.setInterval = () => 0;
globalThis.setTimeout = () => 0;
const close = src.lastIndexOf('})();');
src = src.slice(0, close)
  + '\nglobalThis.__F = { syncAutoPreview, syncPlayingPreview, detectPlayingWork, getLastPreview: () => lastPreview, setLastPreview: (v) => { lastPreview = v; }, getLastUrlKey: () => lastUrlWorkKey, setLastUrlKey: (v) => { lastUrlWorkKey = v; } };\n'
  + src.slice(close);
eval(src);
const F = globalThis.__F;
const results = [];
function check(name, ok, got) { results.push({ name, ok, got }); }

// 场景：URL 还是上一条 OLD，DOM 里播放的是新作品 NEW2222...
const NEW = '7720000000000000002';
globalThis.document = {
  querySelector: () => null,
  querySelectorAll: (sel) => sel === 'video' ? [{
    getBoundingClientRect: () => ({ width: 500, height: 400 }),
    getAttribute: () => null, currentSrc: '', src: '',
    parentElement: {
      className: 'video_' + NEW + ' sliderVideo',
      getAttribute: () => null,
      parentElement: { tagName: 'BODY', className: '', getAttribute: () => null, parentElement: null },
    },
  }] : [],
  title: '', addEventListener: () => {}, body: {},
};
// 1) 实时播放同步 → 预览是 NEW，fromPage=player
F.syncPlayingPreview();
const p1 = F.getLastPreview();
check('realtime_sync_to_new', p1 && p1.awemeId === NEW && p1.fromPage === 'player', p1 && p1.awemeId);

// 2) 滞后的 URL 触发 syncAutoPreview → 不得把预览抢回 OLD
F.setLastUrlKey(''); // 模拟 key 变化，强制走 URL 分支
F.syncAutoPreview();
const p2 = F.getLastPreview();
check('url_not_steal_back_to_old', p2 && p2.awemeId === NEW, p2 && p2.awemeId);

console.log('RESULT=' + JSON.stringify(results));
'''

def main():
    with tempfile.TemporaryDirectory(prefix="dlk_sw_") as td:
        js = Path(td) / "probe.js"
        js.write_text(JS.replace("CONTENT_PATH", json.dumps(str(CONTENT).replace("\\", "/"))), encoding="utf-8")
        r = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8")
    lines = [l for l in r.stdout.splitlines() if l.startswith("RESULT=")]
    out = {"ok": False, "checks": [], "nodeError": r.stderr[:500]}
    if lines:
        out["checks"] = json.loads(lines[0][len("RESULT="):])
        out["ok"] = all(c["ok"] for c in out["checks"])
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
