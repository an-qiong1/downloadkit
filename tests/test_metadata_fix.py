# -*- coding: utf-8 -*-
"""元数据补全链路回归（2026-12-31 跨平台补全 / QQ 详情修复 / 封面缩放）。

覆盖：
  - QQ 旧版单曲详情接口的解析（专辑/封面/年份/时长）
  - 网易云封面自动加 ?param=600y600，避免 7MB 原图被体积上限丢弃
  - enrich_metadata 以原 SongInfo 为底，不丢已有封面/专辑/时长
  - 酷我/汽水等无元数据源：跨平台精确匹配补齐封面+歌词+专辑
  - 跨平台匹配拒绝伴奏/翻唱（只认 TIER_EXACT）
"""
import pytest

from downloadkit.platforms.base import SongInfo
from downloadkit.platforms.qqmusic import _parse_song_detail
from downloadkit.platforms.netease import _thumbnail
from downloadkit import enricher


class _FakePlatform:
    def __init__(self, name, detail=None, lyrics=None, results=None):
        self.name = name
        self._detail = detail
        self._lyrics = lyrics
        self._results = results or []
        self.detail_calls = []

    async def search(self, keyword, limit=20):
        return self._results

    async def get_song_detail(self, song_id):
        self.detail_calls.append(song_id)
        return self._detail

    async def get_lyrics(self, song_id):
        return self._lyrics


def test_parse_qq_song_detail_fields():
    """QQ fcg_play_single_song 响应字段 → SongInfo。"""
    track = {
        "mid": "0039MnYb0qxYhV", "title": "晴天", "interval": 269,
        "time_public": "2003-07-31", "index_album": 3,
        "singer": [{"name": "周杰伦"}],
        "album": {"name": "叶惠美", "mid": "000MkMni19ClKG"},
    }
    song = _parse_song_detail(track)
    assert song.title == "晴天"
    assert song.artist == "周杰伦"
    assert song.album == "叶惠美"
    assert song.year == 2003
    assert song.duration == 269
    assert song.track_number == 3
    assert "T002R500x500M000000MkMni19ClKG" in song.cover


def test_parse_qq_song_detail_empty():
    assert _parse_song_detail({}) is None


def test_netease_thumbnail_adds_param():
    url = "https://p4.music.126.net/abc/123.jpg"
    assert _thumbnail(url) == url + "?param=600y600"
    # 已有参数不重复拼接
    assert _thumbnail(url + "?param=300y300") == url + "?param=300y300"
    # 非网易云域名不动
    assert _thumbnail("https://y.qq.com/a.jpg") == "https://y.qq.com/a.jpg"


async def test_enrich_preserves_existing_fields_when_detail_fails(monkeypatch):
    """QQ 详情失败时不能把搜索阶段已有的封面/专辑/时长冲掉。"""
    fake = _FakePlatform("qqmusic", detail=None, lyrics=None)
    monkeypatch.setattr(enricher, "_get_platform", lambda name: fake)

    async def fake_lyrics(song_id, platform, native):
        return None
    monkeypatch.setattr(enricher, "_get_lyrics_prefer_mda", fake_lyrics)

    async def no_cross(target):
        return None
    monkeypatch.setattr(enricher, "_fill_from_other_platforms", no_cross)

    src = SongInfo(
        title="晴天", artist="周杰伦", album="叶惠美",
        cover="https://y.qq.com/cover.jpg", duration=269,
        platform="qqmusic", song_id="0039MnYb0qxYhV", year=2003,
    )
    out = await enricher.enrich_metadata(src)
    assert out.cover == src.cover
    assert out.album == "叶惠美"
    assert out.duration == 269
    assert out.year == 2003


async def test_enrich_cross_platform_fills_missing_cover_and_lyrics(monkeypatch):
    """酷我源没有详情/歌词 → 从网易云精确匹配补上封面/歌词/专辑。"""
    kuwo = _FakePlatform("kuwo", detail=None, lyrics=None)
    cand = SongInfo(
        title="起风了", artist="冯沁苑(买辣椒也用券)", album="起风了",
        duration=325, platform="netease", song_id="1330348068",
        cover="https://p4.music.126.net/cover.jpg?param=600y600",
    )
    detail = SongInfo(
        title="起风了", artist="冯沁苑(买辣椒也用券)", album="起风了",
        duration=325, platform="netease", song_id="1330348068",
        cover="https://p4.music.126.net/cover.jpg?param=600y600",
        year=2018, track_number=1,
    )
    netease = _FakePlatform("netease", detail=detail, results=[cand])
    platforms = {"kuwo": kuwo, "netease": netease}
    monkeypatch.setattr(enricher, "_get_platform", lambda name: platforms.get(name))

    async def fake_lyrics(song_id, platform, native):
        return ("[00:00.00]我曾将青春翻涌成她", "")
    monkeypatch.setattr(enricher, "_get_lyrics_prefer_mda", fake_lyrics)

    async def no_mda(title, artist):
        return []
    monkeypatch.setattr(enricher, "_mda_match_candidates", no_mda)

    src = SongInfo(title="起风了", artist="买辣椒也用券", platform="kuwo", song_id="999")
    out = await enricher.enrich_metadata(src)
    assert "music.126.net" in out.cover
    assert out.lyrics.startswith("[00:00.00]")
    assert out.album == "起风了"
    assert out.year == 2018
    assert netease.detail_calls == ["1330348068"]


async def test_enrich_cross_platform_rejects_derivative_candidate(monkeypatch):
    """只有伴奏/翻唱候选时宁可留空，也不能张冠李戴。"""
    kuwo = _FakePlatform("kuwo")
    bad = SongInfo(
        title="起风了 (伴奏)", artist="买辣椒也用券", platform="netease",
        song_id="bad-id", cover="https://wrong/cover.jpg",
    )
    netease = _FakePlatform("netease", detail=None, results=[bad])
    qq = _FakePlatform("qqmusic", detail=None, results=[])
    platforms = {"kuwo": kuwo, "netease": netease, "qqmusic": qq}
    monkeypatch.setattr(enricher, "_get_platform", lambda name: platforms.get(name))

    async def fake_lyrics(song_id, platform, native):
        return None
    monkeypatch.setattr(enricher, "_get_lyrics_prefer_mda", fake_lyrics)

    async def no_mda(title, artist):
        return []
    monkeypatch.setattr(enricher, "_mda_match_candidates", no_mda)

    src = SongInfo(title="起风了", artist="买辣椒也用券", platform="kuwo", song_id="999")
    out = await enricher.enrich_metadata(src)
    assert out.cover == ""
    assert out.lyrics == ""
    assert netease.detail_calls == []
    assert qq.detail_calls == []


async def test_enrich_mda_fallback_maps_qq_provider(monkeypatch):
    """网易云/QQ 搜索都搜不到时，用 MDA match 的 qq 候选补齐。"""
    kuwo = _FakePlatform("kuwo")
    netease = _FakePlatform("netease", results=[])
    qq_detail = SongInfo(
        title="晴天", artist="周杰伦", album="叶惠美", duration=269,
        platform="qqmusic", song_id="0039MnYb0qxYhV", year=2003,
        cover="https://y.qq.com/cover.jpg",
    )
    qq = _FakePlatform("qqmusic", detail=qq_detail, results=[])
    platforms = {"kuwo": kuwo, "netease": netease, "qqmusic": qq}
    monkeypatch.setattr(enricher, "_get_platform", lambda name: platforms.get(name))

    async def fake_lyrics(song_id, platform, native):
        return ("[00:00.00]故事的小黄花", "")
    monkeypatch.setattr(enricher, "_get_lyrics_prefer_mda", fake_lyrics)

    async def fake_mda(title, artist):
        return [{
            "provider": "qq", "id": "0039MnYb0qxYhV",
            "title": "晴天", "artist": "周杰伦", "album": "叶惠美",
            "duration_ms": 269000,
        }]
    monkeypatch.setattr(enricher, "_mda_match_candidates", fake_mda)

    src = SongInfo(title="晴天", artist="周杰伦", platform="kuwo", song_id="999")
    out = await enricher.enrich_metadata(src)
    assert out.cover == "https://y.qq.com/cover.jpg"
    assert out.lyrics.startswith("[00:00.00]")
    assert out.album == "叶惠美"
    assert qq.detail_calls == ["0039MnYb0qxYhV"]
