# -*- coding: utf-8 -*-
"""M2 覆盖验证：全屏/沉浸播放页识别（不依赖 URL/hover）。
P1 首页静态卡：无可见 video → 不应误识别（清单为空）。
P2 点卡片进弹层：URL modal_id + 播放器 video_<id> class → 识别到正确作品。
P3 模拟切作品（把 player 容器 class 的 video_<id> 改成另一个真实作品 id，URL 不变）：
   插件应检测到新 id 并更新 preview——这是「正在播放识别不了」的核心回归。
所有断言比对预期 awemeId（修 fix_verify.py 的假绿）。

** v0.4.1（M6）起口径变更 **：播放页（单作品页/全屏播放）不再自动入列，
清单只能靠主页悬停或播放页「加入待下载」按钮显式加入。
所以 P2/P3 现在断言的是「preview 跟上当前播放作品」而**清单保持空**——
这既是识别能力的回归测试，也是"看过的别塞列表"的守卫。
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
    """直接对抖音标签页发 getState 取预览。
    不用 getStateForTab：它内部按 active tab 判定再去问 content，
    页面 loading 期间这条链可能拿不到 fresh 而返回空缓存。"""
    return await sw.evaluate(
        "async () => {"
        "  const tabs = await chrome.tabs.query({});"
        "  for (const t of tabs) {"
        "    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
        "    try {"
        "      const s = await chrome.tabs.sendMessage(t.id, {type:'getState'});"
        "      if (s && s.preview) return s.preview;"
        "    } catch (_) {}"
        "  }"
        "  return null;"
        "}")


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

        # P2 进入播放器：首页点卡片已不再稳定弹层（2026-12-04 实测：点
        # data-aweme-id 的 DIV 只改 hover 态、URL 不进 modal_id，HEAD 基线也一样），
        # 改成直接打开作品页 URL——这才是"全屏/沉浸播放器"的真实入口，
        # 也是用户说的"播放页面"。
        pos = await page.evaluate(
            "() => { const cards=[...document.querySelectorAll('[data-aweme-id], a[href*=\"/video/\"]')];"
            " for (const c of cards) { const r=c.getBoundingClientRect();"
            " if (r.width>80 && r.height>80 && c.offsetParent!==null) {"
            "   const id = c.getAttribute('data-aweme-id') ||"
            "     ((c.getAttribute('href')||'').match(/(\\d{15,20})/)||[])[1] || '';"
            "   if (id) return {x:r.x+r.width/2, y:r.y+r.height/2, id}; } } return null; }")
        step({"step": "P2_click_target", "ok": bool(pos and pos.get("id")), "target": pos})
        if not pos or not pos.get("id"):
            await page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return
        expect_id = pos["id"]
        await page.goto(f"https://www.douyin.com/video/{expect_id}",
                        wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate("() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass
        await page.wait_for_timeout(4000)

        # 等播放器 DOM 就绪（preview 应是 expect_id）
        prev = await sw_preview(sw)
        for _ in range(3):
            if (prev or {}).get("awemeId") == expect_id:
                break
            await page.wait_for_timeout(4000)
            prev = await sw_preview(sw)

        diag = await page.evaluate("""() => {
          const vids = [...document.querySelectorAll('video')].filter(v => {
            const r = v.getBoundingClientRect(); return r.width > 200 && r.height > 200; });
          const modal = document.querySelector('[data-e2e="modal-video-container"]');
          return {url: location.href, search: location.search.slice(0, 80),
                  visibleVideos: vids.length, modalPresent: !!modal};
        }""")
        ids = await queue_ids(sw)
        # v0.4.1：识别要对（preview 跟上），但清单必须仍为空（播放页不自动入列）
        step({"step": "P2_modal_recognized",
              "ok": (prev or {}).get("awemeId") == expect_id and len(ids) == 0,
              "expectId": expect_id, "previewId": (prev or {}).get("awemeId"),
              "fromPage": (prev or {}).get("fromPage"), "queue": ids, "diag": diag,
              "note": "preview 要识别到当前作品；清单保持空（M6：播放页不自动入列）"})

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
            step({"step": "P3_switch_followed",
                  "ok": (prev or {}).get("awemeId") == OTHER_ID and OTHER_ID not in ids,
                  "expectId": OTHER_ID, "previewId": (prev or {}).get("awemeId"),
                  "fromPage": (prev or {}).get("fromPage"), "queue": ids,
                  "note": "URL 未变，仅播放器 DOM class 的 video_<id> 变了，"
                          "preview 要跟上；清单仍不得出现该作品（M6）"})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
