# -*- coding: utf-8 -*-
"""插件发起的下载在软件「进行中」可见 —— agent 侧接线（新问题 1）。

配套：tests/test_agent_queue_visibility.py 测 download_queue 的可观测契约，
本文件测 agent_service 真的把两条链路接了上去（不联网、不真下载）。

真机现象：插件点「下载这个作品」，软件「下载 → 进行中」整段时间空白，
等文件落盘才在「已完成」冒出来。根因是 agent 链路自己 await 下载链，
从不经过 download_queue.add_task()。

注意：agent_service 里登记用的是模块级 download_queue 单例（生产就是它），
所以这些用例都动真实单例，每个用例结束自己 dismiss 干净，避免串到别的测试。
"""
from __future__ import annotations

import asyncio

import pytest

from downloadkit.agent_service import AgentService, AgentTaskRegistry
from downloadkit.creator_collector import CreatorCollection, WorkRef
from downloadkit.download_queue import TaskStatus, download_queue
from downloadkit.exceptions import CancelException
from downloadkit.work_index import WorkIndex

WORK_URL = "https://www.douyin.com/video/7676862672588218875"
SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"


def make_registry(tmp_path):
    return AgentTaskRegistry(persist_path=tmp_path / "tasks.json")


async def wait_status(reg, tid, expect, timeout=12.0):
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rec = reg.get(tid)
        if rec is not None and rec.status == expect:
            return rec
        await asyncio.sleep(0.02)
    return reg.get(tid)


@pytest.fixture(autouse=True)
def _cleanup_queue():
    """每个用例后把本次登记的行清干净，别把状态漏给别的测试。"""
    before = set(download_queue.active_tasks)
    yield
    for tid in set(download_queue.active_tasks) - before:
        download_queue.dismiss_task(tid)


# ----------------------------------------------------------------------
# 单作品
# ----------------------------------------------------------------------

async def test_single_work_registers_into_download_queue(tmp_path):
    """下载进行中：/api/queue/status 的数据源里必须有它，且带平台和标题"""
    started = asyncio.Event()
    release = asyncio.Event()
    out = tmp_path / "作品.mp4"
    out.write_bytes(b"data")

    async def fake_parse(url, **kw):
        return {"title": "真实标题"}

    async def fake_download(info, **kw):
        started.set()
        await release.wait()
        return [out]

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse,
                "download_parsed_fn": fake_download},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    tid = res["task_id"]
    await asyncio.wait_for(started.wait(), timeout=3)

    # 关键断言：软件「进行中」读的就是 get_queue_status()
    status = download_queue.get_queue_status()
    row = next((t for t in status["tasks"] if t["task_id"] == tid), None)
    assert row is not None, "插件下载中没出现在队列状态里（真机就是列表空白）"
    assert row["status"] == "downloading"
    assert row["platform"] == "douyin"
    assert row["title"] == "真实标题", "解析出的标题没回填，列表会显示占位串"
    assert row["external"] is True

    release.set()
    rec = await wait_status(svc.registry, tid, "done")
    assert rec.status == "done"

    # 收尾后落终态，且带上真实文件名（列表标题优先用 filename）
    done = download_queue.active_tasks[tid]
    assert done.status == TaskStatus.COMPLETED
    assert done.filename == "作品.mp4"
    assert done.progress == 1.0


async def test_single_work_progress_lands_in_queue(tmp_path):
    """进度回调要能落进队列（未登记时 update_progress 是 no-op）"""
    out = tmp_path / "p.mp4"
    out.write_bytes(b"x")

    async def fake_parse(url, **kw):
        return {"title": "t"}

    async def fake_download(info, task_id=None, **kw):
        # 模拟下载链里的进度回调（douyin.py 就是这么调的）
        download_queue.update_progress(task_id, 0.5, 512, 1024)
        return [out]

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse,
                "download_parsed_fn": fake_download},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    tid = res["task_id"]
    await wait_status(svc.registry, tid, "done")

    done = download_queue.active_tasks[tid]
    assert done.downloaded_size == 512
    assert done.file_size == 1024


async def test_single_work_failure_marks_queue_failed(tmp_path):
    """失败要落成 failed + 原因，别让「进行中」永远挂一条 100% 的僵尸"""
    async def fake_parse(url, **kw):
        raise RuntimeError("解析挂了")

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    tid = res["task_id"]
    await wait_status(svc.registry, tid, "failed")

    row = download_queue.active_tasks[tid]
    assert row.status == TaskStatus.FAILED
    assert "解析挂了" in row.error


async def test_single_work_deleted_by_desktop_cancel(tmp_path):
    """桌面端点「取消」写的是 download_queue 的取消标记，agent 侧要如实收尾。

    这条是真机上的实际诉求：软件里点了取消，插件那边不能还显示在跑。
    """
    started = asyncio.Event()

    async def fake_parse(url, **kw):
        return {"title": "t"}

    async def fake_download(info, task_id=None, **kw):
        started.set()
        # 模仿下载链：检查点发现被取消就抛 CancelException
        while not download_queue.is_cancelled(task_id):
            await asyncio.sleep(0.02)
        raise CancelException("下载已取消")

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse,
                "download_parsed_fn": fake_download},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    tid = res["task_id"]
    await asyncio.wait_for(started.wait(), timeout=3)

    download_queue.cancel_task(tid)          # 桌面端点按的就是这个
    rec = await wait_status(svc.registry, tid, "cancelled")
    assert rec.status == "cancelled"
    assert download_queue.active_tasks[tid].status == TaskStatus.CANCELLED


async def test_single_work_cancelled_before_download_completes(tmp_path):
    """取消正好落在解析阶段（下载链整段没抛异常）也要判 cancelled，
    不能最后又翻回「已完成」。"""
    out = tmp_path / "ok.mp4"
    out.write_bytes(b"x")

    async def fake_parse(url, **kw):
        return {"title": "t"}

    async def fake_download(info, task_id=None, **kw):
        download_queue.cancel_task(task_id)   # 期间被取消，但不抛异常
        return [out]

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse,
                "download_parsed_fn": fake_download},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    tid = res["task_id"]
    rec = await wait_status(svc.registry, tid, "cancelled")
    assert rec.status == "cancelled"
    assert download_queue.active_tasks[tid].status == TaskStatus.CANCELLED


# ----------------------------------------------------------------------
# 作者批量
# ----------------------------------------------------------------------

def _coll(n=2):
    works = [WorkRef(aweme_id=f"aw{i}", kind="video", title=f"作品{i}",
                     url=f"https://www.douyin.com/video/aw{i}",
                     author_sec_uid=SEC_UID)
             for i in range(n)]
    return CreatorCollection(status="complete", nickname="某作者",
                             works=works, expected_count=n)


async def test_creator_batch_registers_into_download_queue(tmp_path):
    """「下载全部作品」也要在软件「进行中」可见，且进度随子任务推进"""
    import time
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    gate = asyncio.Event()

    def fake_collector_factory():
        class C:
            async def collect(self, sec_uid, expected_count=0):
                return _coll(2)
        return C()

    def make_dl_factory(**kw):
        async def download_one(work, task_id):
            gate.set()
            await asyncio.sleep(0.01)
            p = out_dir / f"{work.aweme_id}.mp4"
            p.write_bytes(b"x")
            return [p]
        return download_one

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"collector_factory": fake_collector_factory,
                "make_download_one_fn": make_dl_factory,
                "index_factory": lambda: WorkIndex(str(tmp_path / "wi.db")),
                "download_dir": tmp_path},
    )
    res = await svc.submit(f"https://www.douyin.com/user/{SEC_UID}",
                           kind="douyin_creator")
    tid = res["task_id"]
    await asyncio.wait_for(gate.wait(), timeout=5)

    row = next((t for t in download_queue.get_queue_status()["tasks"]
                if t["task_id"] == tid), None)
    assert row is not None, "作者批量没出现在队列状态里"
    assert row["status"] == "downloading"
    assert row["platform"] == "douyin"
    assert row["title"] == "某作者", "昵称没回填，列表会显示 secUid 长串"

    rec = await wait_status(svc.registry, tid, "done")
    assert rec.status == "done"
    done = download_queue.active_tasks[tid]
    assert done.status == TaskStatus.COMPLETED
    assert done.progress == 1.0


async def test_creator_batch_failure_marks_queue_failed(tmp_path):
    """采集失败也要把队列那行收掉，不能留僵尸"""
    def fake_collector_factory():
        class C:
            async def collect(self, sec_uid, expected_count=0):
                return CreatorCollection(status="failed", nickname="",
                                         works=[], error_code="RISK")
        return C()

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"collector_factory": fake_collector_factory,
                "index_factory": lambda: WorkIndex(str(tmp_path / "wi.db")),
                "download_dir": tmp_path},
    )
    res = await svc.submit(f"https://www.douyin.com/user/{SEC_UID}",
                           kind="douyin_creator")
    tid = res["task_id"]
    await wait_status(svc.registry, tid, "failed")

    row = download_queue.active_tasks[tid]
    assert row.status == TaskStatus.FAILED
    assert row.error, "失败原因没带到队列行"
