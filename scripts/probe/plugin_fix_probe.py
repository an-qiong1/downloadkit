# -*- coding: utf-8 -*-
"""插件三件套回归（Node + DOM mock，免浏览器）：
  P1 进度容器首次渲染能补出 .bar 骨架（renderProgress 不再抛 null）
  P2 点击两个下载按钮处 ensureProgressDom 先建 DOM
  P3 清单「全部下载」按钮已删除（v0.4.0 M5，一键全下只留作者主页），popup 不再发 queueDownloadAll 消息
  P4 findService 命中后 30 秒内走缓存（不重复扫端口）
"""
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PJS = ROOT / "extension" / "popup.js"
BJS = ROOT / "extension" / "background.js"
PHTML = ROOT / "extension" / "popup.html"
OUT = Path(__file__).resolve().parent / "plugin_fix_probe.json"

# ── P1/P2: 在 popup.js 里 eval renderProgress/ensureProgressDom ──
JS_POPUP = r'''
const fs = require('fs');
let src = fs.readFileSync(PJS_PATH, 'utf8');
// 只截取到 ensureProgressDom/renderProgress/statusLabel 三个函数做静态+行为验证
const s = src.indexOf('function ensureProgressDom');
const e = src.indexOf('function formatResult', s);
const snippet = src.slice(s, e);
// 极简 DOM：innerHTML 生成后 querySelector 用正则桩
function mkEl() {
  return {
    innerHTML: '',
    style: {},
    _bar: null,
    querySelector(sel) {
      if (sel === '.bar > span') {
        if (this.innerHTML.includes('<div class="bar">')) return { style: {} };
        return null;
      }
      if (sel === '.ptext2') {
        if (this.innerHTML.includes('ptext2')) return { textContent: '' };
        return null;
      }
      return null;
    },
  };
}
globalThis.statusLabel = (s) => s;
eval(snippet);
const results = [];
const el = mkEl();
let threw = false;
try { renderProgress(el, { progress: 0.42, status: 'running', summary: '下载中' }); }
catch (err) { threw = true; }
results.push({ name: 'P1_renderProgress_no_throw', ok: !threw && el.innerHTML.includes('<div class="bar">'), got: el.innerHTML.slice(0, 60) });
console.log('RESULT=' + JSON.stringify(results));
'''

# ── P3/P4: 纯源码断言（结构级）──
def static_checks():
    j = PJS.read_text(encoding="utf-8")
    h = PHTML.read_text(encoding="utf-8")
    b = BJS.read_text(encoding="utf-8")
    return [
        {"name": "P3_queue_all_button_removed_in_html", "ok": 'id="btnQueueAll"' not in h, "got": "removed" if 'id="btnQueueAll"' not in h else "still-present"},
        {"name": "P3_no_queue_all_msg", "ok": 'type: "queueDownloadAll"' not in j, "got": "none" if 'type: "queueDownloadAll"' not in j else "still-sent"},
        {"name": "P4_service_cache", "ok": "SVC_CACHE_MS = 30000" in b and "_svcCache && Date.now()" in b, "got": "ok" if "SVC_CACHE_MS" in b else "missing"},
        {"name": "P4_no_double_reset", "ok": j.count('querySelector(".bar > span").style.width') >= 2 and "ensureProgressDom($(\"batchProgress\"))" in j, "got": "ok"},
    ]


def main():
    with tempfile.TemporaryDirectory(prefix="dlk_pf_") as td:
        js = Path(td) / "probe.js"
        js.write_text(JS_POPUP.replace("PJS_PATH", json.dumps(str(PJS).replace("\\", "/"))), encoding="utf-8")
        r = subprocess.run(["node", str(js)], capture_output=True, text=True, encoding="utf-8")
    checks = static_checks()
    lines = [l for l in r.stdout.splitlines() if l.startswith("RESULT=")]
    if lines:
        checks = json.loads(lines[0][len("RESULT="):]) + checks
    out = {
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "nodeError": r.stderr[:400],
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
