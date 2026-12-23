# -*- coding: utf-8 -*-
"""探针：把该作者全部作品的类型判定依据统计清楚。

为 WorkRef 的 kind 字段确定判定规则，避免猜。
检查每个作品：aweme_type / media_type / images / image_post_info /
video.play_addr / duration 的组合关系。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-kinds.json"
API_MARK = "/aweme/v1/web/aweme/post/"


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    rows: list[dict] = []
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
                    images = a.get("images") or []
                    ipi = a.get("image_post_info") or {}
                    v = a.get("video") or {}
                    play = (v.get("play_addr") or {})
                    rows.append({
                        "aweme_id": a.get("aweme_id"),
                        "aweme_type": a.get("aweme_type"),
                        "media_type": a.get("media_type"),
                        "images_len": len(images),
                        "ipi_present": bool(ipi),
                        "ipi_images_len": len(ipi.get("images") or []),
                        "has_play_addr": bool(play.get("url_list")),
                        "video_duration": v.get("duration") or a.get("duration"),
                        "desc_len": len((a.get("desc") or "")),
                        "is_top": a.get("is_top"),
                        "create_time": a.get("create_time"),
                    })
            except Exception as e:
                rows.append({"error": f"{type(e).__name__}: {e}"})

        await page.route(f"**{API_MARK}**", handler)
        print("[1] 打开主页…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(9000)
        print(f"[2] 共 {len(rows)} 个作品")

        # 按 (aweme_type, media_type, 有无images, 有无play_addr) 分桶
        buckets: dict[tuple, int] = {}
        for r in rows:
            if r.get("error"):
                continue
            key = (r.get("aweme_type"), r.get("media_type"),
                   r.get("images_len", 0) > 0, r.get("has_play_addr"))
            buckets[key] = buckets.get(key, 0) + 1

        L = []
        L.append("作品总数: %d" % len(rows))
        L.append("")
        L.append("分桶 (aweme_type, media_type, 有images, 有play_addr) -> 数量:")
        for k, n in sorted(buckets.items(), key=lambda x: -x[1]):
            L.append("  %-45s %d" % (str(k), n))
        L.append("")
        L.append("明细:")
        for r in rows:
            if r.get("error"):
                L.append("  ERROR %s" % r["error"])
                continue
            L.append("  %s type=%-4s mtype=%-4s imgs=%-2s ipi=%-5s play=%-5s dur=%-8s top=%s"
                     % (r.get("aweme_id"), r.get("aweme_type"), r.get("media_type"),
                        r.get("images_len"), r.get("ipi_present"),
                        r.get("has_play_addr"), r.get("video_duration"),
                        r.get("is_top")))
        OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        Path("scripts/probe/_kinds.txt").write_text("\n".join(L), encoding="utf-8")
        print("已写入 _kinds.txt / R0-2-kinds.json")
        return 0
    finally:
        try:
            await browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
