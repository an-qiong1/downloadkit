"""MDA 歌词文件读取 + 网易云 JSON-LRC 转标准 LRC 的测试。

MDA 的 `lyrics` 命令把歌词写到磁盘文件（返回 JSON 只有路径，无内联文本），
且网易云源的 lrc 字段是「每行一条 JSON」，不是标准 LRC。本文件钉死
`mda._read_lrc_file` / `_fmt_lrc_ts` 的转换规则。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.platforms.mda import _fmt_lrc_ts, _read_lrc_file


def _write(tmp_path, content):
    p = tmp_path / "lyric.lrc"
    p.write_text(content, encoding="utf-8")
    return p


class TestFmtLrcTs:
    def test_zero(self):
        assert _fmt_lrc_ts(0) == "[00:00.00]"

    def test_seconds(self):
        assert _fmt_lrc_ts(1000) == "[00:01.00]"

    def test_minutes(self):
        assert _fmt_lrc_ts(61_500) == "[01:01.50]"

    def test_centisecond_rounding(self):
        assert _fmt_lrc_ts(1500) == "[00:01.50]"


class TestReadLrcFile:
    def test_json_lrc_converted(self, tmp_path):
        content = '\n'.join([
            '{"t":0,"c":[{"tx":"作词: "},{"tx":"周杰伦"}]}',
            '{"t":1000,"c":[{"tx":"晴天"}]}',
        ])
        out = _read_lrc_file(_write(tmp_path, content))
        assert out.splitlines()[0] == "[00:00.00]作词: 周杰伦"
        assert out.splitlines()[1] == "[00:01.00]晴天"

    def test_plain_lrc_passthrough(self, tmp_path):
        content = "[ti:晴天]\n[00:10.00]故事的小黄花\n"
        out = _read_lrc_file(_write(tmp_path, content))
        assert out == content

    def test_missing_file_returns_empty(self, tmp_path):
        assert _read_lrc_file(tmp_path / "nope.lrc") == ""

    def test_empty_file_returns_empty(self, tmp_path):
        assert _read_lrc_file(_write(tmp_path, "")) == ""

    def test_nonlrc_json_skipped(self, tmp_path):
        """meta / 无 c 字段的行跳过，不抛错。"""
        content = '\n'.join([
            '{"t":0,"ver":1}',
            '{"t":100,"c":[{"tx":"歌词"}]}',
        ])
        out = _read_lrc_file(_write(tmp_path, content))
        assert out.splitlines()[0] == "[00:00.10]歌词"