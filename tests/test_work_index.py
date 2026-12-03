# -*- coding: utf-8 -*-
"""work_index 测试 —— 全部用临时 DB，不碰用户真实索引。

重点覆盖 PLAN R3-2 的硬要求：
  · 清空下载历史不影响去重（本索引独立于 history）
  · 并发入口原子占位，不并发出多份
  · 文件被移动/删除后要能重下，不死守旧路径
  · failed/missing 可重试，pending/downloading 不可抢
"""
from __future__ import annotations

import os
import threading

import pytest

from downloadkit.work_index import (
    ST_DONE,
    ST_DOWNLOADING,
    ST_FAILED,
    ST_MISSING,
    ST_PENDING,
    WorkIndex,
)


@pytest.fixture()
def idx(tmp_path):
    return WorkIndex(str(tmp_path / "wi.db"))


def touch(p):
    p.write_text("x", encoding="utf-8")
    return str(p)


# ----------------------------------------------------------------------
# 基础增删查
# ----------------------------------------------------------------------

def test_get_missing_returns_none(idx):
    assert idx.get("nonexistent") is None
    assert idx.get("") is None


def test_new_index_is_empty(idx):
    assert idx.stats()["total"] == 0


def test_reserve_new_work_acquires(idx):
    ok, rec = idx.reserve("A1", source="batch", kind="video", title="t")
    assert ok is True
    assert rec.status == ST_DOWNLOADING
    assert rec.kind == "video"
    assert rec.attempts == 1


def test_reserve_requires_aweme_id(idx):
    with pytest.raises(ValueError):
        idx.reserve("")


# ----------------------------------------------------------------------
# 原子占位（PLAN R3-2 核心要求：不并发出多份）
# ----------------------------------------------------------------------

def test_second_reserve_does_not_acquire(idx):
    ok1, _ = idx.reserve("A1")
    ok2, rec2 = idx.reserve("A1")
    assert ok1 is True
    assert ok2 is False
    assert rec2.status == ST_DOWNLOADING


def test_concurrent_reserve_only_one_wins(idx):
    """50 线程抢同一个作品，必须恰好 1 个抢到。"""
    results = []
    lock = threading.Lock()

    def worker(i):
        ok, _ = idx.reserve("SAME")
        with lock:
            results.append(ok)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(50)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(1 for r in results if r) == 1


def test_concurrent_reserve_different_ids_all_win(idx):
    results = []
    lock = threading.Lock()

    def worker(i):
        ok, _ = idx.reserve(f"W{i}")
        with lock:
            results.append(ok)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(30)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sum(1 for r in results if r) == 30


# ----------------------------------------------------------------------
# 完成复用
# ----------------------------------------------------------------------

def test_done_with_paths_not_reacquired(idx, tmp_path):
    p = touch(tmp_path / "f.mp4")
    idx.reserve("A1")
    idx.mark_done("A1", [p])
    ok, rec = idx.reserve("A1")
    assert ok is False
    assert rec.status == ST_DONE
    assert rec.paths == [p]


def test_done_without_paths_can_be_reacquired(idx):
    """DONE 但 paths 为空（脏数据）不能永远卡住"""
    idx.reserve("A1")
    idx.mark_done("A1", [])
    ok, _ = idx.reserve("A1")
    assert ok is True


# ----------------------------------------------------------------------
# 失败与重试
# ----------------------------------------------------------------------

def test_failed_can_be_reacquired(idx):
    idx.reserve("A1")
    idx.mark_failed("A1", "network")
    ok, rec = idx.reserve("A1")
    assert ok is True
    assert rec.attempts == 2


def test_failed_keeps_error_msg(idx):
    idx.reserve("A1")
    idx.mark_failed("A1", "boom")
    assert idx.get("A1").error == "boom"


def test_reacquire_clears_previous_error(idx):
    idx.reserve("A1")
    idx.mark_failed("A1", "boom")
    idx.reserve("A1")
    assert idx.get("A1").error == ""


def test_release_marks_failed_for_retry(idx):
    """取消时释放占位，避免留下假的「正在下载」"""
    idx.reserve("A1")
    idx.release("A1")
    rec = idx.get("A1")
    assert rec.status == ST_FAILED
    ok, _ = idx.reserve("A1")
    assert ok is True


# ----------------------------------------------------------------------
# 路径失效（PLAN R3-2：不死守旧路径）
# ----------------------------------------------------------------------

def test_verify_paths_ok_when_files_exist(idx, tmp_path):
    p1 = touch(tmp_path / "a.mp4")
    p2 = touch(tmp_path / "b.jpg")
    idx.reserve("A1")
    idx.mark_done("A1", [p1, p2])
    ok, alive = idx.verify_paths("A1")
    assert ok is True
    assert set(alive) == {p1, p2}


def test_verify_paths_degrades_when_all_deleted(idx, tmp_path):
    p = touch(tmp_path / "a.mp4")
    idx.reserve("A1")
    idx.mark_done("A1", [p])
    os.remove(p)
    ok, alive = idx.verify_paths("A1")
    assert ok is False
    assert alive == []
    assert idx.get("A1").status == ST_MISSING


def test_missing_can_be_reacquired(idx, tmp_path):
    p = touch(tmp_path / "a.mp4")
    idx.reserve("A1")
    idx.mark_done("A1", [p])
    os.remove(p)
    idx.verify_paths("A1")
    ok, _ = idx.reserve("A1")
    assert ok is True


def test_verify_paths_partial_loss(idx, tmp_path):
    """部分产物丢失：返回还活着的，但整体判失效"""
    p1 = touch(tmp_path / "a.mp4")
    p2 = touch(tmp_path / "b.jpg")
    idx.reserve("A1")
    idx.mark_done("A1", [p1, p2])
    os.remove(p2)
    ok, alive = idx.verify_paths("A1")
    assert ok is False
    assert alive == [p1]
    assert idx.get("A1").status == ST_MISSING


def test_verify_unknown_id(idx):
    ok, alive = idx.verify_paths("nope")
    assert ok is False
    assert alive == []


def test_verify_all_done(idx, tmp_path):
    p1 = touch(tmp_path / "a.mp4")
    p2 = touch(tmp_path / "b.mp4")
    for aid, p in (("A1", p1), ("A2", p2)):
        idx.reserve(aid)
        idx.mark_done(aid, [p])
    os.remove(p2)
    st = idx.verify_all_done()
    assert st["checked"] == 2
    assert st["missing"] == 1
    assert st["still_ok"] == 1


# ----------------------------------------------------------------------
# 批量筛选
# ----------------------------------------------------------------------

def test_filter_new_all_new(idx):
    assert idx.filter_new(["A1", "A2"]) == ["A1", "A2"]


def test_filter_new_skips_done(idx, tmp_path):
    p = touch(tmp_path / "a.mp4")
    idx.reserve("A1")
    idx.mark_done("A1", [p])
    assert idx.filter_new(["A1", "A2"]) == ["A2"]


def test_filter_new_keeps_failed(idx):
    idx.reserve("A1")
    idx.mark_failed("A1", "x")
    assert "A1" in idx.filter_new(["A1"])


def test_filter_new_skips_downloading(idx):
    """正在下的不该被重复入队"""
    idx.reserve("A1")
    assert idx.filter_new(["A1"]) == []


def test_filter_new_preserves_order(idx):
    assert idx.filter_new(["C", "A", "B"]) == ["C", "A", "B"]


def test_filter_new_empty(idx):
    assert idx.filter_new([]) == []


def test_get_many(idx):
    idx.reserve("A1")
    idx.reserve("A2")
    m = idx.get_many(["A1", "A2", "A3"])
    assert set(m) == {"A1", "A2"}


def test_get_many_large_batch(idx):
    """超过 SQLite 变量上限也要能查（分批处理）"""
    ids = [f"X{i}" for i in range(1200)]
    for a in ids[:600]:
        idx.reserve(a)
    m = idx.get_many(ids)
    assert len(m) == 600


# ----------------------------------------------------------------------
# 统计
# ----------------------------------------------------------------------

def test_stats_counts_by_status(idx, tmp_path):
    p = touch(tmp_path / "a.mp4")
    idx.reserve("A1")
    idx.mark_done("A1", [p])
    idx.reserve("A2")
    idx.mark_failed("A2", "x")
    idx.reserve("A3")
    st = idx.stats()
    assert st[ST_DONE] == 1
    assert st[ST_FAILED] == 1
    assert st[ST_DOWNLOADING] == 1
    assert st["total"] == 3
    # 所有状态键都在，即便为 0
    for s in (ST_PENDING, ST_DONE, ST_FAILED, ST_MISSING, ST_DOWNLOADING):
        assert s in st


# ----------------------------------------------------------------------
# 独立性（PLAN R3-2 硬要求）
# ----------------------------------------------------------------------

def test_index_independent_of_history(tmp_path):
    """索引与下载历史是两个独立库，清空历史不影响去重。

    这条是 PLAN R3-2 的明确要求：「用户清空历史不能导致全部作品重新下载」。
    """
    from downloadkit.history import DownloadHistory

    hist = DownloadHistory(str(tmp_path / "history.db"))
    idx = WorkIndex(str(tmp_path / "wi.db"))

    p = touch(tmp_path / "a.mp4")
    idx.reserve("A1")
    idx.mark_done("A1", [p])

    hist.add_record("https://x", "douyin", "t", "a", "", p, 1)
    hist.clear_history()

    assert hist.get_total_count() == 0
    # 索引不受影响
    rec = idx.get("A1")
    assert rec is not None and rec.status == ST_DONE
    assert idx.filter_new(["A1"]) == []


def test_index_key_is_aweme_id_only(tmp_path):
    """主键只用 aweme_id，不带 sec_uid。

    同一个作品可能从作者主页/单作品链接/订阅三条路进来，
    应当算「同一个作品」，不能因为作者 ID 不同而重复下载。
    """
    idx = WorkIndex(str(tmp_path / "wi.db"))
    ok1, r1 = idx.reserve("SAME", author_sec_uid="authorA")
    ok2, r2 = idx.reserve("SAME", author_sec_uid="authorB")
    assert ok1 is True
    assert ok2 is False          # 同一个 aweme_id，第二次抢不到
    assert r1.aweme_id == r2.aweme_id == "SAME"
