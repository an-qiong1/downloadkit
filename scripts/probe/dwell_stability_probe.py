# -*- coding: utf-8 -*-
"""R2-12 悬停入列稳定性验证：针对「有时停很久都加不上」的回归。
  连续悬停所有视口内可见推荐卡（通常 4 张），每张停 3.5s，断言全部入列（无漏加）。
  另测：停在同一张卡中途轻微移动鼠标（模拟卡片内浮层微动）仍能加上。
  踩坑：视口外的卡片坐标 mouse.move 不触发 hover，必须先按 y 过滤视口内卡片。
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "dwell_stability_probe.json"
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
            tempfile.mkdtemp(prefix="dlk_stab_"),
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
        vh = await page.evaluate("() => window.innerHeight")
        cards = await page.evaluate(CARDS_JS, VIDEO_URL.rsplit("/", 1)[-1])
        # 只保留视口内的卡（视口外的坐标 mouse.move 不触发 hover）
        cards = [c for c in cards if 0 < c["y"] < vh - 20]
        step({"step": "cards", "ok": len(cards) >= 4, "count": len(cards),
              "viewportH": vh, "ids": [c["id"] for c in cards[:6]]})
        if len(cards) < 4:
            result["ok"] = False
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            await page.close(); await ctx.close()
            return

        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")

        # 连续悬停所有视口内可见卡，每张停 3.5s，中途在卡片内微动鼠标（模拟浮层干扰）
        targets = cards[:4]
        for i, c in enumerate(targets):
            await page.mouse.move(c["x"], c["y"])
            await page.wait_for_timeout(1200)
            # 卡片内轻微移动（±6px），模拟子元素/浮层微动
            await page.mouse.move(c["x"] + 6, c["y"] + 5)
            await page.wait_for_timeout(2300)
            ids = await qids()
            ok = all(t["id"] in ids for t in targets[: i + 1])
            step({"step": f"dwell_{i+1}", "ok": ok, "hovered": c["id"],
                  "queueCount": len(ids), "queue": ids})

        final = await qids()
        step({"step": "allVisibleAdded", "ok": all(t["id"] in final for t in targets),
              "expect": len(targets), "queueCount": len(final), "queue": final})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
