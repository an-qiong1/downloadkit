# -*- coding: utf-8 -*-
"""R0-2 小实验：验证「页面上下文内 fetch」能否拿到作者作品分页数据。

要验证的核心命题（2026-12-03）：
  2026-09-26 证明「Python 侧自己造请求 / 自己算 a_bogus」全部 403。
  本期 R0-2 主张的是另一条路 —— 在页面上下文里用 page.evaluate 发 fetch，
  复用浏览器正在运行的风控 SDK 与它自己生成的签名凭据。

  本脚本只做验证，不写项目代码、不改任何文件、不触发下载。

实验设计：
  1. 用项目现有 DouyinBrowser 启动（复用同一 profile 与登录态）
  2. 打开作者主页，等待页面自身发出作品列表请求
  3. 拦截 / 记录这些请求的 URL 与响应，确认接口形态
  4. 在页面上下文内主动 fetch 同一接口，带 cursor 翻到第 2 页
  5. 判定 has_more / cursor 是否可控

输出：结果写到 R0-2-result.json，便于留档。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-result.json"

# 抖音作者作品列表接口的已知形态（待实测确认）
POST_LIST_HINTS = ("aweme/post", "/aweme/v1/web/aweme/post")


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    result: dict = {
        "sec_uid": SEC_UID,
        "home": HOME,
        "steps": {},
        "captured_requests": [],
        "verdict": "",
    }

    browser = DouyinBrowser(headless=True)
    try:
        print("[1] 启动浏览器（复用现有 profile 与登录态）…")
        await browser.start()
        ctx = browser._require_ctx()

        # 收集页面上下文里所有和作品列表相关的请求
        captured: list[dict] = []
        page = await ctx.new_page()

        def on_response(resp):
            u = resp.url
            if any(h in u for h in POST_LIST_HINTS):
                captured.append({"url": u, "status": resp.status})

        page.on("response", on_response)

        print(f"[2] 打开作者主页 …")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(8000)

        # 让页面自己触发一次列表请求：轻微滚动即可（不改变实验性质，
        # 目的只是让浏览器发出它自己的原生请求供我们观察接口形态）
        await page.evaluate("() => window.scrollBy(0, 300)")
        await page.wait_for_timeout(5000)

        title = await page.title()
        url_now = page.url
        print(f"    页面标题: {title[:50]}")
        print(f"    当前 URL: {url_now[:80]}")
        print(f"    捕获到作品列表请求: {len(captured)} 条")
        for c in captured[:5]:
            print(f"      [{c['status']}] {c['url'][:140]}")

        result["steps"]["page_opened"] = True
        result["steps"]["title"] = title
        result["captured_requests"] = captured[:10]

        # 风控页判定：标题含验证/验证码/中间页
        low = (title + url_now).lower()
        if any(k in low for k in ("验证", "captcha", "verify")):
            result["verdict"] = "blocked_captcha"
            print("[!] 命中风控验证页，实验终止")
            return 2

        # ---- 核心实验：在页面上下文内主动 fetch，翻第 2 页 ----
        print("[3] 页面上下文内主动 fetch 作者作品接口（第 2 页）…")

        # 从捕获到的真实请求里取参数模板；没有就构造已知形态
        probe_js = r"""
        async (args) => {
            const { secUid, templateUrl } = args;
            const out = { tried: [], ok: false, data: null, error: null };

            // 优先复用页面真实请求的 URL 模板，只改 cursor
            let base;
            if (templateUrl) {
                base = templateUrl;
            } else {
                const u = new URL('https://www.douyin.com/aweme/v1/web/aweme/post/');
                u.searchParams.set('device_platform', 'webapp');
                u.searchParams.set('aid', '6383');
                u.searchParams.set('channel', 'channel_pc_web');
                u.searchParams.set('sec_user_id', secUid);
                u.searchParams.set('max_cursor', '0');
                u.searchParams.set('count', '18');
                u.searchParams.set('publish_video_strategy_type', '2');
                base = u.toString();
            }

            const urls = [];
            // 第一页
            urls.push(base);
            // 第二页：把 max_cursor 改成非 0
            const u2 = new URL(base);
            u2.searchParams.set('max_cursor', '9999999999999999999');
            urls.push(u2.toString());

            for (const url of urls) {
                try {
                    // credentials: include —— 复用页面登录态
                    const r = await fetch(url, { credentials: 'include' });
                    const text = await r.text();
                    let j = null;
                    try { j = JSON.parse(text); } catch (e) {}
                    out.tried.push({
                        url: url.slice(0, 160),
                        status: r.status,
                        len: text.length,
                        parsed: !!j,
                        has_more: j ? j.has_more : null,
                        max_cursor: j ? j.max_cursor : null,
                        n_items: (j && j.aweme_list) ? j.aweme_list.length : null,
                        status_code: j ? j.status_code : null,
                        head: text.slice(0, 120)
                    });
                    if (j && j.aweme_list) { out.ok = true; out.data = j; }
                } catch (e) {
                    out.tried.push({ url: url.slice(0, 160), error: String(e) });
                }
            }
            return out;
        }
        """
        template = captured[0]["url"] if captured else None
        try:
            probe = await page.evaluate(probe_js, {"secUid": SEC_UID,
                                                   "templateUrl": template})
        except Exception as e:
            probe = {"error": f"evaluate 失败: {type(e).__name__}: {e}"}

        result["steps"]["page_context_fetch"] = probe
        print("    结果:")
        for t in probe.get("tried", []):
            if "error" in t:
                print(f"      [ERR] {t['error'][:80]}")
            else:
                print(f"      [{t['status']}] len={t.get('len')} "
                      f"parsed={t.get('parsed')} "
                      f"has_more={t.get('has_more')} "
                      f"items={t.get('n_items')}")
                if t.get("head"):
                    print(f"           head: {t['head'][:100]}")

        # 判定
        tried = probe.get("tried", [])
        good = [t for t in tried if t.get("status") == 200 and t.get("parsed")
                and t.get("n_items") is not None]
        if good:
            has_more_vals = [t.get("has_more") for t in tried
                             if t.get("has_more") is not None]
            result["verdict"] = "success"
            result["steps"]["has_more_observed"] = has_more_vals
            result["steps"]["cursor_works"] = len(has_more_vals) > 1
        elif tried and all(t.get("status") in (403, 401) for t in tried
                           if "status" in t):
            result["verdict"] = "blocked_403"
        else:
            result["verdict"] = "inconclusive"

        print(f"\n[判定] {result['verdict']}")
        return 0 if result["verdict"] == "success" else 1

    except Exception as e:
        import traceback
        result["verdict"] = f"exception: {type(e).__name__}: {e}"
        result["traceback"] = traceback.format_exc()
        print(f"[!] 异常: {type(e).__name__}: {e}")
        return 3
    finally:
        try:
            await browser.close()
        except Exception:
            pass
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"\n结果已写入: {OUT}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
