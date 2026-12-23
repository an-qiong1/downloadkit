# -*- coding: utf-8 -*-
"""插件→桌面软件闭环真机验收（真实 Edge + 真实插件 + 真实后端）。

背景：v0.5.1 插件的分发包/一键准备都已落地，但「浏览器里点下载 → 桌面软件
真的下到文件」这条全链路一直没有真机端到端结论。文档里所有「插件可用」
的说法都来自 probe / 静态推断，不算数。这个 probe 就是补这个缺口。

走真实链路，不用 mock：
  L1 真实 Edge（channel=msedge）加载仓库 extension/ 目录（真实 MV3）
  L2 打开真实 B 站视频页 → content script 上报 pageState → 平台识别为 bilibili
  L3 从扩展页拿该标签页真实状态（等价于 popup 读到的 state）
  L4 用真实 background 消息 smartDownload 提交（等价于用户在 popup 点「智能下载」）
  L5 轮询真实后端 /api/video/{task_id} 直到终态
  L6 校验磁盘上真的出现产物文件（大小 > 0）

注意：不点任何设置写入、不解析无关内容、不碰用户曲库；只下载一个公开 B 站视频。
"""
import asyncio
import json
import os
import tempfile
import time
import urllib.request
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "plugin_e2e_loop_probe.json"
SVC = "http://127.0.0.1:8765"

# 公开视频：人民海军《时空之门》宣传片（2026-12-17 真机已验过可解析）
VIDEO_URL = "https://www.bilibili.com/video/BV1Ut5RzXEka"


def http_json(path, timeout=15):
    with urllib.request.urlopen(SVC + path, timeout=timeout) as r:
        return json.load(r)


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": [], "video_url": VIDEO_URL}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_e2e_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}",
                  f"--load-extension={EXT_DIR}",
                  "--autoplay-policy=no-user-gesture-required"],
        )
        sw = None
        deadline = time.time() + 20
        while time.time() < deadline:
            if ctx.service_workers:
                sw = ctx.service_workers[0]
                break
            await asyncio.sleep(0.5)
        if sw is None:
            step({"step": "L1_sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return
        ext_id = sw.url.split("/")[2]
        step({"step": "L1_sw", "ok": True, "ext_id": ext_id,
              "manifest_version": json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8")).get("version")})

        # ── L2 打开真实 B 站页面，等 content script 上报 ──
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(4000)

        # 扩展页：用来读标签页真实状态 + 发真实 background 消息
        ext_page = await ctx.new_page()
        await ext_page.goto(f"chrome-extension://{ext_id}/popup.html",
                            wait_until="domcontentloaded", timeout=20000)
        await ext_page.wait_for_timeout(1000)

        # ── L3 读该标签页的真实状态（等价 popup 的 getTabState）──
        tabs = await ext_page.evaluate("async () => await chrome.tabs.query({})")
        target = None
        for t in tabs:
            if t.get("url", "").startswith("https://www.bilibili.com/video/"):
                target = t
                break
        if target is None:
            step({"step": "L2_tab_found", "ok": False,
                  "tabs": [t.get("url") for t in tabs]})
            await ext_page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return
        tab_id = target["id"]
        step({"step": "L2_tab_found", "ok": True, "tab_id": tab_id, "url": target.get("url")})

        state = None
        for _ in range(12):
            state = await ext_page.evaluate(
                """async (tabId) => {
                    try {
                      const r = await chrome.tabs.sendMessage(tabId, {type: 'getState'});
                      return r || null;
                    } catch (e) { return null; }
                }""", tab_id)
            if state and state.get("page"):
                break
            await ext_page.wait_for_timeout(1000)
        if not state or not state.get("page"):
            step({"step": "L3_state", "ok": False, "state": state})
            await ext_page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        pg = state.get("page") or {}
        step({"step": "L3_state", "ok": pg.get("platform") == "bilibili",
              "platform": pg.get("platform"), "siteType": state.get("siteType"),
              "title": pg.get("title"), "author": pg.get("author"),
              "cover": (pg.get("cover") or "")[:80],
              "items": len(state.get("items") or [])})

        # ── L3b 用这份**真实**状态喂给 popup 自己的 renderState，
        #      看用户实际会看到的面板长什么样（真实数据，非构造）──
        rendered = await ext_page.evaluate(
            """async (args) => {
                const resp = await chrome.tabs.sendMessage(args.tabId, {type: 'getState'});
                const st = resp || args.state;
                renderState(st);
                await new Promise(r => setTimeout(r, 600));
                const t = (id) => {
                    const el = document.getElementById(id);
                    return el ? (el.textContent || "").trim() : null;
                };
                const btn = document.getElementById('btnVideoDownload');
                const panelVis = (id) => {
                    const el = document.getElementById(id);
                    if (!el) return false;
                    const cs = getComputedStyle(el);
                    return cs.display !== 'none' && el.offsetParent !== null;
                };
                return {
                    visiblePanels: ['secVideo','secMusic','secGeneric'].filter(panelVis),
                    platform: t('videoPlatform'),
                    title: t('videoTitle'),
                    author: t('videoAuthor'),
                    duration: t('videoDuration'),
                    mode: t('videoMode'),
                    svc: t('svcText'),
                    btnText: btn ? btn.textContent.trim() : null,
                    btnDisabled: btn ? btn.disabled : null,
                };
            }""",
            {"tabId": tab_id, "state": state})
        step({"step": "L3b_popup_render", "ok": (
            "secVideo" in (rendered.get("visiblePanels") or [])
            and rendered.get("platform") == "哔哩哔哩"
            and bool(rendered.get("title"))
            and rendered.get("btnDisabled") is False),
              **rendered})
        # ── L4 走真实 background 消息提交（等价 popup 点智能下载）──
        submit = await ext_page.evaluate(
            """async (args) => {
                const resp = await chrome.runtime.sendMessage({
                  type: 'smartDownload',
                  page: args.page,
                  siteType: args.siteType,
                  items: args.items || [],
                  music: args.music || null,
                  hint: { url: args.page.url, quality: '最佳' },
                });
                return resp || null;
            }""",
            {"page": pg, "siteType": state.get("siteType"), "items": state.get("items") or []})

        if not submit or not submit.get("ok"):
            step({"step": "L4_submit", "ok": False, "submit": submit})
            await ext_page.close(); await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        task = submit.get("task") or {}
        task_id = task.get("task_id")
        step({"step": "L4_submit", "ok": bool(task_id), "task_id": task_id,
              "kind": task.get("kind"), "pollPath": task.get("pollPath"),
              "reason": task.get("reason"), "fallbackFrom": task.get("fallbackFrom")})

        # ── L5 轮询真实后端 ──
        poll_path = task.get("pollPath") or "/api/agent/tasks/"
        final = None
        for _ in range(90):
            try:
                final = http_json(poll_path + task_id)
            except Exception as e:
                final = {"error": str(e)}
            st = (final or {}).get("status")
            if st in ("done", "failed", "cancelled", "error", "completed"):
                break
            await asyncio.sleep(2)
        final = final or {}
        step({"step": "L5_poll", "ok": final.get("status") in ("done", "completed"),
              "status": final.get("status"), "task_id": task_id,
              "paths": final.get("paths") or final.get("files") or [],
              "error": final.get("error")})

        # ── L6 磁盘产物 ──
        # 后端 paths 返回的是相对下载根目录的文件名（不是绝对路径），
        # 所以要按「下载根 + 子目录名」解析绝对路径再校验。
        files = final.get("paths") or final.get("files") or []
        root = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads" / "DownloadKit"
        verified = []
        for p in files:
            if not isinstance(p, str):
                continue
            cands = []
            q = Path(p)
            if q.is_absolute():
                cands.append(q)
            else:
                cands.append(root / p)
                cands.append(root / "videos" / p)
                cands.append(root / "music" / p)
            for c in cands:
                if c.exists() and c.is_file():
                    verified.append({"name": p, "path": str(c), "bytes": c.stat().st_size})
                    break
        step({"step": "L6_file", "ok": bool(verified) and all(v["bytes"] > 0 for v in verified),
              "root": str(root), "verified": verified})

        await ext_page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
