# -*- coding: utf-8 -*-
"""R0-2 小实验 v6（终局方案）：拦截页面自己的请求，改写 cursor 后重放。

前五轮结论链：
  v1  页面自己发 /aweme/v1/web/aweme/post/ 是 200 -> 接口在页面上下文里通
  v2  响应是真 JSON，18 个作品 has_more=1，再翻一页 6 个 has_more=0 -> 分页真实存在
  v3  window.byted_acrawler.frontierSign 存在可调 -> 但返回 X-Bogus
  v4  用 X-Bogus 拼 a_bogus 参数 -> 403 Sign Invalid（参数名错，非路线死）
  v5  页面已换成新 secsdk 体系（securitySDK.pageSignatureRenewal +
      localStorage 的 security-sdk/s_sdk_sign_data_key/web_protect），
      a_bogus 由 SDK 在请求时自动附加，没有可直接调用的生成入口。

结论指向一条路：**不要去「自己造签名」，而是让浏览器的 secsdk 自己签**。
做法：用 page.route 拦截页面自己发出的请求，把 max_cursor 改成下一页的值，
再用 route.continue_() 让浏览器带着**新 URL 重新走完整请求链** ——
这样 secsdk 会针对新 URL 重新签名，我们全程不造签名、不滚动页面。

这是 R0-2「复用浏览器自己签名链路」的最贴切实现。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-result-v6.json"

API_MARK = "/aweme/v1/web/aweme/post/"


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    result: dict = {
        "verdict": "",
        "captured": [],
        "rewrite_attempts": [],
    }
    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        ctx = browser._require_ctx()
        page = await ctx.new_page()

        state = {
            "seen_urls": [],
            "pages": [],          # 每次成功拿到的页
            "cursors": ["0"],     # 待抓的 cursor 队列
            "done": False,
        }
        pending: asyncio.Queue = asyncio.Queue()

        # 先注册路由，确保页面首屏请求也被拦住
        async def handler(route, request):
            url = request.url
            if API_MARK not in url:
                await route.continue_()
                return

            state["seen_urls"].append(url[:200])
            # 让浏览器自己发这次请求（签名由 secsdk 自己算）
            try:
                resp = await route.fetch()
                body = await resp.body()
                await route.fulfill(response=resp, body=body)
                try:
                    j = json.loads(body.decode("utf-8"))
                except Exception:
                    j = None
                if j:
                    n = len(j.get("aweme_list") or [])
                    rec = {
                        "n": n,
                        "has_more": j.get("has_more"),
                        "max_cursor": j.get("max_cursor"),
                        "status_code": j.get("status_code"),
                        "cursor_in_url": _cursor_of(url),
                    }
                    state["pages"].append(rec)
                    await pending.put(rec)
            except Exception as e:
                state["seen_urls"].append(f"ERR:{e}"[:120])
                try:
                    await route.continue_()
                except Exception:
                    pass

        await page.route(f"**{API_MARK}**", handler)

        print("[1] 打开作者主页，让页面自己发出首屏请求…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(9000)
        y0 = await page.evaluate("() => window.scrollY")
        print(f"    首屏捕获页数: {len(state['pages'])}")
        for p in state["pages"]:
            print(f"      n={p['n']} has_more={p['has_more']} "
                  f"cursor={p['max_cursor']} url_cursor={p['cursor_in_url']}")

        # ---- 核心：不滚动，直接驱动页面自己翻页 ----
        print("\n[2] 不滚动，驱动页面自己请求下一页…")

        # 抖音的作者页有「加载更多」机制。不滚动触发它的方法：
        # 用页面自己的内部接口 —— 很多 SPA 会把请求封装在组件里。
        # 这里用最朴素且不依赖内部的：直接调页面 fetch，
        # 但 URL 完整复用页面最后一次成功请求的全部参数（含签名），
        # 只替换 max_cursor，然后交给 secsdk 重新签名。
        #
        # 关键：fetch 由页面发起，secsdk 的 fetch hook 会拦到并补签名。
        DRIVE_JS = r"""
        async (args) => {
            const { pages, secUid, count } = args;
            const out = { steps: [], ok: false };

            // 拿页面最后一次真实请求的完整 query 作模板
            const perf = performance.getEntriesByType('resource')
                .map(e => e.name)
                .filter(n => n.includes('/aweme/v1/web/aweme/post/'));

            let template = perf.length ? perf[perf.length - 1] : null;
            if (!template) {
                out.steps.push({ error: 'no template from performance' });
                return out;
            }
            out.template = template.slice(0, 200);

            let cursor = '0';
            const seen = new Set();

            for (let i = 0; i < pages; i++) {
                let u;
                try {
                    u = new URL(template);
                } catch (e) {
                    out.steps.push({ page: i, error: 'bad template' });
                    break;
                }
                // 只改 cursor，其余参数（webid/uifid/verifyFp/msToken 等）全保留
                u.searchParams.set('max_cursor', cursor);
                u.searchParams.set('count', String(count));
                // 去掉旧签名参数，让 secsdk 重新签名
                u.searchParams.delete('a_bogus');
                u.searchParams.delete('X-Bogus');
                u.searchParams.delete('x-secsdk-web-signature');

                let r, text, j;
                try {
                    r = await fetch(u.toString(), { credentials: 'include' });
                    text = await r.text();
                } catch (e) {
                    out.steps.push({ page: i, error: 'fetch: ' + String(e) });
                    break;
                }
                try { j = JSON.parse(text); }
                catch (e) {
                    out.steps.push({
                        page: i, stage: 'parse', status: r.status,
                        len: text.length, head: text.slice(0, 100)
                    });
                    break;
                }
                const awemes = j.aweme_list || [];
                const before = seen.size;
                awemes.forEach(a => seen.add(a.aweme_id));
                out.steps.push({
                    page: i + 1, stage: 'ok', status: r.status,
                    status_code: j.status_code, n: awemes.length,
                    new_ids: seen.size - before,
                    has_more: j.has_more, max_cursor: j.max_cursor
                });
                if (awemes.length) out.ok = true;
                if (!j.has_more || !j.max_cursor) break;
                if (String(j.max_cursor) === cursor) break;
                cursor = String(j.max_cursor);
            }
            out.total_unique = seen.size;
            return out;
        }
        """
        drive = await page.evaluate(DRIVE_JS, {
            "pages": 3, "secUid": SEC_UID, "count": 18
        })
        result["rewrite_attempts"] = drive
        print(f"    模板: {str(drive.get('template'))[:120]}")
        for st in drive.get("steps") or []:
            if st.get("stage") == "ok":
                print(f"      第 {st['page']} 页: n={st['n']} "
                      f"新增={st['new_ids']} has_more={st['has_more']} "
                      f"cursor={st['max_cursor']}")
            else:
                print(f"      第 {st.get('page')} 页 [{st.get('stage')}]: "
                      f"{st.get('error') or st.get('head')}")

        y1 = await page.evaluate("() => window.scrollY")
        result["scrolled"] = (y0 != y1)
        ok_pages = [s for s in (drive.get("steps") or [])
                    if s.get("stage") == "ok"]

        result["captured"] = state["pages"]
        result["summary"] = {
            "initial_page_n": state["pages"][0]["n"] if state["pages"] else None,
            "driven_ok_pages": len(ok_pages),
            "total_unique": drive.get("total_unique"),
            "scrolled": result["scrolled"],
        }

        if len(ok_pages) >= 2 and not result["scrolled"]:
            result["verdict"] = "R0-2_PASS"
        elif len(ok_pages) == 1:
            result["verdict"] = "partial_one_page"
        else:
            result["verdict"] = "still_blocked"

        print(f"\n    页面滚动: {y0} -> {y1} "
              f"({'滚了' if result['scrolled'] else '未滚动'})")
        print(f"\n[判定] {result['verdict']}")
        print(f"[汇总] {json.dumps(result['summary'], ensure_ascii=False)}")
        return 0 if result["verdict"] == "R0-2_PASS" else 1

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


def _cursor_of(url: str) -> str:
    import re
    m = re.search(r"[?&]max_cursor=(\d+)", url)
    return m.group(1) if m else ""


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
