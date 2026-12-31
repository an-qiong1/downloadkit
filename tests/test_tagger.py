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
