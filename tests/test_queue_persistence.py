# -*- coding: utf-8 -*-
"""M1 下载队列持久化正式单元测试。

覆盖：
  - 状态文件默认路径、原子写（临时文件 + os.replace）、写失败保留旧状态且无临时残留；
  - 缺失 / 损坏 JSON / 非对象 / 非 UTF-8 / 缺字段 / 非法记录的降级；
  - 各状态恢复规则（resume True/False、paused、failed、completed/cancelled）；
  - 进度 / 文件名节流写入，状态变化立即写入，外部任务与未声明 task_kind 的任务不落盘；
  - 任务字段往返，music / video / video_batch / playlist_song / subscription_video
    的真实重建与执行（全部依赖均以假函数替换，不联网、不写真实下载目录/历史/用户目录）；
  - 歌单批量父记录、songs 整型下标、_songs 歌曲列表、lane 并发额度恢复与收尾；
  - 重复记录、终态、缺失或损坏父记录不复活。
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

import downloadkit.download_queue as dq_mod
import downloadkit.queue_persistence as qp
from downloadkit.download_queue import DownloadQueue, DownloadTask, TaskStatus
from downloadkit.platforms.base import SongInfo


ZERO_SUMMARY = {"restored": 0, "requeued": 0, "paused": 0, "failed": 0, "skipped": 0}


class FakeClock:
    """只替换 download_queue / queue_persistence 模块里的 time 引用，测试结束由 monkeypatch 复原。"""

    def __init__(self) -> None:
        self.now = 1_700_000_000.0

    def time(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    fake = FakeClock()
    monkeypatch.setattr(dq_mod, "time", fake)
    monkeypatch.setattr(qp, "time", fake)
    return fake


@pytest.fixture(autouse=True)
def isolated_downloads(monkeypatch):
    """把各路由模块绑定的 _downloads 统一换成测试专用字典，绝不碰真实全局表与磁盘。"""
    fake: dict = {}
    from downloadkit.routes import _state, account, music, playlist, queue as queue_routes, video

    for mod in (_state, account, music, playlist, queue_routes, video):
        monkeypatch.setattr(mod, "_downloads", fake)
    return fake


def _video_payload(tag: str = "1") -> dict:
    return {"req": {"url": f"https://www.douyin.com/video/{tag}", "platform": "douyin"}}


def _video_record(task_id: str, status: str = "pending", **overrides) -> dict:
    rec = {
        "task_id": task_id,
        "url": f"https://www.douyin.com/video/{task_id}",
        "platform": "douyin",
        "title": f"标题-{task_id}",
        "status": status,
        "progress": 0.0,
        "filename": "",
        "error": "",
        "file_size": 0,
        "downloaded_size": 0,
        "lane": "",
        "task_kind": "video",
        "payload": _video_payload(task_id),
        "created_at": 100.0,
        "updated_at": 200.0,
    }
    rec.update(overrides)
    return rec


def _song_payload(song: SongInfo, idx: int, batch_tid: str, lane_size: int) -> dict:
    """与 routes/playlist.py、routes/account.py 入队时的 payload 结构保持一致。"""
    return {
        "song": {
            "title": song.title or "",
            "artist": song.artist or "",
            "album": getattr(song, "album", "") or "",
            "duration": int(getattr(song, "duration", 0) or 0),
            "platform": song.platform or "",
            "song_id": str(song.song_id or ""),
            "cover": getattr(song, "cover", "") or "",
        },
        "idx": idx,
        "batch_tid": batch_tid,
        "lane_size": lane_size,
    }


def _song_record(task_id: str, song: SongInfo, idx: int, batch_tid: str,
                 lane_size: int, status: str = "paused", **overrides) -> dict:
    rec = {
        "task_id": task_id,
        "url": str(song.song_id or ""),
        "platform": song.platform or "netease",
        "title": f"{idx + 1}. {song.title} - {song.artist}",
        "status": status,
        "progress": 0.0,
        "filename": "",
        "error": "",
        "file_size": 0,
        "downloaded_size": 0,
        "lane": f"batch:{batch_tid}",
        "task_kind": "playlist_song",
        "payload": _song_payload(song, idx, batch_tid, lane_size),
        "created_at": 100.0 + idx,
        "updated_at": 200.0 + idx,
    }
    rec.update(overrides)
    return rec


def _write_state(path: Path, records: list, clock: FakeClock, downloads: dict | None = None) -> dict:
    payload = {
        "schema_version": qp.SCHEMA_VERSION,
        "updated_at": clock.now,
        "tasks": records,
        "downloads": {} if downloads is None else downloads,
    }
    assert qp.save_state_file(path, payload) is True
    return payload


def _read_state(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _tasks_on_disk(path: Path) -> list:
    return _read_state(path)["tasks"]


# ======================================================================
# 一、状态文件读写：默认路径、原子写、坏文件降级
# ======================================================================

class TestStateFileIO:
    def test_default_state_path_points_to_user_downloadkit_queue_state(self):
        p = qp.default_state_path()
        assert p == Path.home() / ".downloadkit" / "queue_state.json"
        assert p.is_absolute()

    def test_save_state_file_is_atomic_replace_and_leaves_no_temp(self, tmp_path, monkeypatch):
        path = tmp_path / "nested" / "queue_state.json"
        payload = {
            "schema_version": 1,
            "updated_at": 1.5,
            "tasks": [{"title": "晴天 - 周杰伦", "progress": 0.25}],
            "downloads": {},
        }
        real_replace = os.replace
        calls = []

        def spy(src, dst):
            src_p, dst_p = Path(src), Path(dst)
            calls.append((src_p, dst_p))
            assert src_p != dst_p
            # replace 之前临时文件必须已经完整写好
            assert src_p.exists()
            assert json.loads(src_p.read_text(encoding="utf-8")) == payload
            return real_replace(src, dst)

        monkeypatch.setattr(qp, "os", SimpleNamespace(getpid=os.getpid, replace=spy))

        assert qp.save_state_file(path, payload) is True
        assert len(calls) == 1
        src, dst = calls[0]
        assert dst == path
        assert src.parent == path.parent
        assert src.name == f"queue_state.json.{os.getpid()}.tmp"
        assert not src.exists()
        assert [p.name for p in path.parent.iterdir()] == ["queue_state.json"]
        text = path.read_text(encoding="utf-8")
        assert text.endswith("\n")
        # ensure_ascii=False：中文原样落盘
        assert "晴天 - 周杰伦" in text and "\\u6674" not in text
        assert json.loads(text) == payload

    def test_save_state_file_overwrites_previous_state_without_leftovers(self, tmp_path):
        path = tmp_path / "queue_state.json"
        old = {"schema_version": 1, "tasks": [{"task_id": "old"}], "downloads": {}}
        new = {"schema_version": 1, "tasks": [{"task_id": "new"}], "downloads": {}}
        assert qp.save_state_file(path, old) is True
        assert qp.save_state_file(path, new) is True
        assert _read_state(path) == new
        assert [p.name for p in tmp_path.iterdir()] == ["queue_state.json"]

    def test_replace_failure_keeps_old_file_and_cleans_temp(self, tmp_path, monkeypatch):
        path = tmp_path / "queue_state.json"
        old = {"schema_version": 1, "tasks": [{"task_id": "old"}], "downloads": {}}
        new = {"schema_version": 1, "tasks": [{"task_id": "new"}], "downloads": {}}
        assert qp.save_state_file(path, old) is True
        before = path.read_bytes()

        def fail_replace(src, dst):
            raise OSError("replace denied")

        monkeypatch.setattr(qp, "os", SimpleNamespace(getpid=os.getpid(), replace=fail_replace))
        assert qp.save_state_file(path, new) is False
        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == ["queue_state.json"]

    def test_serialization_failure_keeps_old_file_and_cleans_temp(self, tmp_path):
        path = tmp_path / "queue_state.json"
        old = {"schema_version": 1, "tasks": [{"task_id": "old"}], "downloads": {}}
        assert qp.save_state_file(path, old) is True
        before = path.read_bytes()
        # object() 不可 JSON 序列化：json.dumps 阶段就抛 TypeError
        assert qp.save_state_file(path, {"bad": object()}) is False
        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == ["queue_state.json"]

    def test_mkdir_failure_returns_false_without_touching_blocker(self, tmp_path):
        blocker = tmp_path / "blocker"
        blocker.write_text("i am a file", encoding="utf-8")
        assert qp.save_state_file(blocker / "queue_state.json", {"tasks": []}) is False
        assert blocker.read_text(encoding="utf-8") == "i am a file"
        assert [p.name for p in tmp_path.iterdir()] == ["blocker"]

    def test_load_state_file_missing_and_valid(self, tmp_path):
        path = tmp_path / "queue_state.json"
        assert qp.load_state_file(path) is None
        data = {"schema_version": 1, "tasks": [], "downloads": {}}
        assert qp.save_state_file(path, data) is True
        assert qp.load_state_file(path) == data

    def test_load_state_file_corrupt_json_backs_up_and_returns_none(self, tmp_path):
        path = tmp_path / "queue_state.json"
        broken = '{"schema_version": 1, "tasks": ['
        path.write_text(broken, encoding="utf-8")
        assert qp.load_state_file(path) is None
        backup = path.with_suffix(path.suffix + ".corrupt")
        assert not path.exists()
        assert backup.read_text(encoding="utf-8") == broken

    @pytest.mark.parametrize("text", ["[]", "[1, 2]", '"hello"', "123", "null", "true"])
    def test_load_state_file_non_object_json_degrades(self, tmp_path, text):
        path = tmp_path / "queue_state.json"
        path.write_text(text, encoding="utf-8")
        assert qp.load_state_file(path) is None
        # 非对象只忽略、不备份；原文件仍在
        assert path.read_text(encoding="utf-8") == text

    def test_load_state_file_invalid_utf8_backs_up_and_returns_none(self, tmp_path):
        path = tmp_path / "queue_state.json"
        raw = b'{"schema_version": 1, "tasks": [\xff\xfe\x80'
        path.write_bytes(raw)
        assert qp.load_state_file(path) is None
        backup = path.with_suffix(path.suffix + ".corrupt")
        assert not path.exists()
        assert backup.read_bytes() == raw


# ======================================================================
# 二、restore_state 对损坏/非法状态文件的降级
# ======================================================================

class TestCorruptStateRestore:
    def test_corrupt_json_degrades_to_empty_queue(self, tmp_path, clock):
        path = tmp_path / "queue_state.json"
        path.write_text("{broken", encoding="utf-8")
        q = DownloadQueue()
        q.set_state_path(path)
        assert q.restore_state() == ZERO_SUMMARY
        assert q.active_tasks == {}
        assert q.queue.qsize() == 0
        assert q.restored_count == 0
        assert path.with_suffix(".json.corrupt").exists() and not path.exists()

    def test_invalid_utf8_degrades_to_empty_queue_without_raising(self, tmp_path, clock):
        path = tmp_path / "queue_state.json"
        raw = b"\xff\xfe\x00\x80 not utf-8"
        path.write_bytes(raw)
        q = DownloadQueue()
        q.set_state_path(path)
        assert q.restore_state(resume_interrupted=False) == ZERO_SUMMARY
        assert q.active_tasks == {} and q.queue.qsize() == 0
        backup = path.with_suffix(".json.corrupt")
        assert backup.read_bytes() == raw and not path.exists()

    @pytest.mark.parametrize("text", ["[]", '"oops"', "null", "42"])
    def test_non_object_top_level_json_degrades_and_keeps_file(self, tmp_path, clock, text):
        path = tmp_path / "queue_state.json"
        path.write_text(text, encoding="utf-8")
        q = DownloadQueue()
        q.set_state_path(path)
        assert q.restore_state() == ZERO_SUMMARY
        assert q.active_tasks == {} and q.queue.qsize() == 0
        assert path.read_text(encoding="utf-8") == text

    @pytest.mark.parametrize("payload", [
        {"schema_version": 1},
        {"schema_version": 1, "tasks": "oops"},
        {"schema_version": 1, "tasks": 123},
        {"schema_version": 1, "tasks": {"0": {}}},
        {"schema_version": 1, "downloads": {"ghost": {"status": "downloading"}}},
    ])
    def test_missing_or_invalid_tasks_field_degrades_to_empty(self, tmp_path, clock, payload):
        path = tmp_path / "queue_state.json"
        assert qp.save_state_file(path, payload) is True
        q = DownloadQueue()
        q.set_state_path(path)
        assert q.restore_state() == ZERO_SUMMARY
        assert q.active_tasks == {} and q.queue.qsize() == 0
        normalized = _read_state(path)
        assert normalized["tasks"] == []
        assert isinstance(normalized["downloads"], dict)

    def test_malformed_records_are_skipped_individually_without_raising(self, tmp_path, clock):
        path = tmp_path / "queue_state.json"
        good = _video_record("good")
        records = [
            "not-a-dict",
            123,
            None,
            ["x"],
            {"task_kind": "video", "payload": _video_payload("no-id")},          # 缺 task_id
            {"task_id": "no-kind", "payload": _video_payload("no-kind")},        # 缺 task_kind
            _video_record("unknown-kind", task_kind="no_such_kind"),
            _video_record("missing-req", payload={}),
            _video_record("bad-req-type", payload={"req": "oops"}),
            _video_record("invalid-req-fields", payload={"req": {"platform": "douyin"}}),
            _video_record("bad-progress", progress="abc"),
            _video_record("bad-created-at", created_at="not-a-number"),
            good,
            _video_record("good", title="重复记录应被忽略"),
        ]
        _write_state(path, records, clock)
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()
        assert summary == {
            "restored": 1, "requeued": 1, "paused": 0, "failed": 0, "skipped": len(records) - 1,
        }
        assert list(q.active_tasks) == ["good"]
        assert q.active_tasks["good"].title == "标题-good"
        assert q.active_tasks["good"].status == TaskStatus.PENDING
        assert q.queue.qsize() == 1
        # 规范化后的文件只剩有效记录
        assert [r["task_id"] for r in _tasks_on_disk(path)] == ["good"]
        assert q.restored_count == 1

    def test_unknown_status_falls_back_to_pending_without_raising(self, tmp_path, clock):
        """实现注释约定：文件里残留的未知非终态按 pending 续跑，不因枚举转换失败中断整份恢复。"""
        path = tmp_path / "queue_state.json"
        _write_state(path, [_video_record("odd", status="mystery-state")], clock)
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()
        assert summary == {"restored": 1, "requeued": 1, "paused": 0, "failed": 0, "skipped": 0}
        assert q.active_tasks["odd"].status == TaskStatus.PENDING
        assert q.queue.qsize() == 1


# ======================================================================
# 三、恢复规则：各状态、resume True/False、手动恢复/重试、终态不复活
# ======================================================================

class TestRestoreRules:
    def test_default_resume_rules_cover_all_six_statuses(self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        records = [
            _video_record("pending", status="pending"),
            _video_record("downloading", status="downloading", progress=0.4,
                          downloaded_size=40, file_size=100),
            _video_record("paused", status="paused", progress=0.5),
            _video_record("failed", status="failed", error="网络中断", progress=0.3,
                          filename="partial.mp4"),
            _video_record("completed", status="completed", progress=1.0),
            _video_record("cancelled", status="cancelled"),
        ]
        _write_state(path, records, clock)
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()  # 默认 resume_interrupted=True

        assert summary == {"restored": 4, "requeued": 2, "paused": 1, "failed": 1, "skipped": 2}
        assert q.restored_count == 4
        assert set(q.active_tasks) == {"pending", "downloading", "paused", "failed"}
        assert q.active_tasks["pending"].status == TaskStatus.PENDING
        # 上次异常退出时在跑：默认重新入队，而不是直接恢复成 downloading
        assert q.active_tasks["downloading"].status == TaskStatus.PENDING
        assert q.active_tasks["downloading"].progress == 0.4
        assert q.active_tasks["downloading"].downloaded_size == 40
        assert q.active_tasks["paused"].status == TaskStatus.PAUSED
        assert q.is_paused("paused") is True
        assert not q.is_paused("pending") and not q.is_paused("downloading")
        assert q.active_tasks["failed"].status == TaskStatus.FAILED
        assert q.active_tasks["failed"].error == "网络中断"
        assert q.active_tasks["failed"].filename == "partial.mp4"
        assert "completed" not in q.active_tasks and "cancelled" not in q.active_tasks

        entries = []
        while not q.queue.empty():
            entries.append(q.queue.get_nowait())
        assert [t.task_id for t, _ in entries] == ["pending", "downloading"]
        assert all(callable(fn) for _, fn in entries)
        assert [t.status for t, _ in entries] == [TaskStatus.PENDING, TaskStatus.PENDING]

        # 恢复后文件被规范化：downloading 已变 pending，终态不留在待恢复列表
        disk = {r["task_id"]: r for r in _tasks_on_disk(path)}
        assert set(disk) == {"pending", "downloading", "paused", "failed"}
        assert disk["pending"]["status"] == "pending"
        assert disk["downloading"]["status"] == "pending"
        assert disk["paused"]["status"] == "paused"
        assert disk["failed"]["status"] == "failed"
        assert disk["failed"]["error"] == "网络中断"

    @pytest.mark.asyncio
    async def test_without_auto_resume_interrupted_become_paused_then_manual_resume_requeues(
            self, tmp_path, clock):
        path = tmp_path / "queue_state.json"
        records = [
            _video_record("pending", status="pending"),
            _video_record("downloading", status="downloading", progress=0.2),
            _video_record("paused", status="paused"),
            _video_record("failed", status="failed", error="boom"),
        ]
        _write_state(path, records, clock)
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state(resume_interrupted=False)

        assert summary == {"restored": 4, "requeued": 0, "paused": 3, "failed": 1, "skipped": 0}
        for tid in ("pending", "downloading", "paused"):
            assert q.active_tasks[tid].status == TaskStatus.PAUSED
            assert q.is_paused(tid) is True
        assert q.active_tasks["failed"].status == TaskStatus.FAILED
        assert not q.is_paused("failed")
        assert q.queue.qsize() == 0

        disk = {r["task_id"]: r for r in _tasks_on_disk(path)}
        assert disk["pending"]["status"] == "paused"
        assert disk["downloading"]["status"] == "paused"
        assert disk["paused"]["status"] == "paused"
        assert disk["failed"]["status"] == "failed"

        # 关闭自动恢复后，用户手动点「恢复」：仅该任务重新入队并立即写盘
        q.resume_task("pending")
        await asyncio.sleep(0)
        assert q.active_tasks["pending"].status == TaskStatus.PENDING
        assert not q.is_paused("pending")
        assert q.queue.qsize() == 1
        task, fn = q.queue.get_nowait()
        assert task.task_id == "pending" and callable(fn)
        disk = {r["task_id"]: r for r in _tasks_on_disk(path)}
        assert disk["pending"]["status"] == "pending"
        assert disk["downloading"]["status"] == "paused"

    @pytest.mark.asyncio
    async def test_restored_failed_task_stays_retryable(self, tmp_path, clock):
        path = tmp_path / "queue_state.json"
        records = [
            _video_record("failed-task", status="failed", error="网络中断",
                          progress=0.4, filename="part.mp4"),
            _video_record("paused-task", status="paused"),
        ]
        _write_state(path, records, clock)
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()
        assert summary == {"restored": 2, "requeued": 0, "paused": 1, "failed": 1, "skipped": 0}
        t = q.active_tasks["failed-task"]
        assert t.status == TaskStatus.FAILED
        assert t.error == "网络中断" and t.progress == 0.4 and t.filename == "part.mp4"
        assert q.is_paused("paused-task") is True

        assert await q.retry_task("paused-task") is False
        assert await q.retry_task("failed-task") is True
        assert t.status == TaskStatus.PENDING and t.error == ""
        # 重试保留续传进度（既有行为）
        assert t.progress == 0.4 and t.filename == "part.mp4"
        assert q.queue.qsize() == 1
        task, fn = q.queue.get_nowait()
        assert task.task_id == "failed-task" and callable(fn)
        disk = {r["task_id"]: r for r in _tasks_on_disk(path)}
        assert disk["failed-task"]["status"] == "pending"
        assert disk["failed-task"]["error"] == ""
        assert disk["failed-task"]["progress"] == 0.4
        assert disk["paused-task"]["status"] == "paused"

    def test_terminal_records_are_never_revived(self, tmp_path, clock):
        path = tmp_path / "queue_state.json"
        _write_state(path, [
            _video_record("done", status="completed", progress=1.0),
            _video_record("stopped", status="cancelled"),
        ], clock)
        before = path.read_bytes()
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()
        assert summary == {"restored": 0, "requeued": 0, "paused": 0, "failed": 0, "skipped": 2}
        assert q.active_tasks == {} and q.queue.qsize() == 0
        assert q.restored_count == 0
        # 实现约定：整份文件一条都恢复不了且原文件非空时保留旧文件，不覆盖
        assert path.read_bytes() == before

    def test_restore_without_state_file_returns_empty_and_creates_nothing(self, tmp_path):
        path = tmp_path / "missing" / "queue_state.json"
        q = DownloadQueue()
        q.set_state_path(path)
        assert q.restore_state() == ZERO_SUMMARY
        assert q.restored_count == 0
        assert not path.exists() and not path.parent.exists()


# ======================================================================
# 四、写盘时机：状态立即写、进度/文件名节流；失败不影响队列
# ======================================================================

class TestPersistTiming:
    @pytest.mark.asyncio
    async def test_add_persists_immediately_progress_and_filename_are_throttled(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        q = DownloadQueue()
        q.set_state_path(path)

        async def dummy(task):
            return None

        clock.now = 1000.0
        task = await q.add_task(
            task_id="t1", url="https://www.douyin.com/video/1", platform="douyin",
            title="节流测试", download_func=dummy, task_kind="video", payload=_video_payload("1"),
        )
        first = _tasks_on_disk(path)
        assert len(first) == 1
        assert first[0]["status"] == "pending"
        assert first[0]["progress"] == 0.0
        assert first[0]["created_at"] == 1000.0 and first[0]["updated_at"] == 1000.0

        # 1.5s 窗口内：内存已更新，但进度/文件名都不落盘
        clock.now = 1000.4
        q.update_progress("t1", 0.25, downloaded_size=25, file_size=100)
        q.set_filename("t1", "第一集.mp4")
        clock.now = 1001.4
        q.update_progress("t1", 0.35, downloaded_size=35, file_size=100)
        clock.now = 1001.49
        q.update_progress("t1", 0.36, downloaded_size=36, file_size=100)
        disk = _tasks_on_disk(path)[0]
        assert disk["progress"] == 0.0 and disk["downloaded_size"] == 0
        assert disk["file_size"] == 0 and disk["filename"] == ""
        assert disk["updated_at"] == 1000.0
        assert task.progress == 0.36 and task.filename == "第一集.mp4"
        assert task.downloaded_size == 36 and task.file_size == 100

        # 越过 1.5s：一次写入带齐最新进度、大小与文件名
        clock.now = 1001.51
        q.update_progress("t1", 0.6, downloaded_size=60, file_size=100)
        disk = _tasks_on_disk(path)[0]
        assert disk["progress"] == 0.6 and disk["downloaded_size"] == 60
        assert disk["file_size"] == 100 and disk["filename"] == "第一集.mp4"
        assert disk["updated_at"] == 1001.51

        # 新窗口重新计时：不足 1.5s 的更新继续跳过
        clock.now = 1001.7
        q.update_progress("t1", 0.65, downloaded_size=65, file_size=100)
        clock.now = 1003.0  # 距上次写入 1.49s
        q.update_progress("t1", 0.7, downloaded_size=70, file_size=100)
        assert _tasks_on_disk(path)[0]["progress"] == 0.6
        clock.now = 1003.02  # 距上次写入 1.51s
        q.update_progress("t1", 0.8, downloaded_size=80, file_size=100)
        disk = _tasks_on_disk(path)[0]
        assert disk["progress"] == 0.8 and disk["downloaded_size"] == 80
        assert disk["updated_at"] == 1003.02

        # 终态落盘：暂停同样立即写，不被进度节流挡住
        clock.now = 1003.1
        q.pause_task("t1")
        disk = _tasks_on_disk(path)[0]
        assert disk["status"] == "paused" and disk["progress"] == 0.8
        assert disk["updated_at"] == 1003.1

    @pytest.mark.asyncio
    async def test_state_changes_persist_immediately_inside_throttle_window(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        clock.now = 2000.0
        q = DownloadQueue()
        q.set_state_path(path)

        async def dummy(task):
            return None

        await q.add_task(
            task_id="t1", url="https://www.douyin.com/video/1", platform="douyin",
            title="状态变化测试", download_func=dummy, task_kind="video", payload=_video_payload("1"),
        )
        clock.now = 2000.1
        q.update_progress("t1", 0.3, downloaded_size=30, file_size=100)
        # 进度更新被节流
        assert _tasks_on_disk(path)[0]["progress"] == 0.0

        # 暂停：即使距上次写盘仅 0.2s 也立即落盘
        clock.now = 2000.2
        q.pause_task("t1")
        disk = _tasks_on_disk(path)[0]
        assert disk["status"] == "paused" and disk["progress"] == 0.3
        assert disk["updated_at"] == 2000.2

        # 恢复：立即写 pending
        clock.now = 2000.3
        q.resume_task("t1")
        await asyncio.sleep(0)
        disk = _tasks_on_disk(path)[0]
        assert disk["status"] == "pending" and disk["updated_at"] == 2000.3
        assert q.active_tasks["t1"].status == TaskStatus.PENDING

        # 取消：立即从待恢复列表移除
        clock.now = 2000.4
        q.cancel_task("t1")
        assert q.active_tasks["t1"].status == TaskStatus.CANCELLED
        state = _read_state(path)
        assert state["tasks"] == [] and state["downloads"] == {}

        # 取消后的任务重启不会复活
        q2 = DownloadQueue()
        q2.set_state_path(path)
        assert q2.restore_state() == ZERO_SUMMARY
        assert q2.active_tasks == {}

    @pytest.mark.asyncio
    async def test_process_task_completion_removes_record_and_failure_keeps_it(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        clock.now = 3000.0
        q = DownloadQueue()
        q.set_state_path(path)

        async def ok(task):
            q.update_progress(task.task_id, 0.5, downloaded_size=5, file_size=10)
            return None

        async def boom(task):
            q.update_progress(task.task_id, 0.25, downloaded_size=25, file_size=100)
            raise RuntimeError("boom")

        await q.add_task("ok", url="u1", platform="douyin", title="成功", download_func=ok,
                         task_kind="video", payload=_video_payload("ok"))
        await q.add_task("bad", url="u2", platform="douyin", title="失败", download_func=boom,
                         task_kind="video", payload=_video_payload("bad"))

        # 完成任务：终态不进入待恢复列表
        clock.now = 3000.2
        task, fn = q.queue.get_nowait()
        assert task.task_id == "ok"
        await q._process_task(task, fn)
        assert task.status == TaskStatus.COMPLETED and task.progress == 1.0
        disk = _tasks_on_disk(path)
        assert [r["task_id"] for r in disk] == ["bad"]
        assert disk[0]["status"] == "pending"

        # 失败任务：异常不冒泡出 _process_task，失败态与进度、原因保留供重试
        clock.now = 3000.3
        task, fn = q.queue.get_nowait()
        assert task.task_id == "bad"
        await q._process_task(task, fn)
        assert task.status == TaskStatus.FAILED and task.error == "boom"
        disk = _tasks_on_disk(path)
        assert [r["task_id"] for r in disk] == ["bad"]
        assert disk[0]["status"] == "failed" and disk[0]["error"] == "boom"
        assert disk[0]["progress"] == 0.25
        assert disk[0]["downloaded_size"] == 25 and disk[0]["file_size"] == 100

        q2 = DownloadQueue()
        q2.set_state_path(path)
        summary = q2.restore_state()
        assert summary == {"restored": 1, "requeued": 0, "paused": 0, "failed": 1, "skipped": 0}
        assert list(q2.active_tasks) == ["bad"]
        assert q2.active_tasks["bad"].error == "boom"
        assert q2.active_tasks["bad"].progress == 0.25
        assert q2.queue.qsize() == 0

    @pytest.mark.asyncio
    async def test_external_and_untyped_tasks_are_not_persisted(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        q = DownloadQueue()
        q.set_state_path(path)

        async def dummy(task):
            return None

        await q.add_task("normal", url="https://www.douyin.com/video/normal", platform="douyin",
                         title="普通任务", download_func=dummy, task_kind="video",
                         payload=_video_payload("normal"))
        await q.add_task("untyped", url="https://www.douyin.com/video/untyped", platform="douyin",
                         title="未声明类型", download_func=dummy)
        ext = q.register_external_task("external", url="https://www.douyin.com/video/external",
                                       platform="douyin", title="外部协程")
        assert ext._external is True and ext.task_kind == ""
        # 即使外部任务被塞入 task_kind/payload，也不得落盘
        ext.task_kind = "video"
        ext.payload = _video_payload("external")
        q.update_progress("external", 0.5, downloaded_size=50, file_size=100)

        clock.advance(0.1)
        q.pause_task("normal")
        disk = _tasks_on_disk(path)
        assert [r["task_id"] for r in disk] == ["normal"]
        assert disk[0]["status"] == "paused"
        assert "external" in q.active_tasks and "untyped" in q.active_tasks

        q.cancel_task("normal")
        assert _tasks_on_disk(path) == []
        q2 = DownloadQueue()
        q2.set_state_path(path)
        assert q2.restore_state() == ZERO_SUMMARY
        assert q2.active_tasks == {}

    @pytest.mark.asyncio
    async def test_persistence_disabled_by_default_and_toggle_off(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        q = DownloadQueue()
        assert q._persist_enabled is False and q._state_path is None

        async def dummy(task):
            return None

        await q.add_task("a", url="u-a", platform="douyin", title="a", download_func=dummy,
                         task_kind="video", payload=_video_payload("a"))
        assert q.restore_state() == ZERO_SUMMARY
        assert list(tmp_path.iterdir()) == []

        q.set_state_path(path)
        assert q._persist_enabled is True and q._state_path == path
        await q.add_task("b", url="u-b", platform="douyin", title="b", download_func=dummy,
                         task_kind="video", payload=_video_payload("b"))
        assert {r["task_id"] for r in _tasks_on_disk(path)} == {"a", "b"}
        snapshot = path.read_bytes()

        # 关闭开关后一切操作都不再写盘，也不删除已有状态文件
        q.set_state_path(None)
        assert q._persist_enabled is False and q._state_path is None
        q.pause_task("b")
        clock.advance(5.0)
        q.update_progress("b", 0.5, downloaded_size=5, file_size=10)
        q.cancel_task("a")
        assert path.read_bytes() == snapshot

    @pytest.mark.asyncio
    async def test_write_failure_does_not_break_queue_or_corrupt_old_state(
            self, tmp_path, clock, isolated_downloads, monkeypatch):
        path = tmp_path / "queue_state.json"
        old = {
            "schema_version": qp.SCHEMA_VERSION, "updated_at": 1.0,
            "tasks": [_video_record("old", status="paused")], "downloads": {},
        }
        real_save = qp.save_state_file
        assert qp.save_state_file(path, old) is True
        before = path.read_bytes()

        def boom_save(target, payload):
            raise OSError("disk full")

        monkeypatch.setattr(qp, "save_state_file", boom_save)
        q = DownloadQueue()
        q.set_state_path(path)

        async def dummy(task):
            return None

        task = await q.add_task("new", url="u-new", platform="douyin", title="new",
                                download_func=dummy, task_kind="video",
                                payload=_video_payload("new"))
        assert task.task_id == "new" and q.active_tasks["new"] is task
        q.update_progress("new", 0.5, downloaded_size=50, file_size=100)
        q.pause_task("new")
        q.cancel_task("new")
        # 全程不抛异常，旧状态文件字节不变，目录无临时残留
        assert path.read_bytes() == before
        assert [p.name for p in tmp_path.iterdir()] == ["queue_state.json"]

        # 写盘恢复后，下一次状态变化能把当前内存态完整写回
        monkeypatch.setattr(qp, "save_state_file", real_save)
        fresh = DownloadQueue()
        fresh.set_state_path(path)
        await fresh.add_task("after", url="u-after", platform="douyin", title="after",
                             download_func=dummy, task_kind="video",
                             payload=_video_payload("after"))
        assert {r["task_id"] for r in _tasks_on_disk(path)} == {"after"}


# ======================================================================
# 五、任务字段往返与 task_kind 重建
# ======================================================================

@dataclass
class _Meta:
    name: str
    path: Path


class TestTaskRecordAndRebuild:
    def test_task_to_record_roundtrip_preserves_fields_and_sanitizes_payload(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        url = "https://www.douyin.com/video/7300000000000000123"
        raw_payload = {
            "req": {"url": url, "platform": "douyin", "quality": "1080"},
            "meta": _Meta("专辑", Path("a/b")),
            "tags": ("x", "y"),
            "only": {7},
            "nested": {"path": Path("c"), "items": [Path("d"), _Meta("嵌套", Path("e"))]},
        }
        task = DownloadTask(
            task_id="任务_1", url=url, platform="douyin", title='标题 "带引号" 🎵',
            status=TaskStatus.PAUSED, progress=0.625, filename="folder/输出.mp4",
            error="网络中断", file_size=123456789012, downloaded_size=42,
            lane="batch:pl_1", task_kind="video", payload=raw_payload,
            created_at=1700000000.5, updated_at=1700000001.25,
        )
        rec = qp.task_to_record(task)
        assert rec["task_id"] == "任务_1"
        assert rec["url"] == url and rec["platform"] == "douyin"
        assert rec["title"] == '标题 "带引号" 🎵'
        assert rec["status"] == "paused"
        assert rec["progress"] == 0.625 and rec["filename"] == "folder/输出.mp4"
        assert rec["error"] == "网络中断"
        assert rec["file_size"] == 123456789012 and rec["downloaded_size"] == 42
        assert rec["lane"] == "batch:pl_1" and rec["task_kind"] == "video"
        assert rec["created_at"] == 1700000000.5 and rec["updated_at"] == 1700000001.25

        p = rec["payload"]
        assert p["req"] == raw_payload["req"]
        assert p["meta"] == {"name": "专辑", "path": str(Path("a/b"))}
        assert p["tags"] == ["x", "y"] and p["only"] == [7]
        assert p["nested"]["path"] == str(Path("c"))
        assert p["nested"]["items"] == [
            str(Path("d")), {"name": "嵌套", "path": str(Path("e"))},
        ]
        # 必须能直接 JSON 序列化（中文不转义）
        text = json.dumps(rec, ensure_ascii=False)
        assert "任务_1" in text and '\\"带引号\\"' in text
        roundtripped = json.loads(text)

        assert qp.save_state_file(path, qp.build_persist_payload([roundtripped], now=clock.now))
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()
        assert summary == {"restored": 1, "requeued": 0, "paused": 1, "failed": 0, "skipped": 0}
        restored = q.active_tasks["任务_1"]
        assert restored.status == TaskStatus.PAUSED and q.is_paused("任务_1")
        assert (restored.task_id, restored.url, restored.platform, restored.title) == (
            "任务_1", url, "douyin", '标题 "带引号" 🎵',
        )
        assert restored.progress == 0.625 and restored.filename == "folder/输出.mp4"
        assert restored.error == "网络中断"
        assert restored.file_size == 123456789012 and restored.downloaded_size == 42
        assert restored.lane == "batch:pl_1" and restored.task_kind == "video"
        assert restored.payload == roundtripped["payload"]
        assert restored.created_at == 1700000000.5 and restored.updated_at == 1700000001.25
        assert callable(restored.download_func)
        # 无 lane_size 时按队列全局并发数建额度
        assert q.lane_sizes == {"batch:pl_1": q.max_concurrent}
        # 恢复后再快照应与最初记录完全一致（除 _downloads 快照由真实表决定）
        assert qp.task_to_record(restored) == roundtripped

    def test_song_to_payload_serializes_songinfo_and_tolerates_missing_attrs(self):
        song = SongInfo(title="晴天", artist="周杰伦", album="叶惠美", duration=269,
                        platform="netease", song_id=186016, cover="https://img/cover.jpg")
        assert qp.song_to_payload(song) == {
            "title": "晴天", "artist": "周杰伦", "album": "叶惠美", "duration": 269,
            "platform": "netease", "song_id": "186016", "cover": "https://img/cover.jpg",
        }
        sparse = SimpleNamespace(title="只有标题", duration=None)
        assert qp.song_to_payload(sparse) == {
            "title": "只有标题", "artist": "", "album": "", "duration": 0,
            "platform": "", "song_id": "", "cover": "",
        }

    def test_music_builder_restores_song_and_executes(self, tmp_path, monkeypatch,
                                                      isolated_downloads):
        from downloadkit.routes import music

        payload = {"song": {
            "title": "夜曲", "artist": "周杰伦", "album": "十一月的萧邦", "duration": 226,
            "platform": "netease", "song_id": "186001", "cover": "https://img/cover.jpg",
        }}
        func = qp.build_download_func("music", payload, "t-music")
        assert callable(func)
        calls = {}

        async def fake_download_song(song, task_id=None):
            calls["song"] = song
            calls["task_id"] = task_id
            return Path("夜曲 - 周杰伦.mp3")

        monkeypatch.setattr(music, "download_song", fake_download_song)
        isolated_downloads["t-music"] = {"status": "downloading"}
        task = DownloadTask(task_id="t-music", url="186001", platform="netease",
                            title="夜曲 - 周杰伦", download_func=func,
                            task_kind="music", payload=payload)
        asyncio.run(func(task))

        assert calls["task_id"] == "t-music"
        song = calls["song"]
        assert isinstance(song, SongInfo)
        assert (song.title, song.artist, song.album, song.duration, song.platform,
                song.song_id, song.cover) == (
            "夜曲", "周杰伦", "十一月的萧邦", 226, "netease", "186001",
            "https://img/cover.jpg",
        )
        assert task.status == TaskStatus.COMPLETED and task.progress == 1.0
        assert task.filename == "夜曲 - 周杰伦.mp3"
        assert isolated_downloads["t-music"]["status"] == "done"
        assert isolated_downloads["t-music"]["filename"] == "夜曲 - 周杰伦.mp3"

    def test_video_builder_restores_request_fields_and_executes(
            self, tmp_path, monkeypatch, isolated_downloads):
        from downloadkit.routes import video

        url = "https://www.douyin.com/video/7300000000000000001"
        req_data = {
            "url": url, "platform": "douyin", "quality": "1080",
            "merge_motion_photo": False, "apple_live_photo": True,
            "rename_strategy": "overwrite", "filename_hint": "提示标题",
            "referer": "https://ref.example.com/page", "folder": "剧名",
        }
        func = qp.build_download_func("video", {"req": req_data}, "t-video")
        assert callable(func)
        seen = {}

        async def fake_fetch_content(target):
            seen["url"] = target
            return "content-token"

        async def fake_download_content(content, out_root=None, **kwargs):
            seen["content"] = content
            seen["out_root"] = out_root
            seen["kwargs"] = kwargs
            return [Path("video_out.mp4")]

        class _NoHistory:
            def __init__(self):
                self.records = []

            def add_record(self, **kwargs):
                self.records.append(kwargs)

        history = _NoHistory()
        monkeypatch.setattr(video, "fetch_content", fake_fetch_content)
        monkeypatch.setattr(video, "download_content", fake_download_content)
        monkeypatch.setattr(video, "_locate_result_file", lambda fn: None)
        monkeypatch.setattr(video, "download_history", history)
        isolated_downloads["t-video"] = {"status": "downloading"}
        task = DownloadTask(task_id="t-video", url=url, platform="douyin", title="单视频",
                            download_func=func, task_kind="video", payload={"req": req_data})
        asyncio.run(func(task))

        assert seen["url"] == url and seen["content"] == "content-token"
        assert seen["out_root"] is None
        assert seen["kwargs"] == {
            "merge_motion_photo": False, "apple_live_photo": True,
            "task_id": "t-video", "rename_strategy": "overwrite",
        }
        assert task.status == TaskStatus.COMPLETED and task.progress == 1.0
        assert task.filename == "video_out.mp4"
        assert isolated_downloads["t-video"]["status"] == "done"
        assert isolated_downloads["t-video"]["files"] == ["video_out.mp4"]
        assert len(history.records) == 1 and history.records[0]["url"] == url

    def test_video_batch_builder_restores_req_and_every_item(
            self, tmp_path, monkeypatch, isolated_downloads):
        from downloadkit.routes import video

        urls = [
            "https://www.douyin.com/video/7300000000000000011",
            "https://site.example.com/watch/222",
        ]
        items = [
            {"url": urls[0], "title": "抖音条目", "folder": "", "referer": ""},
            {"url": urls[1], "title": "书签标题", "folder": "追剧/国漫",
             "referer": "https://ref.example/from"},
        ]
        req_data = {"urls": urls, "items": None, "quality": "720",
                    "rename_strategy": "rename", "merge_motion_photo": False}
        func = qp.build_download_func(
            "video_batch", {"req": req_data, "items": items}, "t-batch",
        )
        assert callable(func)
        seen = {"douyin_urls": [], "douyin_kwargs": [], "generic": {}}

        async def fake_fetch_content(url):
            seen["douyin_urls"].append(url)
            return f"content:{url}"

        async def fake_download_content(content, out_root=None, **kwargs):
            seen["douyin_kwargs"].append(kwargs)
            return [Path(f"douyin_{content.rsplit('/', 1)[-1]}.mp4")]

        async def fake_parse_generic(url, referer=None):
            seen["generic"]["parse"] = (url, referer)
            return SimpleNamespace(title="解析出的标题", url=url)

        async def fake_download_generic_video(v, out_dir, quality, **kwargs):
            seen["generic"]["download"] = (v, out_dir, quality, kwargs)
            return tmp_path / "generic_out.mp4"

        def fake_detect_platform(url):
            return "douyin" if "douyin.com" in url else "generic"

        monkeypatch.setattr(video, "detect_platform", fake_detect_platform)
        monkeypatch.setattr(video, "fetch_content", fake_fetch_content)
        monkeypatch.setattr(video, "download_content", fake_download_content)
        monkeypatch.setattr(video, "parse_generic", fake_parse_generic)
        monkeypatch.setattr(video, "download_generic_video", fake_download_generic_video)
        monkeypatch.setattr(video, "get_download_subdir", lambda kind: tmp_path)
        monkeypatch.setattr(video, "download_queue", DownloadQueue(max_concurrent=3))
        isolated_downloads["t-batch"] = {
            "status": "downloading", "completed": 0, "failed": 0, "files": [],
        }
        task = DownloadTask(task_id="t-batch", url="", platform="batch", title="批量",
                            download_func=func, task_kind="video_batch")
        asyncio.run(func(task))

        assert seen["douyin_urls"] == [urls[0]]
        assert seen["douyin_kwargs"] == [{
            "merge_motion_photo": False, "task_id": "t-batch", "rename_strategy": "rename",
        }]
        g = seen["generic"]
        assert g["parse"] == (urls[1], "https://ref.example/from")
        v, out_dir, quality, kwargs = g["download"]
        assert quality == "720"
        assert out_dir == tmp_path / "追剧" / "国漫"
        assert kwargs == {"task_id": "t-batch", "rename_strategy": "rename",
                          "name_hint": "书签标题"}
        assert task.status == TaskStatus.COMPLETED and task.progress == 1.0
        assert isolated_downloads["t-batch"]["status"] == "done"
        assert isolated_downloads["t-batch"]["completed"] == 2
        assert isolated_downloads["t-batch"]["failed"] == 0
        assert isolated_downloads["t-batch"]["files"] == [
            "douyin_7300000000000000011.mp4", "generic_out.mp4",
        ]

    def test_subscription_builder_douyin_executes_with_saved_identity(
            self, tmp_path, monkeypatch):
        import downloadkit.batch_adapter as batch_adapter
        import downloadkit.douyin as douyin

        aweme_id = "7300000000000000099"
        sec_uid = "MS4wLjABAAAAxxxx"
        payload = {"aweme_id": aweme_id, "sec_uid": sec_uid,
                   "nickname": "作者甲", "platform": "douyin"}
        func = qp.build_download_func("subscription_video", payload, "sub_task")
        assert callable(func)
        seen = {}

        async def fake_fetch_content(url):
            seen["url"] = url
            return "content-token"

        async def fake_download_content(content, out_root, task_id=None):
            seen["content"] = content
            seen["out_root"] = out_root
            seen["task_id"] = task_id
            return [Path("sub_douyin.mp4")]

        def fake_resolve(uid, nickname):
            seen["resolve"] = (uid, nickname)
            return tmp_path

        monkeypatch.setattr(douyin, "fetch_content", fake_fetch_content)
        monkeypatch.setattr(douyin, "download_content", fake_download_content)
        monkeypatch.setattr(batch_adapter, "resolve_author_root_smart", fake_resolve)
        task = DownloadTask(task_id="ignored-by-helper", url="", platform="douyin", title="")
        asyncio.run(func(task))

        assert seen["url"] == f"https://www.douyin.com/video/{aweme_id}"
        assert seen["content"] == "content-token"
        assert seen["resolve"] == (sec_uid, "作者甲")
        assert seen["task_id"] == f"sub_{sec_uid[:12]}_{aweme_id}"
        assert task.filename == "sub_douyin.mp4"

    @pytest.mark.parametrize("platform,module_name,aweme_id,expected_url,filename", [
        ("bilibili", "bilibili", "BV1xx411c7mD",
         "https://www.bilibili.com/video/BV1xx411c7mD", "bili_out.mp4"),
        ("youtube", "youtube", "dQw4w9WgXcQ",
         "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "yt_out.mp4"),
    ])
    def test_subscription_builder_restores_non_douyin_platform(
            self, tmp_path, monkeypatch, platform, module_name, aweme_id, expected_url, filename):
        import downloadkit.batch_adapter as batch_adapter
        import downloadkit.douyin as douyin
        target_mod = __import__(f"downloadkit.{module_name}", fromlist=["fetch_and_download"])

        payload = {"aweme_id": aweme_id, "sec_uid": "sec_uid_1234567890",
                   "nickname": "作者乙", "platform": platform}
        func = qp.build_download_func("subscription_video", payload, "sub_task")
        assert callable(func)
        seen = {}

        async def fake_fetch_and_download(url, out_dir):
            seen["url"] = url
            seen["out_dir"] = out_dir
            return tmp_path / filename

        seen_resolve = {}

        def fake_resolve(uid, nickname):
            seen_resolve["args"] = (uid, nickname)
            return tmp_path

        async def wrong_douyin_branch(*args, **kwargs):
            raise AssertionError("非抖音订阅恢复后被错误地送进了抖音下载分支")

        monkeypatch.setattr(target_mod, "fetch_and_download", fake_fetch_and_download)
        monkeypatch.setattr(batch_adapter, "resolve_author_root_smart", fake_resolve)
        # 守住抖音分支：一旦平台丢失走错分支，立即以断言失败暴露，绝不联网
        monkeypatch.setattr(douyin, "fetch_content", wrong_douyin_branch)
        monkeypatch.setattr(douyin, "download_content", wrong_douyin_branch)

        task = DownloadTask(task_id="t-sub", url="", platform=platform, title="")
        asyncio.run(func(task))
        assert seen["url"] == expected_url
        assert seen["out_dir"] == tmp_path
        assert seen_resolve["args"] == ("sec_uid_1234567890", "作者乙")
        assert task.filename == filename

    @pytest.mark.parametrize("kind,payload", [
        ("unknown", {}),
        ("", {"req": {"url": "u", "platform": "douyin"}}),
        ("music", {}),
        ("music", {"song": "not-a-dict"}),
        ("music", {"song": None}),
        ("video", {}),
        ("video", {"req": "not-a-dict"}),
        ("video", None),
        ("video_batch", {}),
        ("video_batch", {"req": "not-a-dict"}),
        ("playlist_song", {"song": {"title": "t", "artist": "a"}, "idx": 0}),
        ("playlist_song", {"song": {"title": "t", "artist": "a"}, "idx": 0, "batch_tid": ""}),
        ("playlist_song", {"song": {"title": "t", "artist": "a"}, "idx": "0", "batch_tid": "b"}),
        ("playlist_song", {"song": {"title": "t", "artist": "a"}, "idx": True, "batch_tid": "b"}),
        ("playlist_song", {"song": {"title": "t", "artist": "a"}, "idx": None, "batch_tid": "b"}),
        ("playlist_song", {"song": "bad", "idx": 0, "batch_tid": "b"}),
        ("playlist_song", {"idx": 0, "batch_tid": "b"}),
        ("subscription_video", {}),
        ("subscription_video", {"sec_uid": "s", "nickname": "n"}),
        ("subscription_video", {"aweme_id": "", "sec_uid": "s"}),
    ])
    def test_builder_rejects_unknown_kind_or_incomplete_payload(self, kind, payload):
        assert qp.build_download_func(kind, payload, "task-x") is None


# ======================================================================
# 六、批任务：父记录、songs 整型下标、_songs 歌曲列表、lane 额度
# ======================================================================

def _three_songs() -> list[SongInfo]:
    return [
        SongInfo(title="晴天", artist="周杰伦", album="叶惠美", duration=269,
                 platform="netease", song_id="186016"),
        SongInfo(title="七里香", artist="周杰伦", album="七里香", duration=299,
                 platform="netease", song_id="186017"),
        SongInfo(title="稻香", artist="周杰伦", album="魔杰座", duration=223,
                 platform="netease", song_id="186018"),
    ]


class TestBatchRestore:
    @pytest.mark.asyncio
    async def test_playlist_batch_restores_parent_songs_lane_and_finishes_batch(
            self, tmp_path, monkeypatch, clock, isolated_downloads):
        from downloadkit.routes import playlist

        path = tmp_path / "queue_state.json"
        batch_tid = "playlist_batch_1700000000_deadbeef"
        lane = f"batch:{batch_tid}"
        songs = _three_songs()
        # 三首都在排队时父快照的真实形态：songs 尚无条目（int 下标在完成后写入），_songs 存 SongInfo 对象
        isolated_downloads[batch_tid] = {
            "status": "downloading", "_updated_at": 1.0, "type": "playlist_batch",
            "total": 3, "completed": 0, "failed": 0, "batch_size": 2,
            "playlist_name": "测试歌单", "platform": "netease",
            "songs": {},
            "_songs": list(songs),
        }
        records = [
            _song_record(f"{batch_tid}_s{i}", song, i, batch_tid, 2, status="pending")
            for i, song in enumerate(songs)
        ]
        assert qp.save_state_file(path, qp.build_persist_payload(records, now=clock.now))
        raw = _read_state(path)
        assert raw["downloads"][batch_tid]["songs"] == {}
        assert all(isinstance(x, dict) for x in raw["downloads"][batch_tid]["_songs"])

        # 模拟重启：内存表清空，只剩磁盘状态
        isolated_downloads.clear()
        clock.advance(10.0)
        q = DownloadQueue(max_concurrent=3)
        q.set_state_path(path)
        summary = q.restore_state(resume_interrupted=True)
        assert summary == {"restored": 3, "requeued": 3, "paused": 0, "failed": 0, "skipped": 0}
        assert q.queue.qsize() == 3

        parent = isolated_downloads[batch_tid]
        assert parent["status"] == "downloading"
        assert "finished_at" not in parent
        assert parent["songs"] == {}
        assert all(isinstance(s, SongInfo) for s in parent["_songs"])
        assert parent["_songs"] == songs
        assert parent["playlist_name"] == "测试歌单"
        assert parent["batch_size"] == 2 and parent["total"] == 3 and parent["completed"] == 0
        assert parent["_updated_at"] == clock.now

        # lane 额度按 payload.lane_size=2 恢复（队列全局是 3），且是独立于全局的对象
        assert q.lane_sizes == {lane: 2}
        limiter = q._lane_limiters[lane]
        assert limiter is not q._semaphore

        state = {"active": 0, "max": 0}
        started = []

        async def fake_download_song(song, task_id=None):
            state["active"] += 1
            state["max"] = max(state["max"], state["active"])
            started.append((task_id, song.title))
            await asyncio.sleep(0.02)
            state["active"] -= 1
            return Path(f"{song.title}.mp3")

        monkeypatch.setattr(playlist, "download_song", fake_download_song)
        monkeypatch.setattr(playlist, "download_queue", q)
        entries = [q.queue.get_nowait() for _ in range(3)]
        assert {t.task_id for t, _ in entries} == {f"{batch_tid}_s{i}" for i in range(3)}

        q._running = True
        try:
            await asyncio.gather(*(q._process_task(t, fn) for t, fn in entries))
        finally:
            q._running = False

        # 真实并发受恢复后的 lane 额度限制为 2，第三首只能等前两首归还额度
        assert state["max"] == 2
        assert all(t.status == TaskStatus.COMPLETED for t, _ in entries)
        assert {tid for tid, _ in started} == {f"{batch_tid}_s{i}" for i in range(3)}
        assert parent["status"] == "done" and "finished_at" in parent
        assert parent["completed"] == 3 and parent["failed"] == 0
        assert set(parent["songs"]) == {0, 1, 2}
        assert all(v["status"] == "completed" for v in parent["songs"].values())
        assert all(v["filename"].endswith(".mp3") for v in parent["songs"].values())
        # 三首收尾后额度全部归还并释放 lane
        assert limiter._value == 2
        assert lane not in q.lane_sizes and lane not in q._lane_limiters
        # 完成的批不再有待恢复任务
        assert _tasks_on_disk(path) == []

    @pytest.mark.asyncio
    async def test_restored_batch_existing_song_entries_keep_int_keys_after_manual_resume(
            self, tmp_path, monkeypatch, clock, isolated_downloads):
        """父快照里已有的 songs 条目经 JSON 往返后键是字符串；恢复必须转回 int，
        否则手动恢复暂停曲目重跑完成后会写进重复下标，_finalize_batch 永远等不齐。"""
        from downloadkit.routes import playlist

        path = tmp_path / "queue_state.json"
        batch_tid = "playlist_batch_1700000000_resume001"
        lane = f"batch:{batch_tid}"
        songs = _three_songs()
        isolated_downloads[batch_tid] = {
            "status": "paused", "_updated_at": 1.0, "type": "playlist_batch",
            "total": 3, "completed": 0, "failed": 0, "batch_size": 2,
            "playlist_name": "暂停后续跑", "platform": "netease",
            "songs": {i: {"status": "paused"} for i in range(3)},
            "_songs": list(songs),
        }
        records = [
            _song_record(f"{batch_tid}_s{i}", song, i, batch_tid, 2, status="paused")
            for i, song in enumerate(songs)
        ]
        assert qp.save_state_file(path, qp.build_persist_payload(records, now=clock.now))
        raw = _read_state(path)
        assert list(raw["downloads"][batch_tid]["songs"]) == ["0", "1", "2"]
        isolated_downloads.clear()
        clock.advance(10.0)

        q = DownloadQueue(max_concurrent=3)
        q.set_state_path(path)
        # 自动恢复开启时已暂停的任务也保持暂停，由用户手动恢复
        summary = q.restore_state(resume_interrupted=True)
        assert summary == {"restored": 3, "requeued": 0, "paused": 3, "failed": 0, "skipped": 0}
        parent = isolated_downloads[batch_tid]
        assert parent["status"] == "paused"
        assert set(parent["songs"]) == {0, 1, 2}
        assert all(isinstance(k, int) for k in parent["songs"])
        assert q.lane_sizes == {lane: 2}

        async def fake_download_song(song, task_id=None):
            await asyncio.sleep(0)
            return Path(f"{song.title}.mp3")

        monkeypatch.setattr(playlist, "download_song", fake_download_song)
        monkeypatch.setattr(playlist, "download_queue", q)
        q._running = True
        try:
            for i in range(3):
                tid = f"{batch_tid}_s{i}"
                q.resume_task(tid)
                await asyncio.sleep(0)
                assert q.active_tasks[tid].status == TaskStatus.PENDING
                # 单曲从暂停恢复：父批从 paused 拉回 downloading
                assert parent["status"] == "downloading"
                assert q.queue.qsize() == 1
                task, fn = q.queue.get_nowait()
                assert task.task_id == tid
                await q._process_task(task, fn)
                assert task.status == TaskStatus.COMPLETED
                # 每完成一首，写回的仍是同一批 int 下标，不产生字符串键副本
                assert set(parent["songs"]) == {0, 1, 2}
                assert parent["songs"][i]["status"] == "completed"
        finally:
            q._running = False

        assert parent["status"] == "done" and parent.get("finished_at")
        assert parent["completed"] == 3 and parent["failed"] == 0
        assert set(parent["songs"]) == {0, 1, 2}
        assert all(v["status"] == "completed" for v in parent["songs"].values())
        assert len(parent["songs"]) == 3
        assert q._lane_limiters == {} and q.lane_sizes == {}
        assert _tasks_on_disk(path) == []

    @pytest.mark.asyncio
    async def test_batch_without_auto_resume_parent_paused_and_manual_resume_reshapes_parent(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        batch_tid = "account_batch_1700000000_cafebabe"
        lane = f"batch:{batch_tid}"
        songs = _three_songs()[:2]
        isolated_downloads[batch_tid] = {
            "status": "downloading", "_updated_at": 1.0, "type": "playlist_batch",
            "total": 2, "completed": 0, "failed": 0, "batch_size": 1,
            "playlist_name": "账号歌单勾选", "platform": "netease",
            "songs": {0: {"status": "downloading"}, 1: {"status": "downloading"}},
            "_songs": list(songs),
        }
        records = [
            _song_record(f"{batch_tid}_s{i}", song, i, batch_tid, 1, status="downloading")
            for i, song in enumerate(songs)
        ]
        assert qp.save_state_file(path, qp.build_persist_payload(records, now=clock.now))
        isolated_downloads.clear()
        clock.advance(10.0)
        q = DownloadQueue(max_concurrent=3)
        q.set_state_path(path)
        summary = q.restore_state(resume_interrupted=False)
        assert summary == {"restored": 2, "requeued": 0, "paused": 2, "failed": 0, "skipped": 0}
        assert q.queue.qsize() == 0
        for i in range(2):
            tid = f"{batch_tid}_s{i}"
            assert q.active_tasks[tid].status == TaskStatus.PAUSED and q.is_paused(tid)
        parent = isolated_downloads[batch_tid]
        assert parent["status"] == "paused"
        assert set(parent["songs"]) == {0, 1}
        assert all(isinstance(s, SongInfo) for s in parent["_songs"])
        assert q.lane_sizes == {lane: 1}
        disk = {r["task_id"]: r for r in _tasks_on_disk(path)}
        assert {r["status"] for r in disk.values()} == {"paused"}

        # 手动恢复其中一首：父批状态从 paused 拉回 downloading，任务重新入队
        child1 = f"{batch_tid}_s1"
        q.resume_task(child1)
        await asyncio.sleep(0)
        assert q.active_tasks[child1].status == TaskStatus.PENDING
        assert not q.is_paused(child1)
        assert q.is_paused(f"{batch_tid}_s0") is True
        assert parent["status"] == "downloading"
        assert q.queue.qsize() == 1
        task, fn = q.queue.get_nowait()
        assert task.task_id == child1 and callable(fn)
        disk = {r["task_id"]: r for r in _tasks_on_disk(path)}
        assert disk[child1]["status"] == "pending"
        assert disk[f"{batch_tid}_s0"]["status"] == "paused"

    def test_playlist_child_skipped_when_parent_snapshot_missing(
            self, tmp_path, clock, isolated_downloads):
        path = tmp_path / "queue_state.json"
        batch_tid = "playlist_batch_missing"
        song = _three_songs()[0]
        rec = _song_record(f"{batch_tid}_s0", song, 0, batch_tid, 2, status="pending")
        _write_state(path, [rec], clock, downloads={})
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()
        assert summary == {"restored": 0, "requeued": 0, "paused": 0, "failed": 0, "skipped": 1}
        assert q.active_tasks == {} and q.queue.qsize() == 0
        assert q.lane_sizes == {} and q._lane_limiters == {}
        assert batch_tid not in isolated_downloads

    @pytest.mark.parametrize("bad_parent", [
        "corrupt",
        [],
        {"type": "playlist_batch"},                    # 缺 songs
        {"type": "playlist_batch", "songs": "bad"},    # songs 类型非法
        {"type": "other", "songs": {}},                # 不是歌单批父记录
        {"type": "playlist_batch", "songs": {}},       # 缺计数与总数
        {"type": "playlist_batch", "songs": {}, "total": 3, "completed": 0},  # 缺 failed
        {"type": "playlist_batch", "songs": {}, "total": 3, "completed": True, "failed": 0},
    ])
    def test_playlist_child_skipped_when_parent_snapshot_malformed(
            self, tmp_path, clock, isolated_downloads, bad_parent):
        path = tmp_path / "queue_state.json"
        batch_tid = "playlist_batch_corrupt_parent"
        song = _three_songs()[0]
        rec = _song_record(f"{batch_tid}_s0", song, 0, batch_tid, 2, status="pending")
        assert qp.save_state_file(path, {
            "schema_version": qp.SCHEMA_VERSION, "updated_at": clock.now,
            "tasks": [rec], "downloads": {batch_tid: bad_parent},
        }) is True
        q = DownloadQueue()
        q.set_state_path(path)
        summary = q.restore_state()
        assert summary == {"restored": 0, "requeued": 0, "paused": 0, "failed": 0, "skipped": 1}
        assert q.active_tasks == {} and q.queue.qsize() == 0
        assert q.lane_sizes == {} and q._lane_limiters == {}
        assert batch_tid not in isolated_downloads
