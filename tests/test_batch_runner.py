# -*- coding: utf-8 -*-
"""batch_runner 测试 —— 用假下载函数，不联网、不写真实产物。

重点覆盖：
  · 统计恒等式 total == done+failed+skipped+cancelled
  · 单个失败不阻断其余
  · 批次暂停/取消能挡住后续
  · 暂停/取消能转发给正在跑的子任务（否则「点了没用」）
  · 并发抢占时正确跳过
"""
from __future__ import annotations

import asyncio

import pytest

from downloadkit.batch_download import BatchPlan
from downloadkit.batch_runner import BatchRunner, RunOptions, format_summary
from downloadkit.creator_collector import WorkRef
from downloadkit.work_index import ST_DONE, WorkIndex


@pytest.fixture()
def idx(tmp_path):
    return WorkIndex(str(tmp_path / "wi.db"))


def mk(aid, title="标题", kind="video"):
    return WorkRef(aweme_id=aid, title=title, kind=kind,
                   create_time="2026-11-19T12:00:00+08:00", duration_ms=10000)


def plan_of(works, skipped=0, adopted=0, blocked=""):
    p = BatchPlan(sec_uid="SEC", nickname="作者", works_total=len(works) + skipped)
    p.to_download = list(works)
    p.skipped_existing = skipped
    p.adopted_legacy = adopted
    p.blocked_reason = blocked
    return p


def fast_opts(**kw):
    """测试用：去掉间隔与写清单，跑得快。"""
    kw.setdefault("item_interval", 0)
    kw.setdefault("write_manifest_file", False)
    return RunOptions(**kw)


# ----------------------------------------------------------------------
# 基本执行
# ----------------------------------------------------------------------

async def test_all_success(idx, tmp_path):
    async def dl(work, task_id):
        return [str(tmp_path / f"{work.aweme_id}.mp4")]

    r = await BatchRunner(idx).run(plan_of([mk("A1"), mk("A2")]), dl,
                                   fast_opts())
    assert r.status == "done"
    assert r.succeeded == 2
    assert r.failed == 0
    assert r.total == 2
    assert r.reconcile()


async def test_marks_index_done(idx, tmp_path):
    async def dl(work, task_id):
        return [str(tmp_path / f"{work.aweme_id}.mp4")]

    await BatchRunner(idx).run(plan_of([mk("A1")]), dl, fast_opts())
    rec = idx.get("A1")
    assert rec.status == ST_DONE
    assert len(rec.paths) == 1


async def test_empty_plan(idx):
    async def dl(work, task_id):
        return []

    r = await BatchRunner(idx).run(plan_of([]), dl, fast_opts())
    assert r.total == 0
    assert r.status == "done"


async def test_blocked_plan_reports_failed(idx):
    async def dl(work, task_id):
        return []

    r = await BatchRunner(idx).run(
        plan_of([], blocked="空间不足"), dl, fast_opts())
    assert r.status == "failed"
    assert "空间不足" in r.error


# ----------------------------------------------------------------------
# 失败不阻断（PLAN R3-3 硬要求）
# ----------------------------------------------------------------------

async def test_single_failure_does_not_block_others(idx, tmp_path):
    async def dl(work, task_id):
        if work.aweme_id == "A2":
            raise RuntimeError("boom")
        return [str(tmp_path / f"{work.aweme_id}.mp4")]

    r = await BatchRunner(idx).run(
        plan_of([mk("A1"), mk("A2"), mk("A3")]), dl, fast_opts())
    assert r.succeeded == 2
    assert r.failed == 1
    assert r.status == "partial"
    assert r.reconcile()
    # 失败项记进索引，可重试
    assert idx.get("A2").status == "failed"


async def test_all_failed(idx):
    async def dl(work, task_id):
        raise RuntimeError("boom")

    r = await BatchRunner(idx).run(plan_of([mk("A1")]), dl, fast_opts())
    assert r.status == "failed"
    assert r.failed == 1
    assert r.reconcile()


async def test_empty_paths_counts_as_failed(idx):
    """下载函数返回空列表不能算成功（退出码不能代替业务结果）"""
    async def dl(work, task_id):
        return []

    r = await BatchRunner(idx).run(plan_of([mk("A1")]), dl, fast_opts())
    assert r.failed == 1
    assert "未返回任何产物" in r.items[0].error


async def test_timeout_counts_as_failed(idx):
    async def dl(work, task_id):
        await asyncio.sleep(10)
        return []

    r = await BatchRunner(idx).run(plan_of([mk("A1")]), dl,
                                   fast_opts(item_timeout=0.05))
    assert r.failed == 1
    assert "超时" in r.items[0].error


# ----------------------------------------------------------------------
# 占位与并发
# ----------------------------------------------------------------------

async def test_already_done_is_skipped(idx, tmp_path):
    p = tmp_path / "f.mp4"
    p.write_text("x", encoding="utf-8")
    idx.reserve("A1")
    idx.mark_done("A1", [str(p)])

    called = []

    async def dl(work, task_id):
        called.append(work.aweme_id)
        return [str(p)]

    r = await BatchRunner(idx).run(plan_of([mk("A1"), mk("A2")]), dl,
                                   fast_opts())
    assert "A1" not in called        # 不该重下
    assert r.skipped == 1
    assert r.reconcile()


async def test_counts_skipped_from_plan(idx, tmp_path):
    """plan 阶段已跳过的（去重+认领）要计入 total 与 skipped"""
    async def dl(work, task_id):
        return [str(tmp_path / f"{work.aweme_id}.mp4")]

    r = await BatchRunner(idx).run(
        plan_of([mk("A3")], skipped=2, adopted=1), dl, fast_opts())
    assert r.total == 4
    assert r.skipped == 3
    assert r.succeeded == 1
    assert r.reconcile()


# ----------------------------------------------------------------------
# 暂停 / 取消（本模块最容易做错的部分）
# ----------------------------------------------------------------------

async def test_cancel_blocks_remaining(idx):
    runner = BatchRunner(idx)
    seen = []

    async def dl(work, task_id):
        seen.append(work.aweme_id)
        runner.cancel()           # 第一个下完就取消
        return ["/x"]

    r = await runner.run(plan_of([mk("A1"), mk("A2"), mk("A3")]), dl,
                         fast_opts())
    assert seen == ["A1"]
    assert r.succeeded == 1
    assert r.status == "cancelled"
    # A2/A3 记 cancelled，total 仍能对上
    cancelled = sum(1 for it in r.items if it.status == "cancelled")
    assert cancelled == 2
    assert r.total == r.succeeded + r.failed + r.skipped + cancelled


async def test_pause_holds_then_resume(idx, tmp_path):
    """暂停后不应继续下一个，恢复后继续。"""
    runner = BatchRunner(idx)
    seen = []

    async def dl(work, task_id):
        seen.append(work.aweme_id)
        if work.aweme_id == "A1":
            runner.pause()
            # 200ms 后恢复
            asyncio.get_event_loop().call_later(0.2, runner.resume)
        return [str(tmp_path / f"{work.aweme_id}.mp4")]

    r = await asyncio.wait_for(
        runner.run(plan_of([mk("A1"), mk("A2")]), dl, fast_opts()),
        timeout=5)
    assert seen == ["A1", "A2"]      # 恢复后继续
    assert r.succeeded == 2


async def test_cancel_while_paused(idx):
    """暂停状态下取消，不能永远卡住"""
    runner = BatchRunner(idx)

    async def dl(work, task_id):
        runner.pause()
        asyncio.get_event_loop().call_later(0.15, runner.cancel)
        return ["/x"]

    r = await asyncio.wait_for(
        runner.run(plan_of([mk("A1"), mk("A2")]), dl, fast_opts()),
        timeout=5)
    assert r.status == "cancelled"


class FakeQueue:
    """记录收到的暂停/恢复/取消调用，验证转发是否发生。"""

    def __init__(self):
        self.calls = []

    def pause_task(self, tid):
        self.calls.append(("pause", tid))

    def resume_task(self, tid):
        self.calls.append(("resume", tid))

    def cancel_task(self, tid):
        self.calls.append(("cancel", tid))


async def test_pause_forwarded_to_current_subtask(idx):
    """暂停必须转发给正在跑的子任务，否则「点了没用」"""
    q = FakeQueue()
    runner = BatchRunner(idx, queue=q)

    async def dl(work, task_id):
        runner.pause()               # 应在转发后记录到 queue.calls
        runner.resume()
        return ["/x"]

    await runner.run(plan_of([mk("A1")]), dl, fast_opts())
    kinds = [c[0] for c in q.calls]
    assert "pause" in kinds
    assert "resume" in kinds


async def test_cancel_forwarded_to_current_subtask(idx):
    q = FakeQueue()
    runner = BatchRunner(idx, queue=q)

    async def dl(work, task_id):
        runner.cancel()
        return ["/x"]

    await runner.run(plan_of([mk("A1"), mk("A2")]), dl, fast_opts())
    assert any(c[0] == "cancel" for c in q.calls)


async def test_no_queue_does_not_crash(idx):
    """没有队列时转发被跳过，但不应报错"""
    runner = BatchRunner(idx, queue=None)

    async def dl(work, task_id):
        runner.pause()
        runner.resume()
        runner.cancel()
        return ["/x"]

    await runner.run(plan_of([mk("A1")]), dl, fast_opts())


# ----------------------------------------------------------------------
# 结果与摘要
# ----------------------------------------------------------------------

async def test_result_item_fields(idx, tmp_path):
    async def dl(work, task_id):
        return [str(tmp_path / "a.mp4")]

    r = await BatchRunner(idx).run(plan_of([mk("A1")]), dl, fast_opts())
    d = r.to_dict()
    assert d["items"][0]["aweme_id"] == "A1"
    assert d["items"][0]["status"] == "done"
    assert d["output_dirs"]


async def test_format_summary(idx, tmp_path):
    async def dl(work, task_id):
        return [str(tmp_path / "a.mp4")]

    r = await BatchRunner(idx).run(plan_of([mk("A1")]), dl, fast_opts())
    s = format_summary(r)
    assert "成功 1" in s


async def test_manifest_written(idx, tmp_path):
    async def dl(work, task_id):
        return [str(tmp_path / "out" / "a.mp4")]

    (tmp_path / "out").mkdir()
    r = await BatchRunner(idx).run(
        plan_of([mk("A1")]), dl,
        RunOptions(item_interval=0, write_manifest_file=True,
                   out_dir=str(tmp_path)))
    assert r.manifest_path
    import os
    assert os.path.exists(r.manifest_path)
