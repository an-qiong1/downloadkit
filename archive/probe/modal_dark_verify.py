# -*- coding: utf-8 -*-
"""暗色主题复验：统一后的 legacy 弹窗在暗色下是否可读。

沿用 UI 规范第 7 节的真实 computed 取值口径：读实际前景/背景色，
按 WCAG 相对亮度算对比度，不靠肉眼判断。
"""
import asyncio
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "modal_dark_verify.json"
BASE = "http://127.0.0.1:8765"

BLOCKED = (
    "/api/settings/update", "/api/settings/reset", "/api/video/parse", "/api/sniff",
    "/api/download", "/api/video/download", "/api/agent/download", "/api/subscriptions/check",
)


def _lum(c):
    def f(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2])


def contrast(fg, bg):
    l1, l2 = _lum(fg), _lum(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def parse_rgb(s):
    nums = [float(x) for x in s[s.find("(") + 1:s.find(")")].replace("/", ",").split(",")[:3]]
    return tuple(nums)


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="msedge", headless=True)
        for theme in ("light", "dark"):
            ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
            page = await ctx.new_page()

            async def route_handler(route):
                if any(b in route.request.url for b in BLOCKED):
                    return await route.fulfill(status=200, content_type="application/json",
                                                body='{"ok":true,"blocked":true}')
                return await route.continue_()

            await page.route("**/*", route_handler)
            await page.goto(BASE, wait_until="domcontentloaded", timeout=30000)
            await page.evaluate("(t) => { localStorage.setItem('dk_theme', t); }", theme)
            await page.reload(wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2500)

            # 真实点侧栏进收藏页 → 打开弹窗
            await page.evaluate("""() => {
                const item = document.querySelector('.nav-item[data-tab="collections"]');
                if (item) item.click();
            }""")
            await page.wait_for_timeout(1800)
            await page.evaluate("""() => {
                const btn = document.getElementById('coll-add-btn');
                if (btn) btn.click();
            }""")
            await page.wait_for_timeout(900)

            colors = await page.evaluate("""() => {
                const g = (s) => {
                    const el = document.querySelector(s);
                    if (!el) return null;
                    const cs = getComputedStyle(el);
                    return {fg: cs.color, bg: cs.backgroundColor};
                };
                return {
                    title: g('#coll-add-modal .modal-title'),
                    cancel: g('#coll-add-cancel'),
                    confirm: g('#coll-add-confirm'),
                    box: g('#coll-add-modal .modal-box'),
                    overlayBg: getComputedStyle(document.getElementById('coll-add-modal')).backgroundColor,
                };
            }""")

            ratios = {}
            for k in ("title", "cancel", "confirm"):
                c = colors.get(k)
                if not c:
                    ratios[k] = None
                    continue
                bg = parse_rgb(c["bg"]) if c["bg"] != "rgba(0, 0, 0, 0)" else parse_rgb(colors["box"]["bg"])
                ratios[k] = round(contrast(parse_rgb(c["fg"]), bg), 2)

            ok = all(v is not None and v >= 4.5 for v in ratios.values())
            step({"step": f"{theme}_contrast", "ok": ok, "ratios": ratios,
                  "colors": colors})

            await ctx.close()
        await browser.close()

    result["ok"] = all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
