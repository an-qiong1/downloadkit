# -*- coding: utf-8 -*-
"""M7-② 作者主页闪烁验收。

闪烁的本质是「数据没变却重建 DOM」。用 DOM 节点引用不变来判定：
  F1 连续 renderState 相同状态 5 次 → #queueList 子节点引用必须不变
  F2 连续 renderState 相同状态 5 次 → #creatorName 文本节点不重赋
  F3 背景色/尺寸属性不被反复写（style.display 只在需要时切换）
  F4 状态真的变了（清单新增一项）→ 必须重建（防"永不更新"假绿）
  F5 模拟 2s tick：30 次 renderState 相同数据，统计实际重建次数（应为 0）
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "flicker_probe.json"

SETUP_JS = """() => {
  serviceOk = true;
  taskRows = [];
  queueItems = [
    {awemeId:'111', url:'https://www.douyin.com/video/111', kind:'video', title:'作品一', cover:''},
    {awemeId:'222', url:'https://www.douyin.com/video/222', kind:'video', title:'作品二', cover:''},
  ];
  lastState = {page:{type:'creator', secUid:'SEC_TEST'},
               creator:{nickname:'测试作者', secUid:'SEC_TEST'},
               preview:null};
  lastQueueSig = '';
  lastCreatorUid = '';
  renderState(lastState);
  renderQueueList();
  return true;
}"""


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_flick_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}",
                  f"--load-extension={EXT_DIR}"],
        )
        sw = None
        deadline = time.time() + 20
        while time.time() < deadline:
            if ctx.service_workers:
                sw = ctx.service_workers[0]; break
            await asyncio.sleep(0.5)
        if sw is None:
            step({"step": "sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                           encoding="utf-8", newline="\n")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        ext_id = sw.url.split("/")[2]
        page = await ctx.new_page()
        await page.goto(f"chrome-extension://{ext_id}/popup.html",
                        wait_until="domcontentloaded", timeout=20000)
        await page.wait_for_timeout(1200)

        await page.evaluate(SETUP_JS)
        await page.wait_for_timeout(300)

        # ── F1/F2/F3 相同状态连打 5 次，DOM 引用必须不变 ──
        f1 = await page.evaluate("""() => {
          const list = document.getElementById('queueList');
          const before = [...list.children];
          const nameEl = document.getElementById('creatorName');
          const nameNode = nameEl.firstChild;   // 文本节点引用
          const nameBefore = nameEl.textContent;
          const dispBefore = document.getElementById('secQueue').style.display;
          for (let i = 0; i < 5; i++) {
            renderState(lastState);
          }
          const after = [...list.children];
          const nameNodeAfter = nameEl.firstChild;
          return {
            sameLen: before.length === after.length,
            sameRef: before.length === after.length &&
                     before.every((el, i) => el === after[i]),
            len: before.length,
            nameSame: nameEl.textContent === nameBefore,
            nameNodeSame: nameNode === nameNodeAfter,   // 文本节点没被换掉
            dispSame: document.getElementById('secQueue').style.display === dispBefore,
          };
        }""")
        step({"step": "F1_listNotRebuilt",
              "ok": f1["sameLen"] and f1["sameRef"], **f1})
        step({"step": "F2_creatorNameNotReassigned",
              "ok": f1["nameSame"] and f1["nameNodeSame"], **f1})
        step({"step": "F3_displayNotTouched", "ok": f1["dispSame"], **f1})

        # ── F5 30 次 tick 统计真实重建次数 ──
        f5 = await page.evaluate("""() => {
          const list = document.getElementById('queueList');
          let rebuilds = 0;
          let prev = [...list.children];
          for (let i = 0; i < 30; i++) {
            renderState(lastState);
            const now = [...list.children];
            const same = now.length === prev.length &&
                         now.every((el, j) => el === prev[j]);
            if (!same) rebuilds++;
            prev = now;
          }
          return {rebuilds};
        }""")
        step({"step": "F5_noRebuildOnTick", "ok": f5["rebuilds"] == 0, **f5})

        # ── F4 反向：数据变了必须重建（防假绿）──
        f4 = await page.evaluate("""() => {
          const list = document.getElementById('queueList');
          const before = [...list.children];
          queueItems = queueItems.concat([
            {awemeId:'333', url:'https://www.douyin.com/video/333',
             kind:'video', title:'作品三', cover:''}]);
          renderState(lastState);
          const after = [...list.children];
          return {grew: after.length === before.length + 1,
                  len: after.length};
        }""")
        step({"step": "F4_rebuildOnRealChange", "ok": f4["grew"], **f4})

        # ── F7 预览卡封面：同图不同签名参数不应触发 img.src 重设 ──
        f7 = await page.evaluate("""() => {
          lastState = {page:{type:'work', id:'9'},
                       creator:null,
                       preview:{awemeId:'9', kind:'video', title:'播放页作品',
                                url:'https://www.douyin.com/video/9',
                                cover:'https://p3.douyinpic.com/a/cover.jpeg?sig=AAA',
                                fromPage:'work'},
                       imageUrls:[]};
          renderState(lastState);
          const img = document.getElementById('previewThumb');
          const first = img.src;
          const shown1 = !img.hidden;
          // 同一路径、不同签名参数（模拟签名轮换）
          lastState.preview = {...lastState.preview,
            cover:'https://p3.douyinpic.com/a/cover.jpeg?sig=BBB'};
          renderState(lastState);
          const second = img.src;
          // 真换图（不同路径）→ 必须更新
          lastState.preview = {...lastState.preview,
            cover:'https://p3.douyinpic.com/b/other.jpeg'};
          renderState(lastState);
          const third = img.src;
          return {shown1, first, second, third,
                  sameAfterSigChange: first === second,
                  updatedOnRealChange: third !== second};
        }""")
        step({"step": "F7_previewThumbStable",
              "ok": f7["shown1"] and f7["sameAfterSigChange"]
                    and f7["updatedOnRealChange"], **f7})

        # ── F8 预览卡无封面时隐藏，不显示破图 ──
        f8 = await page.evaluate("""() => {
          lastState.preview = {...lastState.preview, cover:''};
          renderState(lastState);
          return {hidden: document.getElementById('previewThumb').hidden};
        }""")
        step({"step": "F8_thumbHiddenWhenNoCover", "ok": f8["hidden"], **f8})

        # ── F6 作者切换必须重置（换 secUid）──
        f6 = await page.evaluate("""() => {
          lastState = {page:{type:'creator', secUid:'SEC_OTHER'},
                       creator:{nickname:'另一个作者', secUid:'SEC_OTHER'},
                       preview:null};
          renderState(lastState);
          return {name: document.getElementById('creatorName').textContent,
                  uid: document.getElementById('creatorUid').textContent};
        }""")
        step({"step": "F6_creatorSwitchResets",
              "ok": f6["name"] == "另一个作者" and f6["uid"] == "SEC_OTHER", **f6})

        # ── F9 作者名下面那串原始 secUid 不显示、不撑破卡片（新问题 2）──
        # 真机现象：插件在「当前作者主页」名称下面显示一长串乱码并超出卡片。
        # 根因：渲染的是原始 secUid（MS4wLjABAAAA…），无换行/溢出规则。
        # 修复：节点保留但 hidden 不参与布局，并给 .item .s 加断行兜底。
        f9 = await page.evaluate("""() => {
          lastState = {page:{type:'creator', secUid:'MS4wLjABAAAAV3EXAMPLE-VERY-LONG-SEC-UID-STRING-0123456789'},
                       creator:{nickname:'测试作者', secUid:'MS4wLjABAAAAV3EXAMPLE-VERY-LONG-SEC-UID-STRING-0123456789'},
                       preview:null};
          renderState(lastState);
          const uid = document.getElementById('creatorUid');
          const cs = window.getComputedStyle(uid);
          const item = document.querySelector('#secCreators .item').getBoundingClientRect();
          const pop = document.documentElement.getBoundingClientRect();
          return {
            uidDisplay: cs.display,
            uidHasHidden: uid.hasAttribute('hidden'),
            uidVisible: uid.getBoundingClientRect().width > 0,
            itemOverflow: Math.round(item.width) > Math.round(pop.width) + 1,
            itemWidth: Math.round(item.width),
            popWidth: Math.round(pop.width),
            name: document.getElementById('creatorName').textContent,
          };
        }""")
        step({"step": "F9_secUidHiddenNoOverflow",
              "ok": (f9["uidDisplay"] == 'none' and f9["uidHasHidden"]
                     and not f9["uidVisible"] and not f9["itemOverflow"]
                     and f9["name"] == '测试作者'), **f9})

        await page.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8", newline="\n")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
