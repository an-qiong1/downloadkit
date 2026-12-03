# -*- coding: utf-8 -*-
"""R4 单作品图文 fallback 验证：/video/{id} 形态的图文作品，resolve_stream 失败后
应回退按图文解析并走浏览器图片下载成功。"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

CASES = [
    # 失败过的图文
    ("https://www.douyin.com/video/7709011854656078513", "note"),
    ("https://www.douyin.com/video/7706153195479422437", "live_photo(实况)"),
]


async def main() -> int:
    from downloadkit.douyin import fetch_content, download_content
    from downloadkit.douyin_browser import DouyinBrowser
    import tempfile

    # 独立浏览器实例（旧 exe 已停，profile 释放）
    from downloadkit import douyin
    assert douyin._browser_instance is None, "应无残留浏览器实例"

    out_root = Path(tempfile.gettempdir()) / "dlk_r4_single_verify"
    out_root.mkdir(parents=True, exist_ok=True)
    results = []
    for url, label in CASES:
        print(f"\n=== {label}: {url}")
        try:
            content = await fetch_content(url)
            print(f"  解析: backend={content.backend} "
                  f"type={content.content_type}"
                  f" 图={len(content.images)} 实况对={len(content.motion_photo_pairs)}")
            out_dir = out_root / label.split("(")[0]
            files = await download_content(
                content, out_dir,
                task_id=None,
                merge_motion_photo=True,
                apple_live_photo=False,
                rename_strategy="skip",
            )
            paths = [str(p) for p in files]
            print(f"  下载 OK: {len(paths)} 个文件")
            for p in paths:
                pp = Path(p)
                with open(pp, "rb") as f:
                    head = f.read(4)
                magic = ("WEBP" if head[:4] == b"RIFF"
                         else "JPEG" if head[:3] == b"\xff\xd8\xff"
                         else "PNG" if head[:4] == b"\x89PNG"
                         else repr(head))
                print(f"    {pp.name}  {pp.stat().st_size}B  {magic}")
            results.append({"url": url, "ok": True, "files": paths})
        except Exception as e:
            print(f"  FAIL: {type(e).__name__}: {e}")
            results.append({"url": url, "ok": False, "error": str(e)})

    out = Path("scripts/probe/r4_single_verify.json")
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2),
                   encoding="utf-8", newline="\n")
    ok_count = sum(1 for r in results if r["ok"])
    print(f"\n结果: {ok_count}/{len(results)} 成功")
    return 0 if ok_count == len(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))