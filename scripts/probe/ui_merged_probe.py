# -*- coding: utf-8 -*-
"""M5 界面重构验收（v0.4.0）
  校验用户五条需求在 popup 上真的落地：
  U1 header 左上角是 <img src="icons/icon128.png">，不再是蓝紫渐变色块
  U2 清单区没有「全部下载」按钮（#btnQueueAll 不存在）
  U3 清单每项都有独立「下载」按钮（.qdl），且互相独立不串台
  U4 单项下载轮询按 taskId 独立（两个任务同时轮询，停一个不影响另一个）
  U5 预览区「加入待下载」按钮存在，已在列表时变「已加入」且禁用
  U6 内容不变不重建 DOM（#queueList 子节点引用在两次渲染间相同）
  U7 服务未连接时下载按钮禁用（applyServiceGate）
纯前端：不需要抖音页面，不需要真服务；渲染函数直接从弹窗上下文调。
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "ui_merged_probe.json"


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "version": "v0.4.0 M5", "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_ui_"),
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

        ext_id = sw.url.split("/")[2]
        page = await ctx.new_page()
        await page.goto(f"chrome-extension://{ext_id}/popup.html",
                        wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_timeout(1200)

        # ── U1 header 图标 ──
        u1 = await page.evaluate("""() => {
          const el = document.querySelector('header .logo');
          if (!el) return {ok: false, why: '没找到 header .logo'};
          const isImg = el.tagName === 'IMG';
          return {ok: isImg && (el.getAttribute('src')||'').includes('icon128'),
                  tag: el.tagName, src: el.getAttribute('src'),
                  inlineBg: el.getAttribute('style') || ''};
        }""")
        step({"step": "U1_headerIcon", **u1})

        # ── U2 无「全部下载」按钮 ──
        u2 = await page.evaluate("""() => ({
          hasBtn: !!document.getElementById('btnQueueAll'),
          secQueueText: (document.getElementById('secQueue')||{}).innerText || '',
        })""")
        step({"step": "U2_noDownloadAll",
              "ok": (not u2["hasBtn"]) and ("全部下载" not in u2["secQueueText"]),
              **u2})

        # ── U3 每项有独立下载按钮 ──
        u3 = await page.evaluate("""() => {
          queueItems = [
            {awemeId:'1', url:'https://www.douyin.com/video/1', kind:'video', title:'视频甲', cover:''},
            {awemeId:'2', url:'https://www.douyin.com/video/2', kind:'video', title:'视频乙', cover:''},
            {awemeId:'3', url:'https://www.douyin.com/note/3', kind:'note', title:'图文丙', cover:''},
          ];
          taskRows = [];
          document.getElementById('secQueue').style.display = '';
          renderQueueList();
          const rows = [...document.querySelectorAll('#queueList .qitem')].map(el => ({
            id: el.dataset.awemeId,
            hasDl: !!el.querySelector('.qdl'),
            hasRm: !!el.querySelector('.qrm'),
            dlText: (el.querySelector('.qdl')||{}).textContent || '',
          }));
          return {rows, count: rows.length};
        }""")
        ok3 = (u3["count"] == 3 and all(r["hasDl"] and r["hasRm"] for r in u3["rows"])
               and all(r["dlText"] == "下载" for r in u3["rows"]))
        step({"step": "U3_perItemDownload", "ok": ok3, **u3})

        # ── U6 内容不变不重建（引用相等）──
        u6 = await page.evaluate("""() => {
          const list = document.getElementById('queueList');
          const before = [...list.children];
          renderQueueList();   // 数据没变，应命中签名相同直接返回
          const after = [...list.children];
          return {sameLen: before.length === after.length,
                  sameRef: before.length === after.length &&
                           before.every((el, i) => el === after[i]),
                  len: before.length};
        }""")
        step({"step": "U6_noRebuild", "ok": u6["sameLen"] and u6["sameRef"], **u6})

        # ── U6b 内容变了要重建（反向断言，防止签名永不变导致列表不更新）──
        u6b = await page.evaluate("""() => {
          const list = document.getElementById('queueList');
          const before = [...list.children];
          queueItems = queueItems.concat([
            {awemeId:'4', url:'u4', kind:'video', title:'新加的视频', cover:''}]);
          renderQueueList();
          const after = [...list.children];
          return {grew: after.length === before.length + 1, len: after.length};
        }""")
        step({"step": "U6b_rebuildOnChange", "ok": u6b["grew"], **u6b})

        # ── U4 轮询按 taskId 独立：两个任务都在轮询，停一个另一个还在 ──
        u4 = await page.evaluate("""() => {
          // 用假 startPoll 依赖：直接看 pollTimers 表行为
          stopPoll();
          const seen = [];
          const fake = (id) => setInterval(() => seen.push(id), 99999);
          pollTimers.set('T1', fake('T1'));
          pollTimers.set('T2', fake('T2'));
          const twoAlive = pollTimers.size === 2;
          stopPoll('T1');
          const one = pollTimers.size === 1 && pollTimers.has('T2');
          stopPoll('T1');   // 再停一次不该误删 T2
          const stillOne = pollTimers.size === 1 && pollTimers.has('T2');
          stopPoll();
          return {twoAlive, one, stillOne, finalSize: pollTimers.size};
        }""")
        step({"step": "U4_independentPoll",
              "ok": u4["twoAlive"] and u4["one"] and u4["stillOne"]
                    and u4["finalSize"] == 0, **u4})

        # ── U5 预览区「加入待下载」按钮 ──
        u5 = await page.evaluate("""() => {
          const btn = document.getElementById('btnQueuePreview');
          if (!btn) return {ok:false, why:'没有 btnQueuePreview'};
          lastState = {page:{type:'work', id:'9'},
                       preview:{awemeId:'9', kind:'video', title:'正在看的视频',
                                url:'https://www.douyin.com/video/9', fromPage:'player'}};
          queueItems = [];
          renderState(lastState);
          const before = {text: btn.textContent, disabled: btn.disabled,
                          secShown: document.getElementById('secPreview').style.display !== 'none'};
          // 模拟「已加入」
          queueItems = [{awemeId:'9', url:'u', kind:'video', title:'正在看的视频'}];
          renderState(lastState);
          const after = {text: btn.textContent, disabled: btn.disabled};
          return {before, after};
        }""")
        ok5 = (u5["before"]["secShown"] and u5["before"]["text"] == "加入待下载"
               and not u5["before"]["disabled"]
               and u5["after"]["text"] == "已加入" and u5["after"]["disabled"])
        step({"step": "U5_addToQueueBtn", "ok": ok5, **u5})

        # ── U5b 主页场景预览区不出现（悬停结果直接进列表，R2）──
        u5b = await page.evaluate("""() => {
          lastState = {page:{type:'creator', secUid:'SEC_X'},
                       preview:{awemeId:'8', kind:'video', title:'主页悬停的视频',
                                fromPage:'creator'}};
          queueItems = [];
          renderState(lastState);
          return {secPreviewShown:
                    document.getElementById('secPreview').style.display !== 'none'};
        }""")
        step({"step": "U5b_creatorNoPreviewCard",
              "ok": not u5b["secPreviewShown"], **u5b})

        # ── U7 服务未连接 → 下载按钮禁用 ──
        u7 = await page.evaluate("""() => {
          lastState = {page:{type:'creator', secUid:'SEC_X'},
                       preview:{awemeId:'10', kind:'video', title:'视频',
                                fromPage:'player'}};
          queueItems = [{awemeId:'11', url:'u11', kind:'video', title:'视频'}];
          serviceOk = false;
          renderState(lastState);
          renderQueueList();
          applyServiceGate();
          const r = {
            batch: document.getElementById('btnBatch').disabled,
            previewDl: document.getElementById('btnDownload').disabled,
            itemDl: [...document.querySelectorAll('#queueList .qdl')]
                      .every(b => b.disabled),
          };
          // 服务连上后应恢复
          serviceOk = true;
          applyServiceGate();
          renderQueueList();
          r.batchAfter = document.getElementById('btnBatch').disabled;
          r.previewAfter = document.getElementById('btnDownload').disabled;
          r.itemAfter = [...document.querySelectorAll('#queueList .qdl')]
                          .every(b => b.disabled);
          return r;
        }""")
        ok7 = (u7["batch"] and u7["previewDl"] and u7["itemDl"]
               and not u7["batchAfter"] and not u7["previewAfter"]
               and not u7["itemAfter"])
        step({"step": "U7_serviceGate", "ok": ok7, **u7})

        # ── U8 版本号 ──
        u8 = await page.evaluate("""() => ({
          footer: (document.getElementById('footerText')||{}).textContent || '',
          manifest: chrome.runtime.getManifest().version,
        })""")
        # 版本号不写死具体值：只断言 footer 与 manifest 一致，且不是旧的 0.3.0
        ver = u8["manifest"]
        step({"step": "U8_version",
              "ok": (ver in u8["footer"]) and ver != "0.3.0", **u8})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
