"""超长错配拦截（2026-12-31 新增）

背景：酷狗歌单 15 首官方 2~5 分钟的歌，前 7 级源全失效后落到 yt-dlp 的
B 站搜索，命中同名的「1 小时循环 / 合集」长视频（11~138 分钟）并当成功
落盘。旧逻辑只拦"短"（试听片段）不拦"长"。这里验证新增的反向判据：
实际时长 > 整曲时长 × _OVERLONG_DURATION_RATIO 即判错配。
"""
import asyncio
from pathlib import Path

import pytest

from downloadkit import downloader as d
from downloadkit.platforms.base import SongInfo


def test_overlong_ratio_value():
    assert d._OVERLONG_DURATION_RATIO == 1.35
    assert hasattr(d, "_looks_like_overlong_async")


@pytest.mark.asyncio
async def test_helper_flags_loop_video(tmp_path, monkeypatch):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"ID3" + b"\0" * 1000)

    async def _dur(_p):
        return 1194.0  # 20 分钟循环版，歌单整曲 184s

    monkeypatch.setattr(d, "_probe_duration", _dur)
    assert await d._looks_like_overlong_async(f, 184) is True
    assert await d._looks_like_overlong_async(f, 1100) is False  # 正常浮动不误杀
    assert await d._looks_like_overlong_async(f, 0) is False    # 无基准不判
    assert await d._looks_like_overlong_async(f, 184 * 1.36) is True


@pytest.mark.asyncio
async def test_helper_no_probe_never_flags(tmp_path, monkeypatch):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"ID3" + b"\0" * 1000)

    async def _dur(_p):
        return 0.0  # ffprobe 缺失/失败：测不出时长就不判

    monkeypatch.setattr(d, "_probe_duration", _dur)
    assert await d._looks_like_overlong_async(f, 184) is False


@pytest.mark.asyncio
async def test_stream_download_rejects_overlong_and_deletes(tmp_path, monkeypatch):
    """_stream_download 命中错配判据 → 删产物、返回 False（链继续下一级）"""
    target = tmp_path / "歌 - 歌手.mp3"

    class _FakeResp:
        status_code = 200
        headers = {"content-type": "audio/mpeg"}

        def raise_for_status(self):
            pass

        async def aiter_bytes(self, chunk_size=None):
            yield b"ID3" + b"\0" * 50_000

    class _Ctx:
        async def __aenter__(self):
            return _FakeResp()

        async def __aexit__(self, *a):
            return False

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url):
            return _Ctx()

    async def _dur(_p):
        return 3601.0  # WaiTing on You 的 60 分钟循环版

    async def _no_kbps(_p):
        return 0

    monkeypatch.setattr(d.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(d, "_probe_duration", _dur)
    monkeypatch.setattr(d, "probe_audio_bitrate", _no_kbps)

    ok = await d._stream_download("https://x/y.mp3", target, duration_sec=146)
    assert ok is False, "超长错配必须判为本级失败"
    assert not target.exists(), "错配产物必须删除，不许落盘"


@pytest.mark.asyncio
async def test_ytdlp_overlong_product_rejected(tmp_path, monkeypatch):
    """yt-dlp 兜底源产出超长视频音频 → 弃用，不当作成功"""
    from downloadkit import generic_video

    song = SongInfo(title="测试歌", artist="甲", duration=184, platform="kugou", song_id="x")

    class _FakeProc:
        def __init__(self, out_file: Path):
            self.returncode = None
            self._out = out_file

        async def communicate(self):
            self._out.write_bytes(b"ID3" + b"\0" * 50_000)
            self.returncode = 101
            return b"", b""

        def kill(self):
            pass

        async def wait(self):
            self.returncode = -9

    out_file = tmp_path / "测试歌 - 甲.mp3"

    async def fake_exec(*a, **k):
        return _FakeProc(out_file)

    async def _dur(_p):
        return 3601.0

    monkeypatch.setattr(generic_video, "_yt_dlp_cmd", lambda: ["yt-dlp"])
    monkeypatch.setattr(d, "resolve_ffmpeg", lambda: None)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(d, "_probe_duration", _dur)

    with pytest.raises(RuntimeError, match="All yt-dlp sources exhausted"):
        await d._download_via_ytdlp(song, out_file)
    assert not out_file.exists(), "被拒的超长产物要删掉，不能留给下一轮误判"


@pytest.mark.asyncio
async def test_416_completed_artifact_overlong_rejected(tmp_path, monkeypatch):
    """续传 416（服务器说"已下完"）分支同样要拦超长错配：删产物、返回 False"""
    target = tmp_path / "歌 - 歌手.mp3"
    target.write_bytes(b"ID3" + b"\0" * 50_000)

    class _FakeResp:
        status_code = 416
        headers = {"content-type": "audio/mpeg"}

        def raise_for_status(self):
            pass

    class _Ctx:
        async def __aenter__(self):
            return _FakeResp()

        async def __aexit__(self, *a):
            return False

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url):
            return _Ctx()

    async def _dur(_p):
        return 3601.0  # 60 分钟循环版，歌单整曲 146s

    monkeypatch.setattr(d.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(d, "_probe_duration", _dur)
    url = "https://x/y.mp3"
    d._partial_source[str(target)] = url
    try:
        ok = await d._stream_download(url, target, duration_sec=146)
    finally:
        d._partial_source.pop(str(target), None)
    assert ok is False, "416 分支超长错配必须判失败"
    assert not target.exists(), "错配产物要删掉，不能当完整文件收下"


@pytest.mark.asyncio
async def test_416_completed_artifact_normal_duration_accepted(tmp_path, monkeypatch):
    """416 分支正常时长产物仍按已完成接受（不能误伤正常续传）"""
    target = tmp_path / "歌2 - 歌手.mp3"
    target.write_bytes(b"ID3" + b"\0" * 50_000)

    class _FakeResp:
        status_code = 416
        headers = {"content-type": "audio/mpeg"}

        def raise_for_status(self):
            pass

    class _Ctx:
        async def __aenter__(self):
            return _FakeResp()

        async def __aexit__(self, *a):
            return False

    class _FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def stream(self, method, url):
            return _Ctx()

    async def _dur(_p):
        return 148.0  # 与整曲 146s 基本一致

    monkeypatch.setattr(d.httpx, "AsyncClient", _FakeClient)
    monkeypatch.setattr(d, "_probe_duration", _dur)
    url = "https://x/y2.mp3"
    d._partial_source[str(target)] = url
    try:
        ok = await d._stream_download(url, target, duration_sec=146)
    finally:
        d._partial_source.pop(str(target), None)
    assert ok is True
    assert target.exists()


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
