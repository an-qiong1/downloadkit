"""阶段二：失败任务自动补下（2026-12-27）

覆盖：
- 错误分类白名单（临时可重试 / 永久不重试 / 未知不重试）
- 队列级自动重试成功、上限、手动重试清空额度、取消/暂停不执行、清理不误删
- 歌单批量临时失败自动补下，完成后失败计数归零
"""
import asyncio

import pytest

from downloadkit import download_queue as dq
from downloadkit.download_queue import (
    DownloadQueue, TaskStatus, AUTO_RETRY_MAX,
    classify_download_error, RETRYABLE_ERROR_KINDS,
)


@pytest.mark.parametrize("error,kind", [
    ("下载超时（超过 90s 整首预算）", "timeout"),
    ("gequbao 源级超时", "source_timeout"),
    ("httpx.ConnectError: connection refused", "network"),
    ("Client error '429 Too Many Requests'", "rate_limited"),
    ("Server error '503 Service Unavailable'", "server_error"),
    ("stream interrupted: incomplete read", "stream_interrupted"),
    ("未完成分片：缺 3 个", "incomplete_chunk"),
])
def test_transient_errors_are_retryable(error, kind):
    got = classify_download_error(error)
    assert got == kind
    assert got in RETRYABLE_ERROR_KINDS


@pytest.mark.parametrize("error,kind", [
    ("请先登录抖音（未登录）", "login_required"),
    ("需要黑胶 VIP 会员", "vip_required"),
    ("疑似试听片段（会员/版权限制）", "preview_only"),
    ("无效链接", "invalid_link"),
    ("解析失败：cannot parse response", "parse_failed"),
    ("不支持的音频格式", "unsupported_format"),
])
def test_permanent_errors_are_not_retryable(error, kind):
    got = classify_download_error(error)
    assert got == kind
    assert got not in RETRYABLE_ERROR_KINDS


def test_unknown_error_not_retryable_by_default():
    assert classify_download_error("something weird happened") == "unknown"
    assert classify_download_error("") == "unknown"


async def _drain_one(q):
    task, func = q.queue.get_nowait()
    await q._process_task(task, func)
    return task


async def _add_and_run(q, task_id, platform="music", func=None):
    """模拟队列调度器：取走原始入队项并执行 _process_task。"""
    task = await q.add_task(task_id, "u", platform, "标题", func)
    await _drain_one(q)
    return task


@pytest.mark.asyncio
async def test_queue_auto_retry_succeeds_and_keeps_progress(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 0.01)
    q = DownloadQueue(max_concurrent=1)
    calls = {"n": 0}

    async def func(task):
        calls["n"] += 1
        if calls["n"] == 1:
            task.progress = 0.4
            task.downloaded_size = 400
            raise RuntimeError("ReadTimeout: timed out")
        task.filename = "ok.mp3"

    task = await _add_and_run(q, "t1", func=func)
    assert task.status == TaskStatus.FAILED
    assert task.last_error_kind == "timeout"
    assert task.retry_count == 1
    assert task.next_retry_at > 0
    assert task.progress == 0.4, "失败时不能清进度"

    await asyncio.sleep(0.05)
    assert task.status == TaskStatus.PENDING
    assert task.next_retry_at == 0
    assert task.progress == 0.4, "自动重试入队时进度回退了"
    await _drain_one(q)
    assert calls["n"] == 2
    assert task.status == TaskStatus.COMPLETED
    assert task.retry_count == 0
    assert task.last_error_kind == ""


@pytest.mark.asyncio
async def test_queue_permanent_error_no_auto_retry(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 0.01)
    q = DownloadQueue(max_concurrent=1)
    calls = {"n": 0}

    async def func(task):
        calls["n"] += 1
        raise RuntimeError("疑似试听片段（会员/版权限制）")

    task = await _add_and_run(q, "t2", func=func)
    await asyncio.sleep(0.05)
    assert calls["n"] == 1
    assert task.status == TaskStatus.FAILED
    assert task.retry_count == 0
    assert task.next_retry_at == 0
    assert task.last_error_kind == "preview_only"
    assert q.queue.empty()


@pytest.mark.asyncio
async def test_queue_auto_retry_stops_at_max(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 0.01)
    q = DownloadQueue(max_concurrent=1)
    calls = {"n": 0}

    async def func(task):
        calls["n"] += 1
        raise RuntimeError("HTTP 503 Service Unavailable")

    task = await _add_and_run(q, "t3", platform="video", func=func)
    for expected in range(1, AUTO_RETRY_MAX + 1):
        assert task.retry_count == expected
        assert task.next_retry_at > 0
        await asyncio.sleep(0.05)
        await _drain_one(q)
        assert task.status == TaskStatus.FAILED
    assert calls["n"] == 1 + AUTO_RETRY_MAX
    assert task.retry_count == AUTO_RETRY_MAX
    assert task.next_retry_at == 0
    await asyncio.sleep(0.05)
    assert q.queue.empty(), "达到上限后不应再安排自动重试"


@pytest.mark.asyncio
async def test_queue_cancel_cancels_pending_auto_retry(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 30.0)
    q = DownloadQueue(max_concurrent=1)

    async def func(task):
        raise RuntimeError("timeout")

    task = await _add_and_run(q, "t4", func=func)
    assert task.retry_count == 1
    q.cancel_task("t4")
    task = q.active_tasks["t4"]
    assert task.status == TaskStatus.CANCELLED
    assert task.next_retry_at == 0
    await asyncio.sleep(0.02)
    assert q.queue.empty()
    assert "t4" not in q._auto_retry_tasks


@pytest.mark.asyncio
async def test_queue_pause_cancels_pending_auto_retry(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 0.05)
    q = DownloadQueue(max_concurrent=1)
    calls = {"n": 0}

    async def func(task):
        calls["n"] += 1
        raise RuntimeError("timeout")

    task = await _add_and_run(q, "t5", func=func)
    q.pause_task("t5")
    await asyncio.sleep(0.1)
    assert task.status == TaskStatus.PAUSED
    assert task.next_retry_at == 0
    assert calls["n"] == 1
    assert q.queue.empty()


@pytest.mark.asyncio
async def test_cleanup_keeps_failed_task_pending_auto_retry(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 30.0)
    q = DownloadQueue(max_concurrent=1)

    async def func(task):
        raise RuntimeError("timeout")

    task = await _add_and_run(q, "t6", func=func)
    assert q.cleanup_completed() == [], "仍待自动重试的任务被清理循环提前删了"
    assert "t6" in q.active_tasks
    q.cancel_task("t6")
    assert "t6" in q.cleanup_completed()


@pytest.mark.asyncio
async def test_manual_retry_resets_auto_retry_quota(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 30.0)
    q = DownloadQueue(max_concurrent=1)

    async def func(task):
        raise RuntimeError("timeout")

    task = await _add_and_run(q, "t7", func=func)
    assert task.retry_count == 1
    assert await q.retry_task("t7") is True
    assert task.status == TaskStatus.PENDING
    assert task.retry_count == 0
    assert task.next_retry_at == 0
    assert task.last_error_kind == ""
    assert "t7" not in q._auto_retry_tasks


@pytest.mark.asyncio
async def test_external_task_never_auto_retries(monkeypatch):
    monkeypatch.setattr(dq, "compute_auto_retry_delay", lambda i: 0.01)
    q = DownloadQueue(max_concurrent=1)

    async def func(task):
        raise RuntimeError("timeout")

    t = q.register_external_task.__self__ if False else None  # noqa: F841
    from downloadkit.download_queue import DownloadTask
    task = DownloadTask(task_id="ext1", url="u", platform="p", title="x",
                        download_func=func)
    task._external = True
    task.status = TaskStatus.FAILED
    task.error = "timeout"
    q.active_tasks["ext1"] = task
    q._on_task_failed(task)
    assert task.retry_count == 0
    assert task.next_retry_at == 0


@pytest.mark.asyncio
async def test_playlist_batch_auto_retries_transient_failures(monkeypatch):
    import server
    from downloadkit.routes import playlist as playlist_mod
    from downloadkit.routes import queue as queue_mod
    from downloadkit.platforms.base import PlaylistInfo, SongInfo

    q = DownloadQueue(max_concurrent=3)
    d = {}
    for mod in (queue_mod, playlist_mod):
        monkeypatch.setattr(mod, "download_queue", q)
        monkeypatch.setattr(mod, "_downloads", d)
    monkeypatch.setattr(server, "download_queue", q)
    monkeypatch.setattr(server, "_downloads", d)

    n = 5
    pl = PlaylistInfo(
        name="测试歌单", platform="soda", song_count=n,
        songs=[SongInfo(title=f"歌{i}", artist=f"手{i}", album="",
                        platform="soda", song_id=f"sid{i}") for i in range(n)],
    )

    async def fake_parse(url):
        return pl

    monkeypatch.setattr(playlist_mod, "parse_playlist", fake_parse)
    monkeypatch.setattr(playlist_mod, "compute_auto_retry_delay", lambda i: 0.01)

    attempts = {i: 0 for i in range(n)}

    class _FakePath:
        name = "歌.mp3"

    async def fake_download_song(song, task_id=None):
        idx = int(song.song_id.replace("sid", ""))
        attempts[idx] += 1
        if idx in (1, 3) and attempts[idx] == 1:
            raise RuntimeError("Client error '429 Too Many Requests'")
        return _FakePath()

    monkeypatch.setattr(playlist_mod, "download_song", fake_download_song)

    r = await server.api_playlist_batch_download(
        server.PlaylistBatchDownloadRequest(url="u", batch_size=5)
    )
    tid = r["task_id"]

    async def run_all_pending():
        while not q.queue.empty():
            tt, ff = q.queue.get_nowait()
            if tt.task_id.startswith(tid):
                await q._process_task(tt, ff)

    # 初次 5 首并发出队跑完（其中 2 首临时失败）
    await run_all_pending()

    info = d[tid]
    assert info["status"] == "done"
    assert info["failed"] == 2
    assert info["auto_retry_pending"] is True
    assert info["retry_count"] == 1
    assert info["next_retry_at"] > 0
    for idx in (1, 3):
        s = info["songs"][idx]
        assert s["last_error_kind"] == "rate_limited"
        assert s["retry_count"] == 1
        assert s["next_retry_at"] > 0

    # 等定时器触发自动重入队
    await asyncio.sleep(0.05)
    assert info["status"] == "downloading"
    assert info["auto_retry_pending"] is False
    assert info["failed"] == 0, "重入队时失败计数应回退"
    assert info["completed"] == 3, "已完成曲目不能重下"

    # 跑自动补下的两首
    assert q.queue.qsize() == 2
    await run_all_pending()
    assert attempts[1] == 2 and attempts[3] == 2
    assert all(attempts[i] == 1 for i in (0, 2, 4)), "已完成曲目被重复下载"
    assert info["completed"] == 5
    assert info["failed"] == 0
    assert info["status"] == "done"
    assert info["auto_retry_pending"] is False