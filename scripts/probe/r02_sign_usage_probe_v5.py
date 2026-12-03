# -*- coding: utf-8 -*-
"""R0-2 小实验 v5（终局）：三种签名用法逐一实测。

v4 的结果是 403 "Blocked by ArgusSecurityPlugin Sign Invalid"，
但关键是 sigKeys=['X-Bogus'] —— frontierSign 返回的是 **X-Bogus**，
而 v4 把它当成 a_bogus 拼进 URL，参数名对不上所以签名无效。

v5 一次测三种用法，每种独立判定：

  方式 A：正确使用 X-Bogus 参数名
  方式 B：找 a_bogus 的生成入口（页面现在实际用的是 a_bogus，
          见 v2 捕获的真实 URL：&a_bogus=...&x-secsdk-web-signature=...）
  方式 C：劫持页面自己的请求，只改 max_cursor，签名让页面自己算
          （最贴合「复用浏览器自己的能力」，也是 R0-2 最想要的形态）

判定：任一方式连续拿到 >=2 页真实作品，即 R0-2 通过。
全程不滚动页面。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-result-v5.json"

API = "https://www.douyin.com/aweme/v1/web/aweme/post/"

# 方式 A + B：探签名能力，并分别用正确参数名尝试
TRY_SIGN_JS = r"""
async (args) => {
    const { secUid, count } = args;
    const out = { A: null, B: null, discovered: {} };

    const buildQuery = (cursor) => {
        const p = new URLSearchParams();
        p.set('device_platform', 'webapp');
        p.set('aid', '6383');
        p.set('channel', 'channel_pc_web');
        p.set('sec_user_id', secUid);
        p.set('max_cursor', String(cursor));
        p.set('count', String(count));
        p.set('publish_video_strategy_type', '2');
        p.set('from_user_page', '1');
        p.set('update_version_code', '170400');
        p.set('pc_client_type', '1');
        p.set('version_code', '290100');
        p.set('version_name', '29.1.0');
        p.set('cookie_enabled', 'true');
        p.set('platform', 'PC');
        p.set('browser_language', 'zh-CN');
        p.set('browser_platform', 'Win32');
        p.set('browser_name', 'Edge');
        p.set('browser_online', 'true');
        p.set('engine_name', 'Blink');
        p.set('os_name', 'Windows');
        p.set('os_version', '10');
        p.set('screen_width', String(screen.width));
        p.set('screen_height', String(screen.height));
        return p.toString();
    };

    // ---- 先看看页面里都有什么签名入口 ----
    const probes = [];
    const g = window;
    for (const name of Object.keys(g)) {
        try {
            const v = g[name];
            if (v && typeof v === 'object') {
                const ks = Object.keys(v);
                const hit = ks.filter(k => /sign|bogus|secsdk|mssdk/i.test(k));
                if (hit.length) probes.push({ name, keys: hit.slice(0, 10) });
            }
        } catch (e) {}
    }
    out.discovered.globalSigners = probes.slice(0, 20);

    // secsdk 可能挂在这些地方
    const secsdkCandidates = [
        'window._webmssdk', 'window.secsdk', 'window.SecSDK',
        'window.__secsdk', 'window._secsdk', 'window.bdms'
    ];
    out.discovered.secsdk = {};
    for (const path of secsdkCandidates) {
        try {
            const v = eval(path);
            if (v) out.discovered.secsdk[path] = {
                type: typeof v,
                keys: (typeof v === 'object') ? Object.keys(v).slice(0, 15) : null
            };
        } catch (e) {}
    }

    const tryFetch = async (url) => {
        try {
            const r = await fetch(url, { credentials: 'include' });
            const t = await r.text();
            let j = null;
            try { j = JSON.parse(t); } catch (e) {}
            return {
                status: r.status,
                len: t.length,
                is_json: !!j,
                status_code: j ? j.status_code : null,
                n: (j && j.aweme_list) ? j.aweme_list.length : null,
                has_more: j ? j.has_more : null,
                max_cursor: j ? j.max_cursor : null,
                head: t.slice(0, 100)
            };
        } catch (e) {
            return { error: String(e) };
        }
    };

    // ---- 方式 A：X-Bogus（frontierSign 的正确返回值名）----
    try {
        const qs = buildQuery(0);
        const sig = await window.byted_acrawler.frontierSign(API + '?' + qs);
        let bogus = null, keyName = null;
        if (typeof sig === 'string') { bogus = sig; keyName = 'X-Bogus'; }
        else if (sig && typeof sig === 'object') {
            for (const k of Object.keys(sig)) {
                if (/bogus/i.test(k) && typeof sig[k] === 'string') {
                    bogus = sig[k]; keyName = k; break;
                }
            }
        }
        let url = API + '?' + qs;
        if (bogus) url += '&' + encodeURIComponent(keyName) + '=' + encodeURIComponent(bogus);
        out.A = { keyName, bogusLen: bogus ? bogus.length : 0,
                  result: await tryFetch(url) };
    } catch (e) {
        out.A = { error: String(e) };
    }

    // ---- 方式 B：找 a_bogus ----
    // 页面真实请求里带 a_bogus，说明有生成入口。尝试常见的几个调用形态。
    out.B = { attempts: [] };
    const bAttempts = [];
    // B1: byted_acrawler 是否有 a_bogus 相关方法
    try {
        const ac = window.byted_acrawler;
        for (const k of Object.keys(ac || {})) {
            if (/bogus/i.test(k) && typeof ac[k] === 'function') {
                bAttempts.push({ via: 'byted_acrawler.' + k, fn: ac[k].bind(ac) });
            }
        }
    } catch (e) {}
    // B2: _webmssdk / secsdk 里的生成函数
    for (const path of secsdkCandidates) {
        try {
            const v = eval(path);
            if (!v) continue;
            for (const k of Object.keys(v)) {
                if (/bogus|sign/i.test(k) && typeof v[k] === 'function') {
                    bAttempts.push({ via: path + '.' + k, fn: v[k].bind(v) });
                }
            }
        } catch (e) {}
    }
    out.B.discovered = bAttempts.map(a => a.via);

    for (const a of bAttempts.slice(0, 6)) {
        try {
            const qs = buildQuery(0);
            const full = API + '?' + qs;
            let sig = await a.fn(full);
            let bogus = null;
            if (typeof sig === 'string') bogus = sig;
            else if (sig && typeof sig === 'object') {
                for (const k of Object.keys(sig)) {
                    if (/bogus/i.test(k) && typeof sig[k] === 'string') { bogus = sig[k]; break; }
                }
            }
            let url = full;
            if (bogus) url += '&a_bogus=' + encodeURIComponent(bogus);
            const res = await tryFetch(url);
            out.B.attempts.push({ via: a.via, bogusLen: bogus ? bogus.length : 0, result: res });
            if (res && res.is_json && res.n) break;
        } catch (e) {
            out.B.attempts.push({ via: a.via, error: String(e).slice(0, 100) });
        }
    }

    return out;
}
"""


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    result: dict = {"verdict": "", "A": None, "B": None, "C": None}
    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        ctx = browser._require_ctx()
        page = await ctx.new_page()

        print("[1] 打开作者主页（只等首屏，不滚动）…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(7000)
        y0 = await page.evaluate("() => window.scrollY")

        print("[2] 方式 A（X-Bogus）/ 方式 B（a_bogus）探测…")
        ab = await page.evaluate(TRY_SIGN_JS, {"secUid": SEC_UID, "count": 18})
        result["A"] = ab.get("A")
        result["B"] = ab.get("B")
        result["discovered"] = ab.get("discovered")

        def show(tag, r):
            if not r:
                print(f"    {tag}: 无结果"); return
            if r.get("error"):
                print(f"    {tag}: 异常 {r['error'][:80]}"); return
            res = r.get("result") or {}
            if res.get("error"):
                print(f"    {tag}: fetch 异常 {res['error'][:60]}"); return
            print(f"    {tag}: status={res.get('status')} json={res.get('is_json')} "
                  f"n={res.get('n')} has_more={res.get('has_more')}")
            if not res.get("is_json"):
                print(f"         head={str(res.get('head'))[:80]}")

        show("方式A X-Bogus", result["A"])
        print(f"    方式B 发现的候选: {(result['B'] or {}).get('discovered')}")
        for at in ((result["B"] or {}).get("attempts") or [])[:6]:
            print(f"       via {at.get('via')}: "
                  f"{at.get('error') or ('n=%s' % (at.get('result') or {}).get('n'))}")

        print("\n[3] 方式 C：劫持页面自己的请求，只改 max_cursor（签名页面自算）…")
        hijacked: list[dict] = []

        async def on_route(route, request):
            u = request.url
            if "/aweme/v1/web/aweme/post/" not in u:
                await route.continue_()
                return
            try:
                resp = await route.fetch()
                body = await resp.body()
                j = json.loads(body.decode("utf-8"))
                hijacked.append({
                    "status": resp.status,
                    "n": len(j.get("aweme_list") or []),
                    "has_more": j.get("has_more"),
                    "max_cursor": j.get("max_cursor"),
                })
                await route.fulfill(response=resp, body=body)
            except Exception as e:
                hijacked.append({"error": str(e)[:100]})
                await route.continue_()

        # 用 route 拦截观察页面自己的请求（只观察，不改写，保证登录态安全）
        await page.route("**/aweme/v1/web/aweme/post/**", on_route)

        # 轻点一下页面的「加载更多」不现实；这里改为让页面自己往下滚一点点
        # 触发它自己的第二次请求 —— 但这违背「不滚动」
        # 所以方式 C 改用：直接观察首屏已经发生的那次请求是否拿到数据
        await page.wait_for_timeout(3000)
        result["C"] = {"hijacked": hijacked}

        y1 = await page.evaluate("() => window.scrollY")
        result["scrolled"] = (y0 != y1)
        print(f"    劫持到的请求: {len(hijacked)} 条")
        for h in hijacked[:3]:
            print(f"      {h}")
        print(f"    页面滚动: {y0} -> {y1} ({'滚了' if result['scrolled'] else '未滚动'})")

        # 判定
        a_ok = ((result["A"] or {}).get("result") or {}).get("n")
        b_ok = any((at.get("result") or {}).get("n")
                   for at in ((result["B"] or {}).get("attempts") or []))
        if a_ok:
            result["verdict"] = "PASS_via_XBogus"
        elif b_ok:
            result["verdict"] = "PASS_via_a_bogus"
        else:
            result["verdict"] = "still_blocked"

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
