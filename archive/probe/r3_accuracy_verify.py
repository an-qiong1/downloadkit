# -*- coding: utf-8 -*-
"""用带 duration_ms/image_count 的真实数据验证估算准确度。

对照基准（本机 ffprobe/stat 实测）：
  视频 127 KB/s（实测 109~127）；图 0.30 MB/张；实况 0.95 MB（含短视频）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.capacity_check import estimate_total
from downloadkit.creator_collector import WorkRef

# 实测单价（对照用，不参与估算）
REAL_VIDEO_KBPS = 127
REAL_IMAGE_MB = 0.30
REAL_LIVE_MB = 0.95


def main() -> int:
    d = json.loads(
        (Path(__file__).resolve().parent / "R3-collector-result.json")
        .read_text(encoding="utf-8"))
    persist = d.get("_persist") or []
    works = [WorkRef.from_persist_dict(x) for x in persist]

    est = estimate_total(works)
    real = 0.0
    for w in works:
        if w.kind == "video":
            real += (w.duration_ms / 1000) * REAL_VIDEO_KBPS / 1024
        elif w.kind == "note":
            real += max(1, w.image_count) * REAL_IMAGE_MB
        elif w.kind == "live_photo":
            real += REAL_LIVE_MB + max(0, w.image_count - 1) * REAL_IMAGE_MB
        else:
            real += 4.0

    L = []
    L.append("=== 估算 vs 实测对照（24 个真实作品）===")
    L.append("作品数        : %d" % len(works))
    L.append("估算总量      : %.2f MB" % est.total_gb * 1 if False else
             "估算总量      : %.2f MB" % (est.total_bytes / 1024 / 1024))
    L.append("实测推算总量  : %.2f MB" % real)
    ratio = (est.total_bytes / 1024 / 1024) / real if real else 0
    L.append("估算/实测     : %.2f" % ratio)
    L.append("走兜底的项数  : %d" % est.used_fallback)
    L.append("")
    L.append("按类型:")
    for k in sorted(est.by_kind):
        L.append("  %-11s %2d 个  估算 %8.2f MB"
                 % (k, est.count_by_kind[k], est.by_kind[k] / 1024 / 1024))
    L.append("")
    if 0.7 <= ratio <= 1.5:
        L.append("判定: 估算在合理区间（0.7~1.5）")
    elif ratio > 1.5:
        L.append("判定: 偏保守（高估），可接受但可以再调准")
    else:
        L.append("判定: 低估！有写满盘风险，必须调高参数")

    Path("scripts/probe/_accuracy.txt").write_text("\n".join(L), encoding="utf-8")
    print("\n".join(L))
    return 0


if __name__ == "__main__":
    sys.exit(main())
