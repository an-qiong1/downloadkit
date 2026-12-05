# -*- coding: utf-8 -*-
"""诊断：主页（/）正在播放视频的识别信号（2026-12-05 复测）。

用户反馈：主页悬停后预览被识别成「正在播放」，真正在播的视频反而识别不到。
本探针 dump 主页所有 <video> 的尺寸/src/祖先链，并在「未悬停 / 悬停卡片」两种状态下
各取一次，同时读扩展 getState 的 preview，定位 detectPlayingWork 到底认到哪条。
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
HOME_URL = "https://www.douyin.com/"
OUT = Path(__file__).resolve().parent / "home_playing_diag.json"

DUMP_JS = r"""() => {
  const out = {videos: [], playerCandidates: [], url: location.href};
  const vids = [...document.querySelectorAll('video')];
  vids.forEach((v, i) => {
    const r = v.getBoundingClientRect();
    const chain = [];
    let n = v;
    for (let k = 0; k < 16 && n && n.tagName !== 'BODY'; k++) {
      chain.push({tag: n.tagName,
                  cls: String(n.className || '').slice(0, 160),
                  id: n.id || '',
                  aweme: n.getAttribute ? (n.getAttribute('data-aweme-id') || '') : ''});
      n = n.parentElement;
    }
    out.videos.push({i: i, w: Math.round(r.width), h: Math.round(r.height),
                     x: Math.round(r.x), y: Math.round(r.y),
                     src: (v.currentSrc || v.src || '').slice(0, 140), chain: chain});
  });
  document.querySelectorAll('[class*="sliderVideo"], [class*="video_"], [id*="video"]').forEach((el) => {
    const r = el.getBoundingClientRect();
    if (r.width > 100 && r.height > 100) {
      out.playerCandidates.push({tag: el.tagName,
                                 cls: String(el.className || '').slice(0, 160),
                                 id: el.id || '',
                                 aweme: el.getAttribute ? (el.getAttribute('data-aweme-id') || '') : '',
                                 w: Math.round(r.width), h: Math.round(r.height)});
    }
  });
  return out;
}"""

STATE_JS = r"""async () => {
  const tabs = await chrome.tabs.query({});
  for (const t of tabs) {
    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;
    try {
      const s = await chrome.tabs.sendMessage(t.id, {type: 'getState'});
      if (s && s.preview) return {page: s.page, preview: s.preview};
    } catch (_) {}
  }
  return null;
}"""

CARD_JS = r"""() => {
  const cards = [...document.querySelectorAll('a[href*="/video/"], a[href*="/note/"], [data-aweme-id]')];
  for (const c of cards) {
    const r = c.getBoundingClientRect();
    if (r.width > 60 && r.height > 60 && c.offsetParent !== null) {
      return {x: r.x + r.width / 2, y: r.y + r.height / 2};
    }
  }
  return null;
}"""


async def main():
    from playwright.async_api import async_playwright
    res = {}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_hpdiag_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"],
        )
        sw = None
        deadline = time.time() + 20
        while time.time() < deadline:
            if ctx.service_workers:
                sw = ctx.service_workers[0]
                break
            await asyncio.sleep(0.5)
        res["sw"] = bool(sw)
        if not sw:
            await ctx.close()
            OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)
            return
        page = await ctx.new_page()
        await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate(
                "() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass

        # 状态 A：未悬停
        await page.wait_for_timeout(3000)
        res["stateA_noHover"] = await page.evaluate(DUMP_JS)
        res["stateA_preview"] = await sw.evaluate(STATE_JS)

        # 状态 B：悬停第一张可见作品卡
        pos = await page.evaluate(CARD_JS)
        res["hoverCard"] = pos
        if pos:
            await page.mouse.move(pos["x"], pos["y"])
            await page.wait_for_timeout(3000)
            res["stateB_hover"] = await page.evaluate(DUMP_JS)
            res["stateB_preview"] = await sw.evaluate(STATE_JS)

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
