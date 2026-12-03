# -*- coding: utf-8 -*-
"""页面覆盖取证：搜索页/关注页/视频页推荐/直播页 的卡片结构摸底。

与 home_dom_diag.py 同款手法：edge 持久化上下文 + 真实页面，
收集每页的作品链接、data-aweme-id 容器、卡片候选与 outerHTML 样本，
用来决定 parseWorkFromElement 需要补哪些形态。
"""
import asyncio
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "page_coverage_diag.json"

SEARCH_URL = "https://www.douyin.com/search/%E7%BE%8E%E9%BE%99"  # 搜索关键词页
FOLLOW_URL = "https://www.douyin.com/follow"
LIVE_URL = "https://www.douyin.com/live"


CLEAN_LOGIN_JS = (
    "() => {"
    "  document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"],"
    "    .login-guide, [class*=\"LoginPanel\"], [id^=\"login\"],"
    "    [class*=\"login\"], [class*=\"Login\"], .dy-account-optional')"
    "    .forEach(el => el.remove());"
    "}"
)


DIAG_JS = """() => {
  const out = {};
  out.path = location.pathname + location.search;
  out.title = document.title.slice(0, 80);
  out.bodyText = (document.body ? document.body.innerText : '').replace(/\\s+/g, ' ').trim().slice(0, 400);

  // 1. 作品形态链接（任何标签的 href 属性，含 div）
  out.workLikeHrefs = [];
  document.querySelectorAll('[href]').forEach(a => {
    const h = a.getAttribute('href') || '';
    if (/(video|note)\\/\\d{15,20}/.test(h)) {
      out.workLikeHrefs.push({href: h.slice(0, 90), tag: a.tagName,
        text: (a.textContent || '').trim().slice(0, 24)});
    }
  });
  out.workLikeHrefs = out.workLikeHrefs.slice(0, 12);

  // 1b. iframe 数量（搜索结果可能在 iframe 里）
  out.iframeCount = document.querySelectorAll('iframe').length;

  // 2. data-aweme-id 容器盘点
  const ids = [];
  document.querySelectorAll('[data-aweme-id]').forEach(el => {
    ids.push({id: el.getAttribute('data-aweme-id'), tag: el.tagName,
      cls: (el.className || '').toString().slice(0, 60)});
  });
  out.awemeIdCount = ids.length;
  out.awemeIdSample = ids.slice(0, 8);

  // 3. 带 data-e2e 的容器标签（看页面用了哪些数据锚点）
  const e2e = [];
  document.querySelectorAll('[data-e2e]').forEach(el => {
    const v = el.getAttribute('data-e2e');
    if (v && !e2e.includes(v)) e2e.push(v);
  });
  out.e2eTags = e2e.slice(0, 25);

  // 4. 卡片候选：带 douyinpic/byteimg 封面图的容器
  out.cardCandidates = [];
  document.querySelectorAll('li, article, div').forEach(el => {
    if (out.cardCandidates.length >= 10) return;
    if (!el.querySelector('img[src*=douyinpic], img[src*=byteimg]')) return;
    const cls = (el.className || '').toString();
    if (!el.querySelector('img[src*=douyinpic], img[src*=byteimg]') || el.children.length > 12) return;
    out.cardCandidates.push({
      tag: el.tagName, cls: cls.slice(0, 70),
      imgs: el.querySelectorAll('img').length, vid: !!el.querySelector('video'),
      id: el.id || '', dataAweme: el.getAttribute('data-aweme-id') || '',
      e2e: el.getAttribute('data-e2e') || '',
    });
  });

  // 5. 封面图 alt 样本（标题来源）
  out.imgAlts = [];
  document.querySelectorAll('img[src*=douyinpic], img[src*=byteimg]').forEach(img => {
    const a = img.getAttribute('alt');
    if (a) out.imgAlts.push(a.slice(0, 60));
  });
  out.imgAlts = out.imgAlts.slice(0, 8);

  // 6. 第一个封面图的祖先链（看卡片根容器长什么样）
  const cover = document.querySelector('img[src*=douyinpic], img[src*=byteimg]');
  out.ancestorChain = [];
  if (cover) {
    let n = cover.parentElement;
    for (let i = 0; i < 6 && n && n.tagName !== 'BODY'; i++) {
      out.ancestorChain.push({
        tag: n.tagName, cls: (n.className || '').toString().slice(0, 70),
        id: n.id || '', aweme: n.getAttribute('data-aweme-id') || '',
        e2e: n.getAttribute('data-e2e') || '',
        href: n.getAttribute('href') || '',
      });
      n = n.parentElement;
    }
  }
  return out;
}"""


async def diag_page(page, name, url):
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except Exception as e:
        return {"name": name, "gotoError": str(e)[:200]}
    await page.wait_for_timeout(9000)
    try:
        await page.evaluate(CLEAN_LOGIN_JS)
    except Exception:
        pass
    res = {"name": name, "url": page.url}
    try:
        res.update(await page.evaluate(DIAG_JS))
    except Exception as e:
        res["diagError"] = str(e)[:200]
    return res


async def main():
    from playwright.async_api import async_playwright
    import tempfile

    pages = []
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_covdiag_"),
            channel="msedge", headless=False,
        )
        page = await ctx.new_page()

        pages.append(await diag_page(page, "search", SEARCH_URL))
        pages.append(await diag_page(page, "follow", FOLLOW_URL))
        pages.append(await diag_page(page, "live", LIVE_URL))

        # 视频页推荐：先从首页点进一个作品，再在作品页内找推荐流
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(9000)
        await page.evaluate(CLEAN_LOGIN_JS)
        first_video = await page.evaluate(
            "() => {"
            "  const a = document.querySelector('a[href*=\"/video/\"], [href*=\"/video/\"]');"
            "  return a ? (a.getAttribute('href') || '') : '';"
            "}"
        )
        if first_video:
            if first_video.startswith("//"):
                target = "https:" + first_video
            elif first_video.startswith("/"):
                target = "https://www.douyin.com" + first_video
            else:
                target = first_video
            pages.append(await diag_page(page, "video_page", target))

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(pages, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(pages, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
