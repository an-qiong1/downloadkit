# -*- coding: utf-8 -*-
"""已有文件元数据补全（metadata_fill + 文件页接口）回归测试。"""
import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from downloadkit import metadata_fill as mf
from downloadkit.platforms.base import SongInfo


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
    content = b"\xff\xd8\xff" + b"\x00" * 64


def test_song_from_file_parses_title_artist_from_filename(tmp_path):
    """没有 ID3 标签时按「歌名 - 歌手.mp3」解析。"""
    p = tmp_path / "起风了 - 买辣椒也用券.mp3"
    p.write_bytes(b"not a real mp3")
    song = mf.song_from_file(p)
    assert song.title == "起风了"
    assert song.artist == "买辣椒也用券"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg 生成测试音频")
async def test_fill_file_fast_path_writes_lrc_without_network(tmp_path, monkeypatch):
    """封面和歌词已嵌入、只缺 .lrc 时本地直接生成，不触发联网补全。"""
    from downloadkit import tagger

    monkeypatch.setattr(tagger.httpx, "get", lambda *a, **k: _FakeResp())
    mp3 = tmp_path / "晴天 - 周杰伦.mp3"
    _make_mp3(mp3)
    assert tagger.write_tags(mp3, SongInfo(
        title="晴天", artist="周杰伦", cover="https://p4.music.126.net/a.jpg",
        platform="netease", lyrics="[00:00.00]故事的小黄花",
    ))
    mp3.with_suffix(".lrc").unlink()  # 模拟老曲库只有内嵌歌词、没有 .lrc

    async def boom(song):
        raise AssertionError("快速路径不应调用 enrich_metadata")
    monkeypatch.setattr(mf, "enrich_metadata", boom)

    res = await mf.fill_file_metadata(mp3)
    assert res["ok"] is True
    assert res["lrc"] is True
    assert mp3.with_suffix(".lrc").exists()
    assert "故事的小黄花" in mp3.with_suffix(".lrc").read_text(encoding="utf-8")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="需要 ffmpeg 生成测试音频")
async def test_fill_file_fetches_metadata_when_missing(tmp_path, monkeypatch):
    """缺封面/歌词时走 enrich_metadata 并把结果写回文件。"""
    from downloadkit import tagger

    monkeypatch.setattr(tagger.httpx, "get", lambda *a, **k: _FakeResp())

    async def fake_enrich(song):
        return SongInfo(
            title=song.title, artist=song.artist, album="叶惠美",
            cover="https://p4.music.126.net/a.jpg", platform="netease",
            lyrics="[00:00.00]故事的小黄花", year=2003,
        )
    monkeypatch.setattr(mf, "enrich_metadata", fake_enrich)

    mp3 = tmp_path / "晴天 - 周杰伦.mp3"
    _make_mp3(mp3)
    res = await mf.fill_file_metadata(mp3)
    assert res["ok"] is True
    assert res["cover"] is True
    assert res["lyrics"] is True
    assert res["lrc"] is True
    assert mp3.with_suffix(".lrc").exists()


async def test_start_fill_job_tracks_progress(tmp_path, monkeypatch):
    async def fake_fill(p):
        return {"ok": True, "matched": True}
    monkeypatch.setattr(mf, "fill_file_metadata", fake_fill)

    p = tmp_path / "a.mp3"
    p.write_bytes(b"")
    job = mf.start_fill_job([p])
    cur = job
    for _ in range(100):
        cur = mf.get_fill_job(job["id"])
        if cur["status"] == "done":
            break
        await asyncio.sleep(0.02)
    assert cur["status"] == "done"
    assert cur["total"] == 1
    assert cur["success"] == 1
    assert cur["failed"] == 0


def test_find_audio_files_only_missing(tmp_path):
    """scope=missing 只返回缺封面/歌词/.lrc 的文件。"""
    from mutagen.id3 import ID3, TIT2, TPE1, APIC, USLT
    from downloadkit import tagger

    # 用一个假 MP3（mutagen 需要有效音频）——用 ffmpeg 不可用时跳过
    if not shutil.which("ffmpeg"):
        pytest.skip("需要 ffmpeg 生成测试音频")
    good = tmp_path / "good.mp3"
    bad = tmp_path / "bad.mp3"
    _make_mp3(good)
    _make_mp3(bad)
    good.write_bytes(good.read_bytes())  # noop

    # good：手工塞满标签 + .lrc
    tags = ID3()
    tags.add(TIT2(encoding=3, text="good"))
    tags.add(TPE1(encoding=3, text="artist"))
    tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover",
                  data=b"\xff\xd8\xff\x00"))
    tags.add(USLT(encoding=3, lang="chi", desc="", text="[00:00.00]lyrics"))
    tags.save(str(good))
    good.with_suffix(".lrc").write_text("[00:00.00]lyrics\n", encoding="utf-8")

    found = mf.find_audio_files(tmp_path, scope="missing")
    assert found == [bad]
    assert set(mf.find_audio_files(tmp_path, scope="all")) == {good, bad}
