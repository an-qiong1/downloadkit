# -*- coding: utf-8 -*-
"""深挖主页（/jingxuan）主播放器结构：找「真正在播」视频的识别信号。

背景（2026-12-05 home_playing_diag）：
  - 未悬停时唯一 <video> 是 __pre_create_player__ 占位器（h:0、无 src、无 id 信号）
  - 悬停卡片时卡片内冒出 xgplayer 小播放器（有 video_<id>），被误认成「正在播放」
本探针等更久 + 更广地 dump：所有 <video>、所有 video_<id> 元素、所有 data-aweme-id、
以及大面积播放器候选，定位主播放器到底挂在哪、带什么 id 信号。
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
HOME_URL = "https://www.douyin.com/jingxuan"
OUT = Path(__file__).resolve().parent / "home_main_player_diag.json"

DUMP_JS = r"""() => {
  const out = {url: location.href, videos: [], videoIdEls: [], awemeEls: [], bigEls: []};
  // 1. 所有 <video>
  [...document.querySelectorAll('video')].forEach((v, i) => {
    const r = v.getBoundingClientRect();
    const chain = [];
    let n = v;
    for (let k = 0; k < 20 && n && n.tagName !== 'BODY'; k++) {
      chain.push({tag: n.tagName, cls: String(n.className || '').slice(0, 200),
                  id: n.id || '',
                  aweme: n.getAttribute ? (n.getAttribute('data-aweme-id') || '') : ''});
      n = n.parentElement;
    }
    out.videos.push({i: i, w: Math.round(r.width), h: Math.round(r.height),
                     x: Math.round(r.x), y: Math.round(r.y),
                     src: (v.currentSrc || v.src || '').slice(0, 100),
                     paused: v.paused, chain: chain});
  });
  // 2. 所有 class 里带 video_<15-20位> 的元素
  document.querySelectorAll('[class]').forEach((el) => {
    const cls = String(el.className || '');
    const m = cls.match(/(?:^|\s)video_(\d{15,20})(?:\s|$)/);
    if (!m) return;
    const r = el.getBoundingClientRect();
    out.videoIdEls.push({tag: el.tagName, cls: cls.slice(0, 200), id: el.id || '',
                         aweme: el.getAttribute ? (el.getAttribute('data-aweme-id') || '') : '',
                         w: Math.round(r.width), h: Math.round(r.height),
                         x: Math.round(r.x), y: Math.round(r.y), matched: m[1]});
  });
  // 3. 所有 data-aweme-id
  document.querySelectorAll('[data-aweme-id]').forEach((el) => {
    const r = el.getBoundingClientRect();
    out.awemeEls.push({tag: el.tagName, cls: String(el.className || '').slice(0, 160),
                       id: el.id || '', aweme: el.getAttribute('data-aweme-id'),
                       w: Math.round(r.width), h: Math.round(r.height),
                       x: Math.round(r.x), y: Math.round(r.y)});
  });
  // 4. 大面积播放器候选（>500px 宽的 div）
  const all = [...document.querySelectorAll('div')];
  all.sort((a, b) => (b.getBoundingClientRect().width * b.getBoundingClientRect().height)
                    - (a.getBoundingClientRect().width * a.getBoundingClientRect().height));
  for (const el of all.slice(0, 12)) {
    const r = el.getBoundingClientRect();
    if (r.width < 400) break;
    out.bigEls.push({cls: String(el.className || '').slice(0, 200), id: el.id || '',
                     w: Math.round(r.width), h: Math.round(r.height),
                     x: Math.round(r.x), y: Math.round(r.y),
                     hasVideo: !!el.querySelector('video'),
                     videoCount: el.querySelectorAll('video').length});
  }
  return out;
}"""


async def main():
    from playwright.async_api import async_playwright
    res = {}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_hmp_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"],
        )
        page = await ctx.new_page()
        await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(20000)
        try:
            await page.evaluate(
                "() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass
        # 再等一轮，让主播放器真正加载
        await page.wait_for_timeout(8000)
        res["state"] = await page.evaluate(DUMP_JS)

        # 尝试点主播放器播放按钮后再取一次
        try:
            await page.evaluate(
                "() => { const b = document.querySelector('[class*=\"douyin-player\"] [class*=\"play\"], .douyin-player [class*=\"play-btn\"], [class*=\"play-button\"]'); if (b) b.click(); }")
        except Exception:
            pass
        await page.wait_for_timeout(6000)
        res["stateAfterClick"] = await page.evaluate(DUMP_JS)

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
