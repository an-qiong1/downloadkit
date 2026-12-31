"""酷狗登录 + 我的歌单 单元测试（不发真实网络，只验签名口径与状态机）

签名 known-answer 全部按上游 MakcRe/KuGouMusicApi（util/helper.js）的算法
独立复算得到，锁死「参数排序 / 盐值 / body 拼接」这三处最容易改错的地方。

跑：pytest tests/test_kugou_login.py -q
"""
import base64
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.platforms import kugou as kg


# ==================== 签名口径 known-answer ====================

def test_md5_and_mid():
    assert kg._md5("abc") == "900150983cd24fb0d6963f7d28e17f72"
    # calculateMid = str(int(md5(s),16))
    assert kg._calculate_mid("abc") == str(int("900150983cd24fb0d6963f7d28e17f72", 16))


def _ref_web_sign(params: dict, body: str = "") -> str:
    """按上游算法独立实现的参照版（故意不复用被测函数）。"""
    ps = "".join(f"{k}={params[k]}" for k in sorted(params))
    return hashlib.md5((
        f"NVPh5oo715z5DIWAeQlhMDsWXXQV4hwt{ps}{body}"
        f"NVPh5oo715z5DIWAeQlhMDsWXXQV4hwt").encode("utf-8")).hexdigest()


def _ref_android_sign(params: dict, body: str = "") -> str:
    def ser(v):
        return (json.dumps(v, ensure_ascii=False, separators=(",", ":"))
                if isinstance(v, (dict, list)) else str(v))
    ps = "".join(f"{k}={ser(params[k])}" for k in sorted(params))
    return hashlib.md5((
        f"OIlwieks28dk2k092lksi2UIkp{ps}{body}OIlwieks28dk2k092lksi2UIkp").encode("utf-8")).hexdigest()


def test_sign_web_known_answer():
    p = {"appid": 1005, "clientver": 20489, "clienttime": 1700000000,
         "dfid": "-", "mid": "123", "uuid": "-"}
    assert kg._sign_web(p) == _ref_web_sign(p)
    # 已含 signature 的参数集再签一次结果必然不同（防把 signature 自己算进去）
    p2 = dict(p)
    p2["signature"] = "deadbeef"
    assert kg._sign_web(p) != kg._sign_web(p2)


def test_sign_android_includes_body():
    p = {"appid": 1005, "userid": "1", "token": "t"}
    body = '{"a":1,"b":[1,2]}'
    assert kg._sign_android(p, body) == _ref_android_sign(p, body)
    assert kg._sign_android(p, body) != kg._sign_android(p, "")


def test_sign_android_dict_compact():
    """dict 值必须紧凑序列化（无空格），否则签名与上游不一致。"""
    p = {"data": [{"x": 1, "y": 2}], "userid": 0}
    assert kg._sign_android(p, "") == _ref_android_sign(p, "")


# ==================== 设备身份 ====================

def test_new_device_fields():
    dev = kg._new_device()
    assert set(dev) == {"guid", "mid", "dfid"}
    assert dev["dfid"] == "-"
    assert dev["mid"].isdigit() and len(dev["mid"]) > 20
    assert kg._calculate_mid(dev["guid"]) == dev["mid"]
    assert kg._new_device()["guid"] != dev["guid"]


def test_base_params_shape():
    p = kg._base_params("999", "dfid-x")
    assert p["appid"] == 1005 and p["clientver"] == 20489
    assert p["dfid"] == "dfid-x" and p["mid"] == "999"
    assert isinstance(p["clienttime"], int)


def test_qr_scan_target_contains_key():
    u = kg.qr_scan_target("abc123")
    assert "qrcode=abc123" in u and "h5.kugou.com" in u
    assert "appid=1005" in u
    assert "appid=3116" in kg.qr_scan_target("abc123", channel="concept")


# ==================== 歌曲字段归一化（对齐 2026-12-08 真实返回）====================

def test_extract_songs_splits_name_field():
    """真实接口：name 是「歌手，歌手 - 歌名」，歌手取 singerinfo，时长 timelen 已是毫秒。"""
    rows = [{"hash": "H1", "name": "薛之谦 - 演员",
             "singerinfo": [{"name": "薛之谦"}],
             "albuminfo": {"name": "天外来物"}, "timelen": 300000}]
    assert kg._extract_songs(rows) == [{
        "id": "H1", "title": "演员", "artist": "薛之谦",
        "album": "天外来物", "duration_ms": 300000, "platform": "kugou"}]


def test_extract_songs_multi_singer_from_singerinfo():
    rows = [{"hash": "H2", "name": "A，B - Song",
             "singerinfo": [{"name": "A"}, {"name": "B"}], "timelen": 210000}]
    s = kg._extract_songs(rows)[0]
    assert s["artist"] == "A/B" and s["title"] == "Song"


def test_extract_songs_no_dash_keeps_full_name():
    rows = [{"hash": "H3", "name": "纯歌名", "timelen": 60000}]
    s = kg._extract_songs(rows)[0]
    assert s["title"] == "纯歌名" and s["artist"] == ""


def test_extract_songs_skips_blank_and_bad():
    # 空 name / 空行（真实接口里 74 条这种）→ 丢弃
    assert kg._extract_songs([{"hash": "X"}]) == []
    assert kg._extract_songs([{"name": "   "}]) == []
    assert kg._extract_songs([]) == []


def test_extract_songs_timelen_is_ms_not_seconds():
    """回归钉：timelen 当秒用会把 3 分半的歌算成 3400 分钟。"""
    s = kg._extract_songs([{"hash": "H", "name": "a - b", "timelen": 205818}])[0]
    assert s["duration_ms"] == 205818  # ≈3:26，不是 *1000


# ==================== 歌单列表解析（对齐 data.info / global_collection_id）==========

def _pl_body(items, count=None):
    return {"status": 1, "error_code": 0,
            "data": {"info": items, "count": count if count is not None else len(items)}}


def test_get_account_playlists_parses_info_rows(monkeypatch):
    import asyncio
    rows = [
        {"global_collection_id": "g1", "name": "默认收藏", "count": 0, "is_def": 1, "listid": 1},
        {"global_collection_id": "g2", "name": "我喜欢", "count": 2731, "is_def": 2, "listid": 2},
        {"global_collection_id": "g3", "name": "椒2026", "count": 736, "listid": 13},
    ]
    async def fake_post(dev, path, x_router, body_map, token, userid, extra=None, channel=None):
        return _pl_body(rows)
    async def fake_tracks(dev, token, userid, cid, channel=None):
        return [{"id": "h", "title": "t", "artist": "a", "album": "",
                 "duration_ms": 1000, "platform": "kugou"}]
    monkeypatch.setattr(kg, "_android_post", fake_post)
    monkeypatch.setattr(kg, "_fetch_playlist_tracks", fake_tracks)
    out = asyncio.run(kg.get_account_playlists({"mid": "1", "dfid": "-"}, "tk", "7"))
    assert out["success"] is True and out["total"] == 3
    ids = [p["id"] for p in out["playlists"]]
    assert ids == ["g1", "g2", "g3"]              # 用 global_collection_id 当 id
    assert [p["liked"] for p in out["playlists"]] == [True, True, False]  # is_def 1/2 = 收藏
    assert out["playlists"][1]["track_count"] == 2731


# ==================== 歌单接口错误码 ====================

def test_get_account_playlists_expired_code(monkeypatch):
    import asyncio

    async def fake_post(dev, path, x_router, body_map, token, userid, extra=None, channel=None):
        return {"error_code": 20017, "status": 0}

    monkeypatch.setattr(kg, "_android_post", fake_post)
    out = asyncio.run(kg.get_account_playlists(
        {"mid": "1", "dfid": "-"}, "tk", "7", with_tracks=False))
    assert out["success"] is False
    assert out["error_code"] == "expired"


def test_get_account_playlists_other_error(monkeypatch):
    import asyncio

    async def fake_post(dev, path, x_router, body_map, token, userid, extra=None, channel=None):
        return {"error_code": 10004, "status": 0}

    monkeypatch.setattr(kg, "_android_post", fake_post)
    out = asyncio.run(kg.get_account_playlists(
        {"mid": "1", "dfid": "-"}, "tk", "7", with_tracks=False))
    assert out["success"] is False
    assert out["error_code"] == "list_failed"


def test_get_account_playlists_pagination(monkeypatch):
    import asyncio

    calls = []

    async def fake_post(dev, path, x_router, body_map, token, userid, extra=None, channel=None):
        calls.append(body_map["page"])
        return _pl_body([
            {"global_collection_id": "s1", "name": "睡前", "count": 1},
            {"global_collection_id": "s2", "name": "我的收藏", "count": 1, "is_def": 1}])

    async def fake_tracks(dev, token, userid, cid, channel=None):
        return [{"id": cid, "title": "t", "artist": "a", "album": "",
                 "duration_ms": 1000, "platform": "kugou"}]

    monkeypatch.setattr(kg, "_android_post", fake_post)
    monkeypatch.setattr(kg, "_fetch_playlist_tracks", fake_tracks)
    out = asyncio.run(kg.get_account_playlists(
        {"mid": "1", "dfid": "-"}, "tk", "7", with_tracks=True))
    assert out["success"] is True
    assert out["total"] == 2
    assert calls == [1]
    # 「我的收藏」标成 liked，供 --liked 命中
    assert [p["liked"] for p in out["playlists"]] == [False, True]
    assert out["playlists"][0]["songs"][0]["title"] == "t"


# ==================== 登录模块（不发网络）====================

def test_login_module_exports():
    from downloadkit import kugou_login as kl
    for fn in ("kugou_login_status", "kugou_start_login", "kugou_cancel_login",
               "kugou_logout", "qr_image_path", "fetch_account_playlists",
               "load_account", "save_account", "clear_account", "is_logged_in"):
        assert hasattr(kl, fn), fn


def test_not_logged_in_status(tmp_path, monkeypatch):
    from downloadkit import kugou_login as kl
    monkeypatch.setattr(kl, "_COOKIE_FILE", tmp_path / "nope.json")
    assert kl.is_logged_in() is False
    st = kl.kugou_login_status()
    assert st["logged_in"] is False


def test_save_clear_account_roundtrip(tmp_path, monkeypatch):
    from downloadkit import kugou_login as kl
    target = tmp_path / "kugou.json"
    monkeypatch.setattr(kl, "_COOKIE_FILE", target)
    monkeypatch.setattr(kl, "_COOKIE_DIR", tmp_path)
    assert kl.is_logged_in() is False
    kl.save_account("tk-abc", "12345", {"guid": "g", "mid": "m", "dfid": "d"})
    assert kl.is_logged_in() is True
    acc = kl.load_account()
    assert acc["token"] == "tk-abc" and acc["userid"] == "12345"
    assert acc["mid"] == "m" and acc["dfid"] == "d"
    kl.clear_account()
    assert kl.is_logged_in() is False


def test_fetch_playlists_requires_login(tmp_path, monkeypatch):
    import asyncio
    from downloadkit import kugou_login as kl
    monkeypatch.setattr(kl, "_COOKIE_FILE", tmp_path / "nope.json")
    out = asyncio.run(kl.fetch_account_playlists(with_tracks=False))
    assert out["success"] is False
    assert out["error_code"] == "not_logged_in"


def test_save_two_channels_roundtrip(tmp_path, monkeypatch):
    """普通版/概念版两个登录按钮各自保存 token；退一个不影响另一个。"""
    from downloadkit import kugou_login as kl
    target = tmp_path / "kugou.json"
    monkeypatch.setattr(kl, "_COOKIE_FILE", target)
    monkeypatch.setattr(kl, "_COOKIE_DIR", tmp_path)
    kl.save_account("tk-std", "1", {"guid": "g1", "mid": "m1", "dfid": "d1"},
                    channel="standard")
    kl.save_account("tk-con", "1", {"guid": "g2", "mid": "m2", "dfid": "d2"},
                    channel="concept")
    assert kl.load_account("standard")["token"] == "tk-std"
    assert kl.load_account("concept")["token"] == "tk-con"
    assert kl.load_account("concept")["login_appid"] == 3116
    assert kl.load_account()["token"] == "tk-con"     # 最近登录的为活跃账号
    assert [a["channel"] for a in kl.load_accounts()] == ["concept", "standard"]
    st = kl.kugou_login_status()
    assert st["logged_in"] is True
    assert st["channels"]["standard"]["logged_in"] is True
    assert st["channels"]["concept"]["logged_in"] is True

    kl.clear_account("concept")
    assert kl.load_account("concept") == {}
    assert kl.load_account("standard")["token"] == "tk-std"
    st2 = kl.kugou_login_status()
    assert st2["logged_in"] is True
    assert st2["channels"]["concept"]["logged_in"] is False


def test_legacy_flat_cookie_compat(tmp_path, monkeypatch):
    """旧版平铺 kugou.json（概念版 token）自动识别为 concept 渠道。"""
    import json
    from downloadkit import kugou_login as kl
    target = tmp_path / "kugou.json"
    target.write_text(json.dumps({
        "token": "old-tk", "userid": "9", "guid": "g", "mid": "m",
        "dfid": "-", "login_appid": 3116}), encoding="utf-8")
    monkeypatch.setattr(kl, "_COOKIE_FILE", target)
    monkeypatch.setattr(kl, "_COOKIE_DIR", tmp_path)
    assert kl.load_account("concept")["token"] == "old-tk"
    assert kl.load_account("standard") == {}
    assert kl.kugou_login_status()["channels"]["concept"]["logged_in"] is True


def test_write_qr_decodes_base64(tmp_path, monkeypatch):
    from downloadkit import kugou_login as kl
    monkeypatch.setattr(kl, "_QR_DIR", tmp_path)
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n fake").decode()
    p = kl._write_qr("data:image/png;base64," + png)
    assert p is not None and p.is_file()
    assert p.read_bytes().startswith(b"\x89PNG")
    assert kl._write_qr("") is None
    assert kl._write_qr("not::base64@@@") is None


# ==================== server 路由存在 ====================

def test_kugou_routes_registered():
    src = (Path(__file__).resolve().parent.parent / "downloadkit" / "routes" / "account.py").read_text(encoding="utf-8")
    for route in ("/api/kugou/login/status", "/api/kugou/login/start",
                  "/api/kugou/login/cancel", "/api/kugou/logout",
                  "/api/kugou/login/qr-image", "/api/kugou/playlists",
                  "/api/kugou/playlists/{collection_id}/tracks",
                  "/api/netease/playlists",
                  "/api/netease/playlists/{playlist_id}/tracks"):
        assert route in src, route


def test_account_playlist_ui_wired():
    """界面回归钉：「我的歌单」页必须渲染账号歌单区并调两端接口。

    曾经只有手动粘贴收藏的歌单（/api/collections），登录了也不显示账号歌单。
    """
    root = Path(__file__).resolve().parent.parent
    js = (root / "downloadkit" / "static" / "js" / "collections.js").read_text(encoding="utf-8")
    html = (root / "downloadkit" / "static" / "index.html").read_text(encoding="utf-8")
    css = (root / "downloadkit" / "static" / "css" / "main.css").read_text(encoding="utf-8")
    for token in ("acct-section", "acct-grids", "/api/netease/playlists",
                  "/api/kugou/playlists", "/tracks", "loadAcct()", "openAcctDetail"):
        assert token in js, token
    # 缓存版本号需 >= 本轮（写死等值会让后续正常 bump 误报）
    def _ver(path):
        i = html.index(f"{path}?v=")
        return html[i + len(path) + 3: i + len(path) + 12]
    assert _ver("js/collections.js") >= "20261208a", "collections.js 缓存版本号没升"
    assert _ver("css/main.css") >= "20261208a", "main.css 缓存版本号没升"
    assert ".acct-list" in css and "#acct-detail-info" in css


def test_account_playlist_hide_and_restore_reuse_cached_results():
    """隐藏/恢复只重绘缓存，不应再次拉取两个平台的完整歌单。"""
    root = Path(__file__).resolve().parent.parent
    js = (root / "downloadkit" / "static" / "js" / "collections.js").read_text(encoding="utf-8")
    hide = js[js.index("function hideOne("):js.index("function renderHiddenPanel(")]
    assert hide.count("renderAcctFromCache();") == 2
    assert "loadAcct();" not in hide
    assert "var acctPlaylistCache = {};" in js
    assert "Promise.all(ACCT_PLATFORMS.map" in js


def test_netease_tracks_flattened(tmp_path, monkeypatch):
    """子进程返回嵌套 playlists[]，接口层必须摊平成 {songs,total}（与酷狗同构）。"""
    import asyncio
    from downloadkit import netease_login as nl

    async def fake(extra):
        assert extra == ["--playlist", "844", "--tracks"]
        return {"success": True, "nickname": "x", "playlists": [
            {"id": "844", "name": "黑胶", "track_count": 2,
             "songs": [{"title": "A", "artist": "a", "album": "", "duration_ms": 1000},
                       {"title": "B", "artist": "b", "album": "", "duration_ms": 2000}]}]}

    monkeypatch.setattr(nl, "_run_account_script", fake)
    out = asyncio.run(nl.netease_playlist_tracks("844"))
    assert out["success"] is True
    assert out["id"] == "844" and out["name"] == "黑胶"
    assert out["total"] == 2 and out["songs"][0]["title"] == "A"


def test_netease_tracks_error_passthrough(monkeypatch):
    import asyncio
    from downloadkit import netease_login as nl

    async def fake(extra):
        return {"success": False, "error_code": "not_logged_in", "error": "没登录"}

    monkeypatch.setattr(nl, "_run_account_script", fake)
    out = asyncio.run(nl.netease_playlist_tracks("1"))
    assert out["success"] is False and out["error_code"] == "not_logged_in"


def test_kugou_playlist_tracks_endpoint(tmp_path, monkeypatch):
    """单歌单展开函数：未登录报错；已登录返回 songs 列表。"""
    import asyncio
    from downloadkit import kugou_login as kl
    from downloadkit.platforms import kugou as kg

    monkeypatch.setattr(kl, "_COOKIE_FILE", tmp_path / "nope.json")
    out = asyncio.run(kl.fetch_playlist_tracks("collection_3_1_2_0"))
    assert out["success"] is False and out["error_code"] == "not_logged_in"

    monkeypatch.setattr(kl, "_COOKIE_FILE", tmp_path / "k.json")
    monkeypatch.setattr(kl, "_COOKIE_DIR", tmp_path)
    kl.save_account("tk", "7", {"guid": "g", "mid": "m", "dfid": "-"})

    async def fake_tracks(dev, token, userid, cid, channel=None):
        return [{"id": "h", "title": "T", "artist": "A", "album": "",
                 "duration_ms": 1000, "platform": "kugou"}]

    monkeypatch.setattr(kg, "_fetch_playlist_tracks", fake_tracks)
    out2 = asyncio.run(kl.fetch_playlist_tracks("collection_3_1_2_0"))
    assert out2["success"] is True and out2["total"] == 1
    assert out2["songs"][0]["title"] == "T"

