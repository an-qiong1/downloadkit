# -*- coding: utf-8 -*-
"""诊断：真实抖音作者页 DOM 结构，定位插件识别不到的问题。"""
import json
import sys
import tempfile
import time
from pathlib import Path
import asyncio

CREATOR_URL = ("https://www.douyin.com/user/"
               "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k")
OUT = Path(__file__).resolve().parent / "dom_diag.json"


async def main():
    from playwright.async_api import async_playwright
    diag = {}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_diag_"),
            channel="msedge", headless=False,
        )
        page = await ctx.new_page()
        # 拦截请求避免被风控拦，但先普通打开看结构
        await page.goto(CREATOR_URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(6000)

        # 1. 作者名候选
        diag["nickname"] = await page.evaluate(
            "() => {"
            "  const out = {};"
            "  const sels = ['h1[title]','h1','[data-e2e=\"user-title\"]','.wC4ZkVvq',"
            "               'span[title]','[data-e2e=\"user-info\"]', '.jzkKcORL'];"
            "  for (const s of sels) {"
            "    const el = document.querySelector(s);"
            "    if (el) out[s] = el.textContent.trim().slice(0, 40);"
            "  }"
            "  out._bodyHasNick = /昵称|关注|作品/.test(document.body.textContent.slice(0,500));"
            "  return out;"
            "}"
        )

        # 2. 作品卡片结构：a[href] 统计 + 第一个卡片 outerHTML 裁剪
        diag["cards"] = await page.evaluate(
            "() => {"
            "  const anchors = [];"
            "  document.querySelectorAll('a[href]').forEach(a => {"
            "    const h = a.getAttribute('href') || '';"
            "    if (/\\/(video|note)\\/\\d/.test(h)) anchors.push(h.slice(0,80));"
            "  });"
            "  let cardHtml = '';"
            "  const first = document.querySelector('a[href*=\"/video/\"], a[href*=\"/note/\"]');"
            "  if (first) {"
            "    let n = first;"
            "    for (let i=0; i<4 && n.parentElement; i++) n = n.parentElement;"
            "    cardHtml = n ? n.outerHTML.slice(0, 900) : '';"
            "  }"
            "  return { anchorCount: anchors.length, samples: anchors.slice(0,5), cardHtml };"
            "}"
        )

        # 3. 作品容器候选（不含 a 的卡片）
        diag["containers"] = await page.evaluate(
            "() => {"
            "  const out = [];"
            "  document.querySelectorAll('[data-e2e], a, li, div').forEach(el => {"
            "    if (out.length >= 8) return;"
            "    const h = el.getAttribute('href') || '';"
            "    const de = el.getAttribute('data-e2e') || '';"
            "    if ((h && /(video|note)\\/\\d{15,}/.test(h)) || /user-post|feed|card/.test(de)) {"
            "      out.push({tag: el.tagName, dataE2e: de.slice(0,40), href: h.slice(0,60)});"
            "    }"
            "  });"
            "  return out;"
            "}"
        )

        # 4. URL 变化后 content 注入情况：检查页面是否被 SPA 前的首屏（看 body 大小）
        diag["bodySize"] = await page.evaluate(
            "() => ({len: document.body.innerHTML.length, title: document.title})")

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(diag, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(diag, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())