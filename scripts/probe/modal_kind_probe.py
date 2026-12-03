# -*- coding: utf-8 -*-
"""弹层(modal) kind 判据取证：视频 modal vs 图文(note) modal 容器内结构对比。

目标：给 content.js detectModalKind / extractWorkDomTitle 提供稳定判据。
只读 DOM，不改插件。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "modal_kind_probe.json"

VIDEO_MODAL = "https://www.douyin.com/jingxuan?modal_id=7712737964660477224"  # 奶龙视频
NOTE_MODAL = "https://www.douyin.com/jingxuan?modal_id=7546940404206849343"    # say 海~ 图文

CLEAN = (
    "() => { document.querySelectorAll('[id^=\"login-full-panel\"],"
    " [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]')"
    " .forEach(el => el.remove()); }"
)

# 只统计 modal 弹层容器内的结构：[data-e2e="modal-video-container"]
# 找不到时回退到「出现 modal 特征的最近祖先容器」。
INSPECT_JS = """() => {
  const out = {};
  out.url = location.href;

  let box = document.querySelector('[data-e2e="modal-video-container"]');
  out.hasModalContainer = !!box;
  const scope = box || document;

  // 容器内 video
  const vids = [...scope.querySelectorAll('video')];
  out.videos = vids.map(v => ({
    src: (v.currentSrc || v.src || '').slice(0, 90),
    ready: v.readyState,
    duration: v.duration || 0,
    poster: (v.poster || '').slice(0, 80),
  }));

  // 容器内 douyinpic / byteimg 图片数
  out.imgsCover = scope.querySelectorAll('img[src*="douyinpic"]').length;
  out.imgsByte = scope.querySelectorAll('img[src*="byteimg"]').length;

  // 全页 douyinpic 图片数（对照组）
  out.imgsCoverGlobal = document.querySelectorAll('img[src*="douyinpic"]').length;

  // 容器内标题候选
  const titleCands = [];
  scope.querySelectorAll('[data-e2e="video-desc"], .title.cursorPointer, [class*="title"]').forEach(el => {
    const t = (el.textContent || '').trim();
    if (t && t.length > 2 && t.length < 120) titleCands.push({text: t.slice(0, 100),
      cls: (el.className || '').toString().slice(0, 40)});
  });
  out.titleCands = titleCands.slice(0, 6);

  // 图文轮播标志：多个图片 item / slide
  out.imgSlides = scope.querySelectorAll('[class*="slide"] img, [class*="carousel"] img, [class*="swiper"] img').length;
  out.paginationDots = scope.querySelectorAll('[class*="pagination"], [class*="indicator-dot"], [class*="dot-item"]').length;
  out.previewImg = scope.querySelector('img[src*="douyinpic"]')?.src?.slice(0, 120) || '';
  return out;
}"""


async def grab(ctx, label, url):
    page = await ctx.new_page()
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(9000)
        try:
            await page.evaluate(CLEAN)
        except Exception:
            pass
        await page.wait_for_timeout(1500)
        dom = await page.evaluate(INSPECT_JS)
    finally:
        await page.close()
    return dom


async def main():
    from playwright.async_api import async_playwright
    res = {"videoModal": {}, "noteModal": {}}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_kind_"),
            channel="msedge", headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )
        res["videoModal"] = await grab(ctx, "video", VIDEO_MODAL)
        res["noteModal"] = await grab(ctx, "note", NOTE_MODAL)
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())