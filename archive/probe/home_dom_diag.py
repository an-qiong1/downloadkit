# -*- coding: utf-8 -*-
"""深挖首页 /jingxuan 的卡片结构：找作品容器、悬停事件能拿到的信息。"""
import json
import tempfile
import time
from pathlib import Path
import asyncio

HOME_URL = "https://www.douyin.com/"
OUT = Path(__file__).resolve().parent / "home_dom_diag.json"


async def main():
    from playwright.async_api import async_playwright
    res = {}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_homedom_"),
            channel="msedge", headless=False,
        )
        page = await ctx.new_page()
        await page.goto(HOME_URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(10000)

        # 关登录弹窗
        try:
            await page.evaluate(
                "() => {"
                "  document.querySelectorAll('[id^=\"login\"], [class*=\"login\"],"
                "    [class*=\"Login\"], .login-guide, .dy-account-optional').forEach(el => el.remove());"
                "}"
            )
        except Exception as e:
            res["closeLoginErr"] = str(e)

        res["url"] = page.url
        res["path"] = await page.evaluate("() => location.pathname + location.search")

        # 1. 所有 a[href] 里带 douyin 特征/数字的
        res["allLinksSample"] = await page.evaluate(
            "() => {"
            "  const out = [];"
            "  document.querySelectorAll('a[href]').forEach(a => {"
            "    const h = a.getAttribute('href') || '';"
            "    if (h && h !== '#' && !/javascript:/.test(h)) out.push(h.slice(0, 90));"
            "  });"
            "  return out.slice(0, 25);"
            "}"
        )

        # 2. video/note 特征探测（任何形式）
        res["workLikeHrefs"] = await page.evaluate(
            "() => {"
            "  const out = [];"
            "  document.querySelectorAll('a[href]').forEach(a => {"
            "    const h = a.getAttribute('href') || '';"
            "    if (/\\d{15,20}/.test(h)) out.push({href: h.slice(0,80), text: (a.textContent||'').trim().slice(0,30)});"
            "  });"
            "  return out.slice(0, 15);"
            "}"
        )

        # 3. 主要容器 data-e2e 盘点
        res["e2eTags"] = await page.evaluate(
            "() => {"
            "  const out = [];"
            "  document.querySelectorAll('[data-e2e]').forEach(el => {"
            "    const v = el.getAttribute('data-e2e');"
            "    if (v && !out.includes(v)) out.push(v);"
            "  });"
            "  return out.slice(0, 30);"
            "}"
        )

        # 4. video 元素
        res["videoCount"] = await page.evaluate(
            "() => {"
            "  const vids = document.querySelectorAll('video');"
            "  const imgs = document.querySelectorAll('img[alt]');"
            "  const alts = [];"
            "  imgs.forEach(img => { const a = img.getAttribute('alt'); if (a) alts.push(a.slice(0,50)); });"
            "  return {videos: vids.length, imgAlts: alts.slice(0, 8)};"
            "}"
        )

        # 5. 卡片候选：带封面图的容器
        res["cardCandidates"] = await page.evaluate(
            "() => {"
            "  const out = [];"
            "  document.querySelectorAll('li, article, [class]').forEach(el => {"
            "    if (out.length >= 10) return;"
            "    const cls = (el.className || '').toString();"
            "    const hasImg = el.querySelector('img[src*=douyinpic], img[src*=byteimg]');"
            "    if (hasImg && /(card|feed|video|item|swiper|slide|cover)/i.test(cls)) {"
            "      out.push({tag: el.tagName, cls: cls.slice(0,60), imgs: el.querySelectorAll('img').length,"
            "                vid: !!el.querySelector('video')});"
            "    }"
            "  });"
            "  return out;"
            "}"
        )

        # 6. 第一个大卡片 outerHTML 截断（看结构）
        res["bigCardSample"] = await page.evaluate(
            "() => {"
            "  const imgs = document.querySelectorAll('img[src*=douyinpic]');"
            "  if (!imgs.length) return '';"
            "  let n = imgs[0];"
            "  for (let i=0; i<8 && n.parentElement; i++) n = n.parentElement;"
            "  return n.outerHTML.slice(0, 1500);"
            "}"
        )

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())