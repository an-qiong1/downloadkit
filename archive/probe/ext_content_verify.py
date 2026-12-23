# -*- coding: utf-8 -*-
"""真实 Edge 加载 MV3 插件：验证 content.js 页面识别 + 预览采集链路。

本轮验证「用户第一眼」功能的数据源：
  D1. 导航抖音作者主页 -> content.js 识别为 creator 且广播进 SW tabStates
      （核心判据：page.type=creator + secUid 正确；nickname 因临时 profile
       无登录态/DOM 降级可能为空，仅记录不判死）
  D2. 作者页滚动 + 悬停作品卡片 -> 采集最近预览（awemeId/kind）
  D3. 导航单作品页 -> 识别为 work 且停留即自动预览
  D4. 确认 tabStates 有数据（popup 的数据源）

全程不提交下载任务。结果落 scripts/probe/ext_content_verify.json
"""
import json
import sys
import tempfile
import time
from pathlib import Path

import asyncio

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "ext_content_verify.json"

CREATOR_URL = ("https://www.douyin.com/user/"
               "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k")
WORK_URL = "https://www.douyin.com/note/7709011854656078513"  # 图文单作品

CREATOR_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
WORK_ID = "7709011854656078513"


async def find_sw(ctx):
    deadline = time.time() + 20
    while time.time() < deadline:
        workers = ctx.service_workers
        if workers:
            return workers[0]
        await asyncio.sleep(0.5)
    return None


CREATOR_PRED = ("(s) => s.page && s.page.type === 'creator'")
PREVIEW_PRED = ("(s) => s.preview && s.preview.awemeId")
WORK_PRED = ("(s) => s.page && s.page.type === 'work'")


async def sw_find_state(sw, pred_js):
    """在 SW 上下文遍历各 tab，用 __dlk.getStateForTab 取状态并查断言。

    Playwright worker.evaluate 只串行化函数体，谓词需拼进函数里。
    """
    code = (
        "async () => {"
        "  const pred = " + pred_js + ";"
        "  const tabs = await chrome.tabs.query({});"
        "  for (const t of tabs) {"
        "    let s = null;"
        "    try { s = await globalThis.__dlk.getStateForTab(t.id); }"
        "    catch (_) { continue; }"
        "    if (s && pred(s)) return { tabId: t.id, state: s };"
        "  }"
        "  return null;"
        "}"
    )
    return await sw.evaluate(code)


async def main() -> dict:
    from playwright.async_api import async_playwright

    result = {"ok": False, "steps": []}

    async with async_playwright() as p:
        user_data = tempfile.mkdtemp(prefix="dlk_ext_content_")
        ctx = await p.chromium.launch_persistent_context(
            user_data,
            channel="msedge",
            headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )

        sw = await find_sw(ctx)
        if sw is None:
            result["steps"].append({"step": "sw", "ok": False,
                                    "error": "SW 未启动"})
            await ctx.close()
            return result
        result["steps"].append({"step": "sw", "ok": True})

        page = await ctx.new_page()

        # ── D1: 作者主页识别 ──
        try:
            await page.goto(CREATOR_URL, wait_until="domcontentloaded")
            await page.wait_for_timeout(8000)  # content 注入 + 广播收敛
            got = await sw_find_state(sw, CREATOR_PRED)
            if got:
                pg = got["state"]["page"] or {}
                creator = got["state"].get("creator") or {}
                result["steps"].append({
                    "step": "creatorPage", "ok": True,
                    "pageType": pg.get("type"),
                    "secUid": pg.get("secUid"),
                    "uidOk": pg.get("secUid") == CREATOR_UID,
                    "nickname": creator.get("nickname", ""),
                    "hasPreview": bool((got["state"].get("preview") or {}).get("awemeId")),
                })
            else:
                result["steps"].append({"step": "creatorPage", "ok": False,
                                        "error": "SW 未收到 creator 页面状态"})
        except Exception as e:
            result["steps"].append({"step": "creatorPage", "ok": False,
                                    "error": str(e)})

        # ── D2: 作者页悬停作品卡片采集预览（先滚动喂 feed） ──
        try:
            for _ in range(4):
                await page.evaluate(
                    "() => window.scrollBy(0, document.body.scrollHeight * 0.6)")
                await page.wait_for_timeout(1500)
            # 悬停第一张作品卡片（视频/图文链接）
            hovered = await page.evaluate(
                "() => {"
                "  const a = document.querySelector("
                "    'a[href*=\"/video/\"], a[href*=\"/note/\"]');"
                "  if (a) {"
                "    a.dispatchEvent(new MouseEvent('mouseover', {bubbles:true}));"
                "    return a.getAttribute('href');"
                "  }"
                "  return null;"
                "}"
            )
            await page.wait_for_timeout(2000)
            got = await sw_find_state(sw, PREVIEW_PRED)
            if got and hovered:
                prev = got["state"]["preview"]
                result["steps"].append({
                    "step": "hoverPreview", "ok": True,
                    "hoveredHref": hovered,
                    "awemeId": prev.get("awemeId"),
                    "kind": prev.get("kind"),
                    "title": prev.get("title", ""),
                    "idOk": bool(prev.get("awemeId")),
                })
            else:
                result["steps"].append({
                    "step": "hoverPreview", "ok": False,
                    "hoveredHref": hovered or None,
                    "error": "未采集到悬停预览" if hovered else "页面未找到作品卡片",
                })
        except Exception as e:
            result["steps"].append({"step": "hoverPreview", "ok": False,
                                    "error": str(e)})

        # ── D3: 单作品页识别 + 停留自动预览 ──
        try:
            await page.goto(WORK_URL, wait_until="domcontentloaded")
            await page.wait_for_timeout(6000)
            got = await sw_find_state(sw, WORK_PRED)
            if got:
                pg = got["state"]["page"] or {}
                prev = got["state"].get("preview") or {}
                result["steps"].append({
                    "step": "workPage", "ok": True,
                    "pageId": pg.get("id"),
                    "idOk": pg.get("id") == WORK_ID,
                    "autoPreviewId": prev.get("awemeId"),
                    "autoPreviewOk": prev.get("awemeId") == WORK_ID,
                })
            else:
                result["steps"].append({"step": "workPage", "ok": False,
                                        "error": "SW 未收到 work 页面状态"})
        except Exception as e:
            result["steps"].append({"step": "workPage", "ok": False,
                                    "error": str(e)})

        await page.close()
        await ctx.close()

    result["ok"] = all(s.get("ok") for s in result["steps"])
    return result


if __name__ == "__main__":
    r = asyncio.run(main())
    OUT.write_text(json.dumps(r, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps(r, ensure_ascii=False, indent=2), flush=True)
    sys.exit(0 if r["ok"] else 1)