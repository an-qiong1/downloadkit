# -*- coding: utf-8 -*-
"""弹层(modal)真下载链路验证（R2-7 收尾）：
  M1 视频弹层：开 /jingxuan?modal_id=<视频id> → 等 preview → submitDownload(preview.url)
     期望 kind=video、URL 含 /video/、任务 done、产物存在且是 mp4
  M2 图文弹层：开 /jingxuan?modal_id=<note id> → 等 preview → submitDownload(preview.url)
     期望 kind=note、URL 含 /note/、任务 done、产物存在（图片组/合并产物）
  产物路径/summary 落盘，报告后人工核对。真下载，产物进服务端默认保存目录。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "modal_download_probe.json"

VIDEO_ID = "7712737964660477224"   # 奶龙视频
NOTE_ID = "7546940404206849343"    # say 海~ 图文

CLEAN = (
    "() => { document.querySelectorAll('[id^=\\\"login-full-panel\\\"],"
    " [class*=\\\"login-cover\\\"], .login-guide, [class*=\\\"LoginPanel\\\"]')"
    " .forEach(el => el.remove()); }"
)

# 等弹层 preview 出现（syncAutoPreview + refreshModalMeta 在 2s tick 内收敛）
async def wait_preview(sw, timeout_ms=20000):
    t0 = asyncio.get_event_loop().time()
    while True:
        st = await sw.evaluate(
            "async () => {"
            "  const tabs = await chrome.tabs.query({});"
            "  for (const t of tabs) {"
            "    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (s && s.preview) return {url: t.url, preview: s.preview};"
            "    } catch (_) {}"
            "  }"
            "  return null;"
            "}"
        )
        if st:
            return st
        if (asyncio.get_event_loop().time() - t0) * 1000 > timeout_ms:
            return None
        await asyncio.sleep(1.5)


async def submit_and_wait(sw, url, label, res_key, timeout_ms=180000):
    """提交 download 并轮询任务到终态。返回 {status, kind, summary, errors}"""
    try:
        dl = await sw.evaluate(
            """async (url) => {
              const task = await globalThis.__dlk.submitDownload(url, {skip_existing: true});
              const t0 = Date.now();
              for (;;) {
                const t = await globalThis.__dlk.queryTask(task.task_id);
                if (['done','failed','cancelled','error'].includes(t.status)) return t;
                if (Date.now() - t0 > 180000) return {status:'timeout', task_id: task.task_id};
                await new Promise(r => setTimeout(r, 2500));
              }
            }""",
            url,
        )
        out = {
            "url": url,
            "status": (dl or {}).get("status"),
            "kind": (dl or {}).get("kind"),
            "summary": (dl or {}).get("summary"),
            "errors": (dl or {}).get("errors"),
            "taskId": (dl or {}).get("task_id"),
            "paths": (dl or {}).get("paths") or [],
        }
        OUT_holder[res_key] = out
        return out
    except Exception as e:
        OUT_holder[res_key] = {"url": url, "error": str(e)[:300]}
        return OUT_holder[res_key]


OUT_holder = {}


def check_prod(out):
    """产物路径：服务端放在顶层 `paths`（done 时），summary 为空是常态。"""
    paths = []
    if not isinstance(out, dict):
        return paths
    for key in ("paths", "outputDirs"):
        v = out.get(key)
        if isinstance(v, list):
            paths.extend(p for p in v if isinstance(p, str) and p)
    s = out.get("summary") or {}
    if isinstance(s, dict):
        for k in ("paths", "outputDirs", "files", "items", "saved", "results"):
            v = s.get(k)
            if isinstance(v, list):
                for it in v:
                    if isinstance(it, str):
                        paths.append(it)
                    elif isinstance(it, dict):
                        for kk in ("path", "file", "fileName", "savedPath", "out"):
                            if it.get(kk):
                                paths.append(it[kk])
    return paths


async def main():
    from playwright.async_api import async_playwright
    global OUT_holder
    res = {"videoId": VIDEO_ID, "noteId": NOTE_ID}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_dlmodal_"),
            channel="msedge", headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )
        sw = None
        for _ in range(40):
            if ctx.service_workers:
                sw = ctx.service_workers[0]
                break
            await asyncio.sleep(0.5)
        res["sw"] = bool(sw)

        # ── M1 视频弹层 ──
        p1 = await ctx.new_page()
        await p1.goto(f"https://www.douyin.com/jingxuan?modal_id={VIDEO_ID}",
                      wait_until="domcontentloaded", timeout=45000)
        await p1.wait_for_timeout(9000)
        try:
            await p1.evaluate(CLEAN)
        except Exception:
            pass
        got = await wait_preview(sw)
        pv = (got or {}).get("preview") or {}
        res["m1_videoModal"] = {
            "preview": {k: pv.get(k) for k in ("awemeId", "kind", "url", "title", "fromPage")},
            "pageUrl": (got or {}).get("url"),
        }
        if pv.get("url"):
            dl = await submit_and_wait(sw, pv["url"], "m1", "m1_download")
            res["m1_download"] = dl
            res["m1_prod"] = check_prod(dl)
        await p1.close()

        # ── M2 图文弹层 ──
        p2 = await ctx.new_page()
        await p2.goto(f"https://www.douyin.com/jingxuan?modal_id={NOTE_ID}",
                      wait_until="domcontentloaded", timeout=45000)
        await p2.wait_for_timeout(9000)
        try:
            await p2.evaluate(CLEAN)
        except Exception:
            pass
        got2 = await wait_preview(sw)
        pv2 = (got2 or {}).get("preview") or {}
        res["m2_noteModal"] = {
            "preview": {k: pv2.get(k) for k in ("awemeId", "kind", "url", "title", "fromPage")},
            "pageUrl": (got2 or {}).get("url"),
        }
        if pv2.get("url"):
            dl2 = await submit_and_wait(sw, pv2["url"], "m2", "m2_download")
            res["m2_download"] = dl2
            res["m2_prod"] = check_prod(dl2)
        await p2.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    # 摘要（ASCII 化避免 GBK 崩）
    for k in ("m1_videoModal", "m1_download", "m1_prod", "m2_noteModal", "m2_download", "m2_prod"):
        v = res.get(k)
        print(k, "=>", json.dumps(v, ensure_ascii=True, default=str)[:600], flush=True)


if __name__ == "__main__":
    asyncio.run(main())