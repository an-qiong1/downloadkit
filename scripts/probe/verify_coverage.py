# -*- coding: utf-8 -*-
"""识别覆盖面验证（免登录可测部分）：
  C1 视频页推荐流 hover → 预览识别（a[href] 形态，新增覆盖点）
  C2 预览 A 后预览 B → 预览记录切到 B（R2-3 前半）
  C3 提交 B 的下载 → 任务 done 且下载的是 B（R2-3 后半，防错下 A）
  C4 首页精选 hover 回归（原有能力不回归）

搜索页/关注页需登录才能渲染作品区，本脚本不覆盖。
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
VIDEO_URL = "https://www.douyin.com/video/7712737964660477224"
OUT = Path(__file__).resolve().parent / "verify_coverage.json"

PREVIEW_PRED = "d => d && d.preview && d.preview.awemeId && d.preview.kind"


async def sw_state(sw, timeout=25):
    """轮询 SW 侧任一 douyin 标签页的 preview 状态。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = await sw.evaluate(
            "async () => {"
            "  const tabs = await chrome.tabs.query({});"
            "  for (const t of tabs) {"
            "    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (" + PREVIEW_PRED + ") return s;"
            "    } catch (_) {}"
            "  }"
            "  return null;"
            "}"
        )
        if st:
            return st
        await asyncio.sleep(1)
    return None


# 视频页上取可见的作品锚点（排除当前作品、排除隐藏 SEO 链接、按作品 id 去重）
VISIBLE_CARDS_JS = """(currentId) => {
  const seen = new Set();
  const out = [];
  document.querySelectorAll("a[href*='/video/']").forEach(a => {
    const href = a.getAttribute('href') || '';
    if (href.includes('/' + currentId)) return;
    const id = href.replace(/.*\\/(\\d{15,20}).*/, '$1');
    if (seen.has(id)) return;
    const r = a.getBoundingClientRect();
    if (r.width < 60 || r.height < 60) return;
    if (a.offsetParent === null) return;
    seen.add(id);
    out.push({id, href, x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width, h: r.height});
  });
  return out;
}"""


async def visible_cards(page, current_id):
    """返回可见作品卡（滚动进入视口后再测一次坐标）。"""
    cards = await page.evaluate(VISIBLE_CARDS_JS, current_id)
    if not cards:
        # 尽量滚到推荐区再测
        await page.evaluate(
            "() => { const el = document.querySelector('[data-e2e=\"related-video\"]');"
            " if (el) el.scrollIntoView({block: 'center'}); }"
        )
        await page.wait_for_timeout(1200)
        cards = await page.evaluate(VISIBLE_CARDS_JS, current_id)
    return cards


async def hover_xy(page, x, y):
    await page.mouse.move(x, y)
    await page.wait_for_timeout(600)


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_cov_"),
            channel="msedge", headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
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
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return

        # ── C1/C2 视频页推荐流 ──
        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate(
                "() => { document.querySelectorAll('[id^=\"login-full-panel\"],"
                " [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]')"
                " .forEach(el => el.remove()); }"
            )
        except Exception:
            pass

        # 只取推荐区里的可见作品卡（排除当前页自己的 id）
        cur_id = VIDEO_URL.rsplit("/", 1)[-1]
        cards = await visible_cards(page, cur_id)
        step({"step": "recCards", "ok": len(cards) >= 2, "count": len(cards),
              "sample": [(c["href"] or "")[-30:] for c in cards[:3]]})

        if len(cards) >= 2:
            id_a = cards[0]["id"]
            id_b = cards[1]["id"]

            await hover_xy(page, cards[0]["x"], cards[0]["y"])
            await page.wait_for_timeout(2200)
            st_a = await sw_state(sw, timeout=15)
            pv = (st_a or {}).get("preview") or {}
            step({
                "step": "videoRecHoverA", "ok": pv.get("awemeId") == id_a,
                "expect": id_a, "got": pv.get("awemeId"),
                "title": pv.get("title"),
            })

            await hover_xy(page, cards[1]["x"], cards[1]["y"])
            await page.wait_for_timeout(2200)
            st_b = await sw_state(sw, timeout=15)
            pv_b = (st_b or {}).get("preview") or {}
            step({
                "step": "previewSwitchB", "ok": pv_b.get("awemeId") == id_b,
                "expect": id_b, "got": pv_b.get("awemeId"),
                "title": pv_b.get("title"),
            })

            # ── C3 下载 B（验证不会错下 A）──
            if pv_b.get("url"):
                try:
                    dl = await sw.evaluate(
                        "async (url) => {"
                        "  const task = await globalThis.__dlk.submitDownload(url, {skip_existing: true});"
                        "  const t0 = Date.now();"
                        "  for (;;) {"
                        "    const t = await globalThis.__dlk.queryTask(task.task_id);"
                        "    if (['done','failed','cancelled','error'].includes(t.status)) return t;"
                        "    if (Date.now() - t0 > 180000) return {status:'timeout', task_id: task.task_id};"
                        "    await new Promise(r => setTimeout(r, 2500));"
                        "  }"
                        "}",
                        pv_b.get("url"),
                    )
                    step({
                        "step": "downloadB", "ok": (dl or {}).get("status") == "done",
                        "status": (dl or {}).get("status"),
                        "summary": (dl or {}).get("summary"),
                        "errors": (dl or {}).get("errors"),
                        "url": pv_b.get("url"),
                    })
                except Exception as e:
                    step({"step": "downloadB", "ok": False, "error": str(e)[:200]})
        await page.close()

        # ── C4 首页 hover 回归 ──
        page2 = await ctx.new_page()
        await page2.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=45000)
        await page2.wait_for_timeout(10000)
        try:
            await page2.evaluate(
                "() => { document.querySelectorAll('[id^=\"login-full-panel\"],"
                " [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]')"
                " .forEach(el => el.remove()); }"
            )
        except Exception:
            pass
        try:
            home_card = page2.locator("[data-aweme-id]").first
            if await home_card.count():
                expect_id = await home_card.get_attribute("data-aweme-id")
                await home_card.hover(timeout=8000)
                await page2.wait_for_timeout(2500)
                st_h = await sw_state(sw, timeout=15)
                pv_h = (st_h or {}).get("preview") or {}
                step({
                    "step": "homeHoverRegress", "ok": pv_h.get("awemeId") == expect_id,
                    "expect": expect_id, "got": pv_h.get("awemeId"),
                })
            else:
                step({"step": "homeHoverRegress", "ok": False, "error": "首页无 [data-aweme-id] 卡片"})
        except Exception as e:
            step({"step": "homeHoverRegress", "ok": False, "error": str(e)[:150]})
        await page2.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
