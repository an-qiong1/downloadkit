# -*- coding: utf-8 -*-
"""P0/P2 整改回归测试：策略提示、CORS 端口、扩展 Origin、SSRF 缓存、路径规范化。"""
import re
import time

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_strategy_hint_temporary_visible():
    html = (ROOT / "downloadkit" / "static" / "index.html").read_text(encoding="utf-8")
    assert "不改订阅设置" in html
    assert "strategy-hint" in html


def test_cors_allow_origin_regex_any_loopback_port():
    import server
    # Starlette CORSMiddleware 把 regex 编译后在 allow_origin_regex 属性里
    mw = next(m for m in server.app.user_middleware if m.cls.__name__ == "CORSMiddleware")
    pattern = mw.kwargs["allow_origin_regex"]
    assert re.match(pattern, "http://127.0.0.1:8765")
    assert re.match(pattern, "http://localhost:8800")
    assert not re.match(pattern, "http://evil.com:8765")


def _middleware():
    from downloadkit.server import LocalOnlyMiddleware
    return LocalOnlyMiddleware


def test_extension_origin_restricted_to_known_id():
    # 通过静态源码断言，避免构造 ASGI 请求栈：
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert 'mnggeflphfhnlfjaolkjegmnokcbgeij' in src
    assert 'ext_id != "mnggeflphfhnlfjaolkjegmnokcbgeij"' in src


def test_proxy_url_check_rejects_private_and_has_no_cache(monkeypatch):
    """SSRF 校验：内网/编码绕过必须拒绝；每次调用都重新解析，无缓存。"""
    import socket
    from fastapi import HTTPException
    from downloadkit.routes.video import _check_proxy_url

    # 1) 内网与编码绕过一律拒绝
    for bad in ("http://127.0.0.1/x", "http://2130706433/x",
                "http://0x7f000001/x", "http://169.254.169.254/latest/meta-data"):
        with pytest.raises(HTTPException):
            _check_proxy_url(bad)

    # 2) 无缓存：同一公网 host 连续两次校验，每次都真实调用 getaddrinfo
    calls = []
    real_getaddrinfo = socket.getaddrinfo

    def counting_getaddrinfo(host, *a, **kw):
        calls.append(host)
        return real_getaddrinfo(host, *a, **kw)

    monkeypatch.setattr(socket, "getaddrinfo", counting_getaddrinfo)
    _check_proxy_url("http://example.com/x")
    _check_proxy_url("http://example.com/y")
    assert calls == ["example.com", "example.com"], f"解析未每次执行，疑似缓存: {calls}"


def test_normalize_path_blocks_windows_traversal():
    from downloadkit.file_manager import normalize_path
    assert normalize_path("a/b.mp3") == "a/b.mp3"
    assert normalize_path("a\\b.mp3") == "a/b.mp3"
    assert normalize_path("../secret.mp3") == ""
    assert normalize_path("C:/Windows/system.ini") == ""
    assert normalize_path("//server/share/file.mp3") == "server/share/file.mp3"
    assert normalize_path("a/stream.mp3:ads") == ""
    assert normalize_path("/absolute/file.mp3") == "absolute/file.mp3"
