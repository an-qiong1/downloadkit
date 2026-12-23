# -*- coding: utf-8 -*-
"""R4 联调前置验证 v2：区分视频/图文两条链路分别实测。

v1 结论：前 2 个作品恰好都是非视频（1 图 + 1 实况），走 httpx 直连全
ConnectError；视频链路（browser.download 页面内 XHR）尚未实测。

本脚本：
  A. 采集真实作者，按 kind 分组
  B. 选第一个 kind=video 的作品，走 make_download_one + BatchRunner
     真实下载，验证能出文件（含对账）
  C. 对图文/实况作品打印图片 URL 形态，并用 httpx 手动 GET 前 8 字节，
     记录错误详情，定位 ConnectError 根因
  D. 全部产物落在 TEMP，不碰真实下载目录
"""
from __future__ import annotations

import asyncio
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"


async def probe_httpx(url: str, tag: str) -> str:
    """用 httpx 直连图片 URL，返回探测结果（不下载全量）。"""
    import httpx
    try:
        headers = {
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/126.0.0.0 Safari/537.36"),
            "Referer": "https://www.douyin.com/",
        }
        async with httpx.AsyncClient(timeout=15, follow_redirects=True,
                                     headers=headers, trust_env=False) as c:
            r = await c.get(url)
            body = r.content[:16]
            return (f"[{tag}] HTTP {r.status_code} len={len(r.content)} "
                    f"head={body!r}")
    except Exception as e:
        return f"[{tag}] FAIL {type(e).__name__}: {str(e)[:200]}"


async def main() -> int:
    from downloadkit.batch_adapter import make_download_one
    from downloadkit.batch_download import plan_batch
    from downloadkit.batch_runner import BatchRunner, RunOptions, format_summary
    from downloadkit.creator_collector import CreatorCollector
    from downloadkit.douyin_browser import DouyinBrowser
    from downloadkit.work_index import WorkIndex

    L = []
    t0 = time.time()
    tmp = Path(os.environ.get("TEMP", ".")) / "dlk_r4_verify2"
    tmp.mkdir(parents=True, exist_ok=True)
    db = tmp / "wi_r4v2.db"
    if db.exists():
        db.unlink()
    idx = WorkIndex(str(db))
    out_root = tmp / "out"          # 验证产物只进临时目录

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

        plan = plan_batch(coll, idx, tmp)   # 不传 free_bytes_fn -> 真实磁盘
        L.append("[2] plan_batch: 待下载=%d 跳过=%d 认领=%d ok=%s"
                 % (len(plan.to_download), plan.skipped_existing,
                    plan.adopted_legacy, plan.ok))

        video_works = [w for w in plan.to_download if w.kind == "video"]
        note_works = [w for w in plan.to_download if w.kind != "video"]

        # ---- B. 视频链路真实下载 ----
        L.append("")
        L.append("[B] 视频链路：第一个 video 作品真实下载…")
        if not video_works:
            L.append("    !! 采集结果里没有 video 作品，跳过")
        else:
            vw = video_works[0]
            L.append("    作品 %s (%s)" % (vw.aweme_id, vw.title[:30]))
            mini_plan = plan_batch(coll, idx, tmp)
            mini_plan.to_download = [vw]
            dl_one = make_download_one(
                out_root=out_root,
                merge_motion_photo=None,
                apple_live_photo=False,
                rename_strategy="skip",
            )
            runner = BatchRunner(idx)
            r = await runner.run(
                mini_plan, dl_one,
                RunOptions(item_interval=0, item_timeout=300,
                           write_manifest_file=False),
            )
            L.append("    " + format_summary(r))
            L.append("    对账: %s" % ("PASS" if r.reconcile() else "FAIL"))
            real = []
            for it in r.items:
                for p in it.paths:
                    pp = Path(p)
                    real.append((it.aweme_id, str(pp), pp.exists(),
                                 pp.stat().st_size if pp.exists() else 0))
            for aid, p, ex, sz in real:
                L.append("    -> %s exists=%s size=%d %s" % (aid, ex, sz, p))
            if r.items and all(Path(p).exists() and Path(p).stat().st_size > 0
                               for it in r.items for p in it.paths):
                L.append("    [B] PASS 视频链路真实出文件")
            else:
                L.append("    [B] FAIL 视频链路未产出有效文件")

        # ---- C. 图文/实况链路探根因 ----
        L.append("")
        L.append("[C] 图文/实况链路：探测图片 URL 与 httpx 直连…")
        from downloadkit import douyin
        for w in note_works[:3]:
            L.append("    作品 %s kind=%s" % (w.aweme_id, w.kind))
            try:
                content = await douyin.fetch_content(w.url)
                L.append("      backend=%s type=%s 图=%d 实况对=%d"
                         % (getattr(content, "backend", "legacy"),
                            content.content_type.value
                            if content.content_type else "?",
                            len(content.images or []),
                            len(content.motion_photo_pairs or [])))
                for i, img in enumerate((content.images or [])[:2]):
                    L.append("      img[%d].url=%s" % (i, (img.url or "")[:140]))
                    if img.url:
                        L.append("      " + await probe_httpx(img.url,
                                                              f"img{i}"))
                for i, pr in enumerate((content.motion_photo_pairs or [])[:1]):
                    L.append("      pair[%d].video=%s"
                             % (i, (pr.video.url or "")[:140]))
                    if pr.video.url:
                        L.append("      "
                                 + await probe_httpx(pr.video.url,
                                                      f"pair{i}v"))
            except Exception as e:
                L.append("      fetch 失败: %s: %s"
                         % (type(e).__name__, str(e)[:160]))

        out = "\n".join(L)
        out_file = Path("scripts/probe/r4_download_one_verify.txt")
        out_file.write_text(out, encoding="utf-8", newline="\n")
        print(out)
        print("\n[耗时 %.1fs] 结果落盘: %s" % (time.time() - t0, out_file))
        return 0
    finally:
        try:
            await browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))