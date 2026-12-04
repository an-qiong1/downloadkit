# -*- coding: utf-8 -*-
"""M7-② 第二层：真机上封面 URL 会不会每 tick 都变。
若 cover 每次带不同的签名参数（x-signature / x-expires 等），
popup 每次都重设 img.src → 图片重新请求 → 缩略图闪烁。
这是"列表内容没变但视觉在闪"的典型来源。
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse, parse_qs

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "cover_url_stability.json"
VIDEO_URL = "https://www.douyin.com/video/7712737964660477224"


async def sw_preview(sw):
    return await sw.evaluate(
        "async () => { const tabs = await chrome.tabs.query({});"
        " for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
        "  try { const s = await chrome.tabs.sendMessage(t.id, {type:'getState'});"
        "   if (s && s.preview) return s.preview; } catch(_) {} } return null; }")


def strip_query(u):
    """去掉 query，只留路径部分——用来判断"是不是同一张图"。"""
    if not u:
        return ""
    return urlparse(u).path


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "samples": []}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_cst_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}",
                  f"--load-extension={EXT_DIR}"],
        )
        sw = None
        for _ in range(50):
            if ctx.service_workers:
                sw = ctx.service_workers[0]; break
            await asyncio.sleep(0.5)
        if sw is None:
            result["error"] = "SW 未启动"
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return

        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(12000)
        try:
            await page.evaluate("() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass

        # 每 2s 采样 cover，共 8 次（覆盖 4 个 tick 以上）
        urls = []
        for i in range(8):
            prev = await sw_preview(sw)
            u = (prev or {}).get("cover", "")
            urls.append(u)
            print(f"sample{i}: path={strip_query(u)[:90]}", flush=True)
            await page.wait_for_timeout(2000)

        unique_full = len(set(urls))
        unique_path = len(set(strip_query(u) for u in urls if u))
        result["samples"] = [{"i": i, "path": strip_query(u),
                              "fullLen": len(u)} for i, u in enumerate(urls)]
        result["uniqueFull"] = unique_full
        result["uniquePath"] = unique_path
        result["sameImage"] = unique_path == 1 and unique_path > 0
        # 判定：同一张图 = 稳定；路径都不同 = 真在换图（可能是首帧 vs 封面）
        result["ok"] = True
        result["conclusion"] = (
            "路径唯一 → 同一张图，url 参数若每次变只需按路径比较即可避免重载"
            if result["sameImage"] else
            "路径不止一个 → 封面本身在变，需确认是晚渲染覆盖还是真换图")

        await ctx.close()

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print(json.dumps({k: result[k] for k in
                      ("uniqueFull", "uniquePath", "sameImage", "conclusion")},
                     ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
