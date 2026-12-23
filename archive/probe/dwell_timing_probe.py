# -*- coding: utf-8 -*-
"""R2-13 悬停入列耗时计时（黑盒，不改插件代码）：
量出「鼠标停住 → hoverdwell 入列」的真实耗时，定位用户说的『有时超 3 秒才加』根因。
方法：停住那一刻起每 100ms 轮询 SW 的 queueList()，记录目标 id 首次出现的耗时。
场景：S1 静止 / S2 卡片内微动（模拟浮层干扰）/ S3 停住前轻微滚动。
注意：queueAutoAdd 用 storage.local，写入与 SW 轮询有毫秒级抖动，故做多次取 P50/P95。
"""
import asyncio
import json
import statistics
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "dwell_timing_probe.json"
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


async def measure_once(page, sw, card, mode, timeout_ms=6000):
    """返回 (耗时ms 或 None, 是否超时)。mode: still / wiggle / scroll"""
    await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")
    await page.wait_for_timeout(200)  # 等 storage 写入落定，避免首轮竞态
    if mode == "scroll":
        await page.mouse.wheel(0, 120)
        await page.wait_for_timeout(300)
        # 滚动后卡片坐标可能变，重新取一次该卡
        cards = await page.evaluate(CARDS_JS, VIDEO_URL.rsplit("/", 1)[-1])
        hit = next((c for c in cards if c["id"] == card["id"]), None)
        if hit:
            card = hit

    await page.mouse.move(card["x"], card["y"])
    t0 = time.monotonic()
    last = None
    while (time.monotonic() - t0) * 1000 < timeout_ms:
        if mode == "wiggle":
            await page.mouse.move(card["x"] + 1, card["y"] + 1)
            await page.mouse.move(card["x"], card["y"])
        ids = await sw.evaluate(
            "async () => (await globalThis.__dlk.queueList()).map(x => x.awemeId)")
        if card["id"] in ids:
            return round((time.monotonic() - t0) * 1000), True
        await page.wait_for_timeout(100)
    return None, False


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "scenarios": {}, "note": ""}
    step = result.setdefault("steps", []).append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_timing_"),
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
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate("""() => document.querySelectorAll('[id^="login-full-panel"], [class*="login-cover"], .login-guide, [class*="LoginPanel"]').forEach(e=>e.remove())""")
        except Exception:
            pass
        vh = await page.evaluate("() => window.innerHeight")
        cards = await page.evaluate(CARDS_JS, VIDEO_URL.rsplit("/", 1)[-1])
        cards = [c for c in cards if 0 < c["y"] < vh - 40]
        step({"step": "cards", "ok": len(cards) >= 1, "count": len(cards),
              "viewportH": vh, "ids": [c["id"] for c in cards[:5]]})
        if not cards:
            result["ok"] = False
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            await page.close(); await ctx.close()
            return

        # 三种场景各测 5 次（用 3 张卡轮换，避免同 id 已入列影响）
        trials = len(cards)  # 每张卡只用一次，避免同 id 连续悬停时 lastPreview 未重置的假 miss
        for mode in ("still", "wiggle", "scroll"):
            times = []
            misses = 0
            for i in range(trials):
                card = cards[i]
                ms, ok = await measure_once(page, sw, card, mode)
                if ok:
                    times.append(ms)
                else:
                    misses += 1
                await page.mouse.move(5, 5)
                await page.wait_for_timeout(300)
            s = {"n": trials, "misses": misses, "times_ms": times}
            if times:
                s["p50_ms"] = round(statistics.median(times))
                s["p95_ms"] = round(sorted(times)[max(0, len(times) - 1)])
                s["min_ms"] = min(times)
                s["max_ms"] = max(times)
            result["scenarios"][mode] = s
            step({"step": f"scenario_{mode}", "ok": misses == 0, "misses": misses,
                  "p50_ms": s.get("p50_ms"), "p95_ms": s.get("p95_ms")})

        await page.close()
        await ctx.close()

    all_ok = all(sc.get("misses", 1) == 0 for sc in result["scenarios"].values())
    result["ok"] = all_ok
    result["note"] = (
        "当前阈值 2000ms（R2-13 已改）。基线（3秒版）实测 p50≈3172ms、微动/滚动各 1/5 漏加；"
        "修复后 p50 应≈2100-2200ms 且三场景 misses=0（矩形实时重取+250ms 轮询+8px 容差）。"
    )
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
