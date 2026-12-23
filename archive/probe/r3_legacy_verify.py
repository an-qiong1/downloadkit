# -*- coding: utf-8 -*-
"""验证「改目录布局不会导致整批重下」—— 用真实盘上文件测。

场景：用户盘上已有 54 个文件（扁平 videos/images/animated），
新索引是空的（这版才引入）。如果不管它们，首次批量会把 24 个作品
全判成「没下过」而重下。legacy_lookup 要能把它们认领回来。

用真实文件验证，不造假数据。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.batch_download import expected_basename, legacy_lookup
from downloadkit.creator_collector import WorkRef
from downloadkit.utils import get_download_subdir


def main() -> int:
    L = []
    base = Path(os.path.expanduser("~/Downloads/DownloadKit"))
    dirs = [base / c for c in ("videos", "images", "animated")]
    L.append("旧扁平目录:")
    for d in dirs:
        n = len(list(d.glob("*"))) if d.is_dir() else 0
        L.append("  %-8s %s  %d 个文件" % (d.name, "存在" if d.is_dir() else "缺失", n))
    L.append("")

    # 用真实文件名反推：把盘上文件名当作「作品标题+日期」，验证 lookup 命中
    L.append("=== 真实文件认领测试 ===")
    hits = 0
    total = 0
    for d in dirs:
        if not d.is_dir():
            continue
        for f in d.glob("*"):
            if not f.is_file():
                continue
            total += 1
            # 从文件名提取 stem（去掉扩展名与 _N / _motion_N 后缀）
            stem = f.stem
            import re
            m = re.match(r"^(.*?)\s+(\d{4}-\d{2}-\d{2})(?:_(?:motion_)?\d+)?$", stem)
            if not m:
                continue
            title, date = m.group(1), m.group(2)
            w = WorkRef(aweme_id="FAKEID", title=title,
                        create_time=f"{date}T00:00:00+08:00", kind="video")
            hit = legacy_lookup(w, [d])
            if hit is not None:
                hits += 1
                if hits <= 3:
                    L.append("  命中: %s" % f.name[:55])

    L.append("")
    L.append("可解析文件数: %d  认领命中: %d" % (total, hits))
    L.append("")

    # 反向验证：不存在的作品不应误命中
    L.append("=== 反向验证（不该误命中）===")
    ghost = WorkRef(aweme_id="9999999999999999999",
                    title="这个标题绝对不存在abcxyz",
                    create_time="2099-12-31T00:00:00+08:00")
    miss = legacy_lookup(ghost, dirs)
    L.append("  虚构作品 lookup: %s -> %s"
             % (miss, "PASS 未误命中" if miss is None else "FAIL 误命中!"))

    # 命名一致性抽查
    L.append("")
    L.append("=== 命名生成抽查 ===")
    for w in [
        WorkRef(aweme_id="1", title="很久远的存货", create_time="2026-10-10T12:00:00+08:00"),
        WorkRef(aweme_id="2", title="", create_time="2026-10-10T12:00:00+08:00"),
        WorkRef(aweme_id="3", title="标题", create_time=""),
    ]:
        L.append("  title=%-14r date=%-10s -> %s"
                 % (w.title, w.create_time[:10] or "(无)", expected_basename(w)))

    out = "\n".join(L)
    Path("scripts/probe/_legacy.txt").write_text(out, encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
