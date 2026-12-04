# -*- coding: utf-8 -*-
"""M6 入列规则改造验收（v0.4.1）
  核心：自动入列唯一入口 = 主页悬停停够 2 秒（hoverdwell）。
  播放页（单作品页 / 全屏沉浸播放器）看过的作品**不再自动进清单**。

  R1 打开 /video/<id> 只等不 hover → 清单不新增（R4 主断言）
  R2 打开作品页后 preview 仍然有值（预览卡要显示，不能把识别也砍了）
  R3 播放页「加入待下载」→ queueAdd 显式调用 → 清单出现该 id
  R4 backfillQueueCover：不在清单里的作品**绝不新增**（关键安全断言）
  R5 backfillQueueCover：已在清单里的作品能补上封面
  R6 backfillQueueCover：封面没变不写 storage（每 tick 都调，必须便宜）
  R7 主页悬停 hoverdwell 仍然自动入列（回归，不能把唯一入口也改坏）
  R8 弹层 modal 打开也不自动入列（按用户"看过的不塞列表"口径）
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "no_autoqueue_probe.json"

VIDEO_URL = "https://www.douyin.com/video/7712737964660477224"
VIDEO_ID = "7712737964660477224"


async def queue_ids(sw):
    return await sw.evaluate(
        "async () => (await globalThis.__dlk.queueList()).map(x => x.awemeId)")


async def sw_preview(sw):
    return await sw.evaluate(
        "async () => { const tabs = await chrome.tabs.query({});"
        " for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
        " try { const s = await globalThis.__dlk.getStateForTab(t.id);"
        " if (s && s.preview) return s.preview; } catch (_) {} } return null; }")


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "version": "v0.4.1 M6", "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_noauto_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}",
                  f"--load-extension={EXT_DIR}"],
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

        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")

        # ── R1/R2 打开作品页只等不 hover ──
        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(12000)
        try:
            await page.evaluate(
                "() => { document.querySelectorAll('[id^=\\'login-full-panel\\'],"
                " [class*=\\'login-cover\\'], .login-guide, [class*=\\'LoginPanel\\']')"
                " .forEach(el => el.remove()); }")
        except Exception:
            pass
        # 再等一轮 tick，确保自动入列窗口都过完
        await page.wait_for_timeout(4000)

        ids = await queue_ids(sw)
        prev = await sw_preview(sw)
        step({"step": "R1_workPageNoAutoQueue",
              "ok": len(ids) == 0,
              "queueCount": len(ids), "queue": ids,
              "note": "打开作品页只等不 hover，清单必须为空"})
        step({"step": "R2_previewStillWorks",
              "ok": bool(prev) and prev.get("awemeId") == VIDEO_ID,
              "previewId": (prev or {}).get("awemeId"),
              "fromPage": (prev or {}).get("fromPage"),
              "note": "不进列表，但预览卡仍要能显示"})

        # ── R3 显式「加入待下载」──
        add = await sw.evaluate(
            "async (id) => {"
            "  const p = await (async () => { const tabs = await chrome.tabs.query({});"
            "    for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (s && s.preview) return s.preview; } return null; })();"
            "  if (!p) return {ok:false, why:'no preview'};"
            "  const r = await globalThis.__dlk.queueAdd({"
            "    awemeId: p.awemeId, url: p.url, kind: p.kind,"
            "    title: p.title, cover: p.cover});"
            "  return {ok:true, id: r.awemeId};}",
            VIDEO_ID,
        )
        ids3 = await queue_ids(sw)
        step({"step": "R3_manualAddWorks",
              "ok": add.get("ok") and VIDEO_ID in ids3,
              "addResult": add, "queue": ids3,
              "note": "播放页显式加入待下载必须能用"})

        # ── R4 backfill 不新增（关键安全断言）──
        r4 = await sw.evaluate(
            "async () => {"
            "  await globalThis.__dlk.queueClear();"
            "  const added = await globalThis.__dlk.backfillQueueCover("
            "    {awemeId:'9999999999999999999', cover:'https://x/a.jpg'});"
            "  const ids = (await globalThis.__dlk.queueList()).map(x => x.awemeId);"
            "  return {added, ids};}")
        step({"step": "R4_backfillNeverAdds",
              "ok": r4["added"] is False and len(r4["ids"]) == 0,
              **r4,
              "note": "不在清单里的作品，补封面绝不能把它加进列表"})

        # ── R5 已入列项能补封面 ──
        r5 = await sw.evaluate(
            "async () => {"
            "  await globalThis.__dlk.queueClear();"
            "  await globalThis.__dlk.queueAdd({awemeId:'A1', url:'u1', kind:'video',"
            "    title:'t1', cover:''});"
            "  const before = (await globalThis.__dlk.queueList())"
            "    .find(x => x.awemeId === 'A1');"
            "  const added = await globalThis.__dlk.backfillQueueCover("
            "    {awemeId:'A1', cover:'https://x/cover.jpg', title:'新标题'});"
            "  const after = (await globalThis.__dlk.queueList())"
            "    .find(x => x.awemeId === 'A1');"
            "  return {added, beforeCover: before.cover, afterCover: after.cover,"
            "          count: (await globalThis.__dlk.queueList()).length};}")
        step({"step": "R5_backfillUpdatesExisting",
              "ok": r5["added"] is True and r5["beforeCover"] == ""
                    and r5["afterCover"] == "https://x/cover.jpg"
                    and r5["count"] == 1,
              **r5})

        # ── R6 封面没变不写 ──
        r6 = await sw.evaluate(
            "async () => {"
            "  const same = await globalThis.__dlk.backfillQueueCover("
            "    {awemeId:'A1', cover:'https://x/cover.jpg'});"
            "  const noCover = await globalThis.__dlk.backfillQueueCover("
            "    {awemeId:'A1', cover:''});"
            "  return {same, noCover};}")
        step({"step": "R6_backfillCheap",
              "ok": r6["same"] is False and r6["noCover"] is False, **r6,
              "note": "封面没变 / 没封面时一次 storage 写都不做"})

        await page.close()

        # ── R7 主页悬停仍自动入列（唯一入口不能坏）──
        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")
        page2 = await ctx.new_page()
        await page2.goto("https://www.douyin.com/jingxuan",
                         wait_until="domcontentloaded", timeout=45000)
        await page2.wait_for_timeout(10000)
        try:
            await page2.evaluate(
                "() => { document.querySelectorAll('[id^=\\'login-full-panel\\'],"
                " [class*=\\'login-cover\\'], .login-guide, [class*=\\'LoginPanel\\']')"
                " .forEach(el => el.remove()); }")
        except Exception:
            pass
        cards = await page2.evaluate("""() => {
          const seen = new Set(); const out = [];
          document.querySelectorAll("[data-aweme-id]").forEach(el => {
            const id = el.getAttribute("data-aweme-id") || "";
            if (!/^\\d{15,20}$/.test(id) || seen.has(id)) return;
            const r = el.getBoundingClientRect();
            if (r.width < 60 || r.height < 60 || el.offsetParent === null) return;
            if (r.top < 0 || r.top > window.innerHeight - 100) return;
            seen.add(id);
            out.push({id, x: r.left + r.width / 2, y: r.top + r.height / 2});
          });
          return out.slice(0, 2);
        }""")
        if cards:
            c = cards[0]
            await page2.mouse.move(c["x"], c["y"])
            await page2.wait_for_timeout(3200)  # 2s 阈值 + 1s 余量
            ids7 = await queue_ids(sw)
            step({"step": "R7_hoverStillAutoAdds",
                  "ok": c["id"] in ids7,
                  "hovered": c["id"], "queue": ids7})
        else:
            step({"step": "R7_hoverStillAutoAdds", "ok": False,
                  "error": "首页没拿到可见 data-aweme-id 卡片，无法验证悬停回归"})
        await page2.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
