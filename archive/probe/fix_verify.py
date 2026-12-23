# -*- coding: utf-8 -*-
"""修复后全链路验证：
  D1 首页(/jingxuan) div 卡片 hover → 预览识别（修复点 1）
  D2 作者主页 → creator 昵称识别（修复点 2）
  D3 单作品下载（来自首页 hover 的 preview）→ 任务 done
"""
import json
import tempfile
import time
from pathlib import Path
import asyncio

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
CREATOR_URL = ("https://www.douyin.com/user/"
               "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k")
OUT = Path(__file__).resolve().parent / "fix_verify.json"

PREVIEW_PRED = (
    "d => d && d.preview && d.preview.awemeId && d.preview.kind"
)


async def sw_find_state(sw, pred_js, label, timeout=25):
    """轮询 SW 侧某标签页状态，直到谓词为真或超时。"""
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = await sw.evaluate(
            "async () => { const pred = " + pred_js + ";"
            "  const tabs = await chrome.tabs.query({});"
            "  for (const t of tabs) {"
            "    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (pred(s)) return s;"
            "    } catch (_) {}"
            "  }"
            "  return null;"
            "}"
        )
        if last:
            return last
        await asyncio.sleep(1)
    return None


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_fix_"),
            channel="msedge", headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )
        sw = None
        deadline = time.time() + 20
        while time.time() < deadline:
            workers = ctx.service_workers
            if workers:
                sw = workers[0]
                break
            await asyncio.sleep(0.5)
        if sw is None:
            result["steps"].append({"step": "sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return result
        result["steps"].append({"step": "sw", "ok": True, "ext_id": sw.url.split("/")[2]})

        # 服务发现
        try:
            svc = await sw.evaluate("() => globalThis.__dlk.findService()")
            result["steps"].append({"step": "findService", "ok": bool(svc), "service": svc})
        except Exception as e:
            result["steps"].append({"step": "findService", "ok": False, "error": str(e)})

        # ══ D1 首页 div 卡片 hover ══
        page = await ctx.new_page()
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded")
        await page.wait_for_timeout(9000)
        try:
            await page.evaluate(
                "() => {"
                "  document.querySelectorAll('[id^=\"login-full-panel\"],"
                "    [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(el => el.remove());"
                "}"
            )
        except Exception:
            pass

        home_hover = None
        home_expect_id = None
        try:
            card = page.locator("[data-aweme-id]").first
            cnt = await card.count()
            if cnt:
                home_expect_id = await card.get_attribute("data-aweme-id")
                await card.hover(timeout=8000)
                await page.wait_for_timeout(2500)
                home_hover = await sw_find_state(sw, PREVIEW_PRED, "home", timeout=15)
        except Exception as e:
            result["steps"].append({"step": "homeHover", "ok": False, "error": str(e)[:150]})

        home_prev = (home_hover and home_hover.get("preview")) or None
        result["steps"].append({
            "step": "homeHover",
            # 修假绿：必须比对 hover 卡片的预期 id，不能只断言 preview 存在
            "ok": bool(home_prev and home_expect_id and home_prev.get("awemeId") == home_expect_id),
            "expectId": home_expect_id,
            "preview": home_prev,
            "url": page.url,
        })
        await page.close()

        # ══ D2 作者主页识别 ══
        page2 = await ctx.new_page()
        await page2.goto(CREATOR_URL, wait_until="domcontentloaded")
        await page2.wait_for_timeout(7000)
        try:
            await page2.evaluate(
                "() => {"
                "  document.querySelectorAll('[id^=\"login-full-panel\"],"
                "    [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(el => el.remove());"
                "}"
            )
        except Exception:
            pass
        st = await sw_find_state(
            sw,
            "s => s && s.page && s.page.type === 'creator' && s.creator && s.creator.nickname",
            "creator", timeout=20,
        )
        result["steps"].append({
            "step": "authorDetect",
            "ok": bool(st and st.get("creator") and st.get("creator").get("nickname")),
            "nickname": (st and st.get("creator") and st.get("creator").get("nickname")) or None,
            "secUid": (st and st.get("page") and st.get("page").get("secUid")) or None,
        })

        # 作者主页悬停第一张卡片（作者页 a 形态回归）
        try:
            card2 = page2.locator("a[href*='/note/'], a[href*='/video/']").first
            import re
            href2 = await card2.get_attribute("href") or ""
            m2 = re.search(r"/(?:video|note)/(\d{15,20})", href2)
            author_expect_id = m2.group(1) if m2 else None
            await card2.hover(timeout=8000)
            await page2.wait_for_timeout(2000)
            st2 = await sw_find_state(sw, PREVIEW_PRED, "author-card", timeout=15)
            prev2 = (st2 and st2.get("preview")) or None
            result["steps"].append({
                "step": "authorCardHover",
                # 修假绿：必须比对 hover 卡片的预期 id
                "ok": bool(prev2 and author_expect_id and prev2.get("awemeId") == author_expect_id),
                "expectId": author_expect_id,
                "preview": prev2,
            })
        except Exception as e:
            result["steps"].append({"step": "authorCardHover", "ok": False, "error": str(e)[:150]})
        await page2.close()

        # ══ D3 单作品下载（用首页 hover 拿到的 preview url）══
        if home_hover and home_hover.get("preview"):
            try:
                work_result = await sw.evaluate(
                    "async (url) => {"
                    "  const task = await globalThis.__dlk.submitDownload(url, {skip_existing: true});"
                    "  const t0 = Date.now();"
                    "  for (;;) {"
                    "    const t = await globalThis.__dlk.queryTask(task.task_id);"
                    "    if (['done','failed','cancelled','error'].includes(t.status)) return t;"
                    "    if (Date.now() - t0 > 180000) return {status:'timeout', task_id: task.task_id};"
                    "    await new Promise(r => setTimeout(r, 2500));"
                    "  }"
                    "}",
                    home_hover.get("preview").get("url"),
                )
                result["steps"].append({
                    "step": "workDownload",
                    "ok": work_result and work_result.get("status") == "done",
                    "status": work_result and work_result.get("status"),
                    "summary": work_result and work_result.get("summary"),
                    "errors": work_result and work_result.get("errors"),
                })
            except Exception as e:
                result["steps"].append({"step": "workDownload", "ok": False, "error": str(e)[:200]})
        else:
            result["steps"].append({"step": "workDownload", "ok": False, "error": "无可用 preview URL"})

        result["ok"] = all(s["ok"] for s in result["steps"])
        await ctx.close()

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())