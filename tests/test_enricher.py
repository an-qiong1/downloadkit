"""录音版本硬校验在 enricher 内的接线测试。

`enricher._judge_recording` 负责把下载链的候选 SongInfo 送进
`matching.verify_recording`，是「下到别的版本」防线的最后一道闸。

2026-10-24 联网实测背景：四个源搜索只返回 URL，不返回专辑/时长，
所以版本一致性必须靠搜索候选 + 平台详情回填后再判定。
"""
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.platforms.base import SongInfo
from downloadkit.enricher import _judge_recording, _get_lyrics_prefer_mda
from downloadkit.platforms.matching import RecordingVerdict


def _cand(title, artist, album="", dur=0):
    return SongInfo(title=title, artist=artist, album=album, duration=dur)


class TestJudgeRecording:
    def test_returns_verdict(self):
        v = _judge_recording("晴天", "周杰伦", "叶惠美", 269,
                             _cand("晴天", "周杰伦", "叶惠美", 269))
        assert isinstance(v, RecordingVerdict)
        assert v.match is True

    def test_seconds_converted_to_ms(self):
        """duration 是秒，verify_recording 用毫秒 —— 接线必须换算。"""
        v = _judge_recording("晴天", "周杰伦", "叶惠美", 269,
                             _cand("晴天", "周杰伦", "叶惠美", 269))
        assert v.duration_delta_ms == 0

    def test_dj_version_detected(self):
        v = _judge_recording("晴天", "周杰伦", "叶惠美", 269,
                             _cand("晴天 (DJ版)", "DJ阿罗", "", 118))
        assert v.status == "different_recording"

    def test_missing_metadata_confirmation(self):
        v = _judge_recording("晴天", "周杰伦", "叶惠美", 269,
                             _cand("晴天", "周杰伦", "", 0))
        assert v.status == "needs_confirmation"
        assert v.auto_eligible is False


class TestGetLyricsPreferMda:
    """歌词「优先 MDA、回退原生」的接线。"""

    async def test_mda_hit_used(self):
        native = AsyncMock(return_value=("原生歌词", "原生翻译"))
        with patch("downloadkit.enricher.MDAPlatform") as M:
            M.return_value.get_lyrics = AsyncMock(return_value=("MDA歌词", ""))
            result = await _get_lyrics_prefer_mda("186016", "netease", native)
        assert result == ("MDA歌词", "")
        native.assert_not_awaited()  # MDA 命中就不该回退

    async def test_mda_fallback_to_native(self):
        """MDA 拿不到（异常）→ 回退原生。"""
        native = AsyncMock(return_value=("原生歌词", ""))
        with patch("downloadkit.enricher.MDAPlatform") as M:
            M.return_value.get_lyrics = AsyncMock(
                side_effect=RuntimeError("mda down"))
            result = await _get_lyrics_prefer_mda("186016", "netease", native)
        assert result == ("原生歌词", "")
        native.assert_awaited_once_with("186016")

    async def test_mda_returns_none_falls_back(self):
        native = AsyncMock(return_value=("原生歌词", ""))
        with patch("downloadkit.enricher.MDAPlatform") as M:
            M.return_value.get_lyrics = AsyncMock(return_value=None)
            result = await _get_lyrics_prefer_mda("186016", "netease", native)
        assert result == ("原生歌词", "")
        native.assert_awaited_once_with("186016")