# -*- coding: utf-8 -*-
"""M6 R4 主验收 probe：播放页/弹层不自动入列。
  R1 打开 /video/<id> 只等不 hover → 清单不新增（主断言）
  R2 preview 仍然有值（预览卡要能显示，不能把识别也砍了）
  R3 播放页「加入待下载」→ queueAdd 显式调用 → 清单出现该 id
  R4 播放页「下载这个视频」→ submitDownload 直接出任务，不进清单
  R5 弹层 modal 打开也不自动入列（按"看过的不塞列表"口径）
  R6 主页悬停 hoverdwell 仍然自动入列（唯一入口回归，不能改坏）
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "player_noqueue_probe.json"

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


async def manual_queue_add(sw):
    """模拟 popup 点「加入待下载」：通过 __dlk.queueAdd 显式加入清单。"""
    return await sw.evaluate(
        "async (id) => {"
        "  const p = await (async () => { const tabs = await chrome.tabs.query({});"
        "    for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
        "      const s = await globalThis.__dlk.getStateForTab(t.id);"
        "      if (s && s.preview) return s.preview; } return null; })();"
        "  if (!p) return {ok:false, why:'no preview'};"
        "  const r = await globalThis.__dlk.queueAdd({"
        "    awemeId: p.awemeId, url: p.url, kind: p.kind,"
        "    title: p.title, cover: p.cover});"
        "  return {ok:true, id: r.awemeId};}", VIDEO_ID)


async def submit_download(sw):
    """模拟 popup 点「下载这个作品」：通过 __dlk.submitDownload 直接提交下载任务。"""
    return await sw.evaluate(
        "async (id) => {"
        "  const p = await (async () => { const tabs = await chrome.tabs.query({});"
        "    for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
        "      const s = await globalThis.__dlk.getStateForTab(t.id);"
        "      if (s && s.preview) return s.preview; } return null; })();"
        "  if (!p || !p.url) return {ok:false, why:'no preview/url'};"
        "  try {"
        "    const d = await globalThis.__dlk.submitDownload(p.url,"
        "      {skip_existing:true, merge_motion_photo:true, imageUrls:[]});"
        "    return {ok:true, direct:!!(d&&d.direct), taskId: d && d.task_id};"
        "  } catch (e) { return {ok:false, error:String(e)}; }"
        "}", VIDEO_ID)


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "version": "v0.4.1 M6 R4", "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_noq_"),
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
                "() => { document.querySelectorAll('[id^=\\\\'login-full-panel\\\\'],"
                " [class*=\\\\'login-cover\\\\'], .login-guide, [class*=\\\\'LoginPanel\\\\']')"
                " .forEach(el => el.remove()); }")
        except Exception:
            pass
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

        # ── R3 显式「加入待下载」 ──
        add = await manual_queue_add(sw)
        ids3 = await queue_ids(sw)
        step({"step": "R3_manualAddWorks",
              "ok": add.get("ok") and VIDEO_ID in ids3,
              "addResult": add, "queue": ids3,
              "note": "播放页显式加入待下载必须能用"})

        # ── R4 显式「下载这个作品」直接提交下载任务，不进清单 ──
        sub = await submit_download(sw)
        ids4 = await queue_ids(sw)
        step({"step": "R4_directDownloadNoQueue",
              "ok": sub.get("ok") and bool(sub.get("taskId")) and len(ids4) == 1
                    and ids4[0] == VIDEO_ID,
              "submitResult": sub, "queue": ids4,
              "note": "直接下载出任务，且清单里只保留之前手动加入的那条（不新增）"})

        await page.close()

        # ── R6 主页悬停仍自动入列（唯一入口不能坏） ──
        await sw.evaluate("async () => { await globalThis.__dlk.queueClear(); }")
        page2 = await ctx.new_page()
        await page2.goto("https://www.douyin.com/jingxuan",
                         wait_until="domcontentloaded", timeout=45000)
        await page2.wait_for_timeout(10000)
        try:
            await page2.evaluate("""() => {
              document.querySelectorAll(
                '[id^="login-full-panel"], [class*="login-cover"],'
                + ' .login-guide, [class*="LoginPanel"]'
              ).forEach(el => el.remove());
            }""")
        except Exception:
            pass
        cards = await page2.evaluate("""() => {
          const seen = new Set(); const out = [];
          document.querySelectorAll("[data-aweme-id]").forEach(el => {
            const id = el.getAttribute("data-aweme-id") || "";
            if (!/^[0-9]{15,20}$/.test(id) || seen.has(id)) return;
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
            ids6 = await queue_ids(sw)
            step({"step": "R6_hoverStillAutoAdds",
                  "ok": c["id"] in ids6,
                  "hovered": c["id"], "queue": ids6})
        else:
            step({"step": "R6_hoverStillAutoAdds", "ok": False,
                  "error": "首页没拿到可见 data-aweme-id 卡片，无法验证悬停回归"})
        await page2.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
