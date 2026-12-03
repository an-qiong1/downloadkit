# -*- coding: utf-8 -*-
"""batch_download 测试 —— 不联网、不碰真实下载目录。

重点覆盖：
  · 命名规则与 douyin.py 逐字节一致（不一致 = 旧文件找不到 = 重下）
  · 旧目录认领（改目录布局不重下的关键）
  · 去重、裁剪、容量预检的编排顺序
  · BatchResult 的 total 对账
"""
from __future__ import annotations

import json

import pytest

from downloadkit.batch_download import (
    BatchItem,
    BatchPlan,
    BatchResult,
    _publish_date,
    expected_basename,
    legacy_lookup,
    plan_batch,
    write_manifest,
)
from downloadkit.capacity_check import CapacityCheck
from downloadkit.creator_collector import CreatorCollection, WorkRef
from downloadkit.work_index import ST_DONE, WorkIndex

GB = 1024 ** 3
MB = 1024 ** 2


@pytest.fixture()
def idx(tmp_path):
    return WorkIndex(str(tmp_path / "wi.db"))


def mk(aid, title="标题", date="2026-11-19", kind="video", duration_ms=10000):
    return WorkRef(aweme_id=aid, title=title, kind=kind,
                   create_time=f"{date}T12:00:00+08:00" if date else "",
                   duration_ms=duration_ms)


def coll(works, complete=True):
    c = CreatorCollection(sec_uid="SEC", nickname="作者")
    c.works = works
    c.complete = complete
    c.status = "complete" if complete else "incomplete"
    return c


# ----------------------------------------------------------------------
# 命名规则：必须与 douyin.py:build_download_base 完全一致
# ----------------------------------------------------------------------

def test_naming_matches_douyin_implementation():
    """逐字节对照真实实现，不一致就会导致旧文件找不到而重下。"""
    from types import SimpleNamespace

    from downloadkit.douyin import build_download_base

    cases = [
        ("正常标题", "2026-11-19"),
        ("", "2026-11-19"),
        ("   ", "2026-11-19"),
        ("a/b:c*d?e", "2026-11-19"),
        ("标题", ""),
        ("", ""),
        ("x" * 200, "2026-01-01"),
        ("unknown", "2026-01-01"),
    ]
    for title, date in cases:
        content = SimpleNamespace(title=title, publish_date=date, item_id="123")
        want = build_download_base(content)
        got = expected_basename(
            WorkRef(aweme_id="123", title=title,
                    create_time=f"{date}T00:00:00+08:00" if date else ""))
        assert got == want, f"title={title!r} date={date!r}: {got!r} != {want!r}"


def test_naming_without_date_falls_back_to_id():
    assert expected_basename(mk("A1", title="标题", date="")) == "douyin_A1"


def test_naming_long_title_truncated():
    name = expected_basename(mk("A1", title="x" * 200))
    # 120 上限 + 空格 + 10 位日期
    assert len(name) <= 120 + 1 + 10


def test_publish_date_extraction():
    assert _publish_date("2026-11-19T12:00:00+08:00") == "2026-11-19"
    assert _publish_date("2026-11-19") == "2026-11-19"
    assert _publish_date("") == ""
    assert _publish_date("garbage") == ""


# ----------------------------------------------------------------------
# 旧目录认领
# ----------------------------------------------------------------------

def test_legacy_lookup_finds_new_naming(tmp_path):
    d = tmp_path / "videos"
    d.mkdir()
    w = mk("A1", title="我的标题", date="2026-11-19")
    name = expected_basename(w)
    (d / f"{name}.mp4").write_text("x", encoding="utf-8")
    assert legacy_lookup(w, [d]) is not None


def test_legacy_lookup_finds_old_naming(tmp_path):
    """旧命名 douyin_<id>.mp4 也要能找到"""
    d = tmp_path / "videos"
    d.mkdir()
    (d / "douyin_A1.mp4").write_text("x", encoding="utf-8")
    assert legacy_lookup(mk("A1"), [d]) is not None


def test_legacy_lookup_finds_multi_file_note(tmp_path):
    """图文/实况是多文件 stem_1.jpg，命中任一即算下过"""
    d = tmp_path / "images"
    d.mkdir()
    w = mk("A1", title="图文", date="2026-11-19", kind="note")
    name = expected_basename(w)
    (d / f"{name}_1.jpg").write_text("x", encoding="utf-8")
    assert legacy_lookup(w, [d]) is not None


def test_legacy_lookup_handles_ext_mismatch(tmp_path):
    """_align_ext 会把 .jpg 改成 .webp，按同 stem 找其它扩展名也要命中"""
    d = tmp_path / "images"
    d.mkdir()
    w = mk("A1", title="图文", date="2026-11-19", kind="note")
    name = expected_basename(w)
    (d / f"{name}.webp").write_text("x", encoding="utf-8")
    assert legacy_lookup(w, [d]) is not None


def test_legacy_lookup_miss_returns_none(tmp_path):
    d = tmp_path / "videos"
    d.mkdir()
    assert legacy_lookup(mk("GHOST"), [d]) is None


def test_legacy_lookup_missing_dir_ok(tmp_path):
    """目录不存在不能炸"""
    assert legacy_lookup(mk("A1"), [tmp_path / "nope"]) is None


def test_legacy_lookup_ignores_non_media(tmp_path):
    d = tmp_path / "videos"
    d.mkdir()
    w = mk("A1", title="t", date="2026-11-19")
    (d / f"{expected_basename(w)}.txt").write_text("x", encoding="utf-8")
    assert legacy_lookup(w, [d]) is None


# ----------------------------------------------------------------------
# plan_batch 编排
# ----------------------------------------------------------------------

def test_plan_empty_collection(idx, tmp_path):
    plan = plan_batch(coll([]), idx, tmp_path,
                      free_bytes_fn=lambda p: 100 * GB)
    assert plan.blocked_reason
    assert plan.to_download == []


def test_plan_all_new(idx, tmp_path):
    works = [mk("A1"), mk("A2")]
    plan = plan_batch(coll(works), idx, tmp_path,
                      free_bytes_fn=lambda p: 100 * GB)
    assert len(plan.to_download) == 2
    assert plan.skipped_existing == 0
    assert plan.ok is True


def test_plan_skips_done(idx, tmp_path):
    p = tmp_path / "f.mp4"
    p.write_text("x", encoding="utf-8")
    idx.reserve("A1")
    idx.mark_done("A1", [str(p)])
    plan = plan_batch(coll([mk("A1"), mk("A2")]), idx, tmp_path,
                      free_bytes_fn=lambda p: 100 * GB)
    assert [w.aweme_id for w in plan.to_download] == ["A2"]
    assert plan.skipped_existing == 1


def test_plan_adopts_legacy_without_redownload(idx, tmp_path):
    """核心场景：盘上已有文件但索引没记录 -> 认领而非重下"""
    legacy = tmp_path / "videos"
    legacy.mkdir()
    w = mk("A1", title="老作品", date="2026-11-19")
    (legacy / f"{expected_basename(w)}.mp4").write_text("x", encoding="utf-8")

    adopted = []
    plan = plan_batch(coll([w]), idx, tmp_path,
                      legacy_dirs=[legacy],
                      free_bytes_fn=lambda p: 100 * GB,
                      adopter=lambda aid, paths: adopted.append((aid, paths)))

    assert plan.to_download == []
    assert plan.adopted_legacy == 1
    assert adopted and adopted[0][0] == "A1"
    assert plan.blocked_reason      # 没东西可下


def test_plan_limit(idx, tmp_path):
    works = [mk(f"A{i}", date=f"2026-11-{i:02d}") for i in range(1, 11)]
    plan = plan_batch(coll(works), idx, tmp_path, limit=3,
                      free_bytes_fn=lambda p: 100 * GB)
    assert len(plan.to_download) == 3
    # 按日期降序，最近的在前面
    assert plan.to_download[0].create_time.startswith("2026-11-10")


def test_plan_since_filter(idx, tmp_path):
    works = [mk("A1", date="2026-01-01"), mk("A2", date="2026-11-19")]
    plan = plan_batch(coll(works), idx, tmp_path, since="2026-06-01",
                      free_bytes_fn=lambda p: 100 * GB)
    assert [w.aweme_id for w in plan.to_download] == ["A2"]


def test_plan_max_items_truncates(idx, tmp_path):
    works = [mk(f"A{i}") for i in range(20)]
    plan = plan_batch(coll(works), idx, tmp_path, max_items=5,
                      free_bytes_fn=lambda p: 100 * GB)
    assert len(plan.to_download) == 5
    assert any("超过单批上限" in w for w in plan.warnings)


def test_plan_incomplete_collection_warns(idx, tmp_path):
    plan = plan_batch(coll([mk("A1")], complete=False), idx, tmp_path,
                      free_bytes_fn=lambda p: 100 * GB)
    assert any("采集未完成" in w for w in plan.warnings)


def test_plan_blocks_when_capacity_short(idx, tmp_path):
    works = [mk(f"A{i}", duration_ms=100000) for i in range(50)]
    plan = plan_batch(coll(works), idx, tmp_path,
                      free_bytes_fn=lambda p: 1 * MB)
    assert plan.capacity is not None
    assert plan.capacity.needs_confirmation is True
    assert plan.ok is False
    assert plan.blocked_reason


def test_plan_ok_when_capacity_fine(idx, tmp_path):
    plan = plan_batch(coll([mk("A1")]), idx, tmp_path,
                      free_bytes_fn=lambda p: 100 * GB)
    assert plan.ok is True
    assert plan.blocked_reason == ""


def test_plan_skip_existing_false(idx, tmp_path):
    """不跳过已下载时，已完成的也应进入待下"""
    p = tmp_path / "f.mp4"
    p.write_text("x", encoding="utf-8")
    idx.reserve("A1")
    idx.mark_done("A1", [str(p)])
    plan = plan_batch(coll([mk("A1")]), idx, tmp_path, skip_existing=False,
                      free_bytes_fn=lambda p: 100 * GB)
    assert [w.aweme_id for w in plan.to_download] == ["A1"]


def test_plan_to_dict_shape(idx, tmp_path):
    plan = plan_batch(coll([mk("A1")]), idx, tmp_path,
                      free_bytes_fn=lambda p: 100 * GB)
    d = plan.to_dict()
    for k in ("sec_uid", "nickname", "works_total", "to_download",
              "skipped_existing", "adopted_legacy", "ok",
              "blocked_reason", "warnings", "capacity"):
        assert k in d


# ----------------------------------------------------------------------
# BatchResult 对账
# ----------------------------------------------------------------------

def test_result_reconcile_ok():
    r = BatchResult(total=5, succeeded=3, skipped=1, failed=1)
    assert r.reconcile() is True


def test_result_reconcile_fail():
    r = BatchResult(total=5, succeeded=3, skipped=1)
    assert r.reconcile() is False


def test_result_to_dict_shape():
    r = BatchResult(task_id="t", total=1, succeeded=1)
    d = r.to_dict()
    for k in ("task_id", "kind", "status", "total", "succeeded", "skipped",
              "failed", "needs_confirmation", "paths", "output_dirs",
              "manifest_path", "items", "error"):
        assert k in d


def test_result_to_dict_without_items():
    r = BatchResult(task_id="t", items=[BatchItem(aweme_id="1")])
    assert "items" not in r.to_dict(with_items=False)


# ----------------------------------------------------------------------
# 清单落盘
# ----------------------------------------------------------------------

def test_write_manifest_jsonl(tmp_path):
    r = BatchResult(total=2, succeeded=1, failed=1)
    r.items = [
        BatchItem(aweme_id="A1", status="done", paths=["/a.mp4"]),
        BatchItem(aweme_id="A2", status="failed", error="boom"),
    ]
    p = write_manifest(r, tmp_path, "jsonl")
    lines = [json.loads(x) for x in
             open(p, encoding="utf-8").read().strip().split("\n")]
    assert len(lines) == 2
    assert lines[0]["aweme_id"] == "A1"
    assert lines[1]["error"] == "boom"


def test_write_manifest_csv(tmp_path):
    r = BatchResult(total=1, succeeded=1)
    r.items = [BatchItem(aweme_id="A1", status="done", paths=["/a.mp4", "/b.jpg"])]
    p = write_manifest(r, tmp_path, "csv")
    text = open(p, encoding="utf-8").read()
    assert "aweme_id" in text
    assert "A1" in text
    assert "/a.mp4|/b.jpg" in text


def test_write_manifest_creates_dir(tmp_path):
    r = BatchResult(total=0)
    p = write_manifest(r, tmp_path / "deep" / "nested")
    assert (tmp_path / "deep" / "nested").is_dir()
    assert p


def test_plan_skip_existing_false_still_blocks_downloading(idx, tmp_path):
    """不跳过已下载时，仍在下载中的不能重复入队。

    这不是「重新下载」，是并发抢同一个任务 —— 会让同一作品并发下两份。
    """
    idx.reserve("A1")          # 状态 downloading
    plan = plan_batch(coll([mk("A1")]), idx, tmp_path, skip_existing=False,
                      free_bytes_fn=lambda p: 100 * GB)
    assert plan.to_download == []


def test_plan_skip_existing_true_blocks_downloading(idx, tmp_path):
    idx.reserve("A1")
    plan = plan_batch(coll([mk("A1")]), idx, tmp_path, skip_existing=True,
                      free_bytes_fn=lambda p: 100 * GB)
    assert plan.to_download == []
