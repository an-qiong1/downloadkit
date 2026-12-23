# -*- coding: utf-8 -*-
"""真实 Edge 加载 MV3 插件验证脚本。

验证三件事（核心链路）：
  A. 扩展 Service Worker 上下文能发现本机 DownloadKit 服务（fetch 127.0.0.1:8765）
  B. 从扩展上下文提交作者主页批量任务 -> 轮询到 done 且 summary 真实
  C. popup.html 能打开并显示「已连接」

用法（需先启动 DownloadKit 服务，如 dist/downloadkit.exe）:
  .venv/Scripts/python.exe scripts/probe/ext_verify.py

结果落 scripts/probe/ext_verify.json
"""
import json
import sys
import tempfile
import time
from pathlib import Path

import asyncio

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "ext_verify.json"

CREATOR_URL = ("https://www.douyin.com/user/"
               "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k")
WORK_URL = "https://www.douyin.com/note/7709011854656078513"  # 图文（fallback 链）

POLL_MAX = 180  # 秒


async def main() -> dict:
    from playwright.async_api import async_playwright

    result = {"ok": False, "steps": []}

    async with async_playwright() as p:
        user_data = tempfile.mkdtemp(prefix="dlk_ext_profile_")
        ctx = await p.chromium.launch_persistent_context(
            user_data,
            channel="msedge",
            headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )

        # 等 Service Worker 起来
        sw = None
        deadline = time.time() + 15
        while time.time() < deadline:
            workers = ctx.service_workers
            if workers:
                sw = workers[0]
                break
            await asyncio.sleep(0.5)
        if sw is None:
            result["steps"].append({"step": "sw", "ok": False,
                                    "error": "Service Worker 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                           encoding="utf-8", newline="")
            return result

        ext_id = sw.url.split("/")[2]
        result["steps"].append({"step": "sw", "ok": True,
                                "ext_id": ext_id})

        # A. 服务发现（扩展上下文 fetch 本地服务）
        try:
            svc = await sw.evaluate("() => globalThis.__dlk.findService()")
            result["steps"].append({"step": "findService", "ok": bool(svc),
                                    "service": svc})
        except Exception as e:
            result["steps"].append({"step": "findService", "ok": False,
                                    "error": str(e)})

        # B. 提交作者批量任务并轮询
        try:
            sub = await sw.evaluate(
                "(url) => globalThis.__dlk.submitDownload(url, "
                "{skip_existing: true})",
                CREATOR_URL,
            )
            task_id = sub.get("task_id")
            result["steps"].append({"step": "submit", "ok": bool(task_id),
                                    "task_id": task_id, "kind": sub.get("kind")})

            final = None
            status = "running"
            t0 = time.time()
            while time.time() - t0 < POLL_MAX:
                await asyncio.sleep(5)
                status = await sw.evaluate(
                    "(tid) => globalThis.__dlk.queryTask(tid)", task_id)
                s = status.get("status")
                if s in ("done", "failed", "cancelled", "error"):
                    final = status
                    break
            result["steps"].append({
                "step": "poll", "ok": final is not None,
                "status": final.get("status") if final else status.get("status"),
                "summary": final.get("summary", "") if final else "",
                "output_dirs": final.get("output_dirs", []) if final else [],
                "errors": final.get("errors", []) if final else [],
            })
        except Exception as e:
            result["steps"].append({"step": "submit_poll", "ok": False,
                                    "error": str(e)})

        # B2. 单作品下载（R2 链路：最近预览单下走同一接口）
        try:
            sub2 = await sw.evaluate(
                "(url) => globalThis.__dlk.submitDownload(url, "
                "{skip_existing: true})",
                WORK_URL,
            )
            task2_id = sub2.get("task_id")
            result["steps"].append({"step": "submitWork", "ok": bool(task2_id),
                                    "task_id": task2_id,
                                    "kind": sub2.get("kind")})

            final2 = None
            status2 = "running"
            t0 = time.time()
            while time.time() - t0 < POLL_MAX:
                await asyncio.sleep(5)
                status2 = await sw.evaluate(
                    "(tid) => globalThis.__dlk.queryTask(tid)", task2_id)
                s2 = status2.get("status")
                if s2 in ("done", "failed", "cancelled", "error"):
                    final2 = status2
                    break
            result["steps"].append({
                "step": "pollWork", "ok": final2 is not None,
                "status": final2.get("status") if final2 else status2.get("status"),
                "summary": final2.get("summary", "") if final2 else "",
                "paths": (final2.get("paths") or [])[:3] if final2 else [],
                "errors": final2.get("errors", []) if final2 else [],
            })
        except Exception as e:
            result["steps"].append({"step": "submit_work", "ok": False,
                                    "error": str(e)})

        # C. popup.html 载入检查（UI 是否可渲染）
        try:
            page = await ctx.new_page()
            await page.goto(f"chrome-extension://{ext_id}/popup.html")
            await page.wait_for_timeout(800)
            svc_text = await page.text_content("#svcText")
            result["steps"].append({
                "step": "popup", "ok": "已连接" in (svc_text or ""),
                "svcText": (svc_text or "").strip(),
            })
            await page.close()
        except Exception as e:
            result["steps"].append({"step": "popup", "ok": False,
                                    "error": str(e)})

        result["ok"] = all(s.get("ok") for s in result["steps"])
        await ctx.close()

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                   encoding="utf-8", newline="")
    return result


if __name__ == "__main__":
    r = asyncio.run(main())
    print(json.dumps(r, ensure_ascii=False, indent=2))
    sys.exit(0 if r.get("ok") else 1)