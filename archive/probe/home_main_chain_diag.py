# -*- coding: utf-8 -*-
"""诊断：主页主播放器「真播放」时的祖先链与全部属性。

用户反馈：主页主播放器真正播放时也识别不到。
本探针：触发播放后，dump 每个 <video> 的完整祖先链（含全部 data-* 属性与 href），
找出主播放器播放时可用的 aweme_id 信号。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
HOME_URL = "https://www.douyin.com/jingxuan"
OUT = Path(__file__).resolve().parent / "home_main_chain_diag.json"

DUMP_JS = r"""() => {
  const out = {videos: [], feedCards: []};
  [...document.querySelectorAll('video')].forEach((v, i) => {
    const r = v.getBoundingClientRect();
    const chain = [];
    let n = v;
    for (let k = 0; k < 20 && n && n.tagName !== 'BODY'; k++) {
      const entry = {tag: n.tagName, cls: String(n.className || '').slice(0, 220)};
      if (n.id) entry.id = n.id;
      [...n.attributes].forEach((a) => {
        if (a.name.startsWith('data-')) entry[a.name] = (a.value || '').slice(0, 120);
      });
      if (n.getAttribute && n.getAttribute('href')) entry.href = n.getAttribute('href').slice(0, 120);
      chain.push(entry);
      n = n.parentElement;
    }
    out.videos.push({i, w: Math.round(r.width), h: Math.round(r.height),
                     src: (v.currentSrc || v.src || '').slice(0, 80), chain});
  });
  out.feedCards = [...document.querySelectorAll('[data-aweme-id]')].slice(0, 15).map((el) => ({
    cls: String(el.className || '').slice(0, 120),
    aweme: el.getAttribute('data-aweme-id'),
    id: el.id || '',
  }));
  return out;
}"""


async def main():
    from playwright.async_api import async_playwright
    res = {}
    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_hmc_"),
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
        # 触发主播放器播放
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
        res["state"] = await page.evaluate(DUMP_JS)
        await page.close()
        await ctx.close()
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
