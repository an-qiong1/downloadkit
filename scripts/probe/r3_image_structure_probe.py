# -*- coding: utf-8 -*-
"""核核实况判定：dump images 元素结构，确认 live_photo 是否误判。

疑点：classify_kind 把「images[i] 带 video 子对象」判为实况。
      如果所有图文帖的 image 都带一个 video 占位，那就是误判。
      需要看真实结构：video 子对象里有没有真的播放地址。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R3-image-structure.json"
API_MARK = "/aweme/v1/web/aweme/post/"


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    samples: list[dict] = []
    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        ctx = browser._require_ctx()
        page = await ctx.new_page()

        async def handler(route, request):
            if API_MARK not in request.url:
                await route.continue_()
                return
            try:
                resp = await route.fetch()
                body = await resp.body()
                await route.fulfill(response=resp, body=body)
                j = json.loads(body.decode("utf-8"))
                for a in (j.get("aweme_list") or []):
                    imgs = a.get("images") or []
                    if not imgs:
                        continue
                    # 取第一张图的完整结构
                    img0 = imgs[0]
                    v = img0.get("video") or {}
                    play = v.get("play_addr") or {}
                    samples.append({
                        "aweme_id": a.get("aweme_id"),
                        "images_len": len(imgs),
                        "img0_keys": sorted(img0.keys()),
                        "has_video_key": bool(v),
                        "video_keys": sorted(v.keys()) if v else [],
                        "has_play_url": bool(play.get("url_list")),
                        "play_url_count": len(play.get("url_list") or []),
                        "video_duration": v.get("duration"),
                        # 每张图是否都有 video
                        "all_have_video": all(bool((i or {}).get("video")) for i in imgs),
                    })
            except Exception as e:
                samples.append({"error": f"{type(e).__name__}: {e}"})

        await page.route(f"**{API_MARK}**", handler)
        print("[1] 打开主页…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(9000)

        L = []
        L.append("有图作品数: %d" % len(samples))
        L.append("")
        for s in samples:
            if s.get("error"):
                L.append("ERROR " + s["error"])
                continue
            L.append("%-20s imgs=%-2s has_video_key=%-5s all_have_video=%-5s "
                     "has_play_url=%-5s url_count=%s dur=%s"
                     % (s["aweme_id"], s["images_len"], s["has_video_key"],
                        s["all_have_video"], s["has_play_url"],
                        s["play_url_count"], s["video_duration"]))
        L.append("")
        # 统计
        with_v = [s for s in samples if not s.get("error") and s.get("has_video_key")]
        with_play = [s for s in with_v if s.get("has_play_url")]
        L.append("带 video 子对象的: %d / %d" % (len(with_v), len(samples)))
        L.append("其中带真实播放地址的: %d" % len(with_play))
        if samples:
            L.append("")
            L.append("首张图字段: %s" % (samples[0].get("img0_keys")))
            L.append("video 子字段: %s" % (samples[0].get("video_keys")))

        OUT.write_text(json.dumps(samples, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        Path("scripts/probe/_imgs.txt").write_text("\n".join(L), encoding="utf-8")
        print("已写入 _imgs.txt")
        return 0
    finally:
        try:
            await browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
