# -*- coding: utf-8 -*-
"""诊断+复现：抖音推荐流首页（https://www.douyin.com/）hover 识别 + 卡片标题提取。
用户场景：逛首页推荐流，鼠标悬停视频卡片 → 希望弹窗出现该作品并可下载。
"""
import json
import sys
import tempfile
import time
from pathlib import Path
import asyncio

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
HOME_URL = "https://www.douyin.com/"
OUT = Path(__file__).resolve().parent / "home_hover_repro.json"


async def main():
    from playwright.async_api import async_playwright
    res = {}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_home_"),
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
        res["sw"] = bool(sw)
        if not sw:
            await ctx.close()
            return json.dumps(res)

        page = await ctx.new_page()
        await page.goto(HOME_URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(9000)

        # 关登录弹窗
        try:
            await page.evaluate(
                "() => {"
                "  document.querySelectorAll('[id^=\"login-full-panel\"],"
                "    [class*=\"login-cover\"], .login-guide, [class*=\"Login\"]').forEach(el => el.remove());"
                "}"
            )
        except Exception as e:
            res["closeLoginErr"] = str(e)

        # 首页卡片 DOM 结构
        res["cardDom"] = await page.evaluate(
            "() => {"
            "  const out = {links: [], sampleHtml: ''};"
            "  document.querySelectorAll('a[href]').forEach(a => {"
            "    const h = a.getAttribute('href') || '';"
            "    if (/(video|note)\\/\\d{15,}/.test(h)) out.links.push(h.slice(0,70));"
            "  });"
            "  const first = document.querySelector('a[href*=\"/video/\"], a[href*=\"/note/\"]');"
            "  if (first) {"
            "    let n = first;"
            "    for (let i=0; i<5 && n.parentElement; i++) n = n.parentElement;"
            "    out.sampleHtml = (n||first).outerHTML.slice(0, 1000);"
            "  }"
            "  out.pageType = location.pathname;"
            "  return out;"
            "}"
        )

        # 真实 hover 第一张卡片链接
        try:
            card = page.locator("a[href*='/video/'], a[href*='/note/']").first
            await card.hover(timeout=8000)
            await page.wait_for_timeout(2000)
            res["cardHover"] = "ok"
        except Exception as e:
            res["cardHover"] = f"err: {str(e)[:120]}"

        # 读 SW 状态（真实验证 popup 会看到什么）
        st = await sw.evaluate(
            "async () => {"
            "  const tabs = await chrome.tabs.query({});"
            "  const out = [];"
            "  for (const t of tabs) {"
            "    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      out.push({tabId: t.id, page: s.page, creator: s.creator,"
            "                preview: s.preview});"
            "    } catch (_) {}"
            "  }"
            "  return out;"
            "}"
        )
        res["states"] = st

        # 标题提取测试：真实页面上能拿到什么标题
        res["titleCandidates"] = await page.evaluate(
            "() => {"
            "  const a = document.querySelector('a[href*=\"/video/\"], a[href*=\"/note/\"]');"
            "  if (!a) return {};"
            "  const out = {};"
            "  out.href = (a.getAttribute('href')||'').slice(0,70);"
            "  const img = a.querySelector('img');"
            "  if (img) out.imgAlt = (img.getAttribute('alt')||'').slice(0,80);"
            "  const t = a.querySelector('[title]');"
            "  if (t) out.titleAttr = (t.getAttribute('title')||'').slice(0,80);"
            "  const txt = (a.textContent||'').trim().replace(/\\s+/g,' ');"
            "  out.text = txt.slice(0,80);"
            "  return out;"
            "}"
        )

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())