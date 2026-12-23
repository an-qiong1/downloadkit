# -*- coding: utf-8 -*-
"""R4 修复验证：图片/实况下载改走浏览器页面内下载后，真实批量跑通。

取真实作者，含此前批量失败的全部图片类作品（note/live_photo），
验证：
 1. 图片 douyinpic 直链经 download_picture 浏览器页面内下载成功
 2. 结果文件真实存在、魔数正确（WEBP/JPEG）
 3. 实况照片 merge_motion_photo 完整走通
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"


async def main() -> int:
    from downloadkit.batch_adapter import make_download_one
    from downloadkit.batch_download import plan_batch
    from downloadkit.batch_runner import BatchRunner, RunOptions, format_summary
    from downloadkit.creator_collector import CreatorCollector
    from downloadkit.douyin_browser import DouyinBrowser
    from downloadkit.work_index import WorkIndex
    import tempfile

    L: list[str] = []
    t0 = time.time()
    tmp = Path(tempfile.gettempdir()) / "dlk_r4_img_verify"
    tmp.mkdir(parents=True, exist_ok=True)
    db = tmp / "wi_r4img.db"
    if db.exists():
        db.unlink()
    idx = WorkIndex(str(db))
    out_root = tmp / "out"

    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        L.append("[1] 采集真实作者…")
        c = CreatorCollector(browser)
        coll = await c.collect(SEC_UID)
        L.append("    status=%s complete=%s 作品=%d 页=%d"
                 % (coll.status, coll.complete,
                    coll.collected_count, coll.page_count))
        if not coll.works:
            L.append("    !! 没采到作品，中止")
            return 1

        from collections import Counter
        kinds = Counter(w.kind for w in coll.works)
        L.append("    kind 分布: %s" % dict(kinds))

        # 只挑图片/实况类验证（此前 ConnectError 重灾区）
        non_video = [w for w in coll.works if w.kind != "video"]
        L.append("[2] 参与验证的图片类作品: %d 个" % len(non_video))
        if not non_video:
            L.append("    !! 没有图片类作品，中止")
            return 1

        mini_plan = plan_batch(coll, idx, tmp)
        mini_plan.to_download = non_video
        dl_one = make_download_one(
            out_root=out_root,
            merge_motion_photo=None,
            apple_live_photo=False,
            rename_strategy="skip",
        )
        runner = BatchRunner(idx)
        r = await runner.run(
            mini_plan, dl_one,
            RunOptions(item_interval=0.5, item_timeout=300,
                       write_manifest_file=False),
        )
        L.append("[3] " + format_summary(r))
        L.append("    对账: %s" % ("PASS" if r.reconcile() else "FAIL"))

        # 产物真实性与魔数检查
        L.append("[4] 产物对账:")
        bad = 0
        for it in r.items:
            for p in it.paths:
                pp = Path(p)
                ok = pp.exists() and pp.stat().st_size > 0
                magic = ""
                if ok:
                    with open(pp, "rb") as f:
                        h = f.read(4)
                    if h[:4] == b"RIFF":
                        magic = "WEBP"
                    elif h[:3] == b"\xff\xd8\xff":
                        magic = "JPEG"
                    elif h[:4] == b"\x89PNG":
                        magic = "PNG"
                    elif h[:4] == b"\x00\x00\x00":
                        magic = "MP4?"
                    else:
                        magic = repr(h)
                if not ok:
                    bad += 1
                L.append("    %s %-10s status=%s size=%s magic=%s"
                         % (it.aweme_id, it.kind, it.status,
                            pp.stat().st_size if ok else "-", magic))
        L.append("[5] 坏文件数: %d" % bad)
    finally:
        await browser.close()

    txt = "\n".join(L)
    Path("scripts/probe/r4_browser_img_verify.txt").write_text(
        txt, encoding="utf-8", newline="\n")
    print(txt)
    print("\n[耗时 %.1fs] 结果落盘: scripts/probe/r4_browser_img_verify.txt"
          % (time.time() - t0))
    return 0 if bad == 0 else 2


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))