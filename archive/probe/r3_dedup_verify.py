# -*- coding: utf-8 -*-
"""用真实采集的 24 个作品验证去重索引的端到端行为。

对齐 R3 完成标准里的两条：
  · 「第二次执行全部正确跳过」
  · 「中断后续跑不重复」

不下载真实文件（只在临时目录造占位文件），验证的是索引逻辑本身。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.work_index import ST_DONE, WorkIndex


def main() -> int:
    d = json.loads(
        (Path(__file__).resolve().parent / "R3-collector-result.json")
        .read_text(encoding="utf-8"))
    works = [w["aweme_id"] for w in (d.get("works") or [])]
    L = []
    L.append("真实作品数: %d" % len(works))
    L.append("")

    tmp = Path(tempfile.mkdtemp())
    idx = WorkIndex(str(tmp / "wi.db"))

    # ---- 第 1 轮：全部待下载 ----
    todo = idx.filter_new(works)
    L.append("=== 第 1 轮 ===")
    L.append("待下载: %d（应为全部 %d）" % (len(todo), len(works)))

    success = 0
    for i, aid in enumerate(todo):
        ok, rec = idx.reserve(aid, source="batch")
        if not ok:
            L.append("  !! %s 抢不到占位（不应发生）" % aid)
            continue
        # 造一个占位文件模拟下载产物
        p = tmp / f"{aid}.mp4"
        p.write_bytes(b"x" * 1024)
        if i % 7 == 3:
            # 故意让一部分失败，验证失败项下次能重试
            idx.mark_failed(aid, "simulated network error")
        else:
            idx.mark_done(aid, [str(p)], task_id=f"t{i}")
            success += 1

    st = idx.stats()
    L.append("成功 %d，失败 %d" % (success, len(todo) - success))
    L.append("状态分布: %s" % {k: v for k, v in st.items() if v})
    L.append("")

    # ---- 第 2 轮：应只重试失败项 ----
    todo2 = idx.filter_new(works)
    L.append("=== 第 2 轮（模拟「再次执行」）===")
    L.append("待下载: %d" % len(todo2))
    expected2 = len(todo) - success
    L.append("预期: %d（只有上轮失败的）-> %s"
             % (expected2, "PASS" if len(todo2) == expected2 else "FAIL"))

    for aid in todo2:
        ok, _ = idx.reserve(aid)
        if ok:
            p = tmp / f"{aid}.mp4"
            p.write_bytes(b"y" * 1024)
            idx.mark_done(aid, [str(p)])

    # ---- 第 3 轮：应全部跳过 ----
    todo3 = idx.filter_new(works)
    L.append("")
    L.append("=== 第 3 轮（全部完成后）===")
    L.append("待下载: %d -> %s"
             % (len(todo3), "PASS 全部跳过" if not todo3 else "FAIL 仍有待下"))

    # ---- 第 4 轮：模拟产物被删，应能重下 ----
    victim = works[0]
    rec = idx.get(victim)
    Path(rec.paths[0]).unlink()
    ok, _ = idx.verify_paths(victim)
    todo4 = idx.filter_new(works)
    L.append("")
    L.append("=== 第 4 轮（模拟用户删了 1 个文件）===")
    L.append("被删作品 %s 校验: %s" % (victim, "失效(正确)" if not ok else "失败"))
    L.append("待下载: %d（应为 1）-> %s"
             % (len(todo4), "PASS" if len(todo4) == 1 else "FAIL"))
    L.append("重下的正是被删那个: %s"
             % ("PASS" if todo4 == [victim] else "FAIL"))

    # ---- 第 5 轮：并发重复点击 ----
    L.append("")
    L.append("=== 第 5 轮（同一作品并发点两次下载）===")
    idx.mark_missing(victim, "test")
    ok_a, _ = idx.reserve(victim, source="plugin")
    ok_b, rec_b = idx.reserve(victim, source="ai")
    L.append("第一次抢到: %s  第二次抢到: %s" % (ok_a, ok_b))
    L.append("结论: %s" % ("PASS 只有一个真正下载"
                           if ok_a and not ok_b else "FAIL"))

    out = "\n".join(L)
    Path("scripts/probe/_dedup.txt").write_text(out, encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
