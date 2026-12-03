# -*- coding: utf-8 -*-
"""R2-9 清单项下载状态显示验证（纯前端渲染）：
  S1 构造任务表：done / running / failed / 无记录 四种情形
  S2 调 renderQueueList() 渲染清单
  S3 读每条 .qs 标签文本与 class，断言四态正确
  S4 断言「全部下载」按钮文案=待下数量、全下过则禁用
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "queue_status_probe.json"


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_qstat_"),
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
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        # 从 SW url 解析扩展 id
        ext_id = sw.url.split("/")[2]
        popup_url = f"chrome-extension://{ext_id}/popup.html"
        page = await ctx.new_page()
        await page.goto(popup_url, wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_timeout(1500)

        # 注入模拟数据并渲染：done / running / failed / 未下载
        setup = await page.evaluate("""() => {
          taskRows = [
            {input: 'url_done', status: 'done', createdAt: 1},
            {input: 'url_running', status: 'running', createdAt: 2},
            {input: 'url_failed', status: 'failed', createdAt: 3},
          ];
          queueItems = [
            {awemeId: '1', url: 'url_done', kind: 'video', title: '已下的视频'},
            {awemeId: '2', url: 'url_running', kind: 'video', title: '正在下的'},
            {awemeId: '3', url: 'url_failed', kind: 'note', title: '下失败的图文'},
            {awemeId: '4', url: 'url_none', kind: 'video', title: '还没下的'},
          ];
          document.getElementById('secQueue').style.display = '';
          renderQueueList();
          const rows = [...document.querySelectorAll('#queueList .qitem')].map(el => ({
            cls: el.querySelector('.qs').className,
            label: el.querySelector('.qs').textContent,
          }));
          const btn = document.getElementById('btnQueueAll');
          return {rows, btnText: btn.textContent, btnDisabled: btn.disabled};
        }""")

        rows = setup.get("rows", [])
        expect = [("done", "已下过 ✓"), ("running", "下载中"),
                  ("failed", "下载失败"), ("none", "未下载")]
        ok_rows = len(rows) == 4 and all(
            rows[i]["label"] == expect[i][1] and expect[i][0] in rows[i]["cls"]
            for i in range(4)
        )
        step({"step": "statusLabels", "ok": ok_rows, "rows": rows, "expect": expect})

        # 待下数量 = failed + none = 2 → 按钮文案「全部下载 (2)」且启用
        ok_btn = setup.get("btnText") == "全部下载 (2)" and not setup.get("btnDisabled")
        step({"step": "allBtnPending", "ok": ok_btn,
              "text": setup.get("btnText"), "disabled": setup.get("btnDisabled")})

        # 全部改成已下过 → 按钮「都下过了」且禁用
        setup2 = await page.evaluate("""() => {
          queueItems = queueItems.map(x => ({...x, url: 'url_done'}));
          renderQueueList();
          const btn = document.getElementById('btnQueueAll');
          return {btnText: btn.textContent, btnDisabled: btn.disabled};
        }""")
        ok_btn2 = setup2.get("btnText") == "都下过了" and setup2.get("btnDisabled")
        step({"step": "allBtnDone", "ok": ok_btn2,
              "text": setup2.get("btnText"), "disabled": setup2.get("btnDisabled")})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
