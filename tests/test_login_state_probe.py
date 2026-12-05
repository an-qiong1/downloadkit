"""第五轮待办2：登录态「假成功」回归测试。

B站：cookie 名字齐全但 nav 接口说没登录 → 必须判未登录；
     API 超时/异常 → 保守判未登录；短 TTL 缓存不重复打接口。
网易云：credential_present=True 但 authenticated=False → 必须判未登录。
另含 B站文案乱码修复断言。
"""
from pathlib import Path
import sys
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from downloadkit import bilibili_login as bl
from downloadkit import netease_login as nl
import downloadkit.utils as utils

COOKIE_STR = "SESSDATA=xxx; bili_jct=yyy; DedeUserID=123"

# 保存未打补丁的真实函数引用（monkeypatch 只改 httpx.AsyncClient，不改本函数）
_REAL_NAV = bl.nav_confirms_login


def _reset_bili_state():
    """隔离 B站模块全局状态，防测试间污染。"""
    bl._login_state.update(status=bl.LOGIN_IDLE, message="", detail="",
                           started_at=0.0, started_mono=0.0,
                           scan_deadline_mono=0.0, elapsed=0)
    bl._login_task = None
    bl.clear_nav_cache()


@pytest.fixture(autouse=True)
def _isolate():
    _reset_bili_state()
    yield
    _reset_bili_state()


async def _async(val):
    return val


class _FakeAsyncClient:
    """模拟 httpx.AsyncClient，记录 get 调用次数。"""

    def __init__(self, resp):
        self.resp = resp
        self.get_count = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url):
        self.get_count += 1
        return self.resp


def _patch_nav_response(monkeypatch, payload):
    """让真实 nav_confirms_login 走一个假响应。"""
    import httpx
    resp = MagicMock()
    resp.json.return_value = payload
    client = _FakeAsyncClient(resp)
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: client)
    return client


# ── B站 login_status（patch nav_confirms_login 隔离网络） ──────────
async def test_bili_fake_success_cookie_present_but_nav_says_not_logged_in(monkeypatch):
    monkeypatch.setattr(utils, "read_cookie_from_file", lambda p: COOKIE_STR)
    monkeypatch.setattr(bl, "nav_confirms_login", lambda: _async(False))
    out = await bl.login_status()
    assert out["logged_in"] is False
    assert "失效" in out["detail"]


async def test_bili_real_login_nav_confirms(monkeypatch):
    monkeypatch.setattr(utils, "read_cookie_from_file", lambda p: COOKIE_STR)
    monkeypatch.setattr(bl, "nav_confirms_login", lambda: _async(True))
    out = await bl.login_status()
    assert out["logged_in"] is True
    assert "已保存" in out["detail"]


async def test_bili_missing_core_cookie_short_circuits(monkeypatch):
    """核心 cookie 不全时，不该去打 nav 接口。"""
    monkeypatch.setattr(utils, "read_cookie_from_file", lambda p: "SESSDATA=xxx")
    called = {"n": 0}

    async def fake_nav():
        called["n"] += 1
        return True

    monkeypatch.setattr(bl, "nav_confirms_login", fake_nav)
    out = await bl.login_status()
    assert out["logged_in"] is False
    assert called["n"] == 0


# ── B站 nav_confirms_login 本体（patch httpx.AsyncClient） ──────────
async def test_nav_true_when_code0_islogin(monkeypatch):
    _patch_nav_response(monkeypatch, {"code": 0, "data": {"isLogin": True}})
    assert await _REAL_NAV() is True


async def test_nav_false_on_logout_response(monkeypatch):
    _patch_nav_response(monkeypatch, {"code": -101, "data": None})
    assert await _REAL_NAV() is False


async def test_nav_false_when_code0_but_islogin_false(monkeypatch):
    _patch_nav_response(monkeypatch, {"code": 0, "data": {"isLogin": False}})
    assert await _REAL_NAV() is False


async def test_nav_false_on_exception(monkeypatch):
    """nav 超时/异常 → 保守 False，不假成功。"""
    import httpx

    def boom(**kw):
        raise RuntimeError("timeout")

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    assert await _REAL_NAV() is False


async def test_nav_ttl_cache_avoids_repeated_api(monkeypatch):
    """短 TTL 内二次查询不再打接口；过期后重新打。"""
    client = _patch_nav_response(monkeypatch, {"code": 0, "data": {"isLogin": True}})
    bl.clear_nav_cache()
    assert await _REAL_NAV() is True
    assert await _REAL_NAV() is True
    assert client.get_count == 1, f"TTL 内应只打 1 次接口，实际 {client.get_count}"
    # 模拟缓存过期
    bl._nav_cache["at"] -= (bl._NAV_TTL + 1)
    assert await _REAL_NAV() is True
    assert client.get_count == 2, "缓存过期后应重新打接口"


# ── 网易云 ──────────────────────────────────────────────────────
def _patch_call_mda(monkeypatch, accounts):
    import downloadkit.platforms.mda as mda
    monkeypatch.setattr(mda, "call_mda", lambda argv: {"accounts": accounts})


def test_netease_credential_present_but_not_authenticated_is_false(monkeypatch):
    _patch_call_mda(monkeypatch, [{
        "provider": "netease",
        "auth": {"credential_present": True, "authenticated": False},
    }])
    assert nl.is_logged_in() is False


def test_netease_credential_and_authenticated_true(monkeypatch):
    _patch_call_mda(monkeypatch, [{
        "provider": "netease",
        "auth": {"credential_present": True, "authenticated": True},
    }])
    assert nl.is_logged_in() is True


def test_netease_no_credential_is_false(monkeypatch):
    _patch_call_mda(monkeypatch, [{
        "provider": "netease",
        "auth": {"credential_present": False, "authenticated": True},
    }])
    assert nl.is_logged_in() is False


def test_netease_call_mda_exception_is_false(monkeypatch):
    import downloadkit.platforms.mda as mda

    def boom(argv):
        raise RuntimeError("x")

    monkeypatch.setattr(mda, "call_mda", boom)
    assert nl.is_logged_in() is False


# ── 乱码文案 ────────────────────────────────────────────────────
def test_no_garbled_text_in_netease_login_source():
    src = Path(nl.__file__).read_text(encoding="utf-8")
    assert "见过主页使" not in src
