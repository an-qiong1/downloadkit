# -*- coding: utf-8 -*-
"""agent_service（R4 统一接口业务编排）测试 —— 不联网、不真下载。

覆盖（对照 HANDOFF-R4 4.4 验收）：
  · 输入识别：auto 分流作品/主页，显式 kind 仍提取 ID
  · 注册表：重启后未完成任务置 lost（不假报在跑）
  · 单作品：成功/无产物/无 ID/取消
  · 批量：成功/采集失败/取消/重复提交去重
  · 不支持 kind：明确 failed，不假装成功
  · cancel 三个分支：无 runner -> cancelled，批量 -> cancelling，
    单作品(asyncio.Task) -> cancelling
"""
from __future__ import annotations

import asyncio
import time

import pytest

from downloadkit.agent_service import (
    KINDS,
    SUPPORTED_KINDS,
    AgentService,
    AgentTaskRecord,
    AgentTaskRegistry,
    _identify_kind,
)
from downloadkit.creator_collector import CreatorCollection, WorkRef
from downloadkit.work_index import WorkIndex

WORK_URL = "https://www.douyin.com/video/7676862672588218875"
CREATOR_URL = ("https://www.douyin.com/user/"
               "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k")


def make_registry(tmp_path):
    return AgentTaskRegistry(persist_path=tmp_path / "tasks.json")


def make_idx(tmp_path):
    return WorkIndex(str(tmp_path / "wi.db"))


async def wait_status(reg, tid, expect, timeout=12.0):
    """轮询等待任务进入 expect 状态，返回最终记录（超时也返回现状态）。

    批量任务 item_interval 默认 1.2s（agent_service 硬编码），3 个作品
    全程约 3s，再加容错，默认给 12s；单测早到终态不受影响。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rec = reg.get(tid)
        if rec is not None and rec.status == expect:
            return rec
        await asyncio.sleep(0.02)
    return reg.get(tid)


# ----------------------------------------------------------------------
# 输入识别
# ----------------------------------------------------------------------

async def test_identify_auto_split_work_and_creator():
    kind, meta = await _identify_kind(WORK_URL, "auto")
    assert kind == "douyin_work"
    assert meta["aweme_id"] == "7676862672588218875"

    kind, meta = await _identify_kind(CREATOR_URL, "auto")
    assert kind == "douyin_creator"
    assert meta["sec_uid"].startswith("MS4wLjABAAAA")


async def test_identify_explicit_kind_extracts_id():
    # 显式 douyin_work：仍要提取 aweme_id 供链路用
    kind, meta = await _identify_kind(WORK_URL, "douyin_work")
    assert kind == "douyin_work"
    assert meta["aweme_id"] == "7676862672588218875"

    kind, meta = await _identify_kind(CREATOR_URL, "douyin_creator")
    assert kind == "douyin_creator"
    assert meta["sec_uid"].startswith("MS4wLjABAAAA")


async def test_identify_explicit_kind_plain_text_no_id():
    # 显式 kind + 纯文本：kind 保留，但 meta 无 ID（链路会明确 failed）
    kind, meta = await _identify_kind("随便一句话", "douyin_work")
    assert kind == "douyin_work"
    assert "aweme_id" not in meta


async def test_identify_empty_auto_raises():
    with pytest.raises(ValueError):
        await _identify_kind("", "auto")


async def test_identify_bad_kind_raises():
    with pytest.raises(ValueError):
        await _identify_kind("x", "not_a_kind")


def test_kind_sets():
    assert "auto" in KINDS
    assert "unsupported" in KINDS
    assert SUPPORTED_KINDS == KINDS - {"auto", "unsupported"}


# ----------------------------------------------------------------------
# 注册表（持久化 / lost / cancel 分支）
# ----------------------------------------------------------------------

def test_lost_after_reload(tmp_path):
    """重启后 queued/running 置 lost：不假报在跑。"""
    reg = make_registry(tmp_path)
    rec = AgentTaskRecord(task_id="t1", kind="douyin_work", status="queued")
    rec2 = AgentTaskRecord(task_id="t2", kind="douyin_creator",
                           status="running")
    reg.add(rec)
    reg.add(rec2)
    del reg

    reg2 = make_registry(tmp_path)
    assert reg2.get("t1").status == "lost"
    assert reg2.get("t2").status == "lost"
    assert "服务重启" in (reg2.get("t1").summary or "")


def test_paused_after_reload_is_lost(tmp_path):
    """重启后 paused 任务也置 lost：避免 UI 显示已暂停却点继续没反应。"""
    reg = make_registry(tmp_path)
    rec = AgentTaskRecord(task_id="p1", kind="douyin_creator", status="paused")
    reg.add(rec)
    del reg
    reg2 = make_registry(tmp_path)
    assert reg2.get("p1").status == "lost"


def test_registry_cancel_missing_raises(tmp_path):
    reg = make_registry(tmp_path)
    with pytest.raises(KeyError):
        reg.cancel("nope")


def test_registry_cancel_queued_without_runner(tmp_path):
    """无 runner 的排队任务：直接标 cancelled。"""
    reg = make_registry(tmp_path)
    rec = AgentTaskRecord(task_id="t1", kind="douyin_work", status="queued")
    reg.add(rec)
    assert reg.cancel("t1") == "cancelled"
    assert reg.get("t1").status == "cancelled"


def test_registry_cancel_finished_is_noop(tmp_path):
    reg = make_registry(tmp_path)
    rec = AgentTaskRecord(task_id="t1", kind="douyin_work", status="done")
    reg.add(rec)
    assert reg.cancel("t1") == "done"


# ----------------------------------------------------------------------
# 单作品链路（全注入替身）
# ----------------------------------------------------------------------

async def test_work_success(tmp_path):
    out = tmp_path / "f.mp4"
    out.write_bytes(b"data")

    async def fake_parse(url, **kw):
        return {"title": "测试作品"}

    async def fake_download(info, **kw):
        return [out]

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse,
                "download_parsed_fn": fake_download},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    assert res["status"] == "queued"
    assert res["task_id"]
    rec = await wait_status(svc.registry, res["task_id"], "done")
    assert rec.status == "done"
    assert rec.title == "测试作品"
    assert rec.paths == [str(out)]

    st = await svc.status(res["task_id"])
    assert st["status"] == "done"
    assert st["paths"] == [str(out)]


async def test_work_no_paths_is_failed(tmp_path):
    async def fake_parse(url, **kw):
        return {"title": ""}

    async def fake_download(info, **kw):
        return []

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse,
                "download_parsed_fn": fake_download},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    rec = await wait_status(svc.registry, res["task_id"], "failed")
    assert rec.errors and "未返回任何产物" in rec.errors[0]["error"]


async def test_work_no_id_fails(tmp_path):
    """显式 douyin_work + 纯文本：链路明确 failed，不建必败任务硬跑。"""
    svc = AgentService(registry=make_registry(tmp_path))
    res = await svc.submit("这不是链接也不是分享文案", kind="douyin_work")
    rec = await wait_status(svc.registry, res["task_id"], "failed")
    assert "作品 ID" in rec.errors[0]["error"]


async def test_work_exception_is_failed(tmp_path):
    async def fake_parse(url, **kw):
        raise RuntimeError("解析挂了")

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    rec = await wait_status(svc.registry, res["task_id"], "failed")
    assert "RuntimeError" in rec.errors[0]["error"]


async def test_work_cancel(tmp_path):
    """单作品取消：取消 asyncio.Task -> 状态 cancelled。"""
    started = asyncio.Event()

    async def fake_parse(url, **kw):
        started.set()
        await asyncio.sleep(30)
        return {}

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"parse_url_fn": fake_parse},
    )
    res = await svc.submit(WORK_URL, kind="douyin_work")
    # 等任务真正跑起来再取消（模拟用户点取消）
    await asyncio.wait_for(started.wait(), timeout=3)
    cr = await svc.cancel(res["task_id"])
    assert cr["status"] == "cancelling"
    rec = await wait_status(svc.registry, res["task_id"], "cancelled")
    assert rec.status == "cancelled"


# ----------------------------------------------------------------------
# 批量链路（注入 fake collector / download_one / 临时索引）
# ----------------------------------------------------------------------

def fake_collector_factory(coll):
    class FakeCollector:
        async def collect(self, sec_uid, expected_count=0):
            return coll

    return lambda: FakeCollector()


def make_coll(works=None):
    return CreatorCollection(
        sec_uid="MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k",
        nickname="测试作者",
        status="complete",
        complete=True,
        works=works or [WorkRef(aweme_id="A0000000000000001", kind="video")],
    )


def make_dl_factory(tmp_path, delay=0.0, fail_ids=frozenset()):
    """返回 make_download_one 的替身工厂（写假文件，不碰网络）。"""
    def factory(**kw):
        async def dl_one(work, task_id):
            if delay:
                await asyncio.sleep(delay)
            if work.aweme_id in fail_ids:
                return []
            p = tmp_path / f"{work.aweme_id}.mp4"
            p.write_bytes(b"x")
            return [p]
        return dl_one
    return factory


async def test_creator_success(tmp_path):
    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={
            "collector_factory":
                fake_collector_factory(make_coll()),
            "make_download_one_fn": make_dl_factory(tmp_path),
            "index_factory": lambda: make_idx(tmp_path),
            "download_dir": tmp_path / "dl",
        },
    )
    res = await svc.submit(CREATOR_URL, kind="douyin_creator")
    rec = await wait_status(svc.registry, res["task_id"], "done")
    assert rec.status == "done"
    assert "共 1 个：成功 1" in rec.summary
    assert rec.title == "测试作者"
    assert rec.output_dirs, "批量应给输出目录"
    assert (tmp_path / "dl" / "测试作者").exists()


async def test_creator_collect_fail_is_failed(tmp_path):
    coll = CreatorCollection(
        sec_uid="SEC", nickname="", status="failed",
        complete=False, error="登录态失效", works=[])
    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={"collector_factory": fake_collector_factory(coll)},
    )
    res = await svc.submit(CREATOR_URL, kind="douyin_creator")
    rec = await wait_status(svc.registry, res["task_id"], "failed")
    assert "登录态失效" in rec.errors[0]["error"]


async def test_creator_partial_failure_details(tmp_path):
    """部分失败：接口只回失败明细（PLAN 2.3），成功的不塞明细。"""
    works = [WorkRef(aweme_id=f"A{str(i).zfill(19)}", kind="video")
             for i in range(1, 4)]  # 1..3
    works[2 - 1] = WorkRef(aweme_id="A0000000000000002", kind="video")
    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={
            "collector_factory": fake_collector_factory(
                make_coll(works)),
            "make_download_one_fn": make_dl_factory(
                tmp_path, fail_ids={"A0000000000000002"}),
            "index_factory": lambda: make_idx(tmp_path),
            "download_dir": tmp_path / "dl",
        },
    )
    res = await svc.submit(CREATOR_URL, kind="douyin_creator")
    rec = await wait_status(svc.registry, res["task_id"], "done")
    # 1 成功 1 失败 1 跳过？不是：3 个都首次下，2 成功 1 失败
    assert rec.summary.startswith("共 3 个：成功 2")
    errs = rec.errors
    assert len(errs) == 1
    assert errs[0]["aweme_id"] == "A0000000000000002"


async def test_creator_cancel(tmp_path):
    """批量取消：存了 runner 实例，cancel 转发 -> cancelling。"""
    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={
            "collector_factory": fake_collector_factory(make_coll()),
            "make_download_one_fn": make_dl_factory(tmp_path, delay=0.3),
            "index_factory": lambda: make_idx(tmp_path),
            "download_dir": tmp_path / "dl",
        },
    )
    res = await svc.submit(CREATOR_URL, kind="douyin_creator")
    # 等 runner 存进注册表（任务进入下载阶段）
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if svc.registry.get_runner(res["task_id"]) is not None:
            break
        await asyncio.sleep(0.02)
    assert svc.registry.get_runner(res["task_id"]) is not None, \
        "批量任务必须保存 runner 实例（HANDOFF 九.3），否则取消是假的"
    cr = await svc.cancel(res["task_id"])
    assert cr["status"] == "cancelling"


async def test_creator_dedup_on_resubmit(tmp_path):
    """重复提交同一作者：去重靠共享索引，第二次跳过已完成的。"""
    shared = make_idx(tmp_path)
    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={
            "collector_factory":
                fake_collector_factory(make_coll()),
            "make_download_one_fn": make_dl_factory(tmp_path),
            "index_factory": lambda: shared,
            "download_dir": tmp_path / "dl",
        },
    )
    r1 = await svc.submit(CREATOR_URL, kind="douyin_creator")
    await wait_status(svc.registry, r1["task_id"], "done")
    assert "成功 1" in svc.registry.get(r1["task_id"]).summary

    r2 = await svc.submit(CREATOR_URL, kind="douyin_creator")
    rec2 = await wait_status(svc.registry, r2["task_id"], "done")
    assert rec2.status == "done", "重复提交应算完成而非失败（HANDOFF 4.4 去重）"
    assert "已下载" in rec2.summary
    assert "无需再次下载" in rec2.summary


# ----------------------------------------------------------------------
# 不支持 kind / 错误输入
# ----------------------------------------------------------------------

async def test_unsupported_kind_fails_immediately(tmp_path):
    """music/playlist/generic_url：本版明确 failed，不假装成功。"""
    svc = AgentService(registry=make_registry(tmp_path))
    for kind in ("music", "playlist", "generic_url"):
        res = await svc.submit("任何输入", kind=kind)
        assert res["status"] == "queued", kind
        rec = await wait_status(svc.registry, res["task_id"], "failed")
        assert "尚未接入" in rec.errors[0]["error"]


async def test_empty_input_auto_rejected(tmp_path):
    svc = AgentService(registry=make_registry(tmp_path))
    res = await svc.submit("", kind="auto")
    assert res["status"] == "failed"
    assert "input 为空" in res["error"]


# ----------------------------------------------------------------------
# 暂停 / 恢复（仅批量任务；方向 A）
# ----------------------------------------------------------------------

async def test_registry_pause_terminal_is_noop(tmp_path):
    """终态任务暂停：状态不变，不报错。"""
    reg = make_registry(tmp_path)
    for st in ("done", "failed", "cancelled", "lost"):
        rec = AgentTaskRecord(task_id=f"t_{st}", kind="douyin_creator", status=st)
        reg.add(rec)
        assert reg.pause(f"t_{st}") == st
    with pytest.raises(KeyError):
        reg.pause("nope")


async def test_registry_pause_single_work_unsupported(tmp_path):
    """单作品任务（无 BatchRunner）暂停 → unsupported，不假装成功。"""
    reg = make_registry(tmp_path)
    reg.add(AgentTaskRecord(task_id="w1", kind="douyin_work", status="running"))
    assert reg.pause("w1") == "unsupported"
    assert reg.get("w1").status == "running"


async def test_creator_pause_resume_continues(tmp_path):
    """批量 pause→状态 paused→resume→继续下载到 done。"""
    release = asyncio.Event()

    def dl_factory(**kw):
        async def dl_one(work, task_id):
            await release.wait()   # 卡住，直到测试放行
            p = tmp_path / f"{work.aweme_id}.mp4"
            p.write_bytes(b"x")
            return [p]
        return dl_one

    svc = AgentService(
        registry=make_registry(tmp_path),
        inject={
            "collector_factory": fake_collector_factory(make_coll()),
            "make_download_one_fn": dl_factory,
            "index_factory": lambda: make_idx(tmp_path),
            "download_dir": tmp_path / "dl",
        },
    )
    res = await svc.submit(CREATOR_URL, kind="douyin_creator")
    tid = res["task_id"]

    # 等 runner 存进注册表（已进入下载阶段）
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if svc.registry.get_runner(tid) is not None:
            break
        await asyncio.sleep(0.02)
    runner = svc.registry.get_runner(tid)
    assert runner is not None

    pr = await svc.pause(tid)
    assert pr["status"] == "paused"
    assert runner.is_paused is True
    assert (await svc.status(tid))["status"] == "paused"

    rr = await svc.resume(tid)
    assert rr["status"] == "running"
    assert runner.is_paused is False

    release.set()
    rec = await wait_status(svc.registry, tid, "done")
    assert rec.status == "done"
    assert "成功 1" in rec.summary


async def test_resume_non_paused_is_noop(tmp_path):
    """非 paused 状态恢复：状态不变（running/done 都不动）。"""
    reg = make_registry(tmp_path)
    reg.add(AgentTaskRecord(task_id="r1", kind="douyin_creator", status="running"))
    assert reg.resume("r1") == "running"
    reg.update("r1", status="done")
    assert reg.resume("r1") == "done"
    with pytest.raises(KeyError):
        reg.resume("nope")


async def test_status_unknown_raises(tmp_path):
    svc = AgentService(registry=make_registry(tmp_path))
    with pytest.raises(KeyError):
        await svc.status("no_such_task")