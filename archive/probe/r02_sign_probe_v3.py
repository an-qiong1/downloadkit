# -*- coding: utf-8 -*-
"""R0-2 小实验 v3：能否在「不滚动页面」的前提下自己驱动分页。

v2 已证明：/aweme/v1/web/aweme/post/ 在页面上下文里返回真实 JSON，
带 aweme_list / has_more / max_cursor，分页机制真实存在。

但 v2 是靠滚动触发页面自己翻页的，而 R0-2 明确要求「不滚动页面」。
所以要验证最后一环：能否在页面上下文里**自己签名**，然后带着任意 cursor 发请求。

三条路子，按优先级试：
  A. 页面全局暴露的签名函数（window.byted_acrawler.frontierSign /
     window._webmssdk / 各种 sign 函数）
  B. 读页面自己产生的 a_bogus 并复用（同 query 才有效，价值有限）
  C. 让页面自己的 XHR 框架去发（构造合法的 fetch 拦截器）

只做只读探测，不写项目代码、不下载任何东西。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-result-v3.json"


PROBE_JS = r"""
async () => {
    const out = {
        globals: {},
        sign_funcs: [],
        secsdk: null,
        result: null,
        error: null
    };

    // ---- 1. 找出所有可能负责签名的全局对象 ----
    const candidates = [
        'byted_acrawler', '_webmssdk', 'webmssdk', 'SecSDK', 'secsdk',
        'bdms', 'bytedAcrawler', 'BytedAcrawler', 'sign', 'frontierSign',
        'acrawler', '_0x', 'window._$'
    ];
    for (const name of candidates) {
        try {
            const v = window[name];
            if (v !== undefined && v !== null) {
                out.globals[name] = {
                    type: typeof v,
                    keys: (typeof v === 'object') ? Object.keys(v).slice(0, 20) : null
                };
            }
        } catch (e) {}
    }

    // ---- 2. 递归找签名函数（浅层，最多两层）----
    function scanForSigners(obj, path, depth) {
        if (depth > 2 || !obj) return;
        let keys;
        try { keys = Object.keys(obj); } catch (e) { return; }
        for (const k of keys) {
            if (out.sign_funcs.length > 40) return;
            let v;
            try { v = obj[k]; } catch (e) { continue; }
            const p = path + '.' + k;
            if (typeof v === 'function') {
                const kl = k.toLowerCase();
                if (kl.includes('sign') || kl.includes('bogus') || kl.includes('frontier')) {
                    out.sign_funcs.push({ path: p, name: k, arity: v.length });
                }
            } else if (typeof v === 'object' && v !== null && depth < 2) {
                // 只看疑似 SDK 对象，避免全量遍历卡死
                const pl = p.toLowerCase();
                if (pl.includes('acrawler') || pl.includes('secsdk') ||
                    pl.includes('mssdk') || pl.includes('bdms') || pl.includes('byted')) {
                    scanForSigners(v, p, depth + 1);
                }
            }
        }
    }
    for (const name of Object.keys(out.globals)) {
        try { scanForSigners(window[name], name, 0); } catch (e) {}
    }

    // ---- 3. 试着用页面自己的签名函数算一个 a_bogus ----
    // byted_acrawler.frontierSign(URL-like object) 是常见形态
    const trySign = async (query) => {
        const attempts = [];
        const fns = [];
        if (window.byted_acrawler && typeof window.byted_acrawler.frontierSign === 'function')
            fns.push(['byted_acrawler.frontierSign', window.byted_acrawler.frontierSign.bind(window.byted_acrawler)]);
        if (typeof window.frontierSign === 'function')
            fns.push(['frontierSign', window.frontierSign]);

        for (const [label, fn] of fns) {
            try {
                // 常见调用形态：传完整 URL
                const r = await fn('https://www.douyin.com/aweme/v1/web/aweme/post/?' + query);
                attempts.push({ label, ok: true, ret: (typeof r === 'string') ? r.slice(0, 120) : String(r).slice(0, 120) });
            } catch (e) {
                attempts.push({ label, ok: false, err: String(e).slice(0, 120) });
            }
        }
        return attempts;
    };

    const baseQuery = new URLSearchParams({
        device_platform: 'webapp', aid: '6383', channel: 'channel_pc_web',
        sec_user_id: out.__secUid || '', max_cursor: '0', count: '18',
        publish_video_strategy_type: '2', from_user_page: '1',
        version_code: '290100', version_name: '29.1.0',
        browser_language: 'zh-CN', browser_platform: 'Win32',
        browser_name: 'Edge', browser_online: 'true',
        engine_name: 'Blink', os_name: 'Windows', os_version: '10',
        platform: 'PC', cookie_enabled: 'true'
    }).toString();

    out.secsdk = await trySign(baseQuery);
    return out;
}
"""


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    result: dict = {"verdict": "", "probe": None}
    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        ctx = browser._require_ctx()
        page = await ctx.new_page()

        print("[1] 打开作者主页（只为建立页面会话，不做任何滚动）…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(7000)

        title = await page.title()
        print(f"    标题: {title[:40]}")

        print("[2] 探测页面内的签名能力…")
        probe = await page.evaluate(PROBE_JS)
        result["probe"] = probe

        print(f"    找到的全局对象 ({len(probe.get('globals') or {})}):")
        for name, info in (probe.get("globals") or {}).items():
            keys = info.get("keys")
            print(f"      {name}: {info.get('type')}"
                  + (f" keys={keys[:8]}" if keys else ""))

        print(f"    找到的疑似签名函数 ({len(probe.get('sign_funcs') or [])}):")
        for f in (probe.get("sign_funcs") or [])[:15]:
            print(f"      {f.get('path')}  (arity={f.get('arity')})")

        print("    签名尝试:")
        for a in (probe.get("secsdk") or []):
            if a.get("ok"):
                print(f"      [OK]   {a['label']} -> {a.get('ret')}")
            else:
                print(f"      [FAIL] {a['label']} -> {a.get('err')}")

        # 判定
        signers = probe.get("sign_funcs") or []
        sign_ok = any(a.get("ok") for a in (probe.get("secsdk") or []))
        if sign_ok:
            result["verdict"] = "sign_available"
        elif signers:
            result["verdict"] = "signers_found_but_not_callable"
        else:
            result["verdict"] = "no_signer"

        print(f"\n[判定] {result['verdict']}")
        return 0

    except Exception as e:
        import traceback
        result["verdict"] = f"exception: {type(e).__name__}: {e}"
        result["traceback"] = traceback.format_exc()
        print(f"[!] 异常: {e}")
        return 3
    finally:
        try:
            await browser.close()
        except Exception:
            pass
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"结果已写入: {OUT}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
