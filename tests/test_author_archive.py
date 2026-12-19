# -*- coding: utf-8 -*-
"""统一归档回归（2026-12-18）

覆盖：
  · 作者目录根解析 resolve_author_root（复用 safe_author_dir 的清洗口径）
  · 单作品链路 download_parsed 的抖音分支落 <下载根>/<作者目录>/
    （负控：去掉该改动后，落点会退回 out_dir=None，断言必须红）
  · 拿不到昵称时回落 author_<sec_uid 前 12 位>
  · scripts/migrate_author_dirs.py：默认 dry-run 不动盘、--apply 才移动、
    同步 aweme_index.paths、备份 db、同名冲突不覆盖、清理空旧目录
"""
from __future__ import annotations

import asyncio
import importlib.util
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import downloadkit.batch_adapter as batch_adapter
import downloadkit.video_service as vs
from downloadkit.batch_adapter import (
    MAX_AUTHOR_DIR_LEN,
    resolve_author_root,
    safe_author_dir,
)
from downloadkit.work_index import ST_DONE, WorkIndex

ROOT = Path(__file__).resolve().parent.parent
SEC = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"


def run(coro):
    return asyncio.run(coro)


def _load_migration_module():
    path = ROOT / "scripts" / "migrate_author_dirs.py"
    spec = importlib.util.spec_from_file_location("migrate_author_dirs", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ----------------------------------------------------------------------
# resolve_author_root
# ----------------------------------------------------------------------

def test_resolve_author_root_uses_download_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(batch_adapter, "get_download_dir", lambda: tmp_path)
    assert resolve_author_root("王真乐", SEC) == tmp_path / "王真乐"


def test_resolve_author_root_empty_nickname_falls_back(monkeypatch, tmp_path):
    monkeypatch.setattr(batch_adapter, "get_download_dir", lambda: tmp_path)
    got = resolve_author_root("", SEC)
    assert got.parent == tmp_path
    assert got.name == safe_author_dir("", SEC)
    assert got.name.startswith("author_")
    assert SEC[:12] in got.name


def test_resolve_author_root_sanitizes_dangerous_nickname(monkeypatch, tmp_path):
    monkeypatch.setattr(batch_adapter, "get_download_dir", lambda: tmp_path)
    got = resolve_author_root("../../etc/passwd:C*?", SEC)
    assert got.parent == tmp_path
    assert "/" not in got.name and "\\" not in got.name and ":" not in got.name
    assert got.name not in (".", "..")


def test_safe_author_dir_rules_preserved():
    assert safe_author_dir("王真乐", SEC) == "王真乐"
    assert safe_author_dir("   ", SEC).startswith("author_")
    assert safe_author_dir("", "") == "unknown_author"
    long_name = "很" * 200
    assert len(safe_author_dir(long_name, SEC)) <= MAX_AUTHOR_DIR_LEN


# ----------------------------------------------------------------------
# 单作品链路：download_parsed 抖音分支
# ----------------------------------------------------------------------

def test_download_parsed_douyin_lands_in_author_root(monkeypatch, tmp_path):
    """负控测试：若抖音分支仍把 out_dir=None 透传，这里断言必红。"""
    got = {}

    async def fake_dl(content, out_dir, **kw):
        got["out"] = out_dir
        return [Path("x.mp4")]

    monkeypatch.setattr(vs, "douyin_download_content", fake_dl)
    monkeypatch.setattr(batch_adapter, "get_download_dir", lambda: tmp_path)

    content = SimpleNamespace(author="王真乐", author_sec_uid=SEC)
    run(vs.download_parsed({"platform": "douyin", "url": "u", "raw": content}))

    assert got["out"] is not None
    assert Path(got["out"]) == tmp_path / "王真乐"
    assert "王真乐" in str(got["out"])


def test_download_parsed_douyin_raw_none_fetches_then_uses_author_root(
        monkeypatch, tmp_path):
    got = {}

    async def fake_fetch(url):
        return SimpleNamespace(author="王真乐", author_sec_uid=SEC)

    async def fake_dl(content, out_dir, **kw):
        got["out"] = out_dir
        return [Path("x.mp4")]

    monkeypatch.setattr(vs, "douyin_fetch_content", fake_fetch)
    monkeypatch.setattr(vs, "douyin_download_content", fake_dl)
    monkeypatch.setattr(batch_adapter, "get_download_dir", lambda: tmp_path)

    run(vs.download_parsed({"platform": "douyin", "url": "u", "raw": None}))
    assert Path(got["out"]) == tmp_path / "王真乐"


def test_download_parsed_douyin_empty_nickname_uses_sec_uid_dir(
        monkeypatch, tmp_path):
    got = {}

    async def fake_dl(content, out_dir, **kw):
        got["out"] = out_dir
        return [Path("x.mp4")]

    monkeypatch.setattr(vs, "douyin_download_content", fake_dl)
    monkeypatch.setattr(batch_adapter, "get_download_dir", lambda: tmp_path)

    content = SimpleNamespace(author="", author_sec_uid=SEC)
    run(vs.download_parsed({"platform": "douyin", "url": "u", "raw": content}))
    assert Path(got["out"]) == tmp_path / safe_author_dir("", SEC)
    assert Path(got["out"]).name.startswith("author_")


def test_download_parsed_douyin_explicit_out_dir_still_wins(
        monkeypatch, tmp_path):
    got = {}

    async def fake_dl(content, out_dir, **kw):
        got["out"] = out_dir
        return [Path("x.mp4")]

    monkeypatch.setattr(vs, "douyin_download_content", fake_dl)
    monkeypatch.setattr(
        batch_adapter, "get_download_dir",
        lambda: pytest.fail("显式 out_dir 不应再去读下载根"),
    )
    explicit = tmp_path / "custom"
    content = SimpleNamespace(author="王真乐", author_sec_uid=SEC)
    run(vs.download_parsed({"platform": "douyin", "url": "u", "raw": content},
                           out_dir=explicit))
    assert got["out"] == explicit


def test_files_scan_lists_author_archive_dirs(tmp_path):
    """「文件」页要能查到统一归档后的 <作者>/<分类>/ 文件。"""
    from downloadkit.routes.files import _scan_files_sync

    (tmp_path / "videos").mkdir()
    (tmp_path / "videos" / "flat.mp4").write_bytes(b"f")
    author_videos = tmp_path / "王真乐" / "videos"
    author_images = tmp_path / "王真乐" / "images"
    author_animated = tmp_path / "王真乐" / "animated"
    uncategorized_videos = tmp_path / "未分类" / "videos"
    for d in (author_videos, author_images, author_animated, uncategorized_videos):
        d.mkdir(parents=True)
    (author_videos / "a.mp4").write_bytes(b"a")
    (author_images / "b.webp").write_bytes(b"b")
    (author_animated / "c.jpg").write_bytes(b"c")
    (uncategorized_videos / "d.mp4").write_bytes(b"d")
    (author_animated / "_batch_1.jsonl").write_text("{}", encoding="utf-8")

    files = _scan_files_sync(tmp_path)
    by_path = {f["path"]: f for f in files}
    assert "videos/flat.mp4" in by_path
    assert by_path["王真乐/videos/a.mp4"]["category"] == "videos"
    assert by_path["王真乐/videos/a.mp4"]["name"] == "a.mp4"
    assert by_path["王真乐/images/b.webp"]["category"] == "images"
    assert by_path["王真乐/animated/c.jpg"]["category"] == "animated"
    assert by_path["未分类/videos/d.mp4"]["category"] == "videos"
    # 批次清单不是作品，不进文件页
    assert "王真乐/animated/_batch_1.jsonl" not in by_path


def test_locate_result_file_finds_author_archive(tmp_path, monkeypatch):
    """统一归档后队列回填大小/历史记录也要能定位 <作者>/<分类>/ 的产物。"""
    from downloadkit.routes import video as video_mod

    flat = tmp_path / "flat"
    flat.mkdir()
    monkeypatch.setattr(video_mod, "get_download_subdir", lambda sub: flat)
    monkeypatch.setattr(video_mod, "get_download_dir", lambda: tmp_path)
    nested = tmp_path / "王真乐" / "videos" / "x.mp4"
    nested.parent.mkdir(parents=True)
    nested.write_bytes(b"hello")
    assert video_mod._locate_result_file("x.mp4") == nested
    assert video_mod._locate_result_file("nope.mp4") is None


# ----------------------------------------------------------------------
# 迁移脚本
# ----------------------------------------------------------------------

def _make_migration_env(tmp_path):
    root = tmp_path / "DownloadKit"
    old_dir = root / "阿延" / "videos"
    fallback_dir = root / "author_MS4wLjABAAAA" / "videos"
    old_dir.mkdir(parents=True)
    fallback_dir.mkdir(parents=True)
    f1 = old_dir / "a.mp4"
    f2 = old_dir / "b.mp4"
    f3 = fallback_dir / "c.mp4"
    f1.write_bytes(b"a" * 10)
    f2.write_bytes(b"b" * 20)
    f3.write_bytes(b"c" * 30)

    db_path = tmp_path / "work_index.db"
    idx = WorkIndex(db_path)
    for aid, paths in (("A1", [str(f1)]), ("A2", [str(f2)]),
                       ("A3", [str(f3)])):
        idx.reserve(aid, source="test", author_sec_uid=SEC)
        idx.mark_done(aid, paths)

    sub_db = tmp_path / "subscriptions.db"
    conn = sqlite3.connect(str(sub_db))
    conn.execute(
        "CREATE TABLE creators (sec_uid TEXT PRIMARY KEY, nickname TEXT)")
    conn.execute("INSERT INTO creators VALUES (?, ?)", (SEC, "王真乐"))
    conn.commit()
    conn.close()
    return root, db_path, sub_db


def test_migration_default_is_dry_run(tmp_path, capsys):
    mod = _load_migration_module()
    root, db_path, sub_db = _make_migration_env(tmp_path)
    backup_dir = tmp_path / "bkp"

    rc = mod.main([
        "--db", str(db_path), "--download-root", str(root),
        "--subscriptions-db", str(sub_db), "--backup-dir", str(backup_dir),
    ])
    out = capsys.readouterr().out
    assert rc == 0
    assert "DRY-RUN" in out
    assert "[移动]" in out
    # 磁盘和索引原样未动，也没产生备份
    assert (root / "阿延" / "videos" / "a.mp4").exists()
    assert not (root / "王真乐").exists()
    assert not backup_dir.exists()
    rec = WorkIndex(db_path).get("A1")
    assert rec.paths == [str(root / "阿延" / "videos" / "a.mp4")]

    plan = mod.build_plan(db_path, root, mod.load_nicknames(sub_db))
    assert len(plan.moves) == 3
    assert plan.conflicts == [] and plan.missing == []


def test_migration_apply_moves_updates_index_and_cleans_dirs(tmp_path, capsys):
    mod = _load_migration_module()
    root, db_path, sub_db = _make_migration_env(tmp_path)
    # 索引外的扁平文件与旧目录里的批量清单都不该被挪走
    flat = root / "videos" / "flat_external.mp4"
    flat.parent.mkdir(parents=True, exist_ok=True)
    flat.write_bytes(b"flat")
    manifest = root / "阿延" / "videos" / "_batch_test.jsonl"
    manifest.write_text('{"x": 1}\n', encoding="utf-8")

    rc = mod.main([
        "--apply", "--db", str(db_path), "--download-root", str(root),
        "--subscriptions-db", str(sub_db),
    ])
    capsys.readouterr()
    assert rc == 0

    target = root / "王真乐" / "videos"
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        assert (target / name).exists(), f"应落到作者目录: {name}"
        assert not (root / "阿延" / "videos" / name).exists()
        assert not (root / "author_MS4wLjABAAAA" / "videos" / name).exists()
    # 索引外文件不动；非空旧目录不删
    assert flat.exists()
    assert manifest.exists()

    idx = WorkIndex(db_path)
    for aid, name in (("A1", "a.mp4"), ("A2", "b.mp4"), ("A3", "c.mp4")):
        rec = idx.get(aid)
        assert rec.status == ST_DONE
        assert rec.paths == [str(target / name)]
    assert idx.verify_all_done()["missing"] == 0

    # 备份已生成（work_index.db 与 subscriptions.db）
    assert list(tmp_path.glob("work_index.db.bak_*"))
    assert list(tmp_path.glob("subscriptions.db.bak_*"))

    # 幂等：再跑一次没有待移动项
    plan2 = mod.build_plan(db_path, root, mod.load_nicknames(sub_db))
    assert plan2.moves == [] and plan2.conflicts == []


def test_migration_apply_never_overwrites_conflict(tmp_path, capsys):
    mod = _load_migration_module()
    root, db_path, sub_db = _make_migration_env(tmp_path)
    target_dir = root / "王真乐" / "videos"
    target_dir.mkdir(parents=True)
    conflict_target = target_dir / "a.mp4"
    conflict_target.write_bytes(b"ORIGINAL_TARGET")

    rc = mod.main([
        "--apply", "--db", str(db_path), "--download-root", str(root),
        "--subscriptions-db", str(sub_db),
    ])
    out = capsys.readouterr().out
    assert rc == 1  # 有冲突需要人工确认
    assert "[冲突]" in out
    # 目标文件不被覆盖，源文件保留原位，索引仍指原路径
    assert conflict_target.read_bytes() == b"ORIGINAL_TARGET"
    assert (root / "阿延" / "videos" / "a.mp4").exists()
    rec = WorkIndex(db_path).get("A1")
    # 该记录的冲突文件原地保留
    assert rec.paths == [str(root / "阿延" / "videos" / "a.mp4")]
    # 另一条记录的文件仍正常移动
    assert (target_dir / "b.mp4").exists()
