# -*- coding: utf-8 -*-
"""诊断：主页主播放器「真播放」时的识别信号。

用户反馈：悬停预览已不再被识别成「正在播放」，但主页主播放器真正播放时也识别不到。
本探针：加载主页 → 等 feed → 点主播放器区/按空格触发播放 → 对比播放前后 DOM，
找出主播放器播放时可用的 aweme_id 信号（video_<id> / data-aweme-id / src / poster / 全局数据）。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
HOME_URL = "https://www.douyin.com/jingxuan"
OUT = Path(__file__).resolve().parent / "home_real_play_diag.json"

DUMP_JS = r"""() => {
  const out = {};
  const right = document.querySelector('#douyin-right-container');
  out.rightContainerHtml = right ? right.outerHTML.slice(0, 4000) : null;
  const preCreate = document.querySelector('[class*="__pre_create_player__"]');
  out.preCreateHtml = preCreate ? preCreate.outerHTML.slice(0, 2000) : null;
  out.videos = [...document.querySelectorAll('video')].map((v, i) => {
    const r = v.getBoundingClientRect();
    const attrs = {};
    for (const a of v.attributes) attrs[a.name] = (a.value || '').slice(0, 120);
    return {i, w: Math.round(r.width), h: Math.round(r.height), attrs};
  });
  out.videoIdEls = [];
  document.querySelectorAll('[class]').forEach((el) => {
    const cls = String(el.className || '');
    const m = cls.match(/(?:^|\s)video_(\d{15,20})(?:\s|$)/);
    if (m) out.videoIdEls.push({cls: cls.slice(0, 200), matched: m[1]});
  });
  out.awemeEls = [...document.querySelectorAll('[data-aweme-id]')].slice(0, 12).map((el) => ({
    cls: String(el.className || '').slice(0, 120),
    aweme: el.getAttribute('data-aweme-id'),
    id: el.id || '',
  }));
  out.globals = {
    nextData: (typeof __NEXT_DATA__ !== 'undefined') ? 'present' : 'absent',
    routerData: (typeof window._ROUTER_DATA !== 'undefined') ? 'present' : 'absent',
  };
  return out;
}"""


async def main():
    from playwright.async_api import async_playwright
    res = {}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_hrp_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"],
        )
        page = await ctx.new_page()
        await page.goto(HOME_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(25000)
        try:
            await page.evaluate(
                "() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass
        res["stateBefore"] = await page.evaluate(DUMP_JS)

        # 尝试触发主播放器播放：点主播放器区 + 按空格
        try:
            await page.click("#douyin-right-container", position={"x": 400, "y": 300}, timeout=5000)
        except Exception as e:
            res["clickErr"] = str(e)[:120]
        await page.wait_for_timeout(5000)
        try:
            await page.keyboard.press("Space")
        except Exception:
            pass
        await page.wait_for_timeout(8000)
        res["stateAfter"] = await page.evaluate(DUMP_JS)

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
