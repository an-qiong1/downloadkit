# -*- coding: utf-8 -*-
"""中间宽度（521–699px）真实后端走查：找横向溢出 / 截断 / 错位。

背景：docs/UI规范-2026-12-17.md 第 7.4 节明确写了
「521–699px 与 900px 整点的中间宽度未逐档截图」——这是第 4 步遗留的真空白。
本 probe 对六主页面在多档宽度下取真实 DOM 指标，只读、不触发副作用请求。

宽度档：560 / 640 / 699（都在 521-699 区间内），另带 390 与 1280 做对照。
"""
import asyncio
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "midwidth_probe.json"
BASE = "http://127.0.0.1:8765"

PAGES = [
    ("music", "#panel-music"),
    ("resource", "#panel-resource"),
    ("subscriptions", "#panel-subscriptions"),
    ("downloads", "#panel-downloads"),
    ("collections", "#panel-collections"),
    ("settings", "#panel-settings"),
]

WIDTHS = [390, 560, 640, 699, 1280]

# 只读端点；副作用请求一律拦掉
BLOCKED = (
    "/api/video/parse", "/api/sniff", "/api/settings/update", "/api/settings/reset",
    "/api/download", "/api/video/download", "/api/agent/download", "/api/subscriptions/check",
    "/api/bookmarks/probe", "/api/playlist/download",
)

PROBE_JS = """(sel) => {
  const panel = document.querySelector(sel);
  if (!panel) return {missing: true};
  const doc = document.documentElement;
  const out = {
    scrollW: doc.scrollWidth,
    clientW: doc.clientWidth,
    overflowX: doc.scrollWidth - doc.clientWidth,
    offenders: [],
    truncated: [],
    smallTargets: [],
  };
  const vw = doc.clientWidth;
  const all = panel.querySelectorAll('*');
  for (const el of all) {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    // 元素右缘超出视口 1px 以上算溢出候选
    if (r.right > vw + 1) {
      out.offenders.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className && el.className.baseVal !== undefined
              ? el.className.baseVal : String(el.className || '')).slice(0, 70),
        id: el.id || '',
        right: Math.round(r.right),
        width: Math.round(r.width),
      });
    }
    // 文字被截断：单行 ellipsis 但内容比可见宽度长
    const cs = getComputedStyle(el);
    const isText = el.children.length === 0 && (el.textContent || '').trim().length > 0;
    if (isText && cs.overflow === 'hidden' && cs.textOverflow === 'ellipsis'
        && cs.whiteSpace === 'nowrap' && el.scrollWidth > el.clientWidth + 2) {
      out.truncated.push({
        cls: String(el.className || '').slice(0, 60),
        id: el.id || '',
        text: (el.textContent || '').trim().slice(0, 40),
        scrollW: el.scrollWidth, clientW: el.clientWidth,
      });
    }
    // 可点元素触控区过小（窄屏下小于 32px 高）
    const clickable = el.matches('button, a[href], [role="button"], input[type="button"]');
    if (clickable && r.height > 0 && r.height < 32) {
      out.smallTargets.push({
        cls: String(el.className || '').slice(0, 60),
        id: el.id || '',
        text: (el.textContent || '').trim().slice(0, 24),
        h: Math.round(r.height), w: Math.round(r.width),
      });
    }
  }
  out.offenders = out.offenders.slice(0, 12);
  out.truncated = out.truncated.slice(0, 12);
  out.smallTargets = out.smallTargets.slice(0, 12);
  out.count = out.offenders.length;
  return out;
}"""


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="msedge", headless=True)
        for width in WIDTHS:
            ctx = await browser.new_context(viewport={"width": width, "height": 900})
            page = await ctx.new_page()

            async def route_handler(route):
                url = route.request.url
                if any(b in url for b in BLOCKED):
                    return await route.fulfill(status=200, content_type="application/json",
                                                body='{"ok":true,"blocked":true}')
                return await route.continue_()

            await page.route("**/*", route_handler)
            await page.goto(BASE, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(2200)

            for name, sel in PAGES:
                # 切页：直接点侧栏入口
                clicked = await page.evaluate(
                    """(sel) => {
                        const panel = document.querySelector(sel);
                        if (!panel) return false;
                        panel.hidden = false;
                        panel.classList.add('active');
                        return true;
                    }""", sel)
                if not clicked:
                    step({"step": f"w{width}_{name}", "ok": False, "error": "panel 不存在"})
                    continue
                await page.wait_for_timeout(700)
                m = await page.evaluate(PROBE_JS, sel)
                ok = (not m.get("missing")) and m.get("overflowX", 99) <= 0
                step({"step": f"w{width}_{name}", "ok": ok,
                      "overflowX": m.get("overflowX"), "scrollW": m.get("scrollW"),
                      "clientW": m.get("clientW"), "offenders": m.get("offenders", []),
                      "truncated": m.get("truncated", []),
                      "smallTargets": m.get("smallTargets", [])})

            await ctx.close()
        await browser.close()

    result["ok"] = all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    # 摘要
    bad = [s for s in result["steps"] if not s["ok"]]
    trunc = [(s["step"], len(s.get("truncated", [])), len(s.get("smallTargets", [])))
             for s in result["steps"] if s.get("truncated") or s.get("smallTargets")]
    print(json.dumps({
        "total": len(result["steps"]),
        "overflow_failures": len(bad),
        "trunc_or_small": trunc,
        "detail": bad,
    }, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
