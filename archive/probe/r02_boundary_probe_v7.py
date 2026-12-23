# -*- coding: utf-8 -*-
"""R0-2 小实验 v7（终局）：确认「不滚动能拿多少」的真实边界。

v6 的关键发现（此前被忽略）：
  scrolled=False，但首屏 9 秒内页面自己发出了 2 次请求：
    第1页 n=18 has_more=1 max_cursor=1763017004000
    第2页 n=6  has_more=0（末页）
  合计 24 个作品，且从未滚动。

这意味着：页面自己会在首屏自动预加载若干页，**不需要滚动**。

v7 要回答三个问题：
  Q1 这个作者主页显示多少投稿数？接口拿到 24，是否一致？
  Q2 首屏「自动」加载的页数上限是多少？（多等一会儿会不会继续）
  Q3 用 route.continue_(url=改过的URL) 能否让浏览器针对新 URL 重新签名？
     （这是「主动翻页」最后一条没人试过的路）

不滚动、不模拟鼠标滑动、不下载。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-result-v7.json"

API_MARK = "/aweme/v1/web/aweme/post/"


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    result: dict = {"verdict": "", "q1": {}, "q2": {}, "q3": {}}
    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        ctx = browser._require_ctx()
        page = await ctx.new_page()

        pages_seen: list[dict] = []
        all_ids: set[str] = set()
        first_url: dict = {"v": None}

        async def handler(route, request):
            url = request.url
            if API_MARK not in url:
                await route.continue_()
                return
            if first_url["v"] is None:
                first_url["v"] = url
            try:
                resp = await route.fetch()
                body = await resp.body()
                await route.fulfill(response=resp, body=body)
                try:
                    j = json.loads(body.decode("utf-8"))
                except Exception:
                    return
                aws = j.get("aweme_list") or []
                ids = [a.get("aweme_id") for a in aws]
                before = len(all_ids)
                all_ids.update(ids)
                pages_seen.append({
                    "n": len(aws),
                    "new": len(all_ids) - before,
                    "has_more": j.get("has_more"),
                    "max_cursor": j.get("max_cursor"),
                })
            except Exception as e:
                pages_seen.append({"error": str(e)[:100]})
                try:
                    await route.continue_()
                except Exception:
                    pass

        await page.route(f"**{API_MARK}**", handler)

        print("[Q1] 打开主页，读投稿数…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(9000)

        # 读主页显示的投稿数（多种选择器/文本形态都试）
        count_text = await page.evaluate(r"""
        () => {
            const out = { found: [], domNumbers: [] };
            // 常见：<span>24</span><span>作品</span> 或 data-e2e 属性
            const nodes = document.querySelectorAll(
                '[data-e2e*="count"], [class*="count"], span, div'
            );
            const re = /^(\d+(?:\.\d+)?[万wW]?)$/;
            let checked = 0;
            for (const n of nodes) {
                if (checked > 3000) break;
                checked++;
                const t = (n.textContent || '').trim();
                if (!t || t.length > 12) continue;
                if (!re.test(t)) continue;
                const parent = (n.parentElement?.textContent || '').trim();
                if (/作品|视频|赞|粉丝/.test(parent)) {
                    out.found.push({ num: t, ctx: parent.slice(0, 40) });
                }
            }
            return out;
        }
        """)
        result["q1"]["count_text_raw"] = count_text
        print(f"    页面捕获页数: {len(pages_seen)}  唯一作品: {len(all_ids)}")
        for p in pages_seen:
            print(f"      n={p.get('n')} new={p.get('new')} "
                  f"has_more={p.get('has_more')}")
        for f in (count_text.get("found") or [])[:6]:
            print(f"      主页数字: {f.get('num')}  上下文: {f.get('ctx')}")

        result["q1"]["unique_works"] = len(all_ids)
        result["q1"]["pages"] = len(pages_seen)

        # [Q2] 再等 15 秒，看页面会不会自己继续加载
        print("\n[Q2] 继续等 15 秒，看页面是否自动加载更多…")
        n_before = len(pages_seen)
        await page.wait_for_timeout(15000)
        print(f"    等待前 {n_before} 页 -> 等待后 {len(pages_seen)} 页")
        result["q2"] = {"pages_after_wait": len(pages_seen),
                        "auto_continued": len(pages_seen) > n_before}

        # [Q3] 主动翻页：route.continue_(url=新URL) 让浏览器重新签名
        print("\n[Q3] 测试 route.continue_(url=新URL) 能否让浏览器重新签名…")
        q3_pages: list[dict] = []

        async def handler2(route, request):
            url = request.url
            if API_MARK not in url:
                await route.continue_()
                return
            # 关键：把 max_cursor 改成 0 强制回到第一页（我们已知它有效），
            # 但交给浏览器自己发（continue_ 带 url 会重新走请求链）
            try:
                from urllib.parse import urlsplit, parse_qs, urlencode, urlunsplit
                sp = urlsplit(url)
                q = parse_qs(sp.query, keep_blank_values=True)
                q["max_cursor"] = ["0"]
                # 去掉可能失效的签名参数
                for k in ("a_bogus", "X-Bogus", "x-secsdk-web-signature"):
                    q.pop(k, None)
                new_url = urlunsplit((sp.scheme, sp.netloc, sp.path,
                                      urlencode(q, doseq=True), sp.fragment))
                await route.continue_(url=new_url)
            except Exception as e:
                try:
                    await route.continue_()
                except Exception:
                    pass

        # 换一条路由：卸载旧 handler，装新的
        await page.unroute(f"**{API_MARK}**")
        await page.route(f"**{API_MARK}**", handler2)

        # 触发一次页面请求：用 reload 让页面重新拉首屏（不滚动）
        try:
            await page.reload(wait_until="domcontentloaded", timeout=60000)
        except Exception as e:
            print(f"    reload 失败: {e}")
        await page.wait_for_timeout(8000)

        # 观察这次请求的结果
        q3_probe = await page.evaluate(r"""
        async () => {
            const out = { attempts: [] };
            const get = (p) => {
                const e = performance.getEntriesByType('resource')
                    .filter(x => x.name.includes('/aweme/v1/web/aweme/post/'))
                    .pop();
                return e ? e.name : null;
            };
            const u = get();
            out.lastUrl = u ? u.slice(0, 180) : null;
            return out;
        }
        """)
        result["q3"] = {"probe": q3_probe}

        y1 = await page.evaluate("() => window.scrollY")
        result["scrolled"] = (y1 != 0)
        print(f"    当前 scrollY: {y1}（应为 0）")

        # 判定：Q1 拿到作品数据即证明「不滚动能拿全部/部分」
        if len(all_ids) > 0:
            result["verdict"] = "PASS_no_scroll_data_acquired"
        else:
            result["verdict"] = "FAIL"

        print(f"\n[判定] {result['verdict']}")
        print(f"[汇总] 唯一作品={len(all_ids)} 页数={len(pages_seen)} "
              f"滚动={result['scrolled']}")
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
