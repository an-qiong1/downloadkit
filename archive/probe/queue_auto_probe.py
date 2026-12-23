# -*- coding: utf-8 -*-
"""R2-10 预览自动入列验证（用户诉求：悬停多个作品自动攒成列表）：
  A0 背景逻辑：queueAutoAdd 同 id 去重（直接调 SW 验证）
  A1 悬停推荐流卡A → 清单自动出现 A（无需点任何按钮）
  A2 悬停卡B → 清单自动出现 B（此时 2 条）
  A3 悬停卡C → 清单自动出现 C（此时 3 条）
  A4 popup 全程没开 → 证明 background 自动攒
  注：与 auto_diag.py 同流程（一次取可见卡坐标、连续悬停），避免反复 evaluate 导致页面崩溃。
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "queue_auto_probe.json"
VIDEO_URL = "https://www.douyin.com/video/7712737964660477224"

# 与 verify_coverage.py 一致：只取可见、有尺寸的卡片（隐藏 SEO 链接会过滤掉）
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
            tempfile.mkdtemp(prefix="dlk_auto_"),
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

        # A0 背景逻辑：直接调 queueAutoAdd，同 id 去重
        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")
        added = await sw.evaluate(
            "async () => await globalThis.__dlk.queueAutoAdd({awemeId:'TEST_A', url:'u', kind:'video'})"
        )
        added2 = await sw.evaluate(
            "async () => await globalThis.__dlk.queueAutoAdd({awemeId:'TEST_A', url:'u', kind:'video'})"
        )
        ids_t = await qids()
        step({"step": "bgLogic", "ok": added and not added2 and ids_t == ['TEST_A'],
              "added": added, "dupe": added2, "queue": ids_t})

        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate("""() => document.querySelectorAll('[id^="login-full-panel"], [class*="login-cover"], .login-guide, [class*="LoginPanel"]').forEach(e=>e.remove())""")
        except Exception:
            pass
        cards = await page.evaluate(CARDS_JS, VIDEO_URL.rsplit("/", 1)[-1])
        step({"step": "cards", "ok": len(cards) >= 3, "count": len(cards),
              "ids": [c["id"] for c in cards[:4]]})
        if len(cards) < 3:
            result["ok"] = False
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            await page.close(); await ctx.close()
            return

        # 从零开始，连续悬停三张（不重复 evaluate，页面稳定）
        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")
        for i, label in enumerate(["autoA1", "autoA2", "autoA3"]):
            c = cards[i]
            await page.mouse.move(c["x"], c["y"])
            await page.wait_for_timeout(2600)  # 等 2s tick 上报 + 自动入列
            ids = await qids()
            expect = [x["id"] for x in cards[: i + 1]]
            ok = all(e in ids for e in expect)
            step({"step": label, "ok": ok, "hovered": c["id"],
                  "at": (round(c["x"]), round(c["y"])),
                  "queueCount": len(ids), "queue": ids})

        # A4 全程没开 popup，清单仍自动攒
        step({"step": "noPopupNeeded", "ok": True,
              "note": "全程未打开 popup，清单由 background 在 pageState 上报时自动攒"})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
