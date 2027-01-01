# -*- coding: utf-8 -*-
"""标签写入回归测试：无 ID3 头的裸 MP3 也要能写入标签。"""
import shutil
import subprocess
from pathlib import Path

import pytest

from downloadkit.platforms.base import SongInfo
from downloadkit.tagger import write_tags


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg 生成测试音频")
def test_write_tags_on_bare_mp3_without_id3(tmp_path: Path):
    mp3 = tmp_path / "bare.mp3"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
         "-t", "0.3", "-c:a", "libmp3lame", "-b:a", "128k",
         "-write_xing", "0", "-id3v2_version", "0", str(mp3)],
        check=True,
    )
    song = SongInfo(title="测试歌名", artist="测试歌手", album="测试专辑", platform="kugou")
    assert write_tags(mp3, song) is True

    from mutagen.mp3 import MP3
    af = MP3(str(mp3))
    assert af.tags is not None
    assert str(af.tags.get("TIT2", "")) == "测试歌名"
    assert str(af.tags.get("TPE1", "")) == "测试歌手"


def _make_mp3(path: Path):
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
         "-t", "0.3", "-c:a", "libmp3lame", "-b:a", "128k",
         "-write_xing", "0", "-id3v2_version", "0", str(path)],
        check=True,
    )


class _FakeResp:
    status_code = 200
    headers = {"content-type": "image/jpeg"}
    content = b"\xff\xd8\xff" + b"\x00" * 64  # JPEG 魔数足够通过校验


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg 生成测试音频")
def test_write_tags_embeds_cover_lyrics_and_writes_lrc(tmp_path: Path, monkeypatch):
    """封面 + 歌词内嵌，并在同目录生成同名 .lrc。"""
    from downloadkit import tagger
    monkeypatch.setattr(tagger.httpx, "get", lambda *a, **k: _FakeResp())

    mp3 = tmp_path / "晴天 - 周杰伦.mp3"
    _make_mp3(mp3)
    song = SongInfo(
        title="晴天", artist="周杰伦", album="叶惠美", year=2003,
        cover="https://p4.music.126.net/a.jpg", platform="netease",
        lyrics="[00:00.00]故事的小黄花", lyrics_trans="[00:00.00]The little yellow flower",
    )
    assert tagger.write_tags(mp3, song) is True

    from mutagen.mp3 import MP3
    tags = MP3(str(mp3)).tags
    assert len(tags.getall("APIC")) == 1
    assert len(tags.getall("USLT")) == 2  # 原文 + 翻译
    lrc = mp3.with_suffix(".lrc")
    assert lrc.exists()
    assert "故事的小黄花" in lrc.read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg 生成测试音频")
def test_retag_does_not_duplicate_frames(tmp_path: Path, monkeypatch):
    """重复补全同一首歌不能堆叠多张封面/多份歌词。"""
    from downloadkit import tagger
    monkeypatch.setattr(tagger.httpx, "get", lambda *a, **k: _FakeResp())

    mp3 = tmp_path / "稻香 - 周杰伦.mp3"
    _make_mp3(mp3)
    song = SongInfo(
        title="稻香", artist="周杰伦", cover="https://p4.music.126.net/a.jpg",
        platform="netease", lyrics="[00:00.00]对这个世界如果你有太多的抱怨",
    )
    assert tagger.write_tags(mp3, song) is True
    assert tagger.write_tags(mp3, song) is True

    from mutagen.mp3 import MP3
    tags = MP3(str(mp3)).tags
    assert len(tags.getall("APIC")) == 1
    assert len(tags.getall("USLT")) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg 生成测试音频")
def test_cover_html_error_page_is_not_embedded(tmp_path: Path, monkeypatch):
    """封面 URL 返回 200 的 HTML 错误页时，不能把网页塞进 APIC。"""
    from downloadkit import tagger

    class _HtmlResp:
        status_code = 200
        headers = {"content-type": "text/html"}
        content = b"<html>404</html>"

    monkeypatch.setattr(tagger.httpx, "get", lambda *a, **k: _HtmlResp())
    mp3 = tmp_path / "x.mp3"
    _make_mp3(mp3)
    song = SongInfo(title="x", artist="y", cover="https://bad/cover.jpg",
                    platform="kuwo", lyrics="[00:00.00]歌词")
    assert tagger.write_tags(mp3, song) is True
    from mutagen.mp3 import MP3
    tags = MP3(str(mp3)).tags
    assert len(tags.getall("APIC")) == 0
    assert len(tags.getall("USLT")) == 1


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg 生成测试音频")
def test_write_tags_on_bare_mp3_without_id3_original_regression(tmp_path: Path):
    """原裸 MP3 回归保留。"""
    mp3 = tmp_path / "bare2.mp3"
    _make_mp3(mp3)
    assert write_tags(mp3, SongInfo(title="t", artist="a", platform="kugou")) is True
