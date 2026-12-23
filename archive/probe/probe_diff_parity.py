"""对照探针：确认 downloadkit/library_diff.py 与脚本里原实现的差集口径完全一致。

原实现（scripts/playlist_library_sync.py / netease_account_sync.py）抽成
统一模块时，怕改出「以为缺、其实有」或反之的静默偏差 —— 这里对同一批输入
跑两版实现，逐键比对。

跑：python scripts/probe/probe_diff_parity.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import playlist_library_sync as old          # 原实现
import netease_account_sync as old_ne        # 另一处（import 原实现）
from downloadkit import library_diff as new   # 新统一模块

CASES_T = [
    "晴天", "  稻香 ", "Love Story", "小幸运 (2015如果巡回演唱会高雄站)",
    "夜曲（Live）", "", None, "只对你有感觉",
]
CASES_A = [
    "周杰伦", "A / B", "A、B", "A,B", "A&B", "A;B", "A|B",
    "  林俊杰  ", "", None, "Various Artists / 多人",
]
LOOSE = (False, True)


def cmp_fn(name, f_old, f_new, args_list):
    bad = 0
    for a in args_list:
        try:
            o = f_old(*a) if isinstance(a, tuple) else f_old(a)
        except Exception as e:  # noqa: BLE001
            o = f"EXC:{type(e).__name__}"
        try:
            n = f_new(*a) if isinstance(a, tuple) else f_new(a)
        except Exception as e:  # noqa: BLE001
            n = f"EXC:{type(e).__name__}"
        if o != n:
            bad += 1
            print(f"  [DIFF] {name}({a!r})\n     old={o!r}\n     new={n!r}")
    print(f"  {name}: {len(args_list)} 例，差异 {bad}")
    return bad


def main() -> int:
    bad = 0
    print("== norm ==")
    bad += cmp_fn("norm", old.norm, new.norm, [(t,) for t in CASES_T])
    print("== artist_key ==")
    bad += cmp_fn("artist_key", old.artist_key, new.artist_key, [(a,) for a in CASES_A])
    print("== song_key（含 loose 两态）==")
    pairs = [(t, a, l) for t in CASES_T for a in CASES_A for l in LOOSE]
    bad += cmp_fn("song_key", old.song_key, new.song_key, pairs)
    print("== 与 netease_account_sync 那层是否同一实现 ==")
    same_impl = (old_ne.song_key is old.song_key and old_ne.load_library is old.load_library)
    print(f"  netease 脚本是复用 playlist 的函数对象: {same_impl}")

    print("== load_staged（真实暂存夹，若存在）==")
    staged = old.DEFAULT_OUT
    print(f"  暂存夹: {staged} 存在={Path(staged).exists()}")
    for loose in LOOSE:
        o = old.load_staged(staged, loose)
        n = new.load_staged(staged, loose)
        print(f"  loose={loose}: old={len(o)} new={len(n)} 差集={len(o ^ n)}")
        bad += 0 if o == n else 1
        if o != n:
            print(f"    只在 old: {list(o - n)[:3]}")
            print(f"    只在 new: {list(n - o)[:3]}")

    print("== load_library（真实索引 / 缺失容错）==")
    idx = Path(r"C:\Users\AQ\Music\_meta\manifest\pc_latest.jsonl")
    if idx.exists():
        o = old.load_library(idx, False)
        n = new.load_library(idx, False)
        print(f"  索引存在: old={len(o)} new={len(n)} 相同={o == n}")
        bad += 0 if o == n else 1
    else:
        print(f"  索引不存在（{idx}）—— 只验报错语义")
    for mod, label in ((old, "old"), (new, "new")):
        try:
            mod.load_library(Path("Z:/__no__.jsonl"))
            print(f"  {label}: 缺索引未报错  <-- 语义差异")
            bad += 1
        except FileNotFoundError:
            print(f"  {label}: 缺索引抛 FileNotFoundError OK")
    print(f"  new 额外支持 missing_ok -> {len(new.load_library(Path('Z:/__no__.jsonl'), missing_ok=True))} 键（应为 0）")

    print("\n" + ("全部一致 (￣▽￣)" if bad == 0 else f"发现 {bad} 处差异 Orz"))
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
