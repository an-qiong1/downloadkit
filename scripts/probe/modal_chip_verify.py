# -*- coding: utf-8 -*-
"""真机验收：legacy 弹窗样式统一 + chip 触控区（真实后端 + 真实浏览器）。

对照改动前后：
  1. 收藏页「添加收藏歌单」弹窗（.modal-overlay/.modal-box/.modal-footer）
     → 按钮应是胶囊 .ui-modal-btn、主按钮应是 .ui-modal-ok 配色，
       弹窗应有 fade/pop 入场动画（与 uiConfirm 同源）。
  2. 设置页/订阅页的 .seg-chip → 高度应 ≥ 32px（MD3 filter chip 标准）。

只读验收：只开弹窗看样式、量尺寸，不点确认、不写任何设置。
"""
import asyncio
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent / "modal_chip_verify.json"
BASE = "http://127.0.0.1:8765"

BLOCKED = (
    "/api/settings/update", "/api/settings/reset", "/api/video/parse", "/api/sniff",
    "/api/download", "/api/video/download", "/api/agent/download", "/api/subscriptions/check",
)

PROBE_JS = """() => {
  const q = (s) => document.querySelector(s);
  const info = (el) => {
    if (!el) return null;
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    return {
      cls: String(el.className || ''),
      radius: cs.borderRadius,
      padding: cs.padding,
      bg: cs.backgroundColor,
      color: cs.color,
      anim: cs.animationName,
      h: Math.round(r.height),
      w: Math.round(r.width),
    };
  };
  const out = {chips: [], modal: null};
  document.querySelectorAll('.seg-chip').forEach((el) => {
    // 只量可见的 chip（隐藏面板里的元素高度为 0，不算数）
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    const i = info(el);
    if (i) out.chips.push(i);
  });
  const overlay = q('#coll-add-modal');
  if (overlay && !overlay.hidden) {
    out.modal = {
      overlay: info(overlay),
      box: info(q('#coll-add-modal .modal-box')),
      title: info(q('#coll-add-modal .modal-title')),
      footer: info(q('#coll-add-modal .modal-footer')),
      cancel: info(q('#coll-add-cancel')),
      confirm: info(q('#coll-add-confirm')),
    };
  }
  return out;
}"""


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        browser = await p.chromium.launch(channel="msedge", headless=True)
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
        page = await ctx.new_page()

        async def route_handler(route):
            if any(b in route.request.url for b in BLOCKED):
                return await route.fulfill(status=200, content_type="application/json",
                                            body='{"ok":true,"blocked":true}')
            return await route.continue_()

        await page.route("**/*", route_handler)
        await page.goto(BASE, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(2500)

        # ── 1. chip 高度（走真实切页路径，只量当前可见页的 chip）──
        await page.evaluate("() => { window.__switchTab && window.__switchTab('settings'); }")
        await page.wait_for_timeout(1200)
        chips = await page.evaluate(PROBE_JS)
        hs = [c["h"] for c in chips["chips"]]
        step({"step": "chip_height", "ok": bool(hs) and min(hs) >= 32,
              "count": len(hs), "min": min(hs) if hs else None, "max": max(hs) if hs else None,
              "heights": sorted(set(hs))})

        # ── 2. 收藏页弹窗样式（真实点侧栏「我的歌单」→ collections.js 才会 init）──
        clicked_nav = await page.evaluate("""() => {
            const item = document.querySelector('.nav-item[data-tab="collections"]');
            if (!item) return false;
            item.click();
            return true;
        }""")
        await page.wait_for_timeout(1800)
        opened = await page.evaluate("""() => {
            const btn = document.getElementById('coll-add-btn');
            if (!btn) return false;
            btn.click();
            return true;
        }""")
        await page.wait_for_timeout(900)
        data = await page.evaluate(PROBE_JS)
        m = data.get("modal")
        ok = bool(m) and m["cancel"]["radius"] != "0px" and m["confirm"]["bg"] != "rgba(0, 0, 0, 0)"
        step({"step": "legacy_modal_style", "ok": ok,
              "nav_clicked": clicked_nav, "opened": opened, "modal": m})

        await page.evaluate("""() => {
            const c = document.getElementById('coll-add-cancel');
            if (c) c.click();
        }""")
        await page.wait_for_timeout(400)
        closed = await page.evaluate("""() => {
            const o = document.getElementById('coll-add-modal');
            return !!o && o.hidden;
        }""")
        step({"step": "modal_closes", "ok": bool(closed), "hidden": closed})

        await ctx.close()
        await browser.close()

    result["ok"] = all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
