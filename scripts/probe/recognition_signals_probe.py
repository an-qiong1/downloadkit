# -*- coding: utf-8 -*-
"""识别信号单测（Node + DOM mock，免抖音登录）：
验证 v0.4.3 三处识别改造的纯逻辑：
  S1 identifyPage 把 feed/短链 归类正确，不再错误落 other
  S2 parseModalWork 在无 modal_id 时能从弹层容器 DOM 兜底出 id
  S3 detectPlayingWork 从 video 祖先链 data-aweme-id / src 参数兜底出 id
用 mock 的 document/location/chrome 在 Node 里直接跑 content.js 的内部函数。
"""
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "extension" / "content.js"
OUT = Path(__file__).resolve().parent / "recognition_signals_probe.json"

# content.js 是 IIFE，内部函数外部拿不到。用一个技巧：把 IIFE 头尾去掉，
# 把函数体暴露到 globalThis，并 mock 掉 chrome/document/location。
JS = r'''
const fs = require('fs');
let src = fs.readFileSync(CONTENT_PATH, 'utf8');
// mock 环境（content.js 里引用 location/document/chrome/setInterval/setTimeout）
globalThis.__PREVIEWS = [];
globalThis.location = { pathname: '/jingxuan', search: '', hostname: 'www.douyin.com', href: 'https://www.douyin.com/jingxuan' };
globalThis.document = { querySelector: () => null, querySelectorAll: () => [], title: '', addEventListener: () => {}, body: {} };
globalThis.chrome = {
  runtime: {
    sendMessage: (m, cb) => { globalThis.__PREVIEWS.push(m); if (cb) cb(); },
    onMessage: { addListener: () => {} },
    lastError: null,
  },
};
globalThis.setInterval = () => 0;
globalThis.setTimeout = () => 0;
// 在 IIFE 结尾 })(); 之前注入内部函数导出
const close = src.lastIndexOf('})();');
if (close < 0) throw new Error('no IIFE close');
src = src.slice(0, close)
  + '\nglobalThis.__F = { identifyPage, parseModalWork, detectPlayingWork, findWorkIdIn };\n'
  + src.slice(close);
eval(src);

const F = globalThis.__F;
const results = [];
function check(name, got, want) {
  results.push({ name, ok: JSON.stringify(got) === JSON.stringify(want), got, want });
}

// S1: feed / 短链 分类
check('S1_jingxuan_is_feed', F.identifyPage().type, 'feed');
check('S1_root_is_feed', (() => {
  globalThis.location = { pathname: '/', search: '', hostname: 'www.douyin.com', href: 'https://www.douyin.com/' };
  return F.identifyPage().type;
})(), 'feed');
check('S1_shortlink', (() => {
  globalThis.location = { pathname: '/abc/', search: '', hostname: 'v.douyin.com', href: 'https://v.douyin.com/abc/' };
  return F.identifyPage().type;
})(), 'shortlink');

// S2: 无 modal_id，弹层容器 data-aweme-id 兜底
globalThis.location = { pathname: '/jingxuan', search: '', hostname: 'www.douyin.com', href: 'https://www.douyin.com/jingxuan' };
globalThis.document = {
  querySelector: (sel) => {
    if (sel.includes('modal-video-container')) {
      return { querySelector: (s) => s.includes('data-aweme-id')
        ? { getAttribute: () => '7708957594752273683' } : null,
        querySelectorAll: () => [] };
    }
    return null;
  },
  querySelectorAll: () => [],
  title: '',
};
check('S2_modal_dom_fallback', F.parseModalWork(), { id: '7708957594752273683' });

// S3: video 祖先链 data-aweme-id 兜底（无 video_ class，无 modal_id）
globalThis.document = {
  querySelector: () => null,
  querySelectorAll: (sel) => sel === 'video' ? [{
    getBoundingClientRect: () => ({ width: 400, height: 300 }),
    getAttribute: () => null,
    currentSrc: '', src: '',
    parentElement: {
      className: 'random-hash-class',
      getAttribute: (a) => a === 'data-aweme-id' ? '7712737964660477224' : null,
      parentElement: { tagName: 'BODY', className: '', getAttribute: () => null, parentElement: null },
    },
  }] : [],
  title: '',
};
const s3 = F.detectPlayingWork();
check('S3_data_aweme_id_fallback', s3 && s3.id, '7712737964660477224');

// S4: video src 参数兜底
globalThis.document = {
  querySelector: () => null,
  querySelectorAll: (sel) => sel === 'video' ? [{
    getBoundingClientRect: () => ({ width: 400, height: 300 }),
    getAttribute: () => null,
    currentSrc: 'https://v.douyin.com/play?aweme_id=7711756792593780003', src: '',
    parentElement: { tagName: 'BODY', className: '', getAttribute: () => null, parentElement: null },
  }] : [],
  title: '',
};
const s4 = F.detectPlayingWork();
check('S4_src_aweme_id_fallback', s4 && s4.id, '7711756792593780003');

console.log('RESULT=' + JSON.stringify(results));
'''


def main():
    with tempfile.TemporaryDirectory(prefix="dlk_recog_") as td:
        js = Path(td) / "probe.js"
        js.write_text(
            JS.replace("CONTENT_PATH", json.dumps(str(CONTENT).replace("\\", "/"))),
            encoding="utf-8",
        )
        r = subprocess.run(
            ["node", str(js)], capture_output=True, text=True, encoding="utf-8"
        )
    lines = [l for l in r.stdout.splitlines() if l.startswith("RESULT=")]
    result = {"ok": False, "checks": [], "nodeError": r.stderr[:500]}
    if lines:
        checks = json.loads(lines[0][len("RESULT="):])
        result["checks"] = checks
        result["ok"] = all(c["ok"] for c in checks)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
