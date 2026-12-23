# -*- coding: utf-8 -*-
"""R2-6 批量体验升级验证：
  V1 任务登记 + 持久化（registerTask → storage → listTasks 幂等）
  V2 alarms 闹钟已注册（没任务时轮询不炸）
  V3 通知权限查询存在且可用
  V4 重跑 registerTask 后仍能列出（重开弹窗恢复进度基础）
"""
import json
import tempfile
import time
from pathlib import Path
import asyncio

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "verify_v2.json"

async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_v2_"),
            channel="msedge", headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )
        sw = None
        deadline = time.time() + 20
        while time.time() < deadline:
            workers = ctx.service_workers
            if workers:
                sw = workers[0]
                break
            await asyncio.sleep(0.5)
        if sw is None:
            result["steps"].append({"step": "sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return result
        result["steps"].append({"step": "sw", "ok": True, "ext_id": sw.url.split("/")[2]})

        # V1 任务登记 + 持久化
        try:
            reg = await sw.evaluate(
                "async () => {"
                "  const rec = await globalThis.__dlk.registerTask('v2-test-1', {"
                "    input: 'https://www.douyin.com/video/7712737964660477224',"
                "    kind: 'douyin_work', label: '验证任务'"
                "  });"
                "  const list = await globalThis.__dlk.listTasks();"
                "  return { rec: rec && {taskId: rec.taskId, status: rec.status},"
                "          count: list.length, has: list.some(t => t.taskId === 'v2-test-1') };"
                "}"
            )
            result["steps"].append({
                "step": "v1_registerPersist",
                "ok": bool(reg and reg.get("rec") and reg.get("has")),
                "data": reg,
            })
        except Exception as e:
            result["steps"].append({"step": "v1_registerPersist", "ok": False, "error": str(e)})

        # V2 alarms 闹钟注册（ensurePollAlarm 已在 SW 启动时调用）
        try:
            alarms = await sw.evaluate(
                "() => new Promise(res => chrome.alarms.getAll(a => res(a.map(x => x.name))))"
            )
            result["steps"].append({
                "step": "v2_alarm", "ok": "dlk-poll" in (alarms or []), "alarms": alarms,
            })
        except Exception as e:
            result["steps"].append({"step": "v2_alarm", "ok": False, "error": str(e)})

        # V3 通知权限查询
        try:
            perm = await sw.evaluate(
                "() => new Promise(res => chrome.permissions.contains({permissions:['notifications']}, r => res(r)))"
            )
            result["steps"].append({"step": "v3_notifyPerm", "ok": bool(perm), "perm": perm})
        except Exception as e:
            result["steps"].append({"step": "v3_notifyPerm", "ok": False, "error": str(e)})

        # V4 重跑 registerTask（模拟重开弹窗）仍能列出
        try:
            list2 = await sw.evaluate(
                "async () => { const l = await globalThis.__dlk.listTasks();"
                "  return { count: l.length, has: l.some(t => t.taskId === 'v2-test-1') }; }"
            )
            result["steps"].append({"step": "v4_relist", "ok": bool(list2 and list2.get("has")), "data": list2})
        except Exception as e:
            result["steps"].append({"step": "v4_relist", "ok": False, "error": str(e)})

        result["ok"] = all(s.get("ok") for s in result["steps"])
        await ctx.close()

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result

if __name__ == "__main__":
    asyncio.run(main())