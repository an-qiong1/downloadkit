# -*- coding: utf-8 -*-
"""R3 服务端端到端验证：采集 -> 计划 -> 执行编排。

用真实作者、真实浏览器采集，但**不真正下载文件**（download_one 用假实现
返回占位路径），目的是验证编排链路本身：
    CreatorCollector -> plan_batch（去重+认领+预检）-> BatchRunner
并能看到「第二次执行为什么会跳过」。

真正下载文件的验证留到 R4 的 API 联调（那时才有真实的 download_one）。
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"


async def main() -> int:
    from downloadkit.batch_download import plan_batch
    from downloadkit.batch_runner import BatchRunner, RunOptions, format_summary
    from downloadkit.creator_collector import CreatorCollector
    from downloadkit.douyin_browser import DouyinBrowser
    from downloadkit.utils import get_download_subdir
    from downloadkit.work_index import WorkIndex

    L = []
    tmp = Path(os.environ.get("TEMP", ".")) / "dlk_e2e"
    tmp.mkdir(parents=True, exist_ok=True)
    db = tmp / "wi_e2e.db"
    if db.exists():
        db.unlink()
    idx = WorkIndex(str(db))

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

        # 旧目录：真实扁平目录（用于认领已存在文件）
        base = Path(os.path.expanduser("~/Downloads/DownloadKit"))
        legacy = [base / x for x in ("videos", "images", "animated")]

        L.append("")
        L.append("[2] 第一次 plan_batch（索引空）…")
        plan1 = plan_batch(coll, idx, tmp,
                           legacy_dirs=legacy,
                           free_bytes_fn=lambda p: 100 * 1024 ** 3)
        L.append("    待下载=%d 跳过已下=%d 认领旧文件=%d"
                 % (len(plan1.to_download), plan1.skipped_existing,
                    plan1.adopted_legacy))
        d1 = plan1.capacity.to_dict() if plan1.capacity else {}
        L.append("    容量预检: ok=%s 预计 %.2f GB 剩余 %.2f GB"
                 % (d1.get("ok"), d1.get("estimated_gb", 0),
                    d1.get("free_gb", 0)))

        # 假的 download_one：不真下载，只记下会下哪些
        downloaded = []

        async def fake_dl(work, task_id):
            downloaded.append(work.aweme_id)
            p = tmp / f"{work.aweme_id}.mp4"
            p.write_bytes(b"x" * 1024)
            return [str(p)]

        L.append("")
        L.append("[3] 执行（假下载，只验证编排）…")
        runner = BatchRunner(idx)
        r1 = await runner.run(plan1, fake_dl,
                              RunOptions(item_interval=0,
                                         write_manifest_file=False))
        L.append("    实际下载 %d 个" % len(downloaded))
        L.append("    " + format_summary(r1))
        L.append("    对账: %s" % ("PASS" if r1.reconcile() else "FAIL"))
        L.append("    状态分布: done=%d skipped=%d failed=%d total=%d"
                 % (r1.succeeded, r1.skipped, r1.failed, r1.total))

        L.append("")
        L.append("[4] 第二次 plan_batch（索引已有记录）…")
        downloaded.clear()
        plan2 = plan_batch(coll, idx, tmp,
                           legacy_dirs=legacy,
                           free_bytes_fn=lambda p: 100 * 1024 ** 3)
        L.append("    待下载=%d 跳过已下=%d"
                 % (len(plan2.to_download), plan2.skipped_existing))
        L.append("    -> %s" % ("PASS 全部跳过，不会重下"
                                if not plan2.to_download
                                else "FAIL 仍有 %d 个要下" % len(plan2.to_download)))

        L.append("")
        L.append("[5] 索引统计")
        st = idx.stats()
        L.append("    %s" % {k: v for k, v in st.items() if v})

        # 清理测试用的假文件（DB 不删：Windows 上 SQLite 连接未释放会
        # PermissionError，且这个临时 DB 在 TEMP 下不碍事）
        for f in tmp.glob("*.mp4"):
            try:
                f.unlink()
            except OSError:
                pass

        out = "\n".join(L)
        Path("scripts/probe/_e2e.txt").write_text(out, encoding="utf-8",
                                                   newline="\n")
        print(out)
        return 0
    finally:
        try:
            await browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
