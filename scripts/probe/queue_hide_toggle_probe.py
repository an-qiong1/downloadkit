# -*- coding: utf-8 -*-
"""问题4 回归：清单「显示/隐藏已下过」按钮必须真的切换行的显隐。

真机现象（2026-12-05）：点按钮文字会变，但清单行完全不动，
某个已下载完成的作品一直挂在列表里（点是"隐藏"也藏不掉）。

根因：renderQueueList 用 queueSignature() 做「内容没变就不重建」的短路，
而 queueSignature 里没有 hideDone → 切换 hideDone 时签名不变 →
函数在重建前 return → 行的 done-hidden 类永远不更新。

  Q1 hideDone=true 时，done 行必须带 done-hidden（display:none）
  Q2 点「隐藏已下过」→ done 行真的看不见了
  Q3 点「显示已下过」→ done 行真的又出现了
  Q4 来回切 5 次，可见行数每次都要正确（防"只对一次"）
  Q5 非 done 行任何时候都可见（不能把没下过的也藏了）
  Q6 反复 tick（数据不变）不重建 DOM，但切换 hideDone 必须重建
  Q7 空清单时按钮禁用、不报错
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "queue_hide_toggle_probe.json"

SETUP_JS = """() => {
  serviceOk = true;
  taskRows = [
    {input:'https://www.douyin.com/video/111', status:'done', createdAt: 100},
    {input:'https://www.douyin.com/video/222', status:'failed', createdAt: 200},
  ];
  queueItems = [
    {awemeId:'111', url:'https://www.douyin.com/video/111', kind:'video', title:'已下过的', cover:''},
    {awemeId:'222', url:'https://www.douyin.com/video/222', kind:'video', title:'下载失败的', cover:''},
    {awemeId:'333', url:'https://www.douyin.com/video/333', kind:'video', title:'还没下过', cover:''},
  ];
  lastQueueSig = '';
  hideDone = true;
  const tgl = document.getElementById('btnQueueToggleDone');
  tgl.textContent = '显示已下过';
  // 真实流程里 loadQueueAndRender 会按「清单是否有项」开按钮；
  // 这里直接注入数据，必须手动对齐这一步，否则按钮是灰的点不动。
  tgl.disabled = false;
  renderQueueList();
  return true;
}"""

VIS_JS = """() => {
  const list = document.getElementById('queueList');
  const rows = [...list.children].map((el) => ({
    id: el.dataset.awemeId,
    cls: el.className,
    hiddenByClass: el.classList.contains('done-hidden'),
    visible: el.offsetParent !== null || getComputedStyle(el).display !== 'none',
    status: (el.querySelector('.qs') || {}).textContent || '',
  }));
  return {rows, count: document.getElementById('queueCount').textContent,
          btn: document.getElementById('btnQueueToggleDone').textContent};
}"""


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_hide_"),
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

        ext_id = sw.url.split("/")[2]
        page = await ctx.new_page()
        await page.goto(f"chrome-extension://{ext_id}/popup.html",
                        wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_timeout(1000)
        await page.evaluate(SETUP_JS)
        await page.wait_for_timeout(200)

        # ── Q1 初始：hideDone=true → 只有 done 行被藏 ──
        v = await page.evaluate(VIS_JS)
        done_rows = [r for r in v["rows"] if r["id"] == "111"]
        other_rows = [r for r in v["rows"] if r["id"] != "111"]
        step({"step": "Q1_initialDoneHidden",
              "ok": len(v["rows"]) == 3 and done_rows and done_rows[0]["hiddenByClass"]
                    and all(not r["hiddenByClass"] for r in other_rows),
              **v})

        # ── Q2 点「隐藏已下过」（当前 hideDone=true，点一下变 false = 显示）──
        await page.click("#btnQueueToggleDone")
        await page.wait_for_timeout(200)
        v2 = await page.evaluate(VIS_JS)
        r111 = next((r for r in v2["rows"] if r["id"] == "111"), None)
        step({"step": "Q2_clickShowsDone",
              "ok": r111 is not None and not r111["hiddenByClass"]
                    and v2["btn"] == "隐藏已下过",
              **v2})

        # ── Q3 再点一次 → done 行必须重新藏起来 ──
        await page.click("#btnQueueToggleDone")
        await page.wait_for_timeout(200)
        v3 = await page.evaluate(VIS_JS)
        r111b = next((r for r in v3["rows"] if r["id"] == "111"), None)
        step({"step": "Q3_clickHidesDone",
              "ok": r111b is not None and r111b["hiddenByClass"]
                    and v3["btn"] == "显示已下过",
              **v3})

        # ── Q4 来回切 5 次，每次可见行数都要对 ──
        seq = []
        for i in range(5):
            await page.click("#btnQueueToggleDone")
            await page.wait_for_timeout(120)
            vv = await page.evaluate(VIS_JS)
            hidden = sum(1 for r in vv["rows"] if r["hiddenByClass"])
            seq.append({"btn": vv["btn"], "hidden": hidden})
        # hideDone 初始 true → 点 1 次 false(显示) → 隐藏数 0,1,0,1,0
        expect = [0, 1, 0, 1, 0]
        step({"step": "Q4_toggleFiveTimes",
              "ok": [s["hidden"] for s in seq] == expect, "seq": seq})

        # ── Q5 非 done 行任何时候都可见 ──
        v5 = await page.evaluate(VIS_JS)
        bad = [r["id"] for r in v5["rows"]
               if r["id"] != "111" and r["hiddenByClass"]]
        step({"step": "Q5_otherRowsAlwaysVisible", "ok": bad == [], "bad": bad})

        # ── Q6 数据不变连打 5 次 tick 不重建，但切 hideDone 必须重建 ──
        q6 = await page.evaluate("""() => {
          const list = document.getElementById('queueList');
          let prev = [...list.children];
          let rebuilds = 0;
          for (let i = 0; i < 5; i++) {
            renderQueueList();
            const now = [...list.children];
            const same = now.length === prev.length &&
                         now.every((el, j) => el === prev[j]);
            if (!same) rebuilds++;
            prev = now;
          }
          const beforeToggle = [...list.children];
          hideDone = !hideDone;
          renderQueueList();
          const afterToggle = [...list.children];
          const rebuilt = !(afterToggle.length === beforeToggle.length &&
                            afterToggle.every((el, j) => el === beforeToggle[j]));
          return {rebuilds, rebuilt};
        }""")
        step({"step": "Q6_sigCoversHideDone",
              "ok": q6["rebuilds"] == 0 and q6["rebuilt"], **q6})

        # ── Q7 空清单：按钮禁用且不抛错 ──
        q7 = await page.evaluate("""() => {
          queueItems = [];
          lastQueueSig = '';
          let err = '';
          try { renderQueueList(); } catch (e) { err = String(e); }
          return {err, secHidden: document.getElementById('secQueue').style.display === 'none',
                  rows: document.getElementById('queueList').children.length};
        }""")
        step({"step": "Q7_emptyQueueSafe",
              "ok": q7["err"] == "" and q7["secHidden"] and q7["rows"] == 0, **q7})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
