# -*- coding: utf-8 -*-
"""抖音真视频插件闭环验收（真实 Edge + 真实插件 + 真实后端 + 真实抖音登录态）。

与 B 站闭环探针 同构，但走抖音专用链路：
  content.js（抖音专用逻辑，不是 generic-adapter）→ pageState(preview/creator)
  → 真实 submitDownload（/api/agent/download）→ 轮询 /api/agent/tasks/{id}
  → 磁盘产物校验

用的是 work_index.db 里一条历史真实抖音**视频**作品（7622248652544115834），
之前真机只验过图文（note / live_photo），视频这条一直没验。

注意：不新订阅、不批量下载，只处理这一个已存在的作品。
"""
import asyncio
import json
import os
import tempfile
import time
import urllib.request
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "plugin_douyin_e2e_probe.json"
SVC = "http://127.0.0.1:8765"

AWEME_ID = "7622248652544115834"
DOUYIN_URL = f"https://www.douyin.com/video/{AWEME_ID}"


def http_json(path, timeout=15):
    with urllib.request.urlopen(SVC + path, timeout=timeout) as r:
        return json.load(r)


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": [], "url": DOUYIN_URL}
    step = result["steps"].append

    # 前置：抖音登录态
    login = http_json("/api/douyin/login/status")
    step({"step": "D0_login", "ok": bool(login.get("logged_in")), **login})

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_dy_"),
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
            step({"step": "D1_sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return
        ext_id = sw.url.split("/")[2]

        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(DOUYIN_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(6000)

        ext_page = await ctx.new_page()
        await ext_page.goto(f"chrome-extension://{ext_id}/popup.html",
                            wait_until="domcontentloaded", timeout=20000)
        await ext_page.wait_for_timeout(1200)

        tabs = await ext_page.evaluate("async () => await chrome.tabs.query({})")
        target = None
        for t in tabs:
            if AWEME_ID in (t.get("url") or ""):
                target = t
                break
        if target is None:
            step({"step": "D1_tab", "ok": False, "tabs": [t.get("url") for t in tabs]})
            await ext_page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return
        tab_id = target["id"]
        step({"step": "D1_tab", "ok": True, "tab_id": tab_id, "url": target.get("url")})

        # 抖音 content.js 上报的 state（preview 里有 awemeId）
        state = None
        for _ in range(15):
            state = await ext_page.evaluate(
                """async (tabId) => {
                    try {
                      const r = await chrome.tabs.sendMessage(tabId, {type: 'getState'});
                      return r || null;
                    } catch (e) { return null; }
                }""", tab_id)
            if state and (state.get("preview") or {}).get("awemeId"):
                break
            await ext_page.wait_for_timeout(1000)

        pv = (state or {}).get("preview") or {}
        step({"step": "D2_state", "ok": bool(pv.get("awemeId")),
              "platform": (state or {}).get("platform"),
              "awemeId": pv.get("awemeId"),
              "kind": pv.get("kind"),
              "title": (pv.get("title") or "")[:60],
              "cover": (pv.get("cover") or "")[:70],
              "has_creator": bool((state or {}).get("creator"))})

        if not pv.get("awemeId"):
            step({"step": "D3_submit", "ok": False,
                  "error": "抖音页未识别出作品（content.js 没报 awemeId）",
                  "state_keys": list((state or {}).keys())})
            await ext_page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        # 走真实 background submitDownload（等价 popup 点「下载这个作品」）
        submit = await ext_page.evaluate(
            """async (args) => {
                const resp = await chrome.runtime.sendMessage({
                  type: 'submitDownload',
                  input: args.url,
                  opts: { skip_existing: false },
                });
                return resp || null;
            }""",
            {"url": DOUYIN_URL})

        if not submit or not submit.get("ok"):
            step({"step": "D3_submit", "ok": False, "submit": submit})
            await ext_page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        task = submit.get("task") or {}
        task_id = task.get("task_id")
        step({"step": "D3_submit", "ok": bool(task_id), "task_id": task_id,
              "kind": task.get("kind"), "status": task.get("status")})

        final = None
        for _ in range(90):
            try:
                final = http_json(f"/api/agent/tasks/{task_id}")
            except Exception as e:
                final = {"error": str(e)}
            st = (final or {}).get("status")
            if st in ("done", "failed", "cancelled", "error", "completed", "partial"):
                break
            await asyncio.sleep(2)
        final = final or {}
        paths = final.get("paths") or final.get("files") or []
        step({"step": "D4_poll", "ok": final.get("status") in ("done", "completed", "partial"),
              "status": final.get("status"), "error": final.get("error"),
              "paths": paths, "task_id": task_id})

        root = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads" / "DownloadKit"
        verified = []
        for p in paths:
            if not isinstance(p, str):
                continue
            q = Path(p)
            cands = [q] if q.is_absolute() else []
            cands += [root / p, root / "videos" / p, root / "阿延" / "videos" / p,
                      root / "images" / p, root / "阿延" / "images" / p]
            for c in cands:
                if c.exists() and c.is_file():
                    verified.append({"path": str(c), "bytes": c.stat().st_size})
                    break
        step({"step": "D5_file", "ok": bool(verified) and all(v["bytes"] > 0 for v in verified),
              "verified": verified})

        await ext_page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
