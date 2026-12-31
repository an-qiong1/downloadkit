"""账号歌单「试听 + 勾选下载」回归钉（2026-12-08）。

覆盖：
  1. library_diff 与脚本原实现的口径一致性（防差集漂移 → 误下/漏下整批）
  2. downloader.resolve_play_url 只解析不下载 + 验证音频类型
     （网易云 outer 外链对无版权曲 302 到 text/html，绝不能当音频交出去）
  3. server 新端点：preview 出 token、preview/{token} 走 Range 流、
     account/missing 返回下标、account/download 跳过已有
  4. 静态 UI 接线：播放条、分块渲染、勾选/差集按钮都在，缓存版本已升
全部离线（网络用 monkeypatch 替身），不碰真实曲库/暂存夹。
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from downloadkit import library_diff as ld
from downloadkit.platforms.base import SongInfo


# ==================== 1. 差集口径 ====================

def test_norm_and_artist_key_basic():
    assert ld.norm("  稻香  ") == "稻香"
    assert "周杰伦" in ld.artist_key("周杰伦 / 林俊杰")
    assert ld.artist_key("A、B") == ld.artist_key("A/B")


def test_song_key_strict_and_loose():
    k = ld.song_key("晴天", "周杰伦")
    assert k and k != ld.song_key("晴天", "林俊杰")
    # loose 只看歌名
    assert ld.song_key("晴天", "周杰伦", True) == ld.song_key("晴天", "林俊杰", True)
    assert ld.song_key("", "周杰伦") is None


def test_load_library_missing_ok(tmp_path):
    missing = tmp_path / "no.jsonl"
    with pytest.raises(FileNotFoundError):
        ld.load_library(missing)
    assert ld.load_library(missing, missing_ok=True) == set()


def test_load_library_reads_tags(tmp_path):
    idx = tmp_path / "index.jsonl"
    idx.write_text("\n".join([
        json.dumps({"tag_title": "晴天", "tag_artist": "周杰伦"}),
        "not json",
        json.dumps({"tag_title": "", "tag_artist": "x"}),
    ]), encoding="utf-8")
    keys = ld.load_library(idx)
    assert ld.song_key("晴天", "周杰伦") in keys
    assert len(keys) == 1


def test_load_staged_missing_dir(tmp_path):
    assert ld.load_staged(tmp_path / "nope") == set()


def test_known_keys_merges(tmp_path):
    idx = tmp_path / "index.jsonl"
    idx.write_text(json.dumps({"tag_title": "A", "tag_artist": "甲"}), encoding="utf-8")
    keys = ld.known_keys(idx, tmp_path / "no-staged", missing_ok=True)
    assert ld.song_key("A", "甲") in keys


def test_default_diff_scans_project_music_download_dir(tmp_path, monkeypatch):
    """差集默认只扫本项目设置的音乐下载目录，不再写死个人路径。"""
    music = tmp_path / "music"
    music.mkdir()
    (music / "x.mp3").write_bytes(b"")

    class _Tags(dict):
        pass

    class _AF:
        tags = _Tags({"TIT2": "晴天", "TPE1": "周杰伦"})

    monkeypatch.setattr(ld, "default_staged_dir", lambda: music)
    monkeypatch.setattr(ld, "configured_index_path", lambda: None)
    monkeypatch.setattr("mutagen.File", lambda p: _AF())
    assert ld.song_key("晴天", "周杰伦") in ld.known_keys()
    assert ld.load_staged() == {ld.song_key("晴天", "周杰伦")}


def test_resolve_download_subdir_follows_music_setting(tmp_path, monkeypatch):
    from downloadkit import utils
    monkeypatch.delenv("MUSIC_DL_DIR", raising=False)
    custom = tmp_path / "my-music"
    monkeypatch.setattr(utils, "load_config", lambda: {
        "general": {"download_dir": str(tmp_path), "download_dir_music": str(custom)}})
    assert utils.resolve_download_subdir("music") == custom.resolve()
    assert not custom.exists(), "只读解析不应创建目录"

    monkeypatch.setattr(utils, "load_config", lambda: {
        "general": {"download_dir": str(tmp_path), "download_dir_music": ""}})
    assert utils.resolve_download_subdir("music") == (tmp_path / "music").resolve()


def test_library_diff_has_no_hardcoded_personal_paths():
    src = (ROOT / "downloadkit" / "library_diff.py").read_text(encoding="utf-8")
    assert "C:\\Users\\AQ" not in src
    assert "C:/Users/AQ" not in src


# ==================== 2. resolve_play_url ====================

def test_preview_validates_audio_type(monkeypatch):
    """关键回归：非音频 Content-Type 必须被拒，换下一源。"""
    from downloadkit import downloader as dl_mod

    async def fake_url(song): return "https://music.163.com/song/media/outer/url?id=1.mp3"
    async def fake_gequbao(t, a): return "https://kw-er.kuwo.cn/fake.mp3"
    async def fake_kuwo(t, a): return None
    async def fake_kugou(t, a): return None

    class FakeResp:
        def __init__(self, status, ct):
            self.status_code = status
            self.headers = {"content-type": ct}
    calls = []
    async def fake_is_playable(url):
        calls.append(url)
        # 第一个（平台直链）给 HTML，第二个（歌曲宝）给音频
        return "kw-er" in url
    async def no_other(*a, **k): return None

    monkeypatch.setattr(dl_mod, "_get_download_url", fake_url)
    monkeypatch.setattr(dl_mod, "gequbao_search", fake_gequbao)
    monkeypatch.setattr(dl_mod, "kuwo_search", fake_kuwo)
    monkeypatch.setattr(dl_mod, "kugou_search", fake_kugou)
    monkeypatch.setattr(dl_mod, "_is_playable_audio", fake_is_playable)

    song = SongInfo(title="晴天", artist="周杰伦", platform="netease", song_id="1")
    got = asyncio.run(dl_mod.resolve_play_url(song))
    assert got is not None
    assert "kw-er" in got[0] and got[1] == "gequbao"
    assert len(calls) == 2  # 第一个被验伪后继续试了第二个


def test_is_playable_audio_logic(monkeypatch):
    """验流：只认 audio/* 且 200/206。"""
    from downloadkit import downloader as dl_mod
    import httpx

    class FakeClient:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def get(self, url, headers=None):
            class R:
                status_code = 200
                headers = {"content-type": "text/html;charset=utf8"}
            return R()
    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    assert asyncio.run(dl_mod._is_playable_audio("http://x/y")) is False


def test_preview_all_sources_fail(monkeypatch):
    from downloadkit import downloader as dl_mod
    async def no(*a, **k): return None
    monkeypatch.setattr(dl_mod, "_get_download_url", no)
    monkeypatch.setattr(dl_mod, "gequbao_search", no)
    monkeypatch.setattr(dl_mod, "kuwo_search", no)
    monkeypatch.setattr(dl_mod, "kugou_search", no)
    song = SongInfo(title="不存在", artist="没人", platform="netease")
    assert asyncio.run(dl_mod.resolve_play_url(song)) is None


# ==================== 3. server 端点（源码静态断言 + TestClient）====================

def test_server_routes_present():
    # 路由已拆到 downloadkit/routes/account.py
    src = (ROOT / "downloadkit" / "routes" / "account.py").read_text(encoding="utf-8")
    for route in ("/api/music/preview", "/api/music/preview/{token}",
                  "/api/account/missing", "/api/account/download"):
        assert f'"{route}"' in src, route
    # 安全：只由后端解析 URL，前端不传任意 URL（防 SSRF）
    assert "_preview_cache" in src and "resolve_play_url" in src


def test_preview_token_and_stream_roundtrip(monkeypatch):
    from fastapi.testclient import TestClient
    import server

    # 解析替身：绕开真网络
    async def fake_resolve(song):
        return ("https://kw-er.kuwo.cn/fake.mp3", "gequbao")
    monkeypatch.setattr("downloadkit.downloader.resolve_play_url", fake_resolve)

    c = TestClient(server.app, base_url="http://127.0.0.1:8765")
    r = c.post("/api/music/preview", json={
        "title": "Teeth", "artist": "5 Seconds of Summer",
        "platform": "kugou", "song_id": "abc"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] and body["source"] == "gequbao"
    token = body["token"]
    assert body["src"].endswith(token)

    # 流端点：未命中 token 必须 404（测不到真实音频也没关系，验鉴权门）
    assert c.get("/api/music/preview/deadbeef-t token").status_code == 404


def test_account_missing_readonly(monkeypatch):
    from fastapi.testclient import TestClient
    import server

    monkeypatch.setattr("downloadkit.library_diff.known_keys",
                        lambda *a, **k: {ld.song_key("晴天", "周杰伦")})
    c = TestClient(server.app, base_url="http://127.0.0.1:8765")
    r = c.post("/api/account/missing", json={"platform": "kugou", "songs": [
        {"title": "晴天", "artist": "周杰伦"},
        {"title": "新歌", "artist": "某人"},
    ]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["missing_indices"] == [1]
    assert d["have_count"] == 1


def test_account_download_skips_existing(monkeypatch):
    from fastapi.testclient import TestClient
    import server

    monkeypatch.setattr("downloadkit.library_diff.known_keys",
                        lambda *a, **k: {ld.song_key("晴天", "周杰伦")})
    c = TestClient(server.app, base_url="http://127.0.0.1:8765")
    r = c.post("/api/account/download", json={"platform": "kugou", "songs": [
        {"title": "晴天", "artist": "周杰伦"},
    ]})
    assert r.status_code == 200
    d = r.json()
    assert d["task_id"] is None and d["skipped"] == 1


# ==================== 4. UI 接线 ====================

def test_select_missing_maps_indices_to_selkey():
    """回归（2026-12-31）：只选曲库缺的返回的是下标，必须映射成 selKey。

    曾经直接把下标塞进 acct.sel，而勾选/筛选用的是 selKey 键 →
    勾选框全不亮、下载选中筛不出曲目，点了静默无反应。
    """
    js = (ROOT / "downloadkit" / "static" / "js" / "collections.js").read_text(encoding="utf-8")
    start = js.index("function selectMissing()")
    end = js.index("function renderMore()", start)
    body = js[start:end]
    assert "missing_indices" in body
    assert "selKey(" in body, "只选曲库缺的必须把下标映射成 selKey 键"
    assert "new Set((r && r.missing_indices)" not in body
    # 下载选中筛不到曲目时不能再静默 return
    dl_start = js.index("function downloadSelected()")
    dl_body = js[dl_start:dl_start + 1200]
    assert "if (!picked.length) return;" not in dl_body


def test_ui_player_wired():
    static = ROOT / "downloadkit" / "static"
    js = (static / "js" / "collections.js").read_text(encoding="utf-8")
    player = (static / "js" / "audio-player.js").read_text(encoding="utf-8")
    css = (static / "css" / "main.css").read_text(encoding="utf-8")
    html = (static / "index.html").read_text(encoding="utf-8")
    for token in ("ap-chk", "ap-play", "renderMore", "selectMissing",
                  "downloadSelected", "/api/account/download", "/api/account/missing",
                  # 二级页：账号歌单详情占满面板，不再用弹窗
                  "coll-view-list", "coll-view-detail", "acct-back", "showAcctView",
                  "closeAcctDetail"):
        assert token in js, token
    assert "acct-detail-modal" not in js, "账号歌单详情还在用弹窗（应改成二级页）"
    for token in ("AudioPlayer", "preview", "Range", "skip", "playList"):
        assert token in player, token
    assert "#audio-bar" in css and ".ap-row" in css
    assert "js/audio-player.js" in html
