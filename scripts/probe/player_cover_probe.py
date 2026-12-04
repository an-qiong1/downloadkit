# -*- coding: utf-8 -*-
"""M7-① 验收：播放页预览卡真的有封面图。

链路：打开 /video/<id> → content 读到播放器作品与封面 → popup 预览卡
渲染 <img id=previewThumb> 且真实加载成功（naturalWidth > 0）。

  C1 播放页 preview.cover 非空
  C2 封面 URL 在浏览器里能真加载（naturalWidth > 0，且不是头像小图）
  C3 popup 预览卡 img 存在、未隐藏、src 与 preview.cover 一致
  C4 该 img 实际解码成功（naturalWidth > 0）
  C5 预览卡显示的是"播放页场景"（secPreview 可见）
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "player_cover_probe.json"
VIDEO_ID = "7712737964660477224"
VIDEO_URL = f"https://www.douyin.com/video/{VIDEO_ID}"


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}
    step = result["steps"].append

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_pcov_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}",
                  f"--load-extension={EXT_DIR}"],
        )
        sw = None
        deadline = time.time() + 25
        while time.time() < deadline:
            if ctx.service_workers:
                sw = ctx.service_workers[0]; break
            await asyncio.sleep(0.5)
        if sw is None:
            step({"step": "sw", "ok": False, "error": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        ext_id = sw.url.split("/")[2]

        douyin = await ctx.new_page()
        await douyin.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await douyin.wait_for_timeout(12000)
        try:
            await douyin.evaluate("() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass
        await douyin.wait_for_timeout(3000)

        # C1 preview.cover 非空
        prev = await sw.evaluate(
            "async () => { const tabs = await chrome.tabs.query({});"
            " for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "  try { const s = await chrome.tabs.sendMessage(t.id, {type:'getState'});"
            "   if (s && s.preview) return s.preview; } catch(_) {} } return null; }")
        cover = (prev or {}).get("cover", "")
        step({"step": "C1_previewHasCover",
              "ok": bool(cover) and (prev or {}).get("awemeId") == VIDEO_ID,
              "awemeId": (prev or {}).get("awemeId"),
              "coverHead": cover[:110]})

        # C2 封面能真加载 + 不是头像
        c2 = await douyin.evaluate("""async (u) => {
          return await new Promise((resolve) => {
            const img = new Image();
            img.onload = () => resolve({ok: true, w: img.naturalWidth,
                                        h: img.naturalHeight});
            img.onerror = () => resolve({ok: false, w: 0, h: 0});
            img.src = u;
            setTimeout(() => resolve({ok: false, timeout: true}), 12000);
          });
        }""", cover) if cover else {"ok": False, "why": "no cover"}
        is_avatar_like = (c2.get("w", 0) <= 120 and c2.get("h", 0) <= 120) or \
                         any(k in cover.lower() for k in ("avatar", "aweme-avatar"))
        step({"step": "C2_coverLoadsAndNotAvatar",
              "ok": c2.get("ok") is True and not is_avatar_like,
              "natural": [c2.get("w"), c2.get("h")], **c2})

        # C3/C4 打开 popup，看预览卡
        popup = await ctx.new_page()
        await popup.set_viewport_size({"width": 360, "height": 640})
        await popup.goto(f"chrome-extension://{ext_id}/popup.html",
                         wait_until="domcontentloaded", timeout=20000)
        await popup.wait_for_timeout(2500)

        # 注入当前状态（popup 拿的是 active tab，这里直接喂真实 preview）
        await popup.evaluate("""(p) => {
          serviceOk = true;
          lastState = {page:{type:'work', id: p.awemeId},
                       creator:null, preview:p, imageUrls:[]};
          queueItems = [];
          renderState(lastState);
        }""", prev or {})
        await popup.wait_for_timeout(2500)

        c34 = await popup.evaluate("""() => {
          const img = document.getElementById('previewThumb');
          const sec = document.getElementById('secPreview');
          if (!img) return {exists: false};
          return {
            exists: true,
            hidden: img.hidden,
            src: img.src,
            naturalW: img.naturalWidth,
            naturalH: img.naturalHeight,
            previewShown: sec.style.display !== 'none',
            title: document.getElementById('previewTitle').textContent,
          };
        }""")
        step({"step": "C3_popupThumbPresent",
              "ok": c34.get("exists") and not c34.get("hidden")
                    and VIDEO_ID and c34.get("src") == cover,
              **c34})
        step({"step": "C4_popupThumbDecoded",
              "ok": c34.get("naturalW", 0) > 0 and c34.get("naturalH", 0) > 0,
              "natural": [c34.get("naturalW"), c34.get("naturalH")]})
        step({"step": "C5_previewSectionShown",
              "ok": bool(c34.get("previewShown")), **c34})

        # C6 播放页标题不能退化显示成「视频作品」
        title = (prev or {}).get("title", "")
        c6 = await popup.evaluate(
            "() => document.getElementById('previewTitle').textContent")
        step({"step": "C6_previewTitleIsReal",
              "ok": bool(title) and c6 != "视频作品" and c6 != "图文作品",
              "previewTitleFromContent": title[:60],
              "shownInPopup": c6[:60]})

        await popup.screenshot(path=str(Path(__file__).resolve().parent /
                                        "player_cover_popup.png"))

        await popup.close()
        await douyin.close()
        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
