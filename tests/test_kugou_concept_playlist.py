"""酷狗概念版歌单解析单元测试（不发真实网络）"""
import asyncio
import hashlib
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.platforms import kugou as kg
from downloadkit import playlist as pl_mod


# ==================== URL 识别 ====================

class TestKugouPlaylistUrl:
    def test_short_link(self):
        assert kg._is_kugou_playlist_url("https://t1.kugou.com/1wRkn2fG8V2")

    def test_share_page(self):
        assert kg._is_kugou_playlist_url(
            "https://activity.kugou.com/share/v-a00a45b0/index.html?global_specialid=collection_3_1_2_0")

    def test_other_url(self):
        assert not kg._is_kugou_playlist_url("https://music.163.com/playlist?id=1")
        assert not kg._is_kugou_playlist_url("")

    def test_none(self):
        assert not kg._is_kugou_playlist_url(None)


# ==================== gid 提取 ====================

class TestExtractGid:
    def test_from_share_url(self):
        url = ("https://activity.kugou.com/share/v-a00a45b0/index.html?u=1"
               "&global_specialid=collection_3_1739667364_13_0&cType=0")
        assert kg._extract_global_collection_id(url) == "collection_3_1739667364_13_0"

    def test_urlencoded(self):
        url = "https://activity.kugou.com/share/?global_specialid=collection_3_1_2%5F0&x=1"
        assert kg._extract_global_collection_id(url) == "collection_3_1_2_0"

    def test_missing(self):
        assert kg._extract_global_collection_id("https://t1.kugou.com/abc") is None
        assert kg._extract_global_collection_id("") is None


# ==================== 签名 ====================

class TestConceptSign:
    def test_sign_matches_spec(self):
        params = {"b": "2", "a": "1", "appid": "1058"}
        raw = kg._SIGN_SALT + "a=1appid=1058b=2" + kg._SIGN_SALT
        expected = hashlib.md5(raw.encode("utf-8")).hexdigest()
        assert kg._concept_sign(params) == expected

    def test_sign_order_independent(self):
        assert kg._concept_sign({"a": "1", "b": "2"}) == \
               kg._concept_sign({"b": "2", "a": "1"})


# ==================== 歌曲对象解析 ====================

class TestParseConceptSong:
    def test_split_title_artist(self):
        item = {
            "name": "周杰伦 - 晴天",
            "singerinfo": [{"name": "周杰伦"}],
            "albuminfo": {"name": "叶惠美"},
            "hash": "ABC123",
        }
        s = kg._parse_concept_song(item)
        assert s["name"] == "晴天"
        assert s["artist"] == "周杰伦"
        assert s["album"] == "叶惠美"
        assert s["song_id"] == "ABC123"
        assert s["platform"] == "kugou"

    def test_multi_artist(self):
        item = {
            "name": "A - 歌名",
            "singerinfo": [{"name": "甲"}, {"name": "乙"}],
            "hash": "H",
        }
        s = kg._parse_concept_song(item)
        assert s["artist"] == "甲/乙"

    def test_no_split_falls_back_to_singerinfo(self):
        item = {"name": "晴天", "singerinfo": [{"name": "周杰伦"}], "hash": "H"}
        s = kg._parse_concept_song(item)
        assert s["name"] == "晴天"
        assert s["artist"] == "周杰伦"

    def test_empty_name(self):
        assert kg._parse_concept_song({"name": ""}) is None


# ==================== 完整 parse_playlist（monkeypatch httpx） ====================

class FakeResponse:
    def __init__(self, url, payload=None):
        self.url = url
        self._payload = payload
        self.status_code = 200

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


class FakeAsyncClient:
    def __init__(self, final_url, pages):
        self.final_url = final_url
        self.pages = pages  # dict: page -> payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        pass

    async def get(self, url, **kwargs):
        if "get_other_list_file" in url:
            page = int(kwargs["params"]["page"])
            return FakeResponse(url, self.pages.get(page, {}))
        # 短链展开
        return FakeResponse(self.final_url)


def _page_payload(count, infos, page=1):
    return {
        "error_code": 0, "status": 1,
        "data": {"count": count, "info": infos},
    }


class TestKugouConceptParsePlaylist:
    def test_non_kugou_url_returns_none(self):
        assert asyncio.run(kg.parse_playlist("https://music.163.com/playlist?id=1")) is None

    def test_full_parse_with_pagination(self, monkeypatch):
        final_url = ("https://activity.kugou.com/share/?global_specialid="
                     "collection_3_1739667364_13_0")
        page1 = _page_payload(2, [
            {"name": "甲 - 歌一", "singerinfo": [{"name": "甲"}], "hash": "H1"},
        ], 1)
        page2 = _page_payload(2, [
            {"name": "乙 - 歌二", "singerinfo": [{"name": "乙"}], "hash": "H2"},
        ], 2)
        monkeypatch.setattr(kg.httpx, "AsyncClient",
                            lambda *a, **k: FakeAsyncClient(final_url, {1: page1, 2: page2}))
        result = asyncio.run(kg.parse_playlist("https://t1.kugou.com/fake"))
        assert result["song_count"] == 2
        assert [s["name"] for s in result["songs"]] == ["歌一", "歌二"]
        assert result["songs"][0]["song_id"] == "H1"

    def test_no_gid_returns_none(self, monkeypatch):
        monkeypatch.setattr(kg.httpx, "AsyncClient",
                            lambda *a, **k: FakeAsyncClient("https://activity.kugou.com/share/?x=1", {}))
        assert asyncio.run(kg.parse_playlist("https://t1.kugou.com/fake")) is None

    def test_api_error_returns_none(self, monkeypatch):
        final_url = "https://activity.kugou.com/share/?global_specialid=collection_3_1_2_0"
        bad = {"error_code": 20006, "status": 0}
        monkeypatch.setattr(kg.httpx, "AsyncClient",
                            lambda *a, **k: FakeAsyncClient(final_url, {1: bad}))
        assert asyncio.run(kg.parse_playlist("https://t1.kugou.com/fake")) is None


# ==================== playlist.py 适配器 ====================

class TestPlaylistAdapter:
    def _clean_module(self):
        """test_cli_music.py 用直接赋值污染了模块级 parse_playlist，reload 拿干净版本。"""
        import importlib
        return importlib.reload(pl_mod)

    def test_dict_to_playlist_info(self, monkeypatch):
        async def fake_parse(url):
            return {
                "name": "酷狗概念版歌单",
                "song_count": 1,
                "songs": [{
                    "name": "晴天", "artist": "周杰伦",
                    "album": "叶惠美", "song_id": "H1", "platform": "kugou",
                }],
            }
        monkeypatch.setattr(pl_mod, "kugou_concept_parse_playlist", fake_parse)
        info = asyncio.run(pl_mod._parse_kugou_concept_playlist("https://t1.kugou.com/x"))
        assert info.platform == "kugou"
        assert info.song_count == 1
        assert info.songs[0].title == "晴天"
        assert info.songs[0].song_id == "H1"

    def test_route_to_kugou_branch(self, monkeypatch):
        clean = self._clean_module()
        called = []

        async def fake_adapter(url):
            called.append(url)
            from downloadkit.platforms.base import PlaylistInfo
            return PlaylistInfo(name="x", platform="kugou", songs=[])

        monkeypatch.setattr(clean, "_parse_kugou_concept_playlist", fake_adapter)
        info = asyncio.run(clean.parse_playlist("https://t1.kugou.com/x"))
        assert called == ["https://t1.kugou.com/x"]
        assert info.platform == "kugou"


# ==================== 前端统一入口域名（防 unified.js 抢跳） ====================

class TestFrontendPlaylistDomain:
    def test_is_playlist_url_includes_kugou(self):
        """music.js 的 isPlaylistUrl 必须认酷狗域名，否则短链被当视频跳走"""
        root = Path(__file__).resolve().parent.parent
        js = (root / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
        assert "t1.kugou.com/" in js
        assert "activity.kugou.com/share/" in js


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
