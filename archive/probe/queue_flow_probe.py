# -*- coding: utf-8 -*-
"""R2-8 待下载清单链路验证：
  Q1 视频页推荐流 hover 卡A → preview A → queueAdd(A)
  Q2 视频页推荐流 hover 卡B → preview B → queueAdd(B)（第二作品入列）
  Q3 重复 queueAdd(A) → 去重生效，清单仍 2 条
  Q4 跨 kind 入列：note 作品直喂 queueAdd（模拟弹层场景）→ 清单 3 条
  Q5 queueList 字段核对（awemeId/kind/title/url 齐全）
  Q6 queueDownloadAll → 逐个 queryTask 到终态
  Q7 服务端产物核对（paths 真实落盘，mp4/webp exists & bytes）
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "queue_flow_probe.json"
SVC = "http://127.0.0.1:8765"

VIDEO_URL = "https://www.douyin.com/video/7712737964660477224"   # 奶龙
NOTE_ID = "7546940404206849343"                                   # say 海~（已知 note 作品）
NOTE_URL = f"https://www.douyin.com/note/{NOTE_ID}"

PREVIEW_PRED = "d => d && d.preview && d.preview.awemeId && d.preview.kind"

# 视频页上取可见的作品锚点（排除当前作品、排除隐藏 SEO 链接、按作品 id 去重）
VISIBLE_CARDS_JS = """(currentId) => {
  const seen = new Set();
  const out = [];
  document.querySelectorAll("a[href*='/video/']").forEach(a => {
    const href = a.getAttribute('href') || '';
    if (href.includes('/' + currentId)) return;
    const id = href.replace(/.*\\/(\\d{15,20}).*/, '$1');
    if (seen.has(id)) return;
    const r = a.getBoundingClientRect();
    if (r.width < 60 || r.height < 60) return;
    if (a.offsetParent === null) return;
    seen.add(id);
    out.push({id, href, x: r.x + r.width / 2, y: r.y + r.height / 2, w: r.width, h: r.height});
  });
  return out;
}"""


async def sw_state(sw, timeout=25):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = await sw.evaluate(
            "async () => {"
            "  const tabs = await chrome.tabs.query({});"
            "  for (const t of tabs) {"
            "    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (" + PREVIEW_PRED + ") return s;"
            "    } catch (_) {}"
            "  }"
            "  return null;"
            "}"
        )
        if st:
            return st
        await asyncio.sleep(1)
    return None


async def hover_preview(sw, page, card, expect_id, label):
    """hover 一张真实卡片并等预览就绪，返回 (step_dict, preview)。"""
    await page.mouse.move(card["x"], card["y"])
    await page.wait_for_timeout(2500)
    st = await sw_state(sw, timeout=15)
    pv = (st or {}).get("preview") or {}
    return {
        "step": label, "ok": pv.get("awemeId") == expect_id,
        "expect": expect_id, "got": pv.get("awemeId"),
        "kind": pv.get("kind"), "title": (pv.get("title") or "")[:30],
        "url": pv.get("url"),
    }, pv


async def queue_add(sw, item):
    return await sw.evaluate(
        "async (item) => {"
        "  const r = await globalThis.__dlk.queueAdd(item);"
        "  return {ok: !!r, id: r && r.awemeId, kind: r && r.kind};"
        "}",
        item,
    )


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_queue_"),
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

        # ── 视频页 → 推荐流真实 hover ──
        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate(
                "() => { document.querySelectorAll('[id^=\\'login-full-panel\\'],"
                " [class*=\\'login-cover\\'], .login-guide, [class*=\\'LoginPanel\\']')"
                " .forEach(el => el.remove()); }"
            )
        except Exception:
            pass

        cur_id = VIDEO_URL.rsplit("/", 1)[-1]
        cards = await page.evaluate(VISIBLE_CARDS_JS, cur_id)
        if not cards:
            await page.evaluate(
                "() => { const el = document.querySelector('[data-e2e=\\'related-video\\']');"
                " if (el) el.scrollIntoView({block: 'center'}); }"
            )
            await page.wait_for_timeout(1500)
            cards = await page.evaluate(VISIBLE_CARDS_JS, cur_id)
        step({"step": "recCards", "ok": len(cards) >= 2, "count": len(cards),
              "sample": [(c["href"] or "")[-30:] for c in cards[:3]]})
        if len(cards) < 2:
            result["ok"] = False
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            await ctx.close()
            return

        # ── Q1 hover 卡A → 加入 ──
        id_a = cards[0]["id"]
        res_a, pv_a = await hover_preview(sw, page, cards[0], id_a, "hoverCardA")
        step(res_a)
        if res_a["ok"]:
            add_a = await queue_add(sw, {
                "awemeId": id_a, "url": f"https://www.douyin.com/video/{id_a}",
                "kind": pv_a.get("kind") or "video", "title": pv_a.get("title") or "",
            })
            step({"step": "queueAddA", "ok": add_a.get("ok") and add_a.get("id") == id_a,
                  "id": add_a.get("id")})

        # ── Q2 hover 卡B → 加入 ──
        id_b = cards[1]["id"]
        res_b, pv_b = await hover_preview(sw, page, cards[1], id_b, "hoverCardB")
        step(res_b)
        if res_b["ok"]:
            add_b = await queue_add(sw, {
                "awemeId": id_b, "url": f"https://www.douyin.com/video/{id_b}",
                "kind": pv_b.get("kind") or "video", "title": pv_b.get("title") or "",
            })
            step({"step": "queueAddB", "ok": add_b.get("ok") and add_b.get("id") == id_b,
                  "id": add_b.get("id")})

        # ── Q3 重复加入 A → 去重 ──
        await queue_add(sw, {
            "awemeId": id_a, "url": f"https://www.douyin.com/video/{id_a}",
            "kind": "video", "title": "dup A",
        })
        qlist = await sw.evaluate(
            "async () => { const arr = await globalThis.__dlk.queueList();"
            " return arr.map(x => ({awemeId: x.awemeId, kind: x.kind,"
            " title: x.title ? x.title.slice(0, 30) : '', url: x.url.slice(0, 60)})); }"
        )
        ids = [x["awemeId"] for x in qlist]
        step({"step": "dupDedup", "ok": len(qlist) == 2 and ids.count(id_a) == 1,
              "count": len(qlist), "ids": ids})

        # ── Q4 跨 kind 入列（note，模拟弹层场景）──
        add_n = await queue_add(sw, {
            "awemeId": NOTE_ID, "url": NOTE_URL, "kind": "note", "title": "say： 海~",
        })
        qlist2 = await sw.evaluate(
            "async () => { const arr = await globalThis.__dlk.queueList();"
            " return arr.map(x => ({awemeId: x.awemeId, kind: x.kind})); }"
        )
        ids2 = [x["awemeId"] for x in qlist2]
        step({"step": "queueAddNote", "ok": add_n.get("ok") and len(qlist2) == 3,
              "ids": ids2, "id_note": add_n.get("id")})

        # ── Q5 字段核对 ──
        qlist3 = await sw.evaluate(
            "async () => { const arr = await globalThis.__dlk.queueList();"
            " return arr.map(x => ({awemeId: x.awemeId, kind: x.kind,"
            " title: x.title ? x.title.slice(0, 30) : '', url: x.url.slice(0, 60)})); }"
        )
        fields_ok = all(x.get("awemeId") and x.get("url") for x in qlist3)
        step({"step": "queueFields", "ok": fields_ok, "items": qlist3})

        await page.close()

        # ── Q6 全下 ──
        dl = await sw.evaluate(
            "async () => { return await globalThis.__dlk.queueDownloadAll(); }"
        )
        ok_sub = [s for s in dl if not s.get("error")]
        err_sub = [s for s in dl if s.get("error")]
        step({"step": "downloadAll", "ok": len(ok_sub) == 3, "submitted": len(ok_sub),
              "errors": [s.get("error") for s in err_sub][:3],
              "taskIds": [s.get("taskId") for s in ok_sub],
              "awemeIds": [s.get("awemeId") for s in ok_sub]})

        # ── Q7 逐任务到终态 + 产物核对 ──
        for s in ok_sub:
            tid = s.get("taskId")
            fin = await sw.evaluate(
                "async (taskId) => {"
                "  const t0 = Date.now();"
                "  for (;;) {"
                "    const t = await globalThis.__dlk.queryTask(taskId);"
                "    if (['done','failed','cancelled','error'].includes(t.status)) return t;"
                "    if (Date.now() - t0 > 180000) return {status:'timeout', task_id: taskId};"
                "    await new Promise(r => setTimeout(r, 2500));"
                "  }"
                "}",
                tid,
            )
            # 从服务端拉原始 paths（避命令行硬编码全角引号坑）
            paths = []
            try:
                import urllib.request
                with urllib.request.urlopen(f"{SVC}/api/agent/tasks/{tid}", timeout=10) as r:
                    detail = json.loads(r.read().decode("utf-8"))
                paths = detail.get("paths") or []
            except Exception as e:
                paths = [f"FETCH_ERR:{str(e)[:80]}"]
            prod = []
            prod_ok = True
            for pth in paths:
                p = Path(pth)
                exists = p.exists()
                sz = p.stat().st_size if exists else 0
                prod_ok = prod_ok and exists and sz > 0
                prod.append({"path": str(pth)[-60:], "exists": exists, "bytes": sz})
            step({
                "step": f"task_{s.get('awemeId')}", "ok": fin.get("status") == "done" and prod_ok,
                "status": fin.get("status"), "summary": (fin.get("summary") or "")[:60],
                "errors": (fin.get("errors") or [])[:2], "prod": prod,
            })

        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())