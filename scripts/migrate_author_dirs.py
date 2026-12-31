#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把作品索引里散落在旧目录的抖音文件统一迁到「作者目录」下。

口径（见 archive/2026-12/统一归档计划-2026-12-18.md）：
  <下载根>/<作者目录>/{videos,images,animated}/...
作者目录用 batch_adapter.resolve_author_dir 算（昵称优先、sec_uid 兜底），
昵称从 subscriptions.db 的 creators 表取。

安全约束：
  · 默认 --dry-run，只打印迁移计划，不动磁盘、不动 db。
  · --apply 先备份 db（SQLite backup API，含 WAL），再移动文件。
  · 目标已存在同名文件 → 不覆盖，保留原位并在报告里列出。
  · 每移动一个文件都在同一轮里同步更新 aweme_index.paths。
  · 只删「确实空掉」的旧目录（rmdir，非递归删除）。

用法：
  python scripts/migrate_author_dirs.py            # dry-run（默认）
  python scripts/migrate_author_dirs.py --apply    # 真正执行
"""
from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

CATEGORY_DIRS = ("videos", "images", "animated", "music")


@dataclass
class Move:
    aweme_id: str
    src: Path
    dst: Path
    size: int = 0


@dataclass
class Plan:
    root: Path
    moves: list[Move] = field(default_factory=list)
    conflicts: list[tuple[Move, str]] = field(default_factory=list)
    missing: list[tuple[str, Path]] = field(default_factory=list)
    skipped: list[tuple[str, Path, str]] = field(default_factory=list)
    already: list[tuple[str, Path]] = field(default_factory=list)
    record_paths: dict[str, list[str]] = field(default_factory=dict)
    record_targets: dict[str, Path] = field(default_factory=dict)


def _human_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.2f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


def _rel(p: Path, root: Path) -> str:
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return str(p)


def load_nicknames(subscriptions_db: Path) -> dict[str, str]:
    """从 subscriptions.db 的 creators 表取 {sec_uid: nickname}。"""
    if not subscriptions_db.exists():
        return {}
    try:
        conn = sqlite3.connect(str(subscriptions_db))
        try:
            rows = conn.execute(
                "SELECT sec_uid, nickname FROM creators"
            ).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    return {sec: (nick or "") for sec, nick in rows if sec}


def author_root_for(root: Path, sec_uid: str, nicknames: dict[str, str]) -> Path:
    """目标作者目录。复用 batch_adapter.resolve_author_dir 的清洗逻辑。"""
    from downloadkit.batch_adapter import resolve_author_dir
    return resolve_author_dir(root, nicknames.get(sec_uid, ""), sec_uid)


def build_plan(db_path: Path, root: Path,
               nicknames: dict[str, str]) -> Plan:
    """读 aweme_index 里 status='done' 的记录，算出移动计划（不碰磁盘）。"""
    plan = Plan(root=root)
    if not db_path.exists():
        raise FileNotFoundError(f"找不到作品索引数据库: {db_path}")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT aweme_id, paths, author_sec_uid FROM aweme_index "
            "WHERE status = 'done' ORDER BY aweme_id"
        ).fetchall()
    finally:
        conn.close()

    claimed_dst: set[str] = set()
    claimed_src: set[str] = set()

    for row in rows:
        aid = row["aweme_id"]
        sec_uid = row["author_sec_uid"] or ""
        target_root = author_root_for(root, sec_uid, nicknames)
        plan.record_targets[aid] = target_root
        old_paths = [p for p in (row["paths"] or "").split("\n") if p]
        plan.record_paths[aid] = list(old_paths)

        for pstr in old_paths:
            old = Path(pstr)
            src_key = str(old).lower()
            if src_key in claimed_src:
                plan.skipped.append((aid, old, "同一路径被多条记录引用，跳过重复项"))
                continue
            if not old.exists():
                plan.missing.append((aid, old))
                continue
            try:
                rel = old.relative_to(root)
            except ValueError:
                plan.skipped.append((aid, old, "不在下载根目录内"))
                continue

            parts = rel.parts
            cat_idx = next(
                (i for i, part in enumerate(parts) if part in CATEGORY_DIRS),
                None,
            )
            if cat_idx is None or cat_idx + 1 >= len(parts):
                plan.skipped.append((aid, old, "路径里找不到 videos/images/animated 分类"))
                continue
            category = parts[cat_idx]
            rest = parts[cat_idx + 1:]
            dst = target_root / category / Path(*rest)

            if old == dst:
                plan.already.append((aid, old))
                claimed_src.add(src_key)
                continue

            mv = Move(aweme_id=aid, src=old, dst=dst,
                      size=old.stat().st_size if old.is_file() else 0)
            if dst.exists():
                plan.conflicts.append((mv, "目标已存在同名文件"))
                continue
            dst_key = str(dst).lower()
            if dst_key in claimed_dst:
                plan.conflicts.append((mv, "本次计划里已有另一文件要落到同一目标"))
                continue

            claimed_src.add(src_key)
            claimed_dst.add(dst_key)
            plan.moves.append(mv)

    return plan


def print_plan(plan: Plan, db_path: Path, apply: bool) -> None:
    mode = "APPLY（将真正执行）" if apply else "DRY-RUN（只报告，不动手）"
    print(f"== 统一归档迁移计划：{mode} ==")
    print(f"下载根: {plan.root}")
    print(f"索引库: {db_path}")
    print()

    print("-- 目标作者目录 --")
    seen: dict[str, Path] = {}
    for root in plan.record_targets.values():
        seen[str(root)] = root
    for target in sorted(seen):
        print(f"  {target}")
    print()

    for mv in plan.moves:
        print(f"[移动] {_rel(mv.src, plan.root)} -> {_rel(mv.dst, plan.root)}")
    for mv, reason in plan.conflicts:
        print(f"[冲突] {_rel(mv.src, plan.root)} -> {_rel(mv.dst, plan.root)}"
              f"（{reason}，不覆盖，保留原位）")
    for aid, p in plan.missing:
        print(f"[缺失] {aid}: {p}（磁盘上不存在，跳过）")
    for aid, p, reason in plan.skipped:
        print(f"[跳过] {aid}: {_rel(p, plan.root)}（{reason}）")
    if plan.already:
        print(f"[已就位] {len(plan.already)} 个路径已在目标位置，无需移动")

    total_bytes = sum(m.size for m in plan.moves)
    changed = len({m.aweme_id for m in plan.moves})
    print()
    print(f"合计: 待移动 {len(plan.moves)} 个文件 / {_human_size(total_bytes)}，"
          f"冲突 {len(plan.conflicts)}，缺失 {len(plan.missing)}，"
          f"跳过 {len(plan.skipped)}，已就位 {len(plan.already)}；"
          f"将更新索引 {changed} 条记录")


def backup_sqlite(src: Path, backup_dir: Path, stamp: str) -> Path | None:
    """用 SQLite backup API 做一致性备份（WAL 下比直接 copy 文件稳）。"""
    if not src.exists():
        return None
    backup_dir.mkdir(parents=True, exist_ok=True)
    dst = backup_dir / f"{src.name}.bak_{stamp}"
    n = 1
    while dst.exists():
        dst = backup_dir / f"{src.name}.bak_{stamp}_{n}"
        n += 1
    s = sqlite3.connect(str(src))
    try:
        d = sqlite3.connect(str(dst))
        try:
            s.backup(d)
        finally:
            d.close()
    finally:
        s.close()
    return dst


def _cleanup_empty_dirs(start: Path, root: Path,
                        removed: list[Path]) -> None:
    """只 rmdir 确实空掉的目录，向上走到下载根为止；保护顶层分类目录。"""
    cur = start
    while cur != root and root in cur.parents:
        # 下载根本身的 videos/images/animated 等顶层分类目录不动
        if cur.parent == root and cur.name in CATEGORY_DIRS:
            break
        try:
            if any(cur.iterdir()):
                break
            cur.rmdir()
            removed.append(cur)
        except OSError:
            break
        cur = cur.parent


def apply_plan(plan: Plan, db_path: Path, subscriptions_db: Path,
               backup_dir: Path) -> int:
    """执行迁移：备份 db -> 移动 -> 同步索引 -> 清理空目录 -> 验证。"""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bkp1 = backup_sqlite(db_path, backup_dir, stamp)
    bkp2 = backup_sqlite(subscriptions_db, backup_dir, stamp)
    print()
    print(f"[备份] {bkp1}")
    if bkp2:
        print(f"[备份] {bkp2}")

    moved: dict[str, str] = {}
    moved_rows: list[tuple[str, Move]] = []
    failed: list[Move] = []
    moved_bytes = 0
    for mv in plan.moves:
        if not mv.src.exists():
            print(f"[跳过执行] 源文件已不在: {mv.src}")
            failed.append(mv)
            continue
        if mv.dst.exists():
            print(f"[冲突执行] 目标已存在，不覆盖: {mv.dst}")
            failed.append(mv)
            continue
        try:
            mv.dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(mv.src), str(mv.dst))
        except OSError as e:
            print(f"[失败] {mv.src} -> {mv.dst}: {e}")
            failed.append(mv)
            continue
        moved[str(mv.src)] = str(mv.dst)
        moved_rows.append((mv.aweme_id, mv))
        moved_bytes += mv.size
        print(f"[已移动] {_rel(mv.src, plan.root)} -> {_rel(mv.dst, plan.root)}")

    # 同步索引：只改真正移动成功的路径，保留记录原有顺序与未移动项
    updated = 0
    if moved:
        from downloadkit.work_index import WorkIndex
        wi = WorkIndex(str(db_path))
        affected = sorted({aid for aid, _ in moved_rows})
        for aid in affected:
            old_paths = plan.record_paths.get(aid, [])
            new_paths = [moved.get(p, p) for p in old_paths]
            if new_paths != old_paths:
                wi.mark_done(aid, new_paths)
                updated += 1
        verify = wi.verify_all_done(limit=10000)
    else:
        from downloadkit.work_index import WorkIndex
        verify = WorkIndex(str(db_path)).verify_all_done(limit=10000)

    # 清理空掉的旧目录（逆序：先分类目录再作者目录）
    removed: list[Path] = []
    for mv in sorted((m for m in plan.moves if str(m.src) in moved),
                     key=lambda m: len(m.src.parts), reverse=True):
        _cleanup_empty_dirs(mv.src.parent, plan.root, removed)
    for d in removed:
        print(f"[删空目录] {_rel(d, plan.root)}")

    print()
    conflicts = len(plan.conflicts) + len(failed)
    print(f"完成: 移动 {len(moved_rows)} 个文件 / {_human_size(moved_bytes)}，"
          f"失败/冲突 {conflicts}，更新索引 {updated} 条记录，"
          f"删除空目录 {len(removed)} 个")
    print(f"验证 verify_all_done: checked={verify['checked']} "
          f"still_ok={verify['still_ok']} missing={verify['missing']}")
    if conflicts:
        print("注意: 有文件未移动（见上方 [冲突]/[跳过执行]/[失败]），请人工确认")
    return 1 if (verify["missing"] or conflicts) else 0


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    ap = argparse.ArgumentParser(
        description="把作品索引里的抖音文件统一迁到 <下载根>/<作者目录>/ 下")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="只打印迁移计划，不动手（默认）")
    mode.add_argument("--apply", action="store_true",
                      help="备份 db 后执行移动与索引同步")
    ap.add_argument("--download-root", default=None,
                    help="下载根目录（默认按配置 utils.get_download_dir()）")
    ap.add_argument("--db", default=None,
                    help="work_index.db 路径（默认 ~/.downloadkit/work_index.db）")
    ap.add_argument("--subscriptions-db", default=None,
                    help="subscriptions.db 路径（默认 ~/.downloadkit/subscriptions.db）")
    ap.add_argument("--backup-dir", default=None,
                    help="db 备份目录（默认与 db 同目录）")
    args = ap.parse_args(argv)

    home = Path.home() / ".downloadkit"
    db_path = Path(args.db) if args.db else home / "work_index.db"
    sub_db = Path(args.subscriptions_db) if args.subscriptions_db else home / "subscriptions.db"
    if args.download_root:
        root = Path(args.download_root)
    else:
        from downloadkit.utils import get_download_dir
        root = Path(get_download_dir())
    backup_dir = Path(args.backup_dir) if args.backup_dir else db_path.parent

    nicknames = load_nicknames(sub_db)
    plan = build_plan(db_path, root, nicknames)
    print_plan(plan, db_path, apply=bool(args.apply))
    if not args.apply:
        print("\n（这是 dry-run；确认无误后加 --apply 执行）")
        return 0
    return apply_plan(plan, db_path, sub_db, backup_dir)


if __name__ == "__main__":
    raise SystemExit(main())
