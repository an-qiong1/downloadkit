# -*- coding: utf-8 -*-
"""酷狗登录态 VIP 直链（/v5/url）的回归测试。

覆盖：标准版/概念版双通道命中、无权益不重试低音质、无登录态不发请求、签名参数齐全。
"""
import asyncio

import downloadkit.platforms.kugou as kg
from downloadkit import kugou_login as kl

HASH = "345C3C5CC070319A47F5F9F4B6C90FD9"


class _Resp:
    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code

    def json(self):
        return self._body


def _fake_client_factory(calls, body):
    """body 可为 dict 或 callable(params)->dict，便于按通道返回不同结果。"""
    class _Fake:
        def __init__(self, *a, **kw):
            self.kwargs = kw

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, headers=None):
            calls.append({"url": url, "params": dict(params or {}),
                          "headers": dict(self.kwargs.get("headers") or {})})
            out = body(params or {}) if callable(body) else body
            return _Resp(out)
    return _Fake


def _patch_account(monkeypatch, acc):
    accs = [dict(acc)] if acc and acc.get("token") else []
    monkeypatch.setattr(kl, "load_accounts", lambda: accs)
    monkeypatch.setattr(kl, "load_account", lambda: acc)


def test_vip_url_hit(monkeypatch):
    calls = []
    _patch_account(monkeypatch, {"token": "tk", "userid": "42",
                                 "mid": "123", "dfid": "df"})
    monkeypatch.setattr(kg.httpx, "AsyncClient",
                        _fake_client_factory(calls, {"status": 1, "url": ["http://a/b.mp3"]}))
    url = asyncio.run(kg._try_vip_url(HASH))
    assert url == "http://a/b.mp3"
    assert len(calls) == 1
    p = calls[0]["params"]
    assert calls[0]["url"].endswith("/v5/url")
    assert p["hash"] == HASH.lower() and p["quality"] == "320"
    assert p["token"] == "tk" and p["userid"] == "42" and p["appid"] == "1005"
    # key/signature 必须都在，缺一个服务端就 400/风控
    assert len(p["key"]) == 32 and len(p["signature"]) == 32
    assert p["key"] == kg._vip_sign_key(p["hash"], "123", "42", "1005")
    assert p["signature"] == kg._sign_android({k: v for k, v in p.items() if k != "signature"})
    assert calls[0]["headers"]["x-router"] == "trackercdn.kugou.com"


def test_vip_url_concept_login_hits_concept_channel_first(monkeypatch):
    """概念版扫码的 token（login_appid=3116）先走概念版通道，一步命中 VIP 曲。"""
    calls = []
    _patch_account(monkeypatch, {"token": "tk2", "userid": "42", "mid": "123",
                                 "dfid": "-", "login_appid": 3116})
    monkeypatch.setattr(
        kg.httpx, "AsyncClient",
        _fake_client_factory(calls, {"status": 1, "url": ["http://fs.youthandroid2/x.mp3"]}))
    url = asyncio.run(kg._try_vip_url(HASH))
    assert url == "http://fs.youthandroid2/x.mp3"
    assert len(calls) == 1
    p = calls[0]["params"]
    assert p["appid"] == "3116" and p["pid"] == "411"
    assert p["page_id"] == "967177915"
    assert p["quality"] == "320" and p["clientver"] == "11430"
    assert p["key"] == kg._vip_sign_key(p["hash"], "123", "42", "3116",
                                        kg._KEY_SALT_CONCEPT)
    assert p["signature"] == kg._sign_android(
        {k: v for k, v in p.items() if k != "signature"}, salt=kg._SALT_CONCEPT)


def test_vip_url_denied_no_retry_low_quality(monkeypatch):
    calls = []
    _patch_account(monkeypatch, {"token": "tk", "userid": "42",
                                 "mid": "123", "dfid": "-"})
    monkeypatch.setattr(kg.httpx, "AsyncClient",
                        _fake_client_factory(
                            calls, {"status": 2, "fail_process": ["pkg", "buy"]}))
    assert asyncio.run(kg._try_vip_url(HASH)) is None
    # 每个通道被拒不换音质（不该 320→128 白耗预算）；两通道各打一次 320
    assert len(calls) == 2
    assert [c["params"]["quality"] for c in calls] == ["320", "320"]
    assert [c["params"]["appid"] for c in calls] == ["1005", "3116"]


def test_vip_url_fallback_standard_then_concept(monkeypatch):
    """概念版 token 走标准版通道被拒（status=2 无 fail_process），回落到概念版通道命中。"""
    calls = []

    def body(params):
        if params.get("appid") == "3116":
            return {"status": 1, "url": ["http://concept/ok.mp3"]}
        return {"status": 2, "priv_status": 0}

    _patch_account(monkeypatch, {"token": "tk2", "userid": "42", "mid": "123",
                                 "dfid": "-", "login_appid": 1005})
    monkeypatch.setattr(kg.httpx, "AsyncClient", _fake_client_factory(calls, body))
    assert asyncio.run(kg._try_vip_url(HASH)) == "http://concept/ok.mp3"
    assert [c["params"]["appid"] for c in calls] == ["1005", "3116"]
    assert [c["params"]["quality"] for c in calls] == ["320", "320"]


def test_vip_url_no_login_no_request(monkeypatch):
    calls = []
    _patch_account(monkeypatch, {})
    monkeypatch.setattr(kg.httpx, "AsyncClient",
                        _fake_client_factory(calls, {"status": 1, "url": ["http://a"]}))
    assert asyncio.run(kg._try_vip_url(HASH)) is None
    assert calls == []


def test_vip_url_bad_hash_rejected(monkeypatch):
    calls = []
    _patch_account(monkeypatch, {"token": "tk", "userid": "42", "mid": "123"})
    monkeypatch.setattr(kg.httpx, "AsyncClient",
                        _fake_client_factory(calls, {"status": 1, "url": ["http://a"]}))
    assert asyncio.run(kg._try_vip_url("not-a-hash")) is None
    assert calls == []


def test_vip_url_uses_both_saved_channels(monkeypatch):
    """普通版+概念版同时登录：标准账号无权益时继续用概念版账号拿直链。"""
    calls = []
    accs = [
        {"token": "tk-std", "userid": "42", "mid": "123", "dfid": "-", "login_appid": 1005},
        {"token": "tk-con", "userid": "42", "mid": "123", "dfid": "-", "login_appid": 3116},
    ]

    def body(params):
        if params.get("token") == "tk-con" and params.get("appid") == "3116":
            return {"status": 1, "url": ["http://concept/ok.mp3"]}
        return {"status": 2, "fail_process": ["pkg", "buy"]}

    monkeypatch.setattr(kl, "load_accounts", lambda: [dict(a) for a in accs])
    monkeypatch.setattr(kl, "load_account", lambda: dict(accs[0]))
    monkeypatch.setattr(kg.httpx, "AsyncClient", _fake_client_factory(calls, body))
    assert asyncio.run(kg._try_vip_url(HASH)) == "http://concept/ok.mp3"
    assert [c["params"]["token"] for c in calls][:4] == ["tk-std", "tk-std", "tk-con"]
    assert calls[0]["params"]["appid"] == "1005"
    assert calls[-1]["params"]["appid"] == "3116"


def test_search_and_get_url_prefers_song_hash(monkeypatch):
    """歌单原始 hash 走 VIP 直链命中后，不应再去搜索。"""
    seen = []

    async def fake_vip(h, quality="320"):
        seen.append(h)
        return "http://vip/ok.mp3" if h == HASH else None

    async def boom(*a, **kw):
        raise AssertionError("VIP 命中后不该继续搜索/匿名链")

    monkeypatch.setattr(kg, "_try_vip_url", fake_vip)
    monkeypatch.setattr(kg.httpx, "AsyncClient", boom)
    out = asyncio.run(kg.search_and_get_url("许嵩", "我想牵着你的手", song_hash=HASH))
    assert out == "http://vip/ok.mp3"
    assert seen == [HASH]
