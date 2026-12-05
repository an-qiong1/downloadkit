"""第五轮待办5：yt-dlp 整体超时 kill+wait 验证。

downloader.py 的 _download_via_ytdlp 用 wait_for 给 yt-dlp 子进程套总闸：
超时/取消时 kill+wait，防卡死的 yt-dlp 成僵尸进程累积。
本测试把超时阈值 monkeypatch 到极小值，用假 subprocess 验证：
  1. 超时 → kill + wait，无僵尸（returncode 被设置）；
  2. 取消 → kill + wait，且 CancelledError 继续上抛；
  3. 正常完成 → 不 kill；
  4. 阈值来自常量（可配置，日志文案跟着变）。
"""
import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from downloadkit import downloader as d
from downloadkit.platforms.base import SongInfo


class FakeProc:
    """假 yt-dlp 子进程：communicate 可控，记录 kill/wait。"""

    def __init__(self, communicate_awaits_forever=True):
        self.returncode = None
        self.killed = 0
        self.waited = 0
        self._forever = communicate_awaits_forever

    async def communicate(self):
        if self._forever:
            await asyncio.Event().wait()
        return b"", b""

    def kill(self):
        self.killed += 1
        # 真 kill 后 returncode 会由 wait 回收；这里模拟为 None 直到 wait
        self.returncode = None

    async def wait(self):
        self.waited += 1
        self.returncode = -9  # 模拟被 SIGKILL 回收


@pytest.fixture
def patch_env(monkeypatch, tmp_path):
    """隔离 _download_via_ytdlp 的外部依赖。"""
    # _download_via_ytdlp 内部 from .generic_video import _yt_dlp_cmd，需 patch 源模块
    from downloadkit import generic_video
    monkeypatch.setattr(generic_video, "_yt_dlp_cmd", lambda: ["yt-dlp"])
    monkeypatch.setattr(d, "resolve_ffmpeg", lambda: None)
    # 默认无产物（超时/取消用例用不到产物）
    monkeypatch.setattr(d, "_artifact_state", lambda *a, **k: None)
    async def _no_preview(*a, **k): return False
    async def _ok_mp3(*a, **k): return True
    monkeypatch.setattr(d, "_looks_like_preview_async", _no_preview)
    monkeypatch.setattr(d, "_ensure_mp3", _ok_mp3)
    return tmp_path


def _song():
    return SongInfo(title="测试歌", artist="甲", duration=200, platform="p", song_id="1")


async def test_timeout_kills_and_waits_no_zombie(monkeypatch, patch_env):
    """两个源都超时：每个都 kill+wait，returncode 被回收（无僵尸）。"""
    monkeypatch.setattr(d, "YTDLP_TOTAL_TIMEOUT_SEC", 0.05)
    procs = []

    async def fake_exec(*a, **k):
        p = FakeProc()
        procs.append(p)
        return p

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    with pytest.raises(RuntimeError, match="All yt-dlp sources exhausted"):
        await d._download_via_ytdlp(_song(), Path(patch_env) / "out.mp3")

    assert len(procs) == 2, f"应尝试两个源，实际 {len(procs)}"
    for p in procs:
        assert p.killed == 1, f"超时应 kill 一次，实际 {p.killed}"
        assert p.waited == 1, f"kill 后应 wait 回收，实际 {p.waited}"
        assert p.returncode is not None, "returncode 应被 wait 回收，不留僵尸"


async def test_cancel_kills_waits_and_reraises(monkeypatch, patch_env):
    """取消：kill+wait 后 CancelledError 必须继续上抛，不能吞。"""
    monkeypatch.setattr(d, "YTDLP_TOTAL_TIMEOUT_SEC", 30)
    procs = []

    async def fake_exec(*a, **k):
        p = FakeProc()
        procs.append(p)
        return p

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    task = asyncio.create_task(d._download_via_ytdlp(_song(), Path(patch_env) / "out.mp3"))
    await asyncio.sleep(0.05)  # 让子进程启动并进入 communicate
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(procs) == 1
    assert procs[0].killed == 1
    assert procs[0].waited == 1
    assert procs[0].returncode is not None


async def test_normal_completion_does_not_kill(monkeypatch, patch_env):
    """正常完成（communicate 立即返回）不触发 kill。"""
    monkeypatch.setattr(d, "YTDLP_TOTAL_TIMEOUT_SEC", 30)
    procs = []
    artifact = Path(patch_env) / "out.mp3"
    artifact.write_bytes(b"mp3")

    async def fake_exec(*a, **k):
        p = FakeProc(communicate_awaits_forever=False)
        procs.append(p)
        return p

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    # 让 _artifact_state 返回一个新产物，使函数判定为成功
    state = {"n": 0}
    def fake_state(*a, **k):
        state["n"] += 1
        if k.get("return_path"):
            return artifact, ("new", state["n"])
        return ("new", state["n"])
    monkeypatch.setattr(d, "_artifact_state", fake_state)

    result = await d._download_via_ytdlp(_song(), artifact)
    assert result == artifact
    assert procs[0].killed == 0, "正常完成不该 kill"


def test_timeout_is_configurable_constant():
    """阈值是模块级常量，可 monkeypatch（不是散落的硬编码 900）。"""
    assert isinstance(d.YTDLP_TOTAL_TIMEOUT_SEC, int)
    assert d.YTDLP_TOTAL_TIMEOUT_SEC > 0
