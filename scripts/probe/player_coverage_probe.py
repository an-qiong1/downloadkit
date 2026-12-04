# -*- coding: utf-8 -*-
"""M2 覆盖验证：全屏/沉浸播放页识别（不依赖 URL/hover）。
P1 首页静态卡：无可见 video → 不应误识别（清单为空）。
P2 点卡片进弹层：URL modal_id + 播放器 video_<id> class → 识别到正确作品。
P3 模拟切作品（把 player 容器 class 的 video_<id> 改成另一个真实作品 id，URL 不变）：
   插件应检测到新 id 并更新 preview / 入列——这是「正在播放识别不了」的核心回归。
所有断言比对预期 awemeId（修 fix_verify.py 的假绿）。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "player_coverage_probe.json"

OTHER_ID = "7712737964660477224"  # 用于模拟切作品的另一个真实作品 id


async def queue_ids(sw):
    return await sw.evaluate(
        "async () => (await globalThis.__dlk.queueList()).map(x => x.awemeId)")


async def sw_preview(sw):
    return await sw.evaluate(
        "async () => { const tabs = await chrome.tabs.query({});"
        " for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
        " try { const s = await globalThis.__dlk.getStateForTab(t.id); if (s && s.preview) return s.preview; }"
        " catch (_) {} } return null; }")


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_player_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"],
        )
        sw = None
        for _ in range(40):
            if ctx.service_workers:
                sw = ctx.service_workers[0]; break
            await asyncio.sleep(0.5)
        if not sw:
            step({"step": "sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        page = await ctx.new_page()
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate("() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass
        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")

        # P1 首页静态卡：无可见 video，不应误识别
        await page.wait_for_timeout(2500)
        ids = await queue_ids(sw)
        prev = await sw_preview(sw)
        step({"step": "P1_home_no_false_positive", "ok": len(ids) == 0,
              "queue": ids, "previewId": (prev or {}).get("awemeId")})

        # P2 点第一张可见卡 → 弹层播放
        pos = await page.evaluate(
            "() => { const cards=[...document.querySelectorAll('[data-aweme-id], a[href*=\"/video/\"]')];"
            " for (const c of cards) { const r=c.getBoundingClientRect();"
            " if (r.width>80 && r.height>80 && c.offsetParent!==null)"
            " return {x:r.x+r.width/2, y:r.y+r.height/2, id:c.getAttribute('data-aweme-id')||''}; } return null; }")
        step({"step": "P2_click_target", "ok": bool(pos and pos.get("id")), "target": pos})
        if not pos or not pos.get("id"):
            await page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return
        expect_id = pos["id"]
        await page.mouse.click(pos["x"], pos["y"])
        await page.wait_for_timeout(7000)

        prev = await sw_preview(sw)
        ids = await queue_ids(sw)
        step({"step": "P2_modal_recognized", "ok": (prev or {}).get("awemeId") == expect_id and expect_id in ids,
              "expectId": expect_id, "previewId": (prev or {}).get("awemeId"),
              "fromPage": (prev or {}).get("fromPage"), "queue": ids})

        # P3 模拟切作品：把 player 容器 class 里的 video_<id> 换成 OTHER_ID，URL 不变
        changed = await page.evaluate("""(newId) => {
          const vids = [...document.querySelectorAll('video')].filter(v => {
            const r = v.getBoundingClientRect(); return r.width > 200 && r.height > 200;
          });
          for (const v of vids) {
            let n = v;
            for (let i = 0; i < 14 && n && n.tagName !== 'BODY'; i++) {
              const c = n.className || '';
              const m = String(c).match(/(^|\\s)video_(\\d{15,20})(\\s|$)/);
              if (m) {
                n.className = String(c).replace(m[2], newId);
                return {ok: true, newClass: n.className.slice(0, 120)};
              }
              n = n.parentElement;
            }
          }
          return {ok: false};
        }""", OTHER_ID)
        step({"step": "P3_class_mutated", "ok": changed.get("ok"), "detail": changed})
        if changed.get("ok"):
            await page.wait_for_timeout(3000)  # 等 2s 定时器跑一轮
            prev = await sw_preview(sw)
            ids = await queue_ids(sw)
            step({"step": "P3_switch_followed", "ok": (prev or {}).get("awemeId") == OTHER_ID and OTHER_ID in ids,
                  "expectId": OTHER_ID, "previewId": (prev or {}).get("awemeId"),
                  "fromPage": (prev or {}).get("fromPage"), "queue": ids,
                  "note": "URL 未变，仅播放器 DOM class 的 video_<id> 变了，插件应跟上"})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
