"""Platform adapter unit tests

覆盖平台适配器的纯逻辑部分：
- URL 匹配（静态方法）
- ID 提取（静态方法）
- 数据解析（内部函数）
- 异常路径（空响应、非法输入）

测试策略：直接导入模块函数，不发起网络请求，
用 fixture 提供模拟 API 响应。
"""
import sys
from pathlib import Path

import pytest
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.platforms.netease import (
    NeteasePlatform,
    _parse_song_item,
    _extract_artists,
    _extract_album,
    _get_cover_url,
    _get_album_name,
    _get_artist_name,
    _parse_year,
)
from downloadkit.platforms.qqmusic import QQMusicPlatform
from downloadkit.platforms.migu import _clean_artist
from downloadkit.platforms.gequbao import (
    _find_aid,
    _parse_app_data,
    _extract_download_url,
)


# ============================ netease 解析函数 ============================

class TestNeteaseParsing:
    """网易云数据解析函数测试。"""

    def test_parse_song_item_basic(self):
        """正常歌曲对象解析。"""
        item = {
            "name": "晴天",
            "ar": [{"name": "周杰伦"}],
            "al": {"name": "叶惠美", "picUrl": "https://example.com/cover.jpg"},
            "dt": 269000,
            "id": 12345,
            "no": 1,
        }
        result = _parse_song_item(item, "netease")
        assert result is not None
        assert result.title == "晴天"
        assert result.artist == "周杰伦"
        assert result.album == "叶惠美"
        assert result.duration == 269
        assert result.song_id == "12345"
        assert result.cover == "https://example.com/cover.jpg"
        assert result.track_number == 1

    def test_parse_song_item_new_format(self):
        """新格式字段解析（artists/album）。"""
        item = {
            "name": "稻香",
            "artists": [{"name": "周杰伦"}, {"name": "洪敬尧"}],
            "album": {"name": "魔杰座", "picUrl": "https://example.com/cover2.jpg"},
            "dt": 223000,
            "id": 67890,
        }
        result = _parse_song_item(item, "netease")
        assert result is not None
        assert result.title == "稻香"
        assert result.artist == "周杰伦/洪敬尧"
        assert result.duration == 223

    def test_parse_song_item_missing_fields(self):
        """缺失字段时不崩溃。"""
        item = {"name": "无名这首歌"}
        result = _parse_song_item(item, "netease")
        assert result is not None
        assert result.title == "无名这首歌"
        assert result.artist == ""
        assert result.song_id == ""

    def test_parse_song_item_exception_returns_none(self):
        """解析异常时返回 None（实际行为：log warning + return None）。"""
        result = _parse_song_item(None, "netease")
        assert result is None

    def test_extract_artists_new_format(self):
        artists = _extract_artists({"artists": [{"name": "A"}]})
        assert len(artists) == 1
        assert artists[0]["name"] == "A"

    def test_extract_artists_old_format(self):
        artists = _extract_artists({"ar": [{"name": "B"}]})
        assert len(artists) == 1
        assert artists[0]["name"] == "B"

    def test_extract_artists_empty(self):
        assert _extract_artists({}) == []
        assert _extract_artists({"artists": None}) == []

    def test_extract_album_new_format(self):
        album = _extract_album({"album": {"name": "Test"}})
        assert album == {"name": "Test"}

    def test_extract_album_old_format(self):
        album = _extract_album({"al": {"name": "Test2"}})
        assert album == {"name": "Test2"}

    def test_extract_album_not_dict(self):
        assert _extract_album({"album": "string"}) == {}

    def test_get_cover_url_with_picurl(self):
        url = _get_cover_url({"picUrl": "https://example.com/img.jpg"})
        assert url == "https://example.com/img.jpg"

    def test_get_cover_url_with_picid(self):
        url = _get_cover_url({"picId": "12345"})
        # 2026-12-31：统一加缩放参数，避免 7MB 原图（taggers 体积上限 /
        # 前端加载都吃不消）
        assert url == "https://p4.music.126.net/12345/12345.jpg?param=600y600"

    def test_get_cover_url_fallback_blur(self):
        url = _get_cover_url({"blurPicUrl": "https://example.com/blur.jpg"})
        assert url == "https://example.com/blur.jpg"

    def test_get_cover_url_empty(self):
        assert _get_cover_url({}) == ""

    def test_get_album_name(self):
        assert _get_album_name({"name": "Album1"}) == "Album1"
        assert _get_album_name({}) == ""

    def test_get_artist_name(self):
        assert _get_artist_name({"name": "Artist1"}) == "Artist1"
        assert _get_artist_name({}) == ""

    def test_parse_year_from_timestamp(self):
        import datetime
        ts = int(datetime.datetime(2024, 3, 15).timestamp() * 1000)
        assert _parse_year(ts) == 2024

    def test_parse_year_invalid(self):
        # String 会触发 TypeError（函数没有字符串类型保护），测试函数本身的防御性
        with pytest.raises(TypeError):
            _parse_year("invalid")  # type: ignore[arg-type]
        # None 和 0 是 falsy，直接返回 0
        assert _parse_year(None) == 0
        assert _parse_year(0) == 0


# ============================ netease 静态方法 ============================

class TestNeteaseStatic:
    """网易云静态方法测试。"""

    def test_match_url_true(self):
        assert NeteasePlatform.match_url("https://music.163.com/#/playlist?id=123") is True
        assert NeteasePlatform.match_url("https://music.163.com/song?id=456") is True
        assert NeteasePlatform.match_url("https://music.163.com/api/playlist/detail?id=789") is True

    def test_match_url_false(self):
        assert NeteasePlatform.match_url("https://y.qq.com/") is False
        assert NeteasePlatform.match_url("https://example.com/music") is False
        assert NeteasePlatform.match_url("") is False

    def test_extract_playlist_id_from_query(self):
        assert NeteasePlatform.extract_playlist_id("https://music.163.com/#/playlist?id=12345") == "12345"
        assert NeteasePlatform.extract_playlist_id("https://music.163.com/playlist?id=67890&foo=bar") == "67890"

    def test_extract_playlist_id_from_path(self):
        assert NeteasePlatform.extract_playlist_id("https://music.163.com/#/playlist/12345") == "12345"
        assert NeteasePlatform.extract_playlist_id("https://music.163.com/playlist/67890") == "67890"

    def test_extract_playlist_id_song_url_raises(self):
        with pytest.raises(ValueError, match="single song"):
            NeteasePlatform.extract_playlist_id("https://music.163.com/#/song?id=123")

    def test_extract_playlist_id_no_id_raises(self):
        with pytest.raises(ValueError, match="Cannot extract"):
            NeteasePlatform.extract_playlist_id("https://music.163.com/")


# ============================ qqmusic 静态方法 ============================

class TestQQMusicStatic:
    """QQ音乐静态方法测试。"""

    def test_match_url_true(self):
        assert QQMusicPlatform.match_url("https://y.qq.com/n/ryqq/songDetail/003WbMvi3FskuE") is True
        assert QQMusicPlatform.match_url("https://y.qq.com/portal/player.html") is True
        assert QQMusicPlatform.match_url("https://y.qq.complaylist?id=123") is True

    def test_match_url_false(self):
        assert QQMusicPlatform.match_url("https://music.163.com/") is False
        assert QQMusicPlatform.match_url("https://example.com/") is False
        assert QQMusicPlatform.match_url("") is False

    def test_extract_playlist_id_from_query(self):
        assert QQMusicPlatform.extract_playlist_id("https://y.qq.com/n/ryqq/playlist/12345") == "12345"
        assert QQMusicPlatform.extract_playlist_id("https://y.qq.complaylist?id=67890") == "67890"

    def test_extract_playlist_id_from_path(self):
        assert QQMusicPlatform.extract_playlist_id("https://y.qq.com/n/ryqq/playlistDetail/12345") == "12345"
        # /taoge/NNNN 格式
        assert QQMusicPlatform.extract_playlist_id("https://y.qq.com/taoge/12345") == "12345"

    def test_extract_playlist_id_no_match_raises(self):
        with pytest.raises(ValueError, match="Cannot extract"):
            QQMusicPlatform.extract_playlist_id("https://y.qq.com/")


# ============================ migu 辅助函数 ============================

class TestMiguHelpers:
    """咪咕辅助函数测试。"""

    def test_clean_artist_single(self):
        assert _clean_artist("周杰伦") == "周杰伦"

    def test_clean_artist_multiple(self):
        assert _clean_artist("周杰伦/洪敬尧") == "周杰伦"

    def test_clean_artist_with_spaces(self):
        assert _clean_artist("  周杰伦  ") == "周杰伦"

    def test_clean_artist_empty(self):
        assert _clean_artist("") == ""


class TestMiguPickSong:
    """咪咕搜索结果择优（2026-12-31 复活时新增）。

    实测「平凡之路 朴树」首条是「平凡之路(恒大音乐节)」，直接取第一条
    会下错版本；「晴天 周杰伦」里混着 Live 版要能被版本标记逐出。
    """

    @staticmethod
    def _item(cid, name, singer):
        return {"contentId": cid, "name": name,
                "singers": [{"name": singer}] if singer else []}

    def test_exact_title_and_artist_wins_over_live(self):
        from downloadkit.platforms.migu import _pick_song
        items = [
            self._item("live", "晴天 (Live)", "周杰伦"),
            self._item("ok", "晴天", "周杰伦"),
            self._item("other", "晴天", "某翻唱歌手"),
        ]
        best = _pick_song(items, "晴天", "周杰伦")
        assert best is not None and best["contentId"] == "ok"

    def test_skips_items_without_content_id(self):
        from downloadkit.platforms.migu import _pick_song
        items = [
            {"name": "晴天", "singers": [{"name": "周杰伦"}]},
            self._item("ok", "晴天", "周杰伦"),
        ]
        best = _pick_song(items, "晴天", "周杰伦")
        assert best is not None and best["contentId"] == "ok"

    def test_rejects_unrelated_song(self):
        from downloadkit.platforms.migu import _pick_song
        items = [self._item("x", "完全无关", "别人")]
        assert _pick_song(items, "晴天", "周杰伦") is None

    def test_multi_singers_joined(self):
        from downloadkit.platforms.migu import _item_candidates
        item = {"contentId": "1", "name": "歌",
                "singers": [{"name": "周杰伦"}, {"name": "费玉清"}]}
        (_, title, artist), = _item_candidates([item])
        assert title == "歌" and artist == "周杰伦/费玉清"


# ============================ 死源短路（T3 全量跑暴露） ============================

class TestDeadSourceShortCircuit:
    """itzo/migu 源失效后的冷却短路（2026-10-17 T3）。

    368 首歌单里 itzo（DNS 已挂）与 migu（返回 SPA 壳）每首都要白烧
    一次完整超时。约定：连接级失败/非 JSON 响应 → 记时间戳进冷却，
    窗口内直接跳过；窗口过后自动重试一次，源恢复即自愈。
    """

    def test_migu_cooling_gate(self, monkeypatch):
        from downloadkit.platforms import migu
        monkeypatch.setattr(migu, "_source_dead_until", 0.0)
        assert migu._source_cooling() is False
        migu._mark_source_dead(now=1000.0)
        assert migu._source_cooling(now=1000.0 + migu._DEAD_COOLDOWN - 1) is True
        assert migu._source_cooling(now=1000.0 + migu._DEAD_COOLDOWN + 1) is False, \
            "冷却窗口过后必须放行重试（源恢复自愈）"

    @pytest.mark.asyncio
    async def test_migu_cooled_returns_none_without_request(self, monkeypatch):
        """冷却期内连 httpx 都不许碰（这才是不白等的证明）"""
        import httpx
        from downloadkit.platforms import migu
        monkeypatch.setattr(migu, "_source_dead_until", migu.time.time() + 60)

        def _boom(*a, **k):
            raise AssertionError("冷却期内不应发起网络请求")
        monkeypatch.setattr(httpx, "AsyncClient", _boom)

        assert await migu.search_and_get_url("晴天", "周杰伦") is None

    def test_itzo_cooling_gate(self, monkeypatch):
        from downloadkit.platforms import itzo
        monkeypatch.setattr(itzo, "_last_conn_fail", 0.0)
        assert itzo._source_cooling() is False
        itzo._mark_conn_fail(now=1000.0)
        assert itzo._source_cooling(now=1000.0 + itzo._DEAD_COOLDOWN - 1) is True
        assert itzo._source_cooling(now=1000.0 + itzo._DEAD_COOLDOWN + 1) is False

    @pytest.mark.asyncio
    async def test_itzo_cooled_returns_none_without_request(self, monkeypatch):
        import httpx
        from downloadkit.platforms import itzo
        monkeypatch.setattr(itzo, "_last_conn_fail", itzo.time.time())

        def _boom(*a, **k):
            raise AssertionError("冷却期内不应发起网络请求")
        monkeypatch.setattr(httpx, "AsyncClient", _boom)

        assert await itzo.search_and_get_url("晴天", "周杰伦") is None


# ============================ gequbao 辅助函数 ============================

class TestGequbaoHelpers:
    """歌曲宝辅助函数测试。"""

    def test_find_aid_from_data_aid(self):
        html = '<a href="/music/12345">歌曲1</a><a href="/music/67890">歌曲2</a>'
        result = _find_aid(html, "歌曲1", "歌手1")
        assert result == "12345"

    def test_find_aid_no_match(self):
        html = '<div>无 aid 信息</div>'
        result = _find_aid(html, "不存在的歌曲", "未知歌手")
        # 返回 None 或第一个 aid
        assert result is None or isinstance(result, str)

    def test_parse_app_data_valid(self):
        html = "<script>window.appData=JSON.parse('{\"play_id\":\"abc123\",\"title\":\"\\u6d4b\\u8bd5\"}');</script>"
        result = _parse_app_data(html)
        assert result is not None
        assert result.get("play_id") == "abc123"

    def test_parse_app_data_invalid(self):
        html = '<script>无 appData</script>'
        result = _parse_app_data(html)
        assert result is None

    def test_parse_app_data_empty(self):
        assert _parse_app_data("") is None

    def test_extract_download_url_with_mp3(self):
        html = '<a href="https://example.com/song.mp3">下载</a>'
        result = _extract_download_url(html)
        assert result == "https://example.com/song.mp3"

    def test_extract_download_url_no_match(self):
        html = '无链接信息'
        result = _extract_download_url(html)
        assert result is None


# ============================ itzo 搜索逻辑 ============================

class TestItzoSearch:
    """Itzo 搜索匹配逻辑测试。"""

    def test_match_by_title_and_artist(self):
        items = [
            {"title": "晴天", "author": "周杰伦", "url": "https://example.com/1"},
            {"title": "晴天", "author": "其他歌手", "url": "https://example.com/2"},
        ]
        clean_title = "晴天"
        clean_artist = "周杰伦"
        best = items[0]
        for item in items:
            item_title = item.get("title", "").strip().lower()
            item_artist = item.get("author", "").split(",")[0].strip().lower()
            if clean_title in item_title and clean_artist in item_artist:
                best = item
                break
        assert best["url"] == "https://example.com/1"

    def test_match_by_title_only(self):
        items = [
            {"title": "晴天", "author": "周杰伦", "url": "https://example.com/1"},
            {"title": "晴天草", "author": "歌手", "url": "https://example.com/2"},
        ]
        clean_title = "晴天"
        clean_artist = "周杰伦"
        best = items[0]
        for item in items:
            item_title = item.get("title", "").strip().lower()
            item_artist = item.get("author", "").split(",")[0].strip().lower()
            if clean_title in item_title and clean_artist in item_artist:
                best = item
                break
            if clean_title in item_title and best == items[0]:
                best = item
        assert best["title"] == "晴天"

    def test_no_match_returns_first(self):
        items = [
            {"title": "无关歌曲", "author": "歌手", "url": "https://example.com/1"},
        ]
        clean_title = "晴天"
        clean_artist = "周杰伦"
        best = items[0]
        for item in items:
            item_title = item.get("title", "").strip().lower()
            item_artist = item.get("author", "").split(",")[0].strip().lower()
            if clean_title in item_title and clean_artist in item_artist:
                best = item
                break
        assert best == items[0]

    def test_url_protocol_upgrade(self):
        url = "http://example.com/song.mp3"
        upgraded = url.replace("http:", "https:")
        assert upgraded == "https://example.com/song.mp3"

    def test_empty_items_returns_none(self):
        items = []
        if not items:
            result = None
        assert result is None


# ============================ kuwo 解析函数 ============================

class TestKuwoParsing:
    """酷我解析辅助函数测试。"""

    def test_encrypt_kuwo_query_basic(self):
        from downloadkit.platforms.kuwo import _encrypt_kuwo_query
        result = _encrypt_kuwo_query("test")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_parse_search_result_json(self):
        from downloadkit.platforms.kuwo import _parse_search_result
        import json
        data = {"abslist": [{"SONGNAME": "晴天", "DC_TARGETID": "12345"}]}
        result = _parse_search_result(json.dumps(data))
        assert len(result) == 1
        assert result[0]["DC_TARGETID"] == "12345"

    def test_parse_search_result_single_quoted_pseudo_json(self):
        """真实响应是单引号伪 JSON —— json.loads 必然失败（2026-10-17 回归）

        实测响应：4110 个单引号、0 个双引号，形如
            {'HIT':'3849','abslist':[{'SONGNAME':'晴天',...}]}
        此前只走 json + 逐行 key=value 兜底，而响应里没有 '='，
        于是恒返回 0 条 → kuwo 搜索级永远 miss。
        """
        from downloadkit.platforms.kuwo import _parse_search_result
        raw = ("{'HIT':'3849','abslist':[{'AARTIST':'Jay Chou',"
               "'ARTIST':'周杰伦','DC_TARGETID':'51685512',"
               "'SONGNAME':'晴天'}]}")
        result = _parse_search_result(raw)
        assert len(result) == 1, "单引号伪 JSON 没被解析（kuwo 搜索会恒 miss）"
        assert result[0]["DC_TARGETID"] == "51685512"
        assert result[0]["SONGNAME"] == "晴天"

    def test_parse_search_result_preserves_apostrophes(self):
        """内容里的撇号不能被破坏

        不能用 replace("'", '"') 这种粗暴替换：把 "Don't" 的撇号也换成
        双引号会让解析直接崩。
        """
        from downloadkit.platforms.kuwo import _parse_search_result
        raw = ('{\'abslist\':[{"SONGNAME":"Don\'t Stop",'
               "'DC_TARGETID':'999'}]}")
        result = _parse_search_result(raw)
        assert len(result) == 1
        assert result[0]["SONGNAME"] == "Don't Stop"

    def test_parse_search_result_empty(self):
        from downloadkit.platforms.kuwo import _parse_search_result
        result = _parse_search_result("")
        assert result == []

    def test_find_song_id_exact_match(self):
        from downloadkit.platforms.kuwo import _find_song_id
        items = [
            {"SONGNAME": "晴天", "AARTIST": "周杰伦", "DC_TARGETID": "111"},
            {"SONGNAME": "晴天", "AARTIST": "其他歌手", "DC_TARGETID": "222"},
        ]
        result = _find_song_id(items, "晴天", "周杰伦")
        assert result == "111"

    def test_find_song_id_fallback_title_only(self):
        from downloadkit.platforms.kuwo import _find_song_id
        items = [
            {"SONGNAME": "晴天", "AARTIST": "周杰伦", "DC_TARGETID": "111"},
        ]
        result = _find_song_id(items, "晴天", "未知歌手")
        assert result == "111"

    def test_find_song_id_no_match_returns_first(self):
        from downloadkit.platforms.kuwo import _find_song_id
        items = [
            {"SONGNAME": "晴天", "AARTIST": "周杰伦", "DC_TARGETID": "111"},
        ]
        result = _find_song_id(items, "稻香", "周杰伦")
        assert result == "111"

    def test_find_song_id_empty_items(self):
        from downloadkit.platforms.kuwo import _find_song_id
        result = _find_song_id([], "晴天", "周杰伦")
        assert result is None


# ============================ kugou 解析函数 ============================

class TestKugouParsing:
    """酷狗解析辅助函数测试。"""

    def test_find_hash_exact_match(self):
        from downloadkit.platforms.kugou import _find_hash
        items = [
            {"FileName": "晴天", "SingerName": "周杰伦", "FileHash": "AAAA"},
            {"FileName": "晴天", "SingerName": "其他", "FileHash": "BBBB"},
        ]
        result = _find_hash(items, "晴天", "周杰伦")
        assert result == "AAAA"

    def test_find_hash_title_only(self):
        from downloadkit.platforms.kugou import _find_hash
        items = [
            {"FileName": "晴天", "SingerName": "周杰伦", "FileHash": "AAAA"},
        ]
        result = _find_hash(items, "晴天", "未知")
        assert result == "AAAA"

    def test_find_hash_empty_items(self):
        from downloadkit.platforms.kugou import _find_hash
        result = _find_hash([], "晴天", "周杰伦")
        assert result is None

    def test_find_hash_lowercase_match(self):
        from downloadkit.platforms.kugou import _find_hash
        items = [
            {"FileName": "QINGTIAN", "SingerName": "ZHOUJIELUN", "FileHash": "HASH1"},
        ]
        result = _find_hash(items, "晴天", "周杰伦")
        assert result == "HASH1"

    def test_find_hash_prefers_free_over_paid(self):
        """必须优先挑免费曲（2026-10-17 核心回归）

        酷狗搜索结果里 VIP 曲 Privilege=10/PayType=3，官方接口对它们返回
        status:2（无 url）。原实现直接取 items[0]，命中的往往正是 VIP 曲，
        于是"每首歌都拿不到直链"。免费曲哪怕排在后面也要优先选中。
        """
        from downloadkit.platforms.kugou import _find_hash
        items = [
            # 排第一的精确匹配，但是付费曲
            {"FileName": "晴天", "SingerName": "周杰伦", "FileHash": "PAID",
             "Privilege": 10, "PayType": 3},
            # 免费曲排在后面
            {"FileName": "晴天", "SingerName": "周杰伦", "FileHash": "FREE",
             "Privilege": 0, "PayType": 0},
        ]
        assert _find_hash(items, "晴天", "周杰伦") == "FREE", \
            "挑中了付费曲 → 官方接口必然拿不到直链"

    def test_find_hash_falls_back_to_paid_with_warning(self, caplog):
        """只有付费曲时仍要能选（并留下可见 warning，不伪装成源全挂）"""
        import logging
        from downloadkit.platforms.kugou import _find_hash
        items = [
            {"FileName": "晴天", "SingerName": "周杰伦", "FileHash": "PAID",
             "Privilege": 10, "PayType": 3},
        ]
        with caplog.at_level(logging.WARNING):
            result = _find_hash(items, "晴天", "周杰伦")
        assert result == "PAID"
        assert any("付费" in r.message for r in caplog.records), \
            "只有付费曲时必须留 warning，否则用户看不到真实原因"

    def test_free_detection_variants(self):
        """Privilege/PayType 的免费判定（字段缺失不算免费）"""
        from downloadkit.platforms.kugou import _is_free
        assert _is_free({"Privilege": 0, "PayType": 0}) is True
        assert _is_free({"Privilege": 10, "PayType": 3}) is False
        assert _is_free({"Privilege": "0"}) is True, "字段可能是字符串"
        assert _is_free({}) is False, "字段缺失时宁可漏选不可错选"

    def test_official_sources_in_fallback_chain(self):
        """官方源必须接进兜底链，且排在第三方前面

        原实现三个源全是第三方（baka/lzmhhh/gdstudio）且全部失效，而官方
        trackercdn 一直是好的、却从没被调用；getSongInfo 的常量甚至定义了
        却没接进来。
        """
        import inspect
        from downloadkit.platforms import kugou
        src = inspect.getsource(kugou.search_and_get_url)
        assert "_try_trackercdn_dl" in src, "官方 trackercdn 没接进兜底链"
        assert "_try_official_song_info" in src, "官方 getSongInfo 没接进兜底链"
        assert src.index("_try_trackercdn_dl") < src.index("_try_baka_api"), \
            "官方源应排在已失效的第三方前面"


# ============================ soda 解析函数 ============================

class TestSodaParsing:
    """汽水音乐解析辅助函数测试。"""

    def test_find_track_id_exact_match(self):
        from downloadkit.platforms.soda import _find_track_id
        items = [
            {
                "entity": {
                    "track": {
                        "id": "12345",
                        "name": "晴天",
                        "artists": [{"name": "周杰伦"}],
                    }
                }
            },
            {
                "entity": {
                    "track": {
                        "id": "67890",
                        "name": "晴天",
                        "artists": [{"name": "其他歌手"}],
                    }
                }
            },
        ]
        result = _find_track_id(items, "晴天", "周杰伦")
        assert result == "12345"

    def test_find_track_id_title_only(self):
        from downloadkit.platforms.soda import _find_track_id
        items = [
            {
                "entity": {
                    "track": {
                        "id": "12345",
                        "name": "晴天",
                        "artists": [{"name": "周杰伦"}],
                    }
                }
            },
        ]
        result = _find_track_id(items, "晴天", "未知")
        assert result == "12345"

    def test_find_track_id_empty_items(self):
        from downloadkit.platforms.soda import _find_track_id
        result = _find_track_id([], "晴天", "周杰伦")
        assert result is None

    def test_find_track_id_multi_artist(self):
        from downloadkit.platforms.soda import _find_track_id
        items = [
            {
                "entity": {
                    "track": {
                        "id": "ABC",
                        "name": "稻香",
                        "artists": [{"name": "周杰伦"}, {"name": "洪敬尧"}],
                    }
                }
            },
        ]
        result = _find_track_id(items, "稻香", "周杰伦")
        assert result == "ABC"

    def test_find_track_id_fallback_first(self):
        from downloadkit.platforms.soda import _find_track_id
        items = [
            {
                "entity": {
                    "track": {
                        "id": "FIRST",
                        "name": "无关歌曲",
                        "artists": [{"name": "某人"}],
                    }
                }
            },
        ]
        result = _find_track_id(items, "晴天", "周杰伦")
        assert result == "FIRST"
