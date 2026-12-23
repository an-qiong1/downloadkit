# -*- coding: utf-8 -*-
"""精准复现：加载插件后真实 hover 首张作品卡片，看 content 是否广播预览。"""
import json
import sys
import tempfile
import time
from pathlib import Path
import asyncio

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
CREATOR_URL = ("https://www.douyin.com/user/"
               "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k")
OUT = Path(__file__).resolve().parent / "hover_repro.json"


async def main():
    from playwright.async_api import async_playwright
    res = {}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_hover_"),
            channel="msedge", headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )
        # 等 SW
        sw = None
        deadline = time.time() + 20
        while time.time() < deadline:
            workers = ctx.service_workers
            if workers:
                sw = workers[0]
                break
            await asyncio.sleep(0.5)
        res["sw"] = bool(sw)
        if not sw:
            await ctx.close()
            return json.dumps(res)

        page = await ctx.new_page()
        await page.goto(CREATOR_URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(8000)

        # 关掉登录弹窗，模拟已登录用户的页面（无遮挡）
        try:
            await page.evaluate(
                "() => {"
                "  const els = document.querySelectorAll('[id^=\"login-full-panel\"],"
                "    [class*=\"login-cover\"], .login-guide');"
                "  els.forEach(el => el.remove());"
                "  return els.length;"
                "}"
            )
        except Exception as e:
            res["closeLoginErr"] = str(e)
        await page.wait_for_timeout(500)

        # 第一次：真实 mouseover → 卡片
        card = page.locator("a[href*='/note/'], a[href*='/video/']").first
        try:
            await card.hover()
            await page.wait_for_timeout(2000)
        except Exception as e:
            res["hoverErr"] = str(e)

        # 读 SW 侧 tabStates 有没有预览
        st = await sw.evaluate(
            "async () => {"
            "  const tabs = await chrome.tabs.query({});"
            "  const out = [];"
            "  for (const t of tabs) {"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (s) out.push({tabId: t.id, page: s.page, creator: s.creator,"
            "                        preview: s.preview, ts: s.ts});"
            "    } catch (_) {}"
            "  }"
            "  return out;"
            "}"
        )
        res["states"] = st

        # 兜底：真实 hover 图片（鼠标悬停在图上而非链接文本）
        img = page.locator("a[href*='/note/'] img, a[href*='/video/'] img").first
        try:
            await img.hover()
            res["dispatch"] = "img hovered"
        except Exception as e:
            res["dispatch"] = f"img hover err: {e}"
        await page.wait_for_timeout(1500)
        st2 = await sw.evaluate(
            "async () => {"
            "  const tabs = await chrome.tabs.query({});"
            "  for (const t of tabs) {"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (s && s.preview && s.preview.awemeId) return s.preview;"
            "    } catch (_) {}"
            "  }"
            "  return null;"
            "}"
        )
        res["afterDispatchPreview"] = st2

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())