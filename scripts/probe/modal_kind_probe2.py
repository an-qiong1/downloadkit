# -*- coding: utf-8 -*-
"""弹层 kind 判据精修取证（第二轮）：video 弹层 vs 图文(note) 弹层。

上一轮发现：图文弹层第一个 <video> 是 BGM mp3（http URL），视频弹层是 blob:。
本轮统计：
  a) modal 容器内所有 video 的 src 协议/域名分类
  b) 容器内 douyinpic 图片里「非头像、大图」(宽>200) 的数量 —— 图文轮播强信号
  c) 推荐流里 blob video 的时长范围，避免误归因当前作品
只读 DOM，不改插件。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "modal_kind_probe2.json"

VIDEO_MODAL = "https://www.douyin.com/jingxuan?modal_id=7712737964660477224"  # 奶龙视频
NOTE_MODAL = "https://www.douyin.com/jingxuan?modal_id=7546940404206849343"    # say 海~ 图文

CLEAN = (
    "() => { document.querySelectorAll('[id^=\"login-full-panel\"],"
    " [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]')"
    " .forEach(el => el.remove()); }"
)

INSPECT_JS = """() => {
  const out = {};
  out.url = location.href;

  let box = document.querySelector('[data-e2e="modal-video-container"]');
  out.hasModalContainer = !!box;
  const scope = box || document;

  // a) 容器内 video 分类
  const vids = [...scope.querySelectorAll('video')];
  out.videos = vids.slice(0, 4).map(v => {
    const src = (v.currentSrc || v.src || '');
    let cat = 'empty';
    if (src.startsWith('blob:')) cat = 'blob';
    else if (/ies-music|\.mp3|music/.test(src)) cat = 'bgm';
    else if (src) cat = 'http';
    return {cat, ready: v.readyState, dur: Math.round(v.duration || 0),
            src: src.slice(0, 70)};
  });

  // b) 容器内 douyinpic 大图（非头像/非 icon，宽>200 或 src 无 avatar 特征）
  const big = [];
  scope.querySelectorAll('img[src*="douyinpic"], img[src*="byteimg"]').forEach(img => {
    const src = img.getAttribute('src') || '';
    const r = img.getBoundingClientRect();
    if (r.width > 200 && r.height > 200) {
      big.push({w: Math.round(r.width), h: Math.round(r.height),
                avatar: /avatar/.test(src), src: src.slice(0, 60)});
    }
  });
  out.bigImgs = big.slice(0, 12);
  out.bigImgsCount = big.length;
  out.bigImgsNonAvatar = big.filter(b => !b.avatar).length;

  // 轮播指示器（图文多图时常见）
  out.dots = scope.querySelectorAll('[class*="pagination"], [class*="dot"], [class*="indicator"]').length;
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
            tempfile.mkdtemp(prefix="dlk_kind2_"),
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
    # print 走文件避免 GBK；这里用 repr 只打印 ASCII 摘要
    for k, v in res.items():
        print(k, "videos=", [(x["cat"], x["ready"], x["dur"]) for x in v.get("videos", [])],
              "big", v.get("bigImgsCount"), "nonAvatar", v.get("bigImgsNonAvatar"),
              "dots", v.get("dots"), flush=True)


if __name__ == "__main__":
    asyncio.run(main())