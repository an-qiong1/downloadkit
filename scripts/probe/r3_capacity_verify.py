# -*- coding: utf-8 -*-
"""用真实采集结果验证容量估算是否靠谱。

拿 R3-collector-result.json 里 24 个真实作品（含 kind/duration_ms/image_count），
跑一遍估算，与「如果真下载会占多少」做对照。

真实对照基准来自本机已下载的同类文件（见 capacity_check.py 顶部注释）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.capacity_check import (
    DEFAULT_IMAGE_BYTES,
    DEFAULT_LIVE_PHOTO_BYTES,
    DEFAULT_VIDEO_BYTES_PER_SEC,
    check_capacity,
    estimate_bytes_for_work,
    estimate_total,
)
from downloadkit.creator_collector import WorkRef


def main() -> int:
    src = Path(__file__).resolve().parent / "R3-collector-result.json"
    d = json.loads(src.read_text(encoding="utf-8"))
    works_raw = d.get("works") or []

    # 从真实结果重建 WorkRef（契约字段里没有 duration/image_count，
    # 用 _diag 里的类型分布交叉，其余按 kind 估）
    works = []
    for w in works_raw:
        works.append(WorkRef(
            aweme_id=w["aweme_id"], kind=w["kind"], title=w.get("title", ""),
            create_time=w.get("create_time", ""),
        ))

    L = []
    L.append("=== 真实采集的 24 个作品 ===")
    L.append("")
    est = estimate_total(works)
    L.append("估算总计: %.2f MB" % (est.total_bytes / 1024 / 1024))
    L.append("按类型:")
    for k in est.by_kind:
        L.append("  %-11s %2d 个  %8.2f MB"
                 % (k, est.count_by_kind[k], est.by_kind[k] / 1024 / 1024))
    L.append("用兜底估算的项: %d" % est.used_fallback)
    L.append("")

    # 对照：这 24 个作品若真下载，真实体积约多少？
    # 依据本机实测：视频 127KB/s、图 0.30MB、实况 0.95MB
    real_bytes = 0
    from downloadkit.creator_collector import classify_kind
    L.append("=== 用实测单价推算「真实体积」作对照 ===")
    for w in works:
        if w.kind == "video":
            # 采集结果里没带 duration，只能按样本均值 16.7s 推算
            b = 16.7 * 127 * 1024
        elif w.kind == "note":
            b = 1 * 0.30 * 1024 * 1024   # 契约里没 image_count，按 1 张
        else:
            b = 0.95 * 1024 * 1024
        real_bytes += b
    L.append("推算真实体积: %.2f MB" % (real_bytes / 1024 / 1024))
    L.append("估算/真实 比值: %.2f"
             % (est.total_bytes / real_bytes if real_bytes else 0))
    L.append("")

    # 容量预检演示：注入不同剩余空间
    L.append("=== 容量预检（注入不同剩余空间）===")
    for free_gb in (100, 1, 0.5, 0.05):
        free = int(free_gb * 1024 ** 3)
        chk = check_capacity(
            works, "/fake/target",
            free_bytes_fn=lambda p, f=free: f,
            min_reserve=None,
        )
        L.append("  剩余 %6.2f GB -> ok=%-5s needs_confirm=%-5s"
                 % (free_gb, chk.ok, chk.needs_confirmation))
        L.append("     %s" % chk.reason)
        if chk.suggestions:
            for s in chk.suggestions:
                L.append("     · %s" % s.get("label"))

    Path("scripts/probe/_capacity.txt").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
