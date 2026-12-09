"""插件发起的下载在软件「进行中」可见（新问题 1，2026-12-05 真机）。

真机现象：浏览器插件点「下载这个作品」，软件「下载 → 进行中」整段时间
空白，等文件落盘后才在「已完成」里冒出来。

根因：插件走 POST /api/agent/download → agent_service 自己 await 下载链，
从来不经过 download_queue.add_task()。于是
  - active_tasks 里没有它 → /api/queue/status 看不到；
  - download_queue.update_progress() 对未知 task_id 是 no-op → 进度丢失；
  - 桌面端点暂停/取消也找不到人接。

修复：agent 两条链路（单作品 / 作者批量）开跑就 register_external_task()
登记、结束时 finish_external_task() 落终态。执行仍由 agent 自己的协程负责，
不进本队列 _process_task，所以不占并发额度、不会被重复执行；但登记之后
update_progress / set_filename / is_paused / is_cancelled 全按 task_id 命中
—— 这些回调本来就在下载链里按 task_id 查，一行都不用改。

本文件只测 download_queue 这一侧的可观测契约（agent 侧接线见
test_agent_service.py::test_single_work_registers_into_download_queue）。
"""

import pytest

from downloadkit.download_queue import DownloadQueue, TaskStatus
from downloadkit.routes import queue as queue_mod


@pytest.fixture
def q():
    return DownloadQueue(max_concurrent=3, cleanup_interval=600)


def test_register_external_task_visible_in_status(q):
    """登记后 get_queue_status 必须能看到它（这就是「进行中」的数据源）"""
    q.register_external_task("agent_douyin_work_1", platform="douyin",
                             title="测试作品")

    status = q.get_queue_status()
    ids = [t["task_id"] for t in status["tasks"]]
    assert "agent_douyin_work_1" in ids
    assert status["downloading"] == 1

    row = next(t for t in status["tasks"]
               if t["task_id"] == "agent_douyin_work_1")
    assert row["status"] == "downloading"
    assert row["platform"] == "douyin"
    assert row["title"] == "测试作品"


def test_register_external_task_marked_external(q):
    """外部任务要带 external 标记：前端据此不给失败行「重试」（点了只会报错）"""
    q.register_external_task("ext-1")
    row = q.get_queue_status()["tasks"][0]
    assert row["external"] is True

    # 普通任务不能被误标
    import asyncio

    async def _noop(task):
        pass

    asyncio.get_event_loop_policy().new_event_loop().run_until_complete(
        q.add_task("normal-1", "https://e/x.mp4", "douyin", "普通", _noop))
    normal = next(t for t in q.get_queue_status()["tasks"]
                  if t["task_id"] == "normal-1")
    assert normal["external"] is False


def test_update_progress_now_lands(q):
    """登记后进度回调不再被丢弃（未登记时 update_progress 是 no-op）"""
    q.register_external_task("ext-2")

    # 未登记的 task_id 仍然是 no-op，不能因为改这里就凭空造任务
    q.update_progress("nobody", 0.5, 100, 200)
    assert "nobody" not in q.active_tasks

    q.update_progress("ext-2", 0.42, 4200, 10000)
    task = q.active_tasks["ext-2"]
    assert task.progress == pytest.approx(0.42)
    assert task.downloaded_size == 4200
    assert task.file_size == 10000


def test_set_title_backfills(q):
    """解析出真实标题后回填，列表里别一直显示占位串"""
    q.register_external_task("ext-3", title="占位")
    q.set_title("ext-3", "真实标题")
    assert q.active_tasks["ext-3"].title == "真实标题"
    # 空标题不清空已有值
    q.set_title("ext-3", "")
    assert q.active_tasks["ext-3"].title == "真实标题"


def test_finish_external_task_completed(q):
    q.register_external_task("ext-4")
    q.finish_external_task("ext-4", TaskStatus.COMPLETED,
                           filename="作品名.mp4")
    task = q.active_tasks["ext-4"]
    assert task.status == TaskStatus.COMPLETED
    assert task.filename == "作品名.mp4"
    assert task.progress == 1.0

    status = q.get_queue_status()
    assert any(t["task_id"] == "ext-4" and t["status"] == "completed"
               for t in status["tasks"])


def test_finish_external_task_failed_carries_error(q):
    q.register_external_task("ext-5")
    q.finish_external_task("ext-5", TaskStatus.FAILED, error="网络断了")
    task = q.active_tasks["ext-5"]
    assert task.status == TaskStatus.FAILED
    assert task.error == "网络断了"


def test_finish_external_task_clears_pending_signals(q):
    """收尾要把暂停/取消标记清掉，否则同 id 复用会串状态"""
    q.register_external_task("ext-6")
    q.pause_task("ext-6")
    q.finish_external_task("ext-6", TaskStatus.CANCELLED)
    assert q.is_paused("ext-6") is False
    assert q.is_cancelled("ext-6") is False


def test_finish_unknown_task_is_noop(q):
    """收尾不存在的任务不能炸（任务可能已被 cleanup 清掉）"""
    q.finish_external_task("ghost", TaskStatus.COMPLETED)   # 不抛异常即通过


def test_external_task_not_consumed_by_cleanup_while_running(q):
    """进行中的外部任务不能被 cleanup 清掉"""
    q.register_external_task("ext-7")
    removed = q.cleanup_completed()
    assert removed == []
    assert "ext-7" in q.active_tasks


def test_external_task_cleaned_up_after_terminal(q):
    """落终态后才允许被 cleanup 收走（否则「进行中」永远挂一条僵尸行）"""
    q.register_external_task("ext-8")
    q.finish_external_task("ext-8", TaskStatus.COMPLETED)
    removed = q.cleanup_completed()
    assert "ext-8" in removed
    assert "ext-8" not in q.active_tasks


def test_resume_external_task_flips_back_to_downloading(q):
    """外部任务恢复时不能当普通任务重新入队（会重复执行）。

    它自己的协程还在跑，只要把状态翻回 downloading、清掉暂停标记即可，
    下载链的分块循环看到 is_paused 变 False 会自己继续。
    """
    q.register_external_task("ext-9")
    q.pause_task("ext-9")
    assert q.active_tasks["ext-9"].status == TaskStatus.PAUSED

    q.resume_task("ext-9")
    task = q.active_tasks["ext-9"]
    assert task.status == TaskStatus.DOWNLOADING
    assert q.is_paused("ext-9") is False
    # 没有被塞进执行队列
    assert q.queue.empty()


def test_cancel_signal_reaches_external_task(q):
    """桌面端点取消写的就是这组标记，下载链的检查点读同一份"""
    q.register_external_task("ext-10")
    q.cancel_task("ext-10")
    assert q.is_cancelled("ext-10") is True
    assert q.active_tasks["ext-10"].status == TaskStatus.CANCELLED


# ----------------------------------------------------------------------
# 接口层：软件「进行中」读的就是 /api/queue/status，这里验 JSON 里真带出来
# ----------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_queue_status_exposes_external_task(monkeypatch):
    """/api/queue/status 是软件「进行中」的唯一数据源，

    agent 登记的外部任务必须原样出现在 tasks 里 —— 这就是新问题 1
    （插件下载中不显示）在接口层的落点。
    """
    import server

    q_isolated = DownloadQueue(3)
    monkeypatch.setattr(queue_mod, "download_queue", q_isolated)
    monkeypatch.setattr(queue_mod, "_downloads", {})

    q_isolated.register_external_task("agent_douyin_work_999",
                                      platform="douyin", title="插件作品")
    q_isolated.update_progress("agent_douyin_work_999", 0.3, 100, 300)

    status = await server.api_queue_status()
    row = next((t for t in status["tasks"]
                if t["task_id"] == "agent_douyin_work_999"), None)
    assert row is not None, "外部任务没出现在 /api/queue/status 里"
    assert row["status"] == "downloading"
    assert row["title"] == "插件作品"
    assert row["platform"] == "douyin"
    assert row["progress"] == pytest.approx(0.3)
    assert row["downloaded_size"] == 100
    assert row["external"] is True
    # 统计口径也得算进去，否则角标会显示 0
    assert status["downloading"] == 1


@pytest.mark.asyncio
async def test_api_queue_status_external_task_finished(monkeypatch):
    """收尾后接口层也要如实反映终态（否则「进行中」一直挂着一条僵尸行）"""
    import server

    q2 = DownloadQueue(3)
    monkeypatch.setattr(queue_mod, "download_queue", q2)
    monkeypatch.setattr(queue_mod, "_downloads", {})

    q2.register_external_task("agent_douyin_work_finished")
    q2.finish_external_task("agent_douyin_work_finished",
                            TaskStatus.COMPLETED, filename="x.mp4")

    status = await server.api_queue_status()
    row = next(t for t in status["tasks"]
               if t["task_id"] == "agent_douyin_work_finished")
    assert row["status"] == "completed"
    assert row["filename"] == "x.mp4"
