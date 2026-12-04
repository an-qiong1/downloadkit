# -*- coding: utf-8 -*-
"""R2-11 悬停停留确认验证（防误触）：
  D1 快速划过卡片A（停 0.5 秒就走）→ 不入列
  D2 快速划过卡片B（停 0.5 秒）→ 不入列
  D3 停在卡片A 够 3.5 秒 → 才入列
  D4 划到卡片B 停留 3.5 秒 → B 也入列（清单 2 条）
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "dwell_probe.json"
VIDEO_URL = "https://www.douyin.com/video/7712737964660477224"

CARDS_JS = """(currentId) => {
  const seen = new Set(); const out = [];
  document.querySelectorAll("a[href*='/video/']").forEach(a => {
    const href = a.getAttribute('href') || '';
    if (href.includes('/' + currentId)) return;
    const id = href.replace(/.*\\/(\\d{15,20}).*/, '$1');
    if (seen.has(id)) return;
    const r = a.getBoundingClientRect();
    if (r.width < 60 || r.height < 60 || a.offsetParent === null) return;
    // 视口外的卡片 mouse.move 打不到，会假失败（doc: 必须按 y 过滤）
    if (r.top < 0 || r.top > window.innerHeight - 100) return;
    if (r.left < 0 || r.left > window.innerWidth - 20) return;
    seen.add(id);
    out.push({id, href, x: r.x + r.width/2, y: r.y + r.height/2});
  });
  return out;
}"""


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_dwell_"),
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
        if sw is None:
            step({"step": "sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        async def qids():
            return await sw.evaluate(
                "async () => (await globalThis.__dlk.queueList()).map(x => x.awemeId)"
            )

        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate("""() => document.querySelectorAll('[id^="login-full-panel"], [class*="login-cover"], .login-guide, [class*="LoginPanel"]').forEach(e=>e.remove())""")
        except Exception:
            pass
        cards = await page.evaluate(CARDS_JS, VIDEO_URL.rsplit("/", 1)[-1])
        step({"step": "cards", "ok": len(cards) >= 2, "count": len(cards),
              "ids": [c["id"] for c in cards[:3]]})
        if len(cards) < 2:
            result["ok"] = False
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            await page.close(); await ctx.close()
            return

        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")

        # D1/D2 快速划过：停 0.5s 就走，等 4s 看是否误入列
        for c in cards[:2]:
            await page.mouse.move(c["x"], c["y"])
            await page.wait_for_timeout(500)
            await page.mouse.move(5, 5)  # 划走
        await page.wait_for_timeout(4000)
        ids = await qids()
        step({"step": "fastPassNoAdd", "ok": len(ids) == 0,
              "note": "快速划过两张卡后清单应为空", "queue": ids})

        # D3 停在卡A 够 3.5s → 才入列
        a = cards[0]
        await page.mouse.move(a["x"], a["y"])
        await page.wait_for_timeout(3500)
        ids = await qids()
        step({"step": "dwellAddA", "ok": a["id"] in ids,
              "hovered": a["id"], "queue": ids})

        # D4 划到卡B 停 3.5s → B 入列（清单 2 条）
        b = cards[1]
        await page.mouse.move(b["x"], b["y"])
        await page.wait_for_timeout(3500)
        ids = await qids()
        step({"step": "dwellAddB", "ok": a["id"] in ids and b["id"] in ids and len(ids) == 2,
              "hovered": b["id"], "queue": ids})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
