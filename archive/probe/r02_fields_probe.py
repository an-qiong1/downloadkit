# -*- coding: utf-8 -*-
"""探针：dump 一个真实 aweme_list 条目的完整字段结构。

目的：确定 WorkRef 各字段能从接口哪里取到，避免猜字段名。
只读取、不下载、不滚动超过必要。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-fields.json"
API_MARK = "/aweme/v1/web/aweme/post/"


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    captured: list[dict] = []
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
                aws = j.get("aweme_list") or []
                if aws and not captured:
                    a = aws[0]
                    # 记录第一层字段名 + 关键子结构
                    info = {
                        "top_keys": sorted(a.keys()),
                        "aweme_id": a.get("aweme_id"),
                        "desc": (a.get("desc") or "")[:60],
                        "create_time": a.get("create_time"),
                        "aweme_type": a.get("aweme_type"),
                        "media_type": a.get("media_type"),
                        "has_image_post_info": bool(a.get("image_post_info")),
                        "image_post_info_keys": (sorted((a.get("image_post_info") or {}).keys())
                                                 if a.get("image_post_info") else None),
                        "video_keys": (sorted((a.get("video") or {}).keys())
                                       if a.get("video") else None),
                        "author_keys": (sorted((a.get("author") or {}).keys())
                                        if a.get("author") else None),
                        "author_sec_uid": (a.get("author") or {}).get("sec_uid"),
                        "author_nickname": (a.get("author") or {}).get("nickname"),
                        "cover": _cover_of(a),
                        "statistics_keys": (sorted((a.get("statistics") or {}).keys())
                                            if a.get("statistics") else None),
                        "is_top": a.get("is_top"),
                        "duration": a.get("duration"),
                        "images_count": len(((a.get("images") or []))),
                    }
                    captured.append(info)
            except Exception as e:
                captured.append({"error": f"{type(e).__name__}: {e}"})

        await page.route(f"**{API_MARK}**", handler)
        print("[1] 打开主页…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(9000)

        print(f"[2] 捕获 {len(captured)} 个样本")
        OUT.write_text(json.dumps(captured, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"    已写入 {OUT}")
        return 0
    finally:
        try:
            await browser.close()
        except Exception:
            pass


def _cover_of(a: dict) -> str:
    """按优先级从几种常见位置取封面 URL。"""
    v = a.get("video") or {}
    for path in (
        (v.get("cover") or {}).get("url_list"),
        (v.get("origin_cover") or {}).get("url_list"),
        (v.get("dynamic_cover") or {}).get("url_list"),
    ):
        if path:
            return path[0]
    ipi = a.get("image_post_info") or {}
    imgs = ipi.get("images") or []
    if imgs:
        ul = (imgs[0].get("display_image") or {}).get("url_list") or []
        if ul:
            return ul[0]
    return ""


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
