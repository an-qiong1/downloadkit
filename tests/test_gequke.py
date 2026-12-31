"""歌曲客源（platforms/gequke.py）单测。

协议（2026-12-31 实测）：
  搜索页表格行 → /song/<id> 页面 play_id + appData → POST /api/music 换直链。
这里只测纯解析逻辑 + 用假 httpx 客户端走一遍换链（不发真实网络）。
"""
import pytest

from downloadkit.platforms import gequke


SEARCH_HTML = """
<table><tbody>
<tr><th>序号</th><th>歌名</th><th>歌手</th></tr>
<tr><td>1</td><td><a href="/song/10" class="text-info font-weight-bold">
    晴天 (Live)</a></td><td style="color:#666">周杰伦</td></tr>
<tr><td>2</td><td><a href="/song/11" class="text-info font-weight-bold">
    晴天</a></td><td style="color:#666">周杰伦</td></tr>
<tr><td>3</td><td><a href="/song/12" class="text-info font-weight-bold">
    晴天</a></td><td style="color:#666">某翻唱</td></tr>
</tbody></table>
"""

SONG_HTML = """
<script>
appData = {"mp3_id":11,"mp3_title":"晴天","mp3_author":"周杰伦"}
mp3_id = '11'
play_id = 'abc123def456'
mp3_type = 0
</script>
"""


def test_parse_rows_extracts_id_title_artist():
    rows = gequke._parse_rows(SEARCH_HTML)
    assert [r[0] for r in rows] == ["10", "11", "12"]
    assert rows[1][1] == "晴天" and rows[1][2] == "周杰伦"


def test_pick_candidates_prefers_exact_and_drops_live():
    sids = gequke._pick_candidates(SEARCH_HTML, "晴天", "周杰伦")
    assert sids and sids[0] == "11"
    assert "10" not in sids, "Live 版必须被版本标记挡掉"


def test_pick_candidates_none_when_unrelated():
    assert gequke._pick_candidates(SEARCH_HTML, "完全无关", "没人") == []


def test_parse_play_page():
    info = gequke._parse_play_page(SONG_HTML)
    assert info["play_id"] == "abc123def456"
    assert info["mp3_type"] == "0"
    assert info["app"]["mp3_title"] == "晴天"
    assert info["app"]["mp3_author"] == "周杰伦"


def test_verify_app():
    app = {"mp3_title": "晴天", "mp3_author": "周杰伦"}
    assert gequke._verify_app(app, "晴天", "周杰伦") is True
    assert gequke._verify_app(app, "晴天", "林俊杰") is False
    assert gequke._verify_app(app, "稻香", "周杰伦") is False
    assert gequke._verify_app({}, "任何", "任何人") is True


@pytest.mark.asyncio
async def test_flow_falls_through_to_second_candidate(monkeypatch):
    """首条候选换链返回 code=100（无直链）时顺延下一条，不在一棵树上吊死。"""
    pages = {
        "/song/11": """appData = {"mp3_title":"晴天","mp3_author":"周杰伦"};
                      play_id = 'a1'; mp3_type = 0;""",
        "/song/13": """appData = {"mp3_title":"晴天","mp3_author":"周杰伦"};
                      play_id = 'b2'; mp3_type = 0;""",
    }
    calls = []

    class FakeResp:
        def __init__(self, text="", status=200, payload=None):
            self.text = text
            self.status_code = status
            self._payload = payload or {}

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            calls.append(("GET", url))
            if "search" in url:
                html = (
                    '<tr><td>1</td><td><a href="/song/11">晴天</a></td>'
                    '<td>周杰伦</td></tr>'
                    '<tr><td>2</td><td><a href="/song/13">晴天</a></td>'
                    '<td>周杰伦</td></tr>'
                )
                return FakeResp(html)
            for path, html in pages.items():
                if url.endswith(path):
                    return FakeResp(html)
            return FakeResp("", 404)

        async def post(self, url, data=None, headers=None, timeout=None):
            calls.append(("POST", url, data))
            assert headers.get("X-Requested-With") == "Http"
            assert headers.get("X-Custom-Header") == "Key"
            if data["id"] == "a1":
                return FakeResp(payload={"code": 100, "data": {"url": ""},
                                         "msg": "在线播放加载失败"})
            return FakeResp(payload={"code": 200,
                                     "data": {"url": "https://cdn.example/a.mp3"}})

    monkeypatch.setattr(gequke.httpx, "AsyncClient", FakeClient)
    url = await gequke.search_and_get_url("晴天", "周杰伦")
    assert url == "https://cdn.example/a.mp3"
    posts = [c for c in calls if c[0] == "POST"]
    assert [p[2]["id"] for p in posts] == ["a1", "b2"]


@pytest.mark.asyncio
async def test_flow_returns_none_on_bad_search_status(monkeypatch):
    class FakeResp:
        status_code = 503
        text = ""

        def json(self):
            return {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return FakeResp()

    monkeypatch.setattr(gequke.httpx, "AsyncClient", FakeClient)
    assert await gequke.search_and_get_url("晴天", "周杰伦") is None
