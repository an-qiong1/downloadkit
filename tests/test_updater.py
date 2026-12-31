# -*- coding: utf-8 -*-
"""M2 自动更新（downloadkit.updater）单元测试。

隔离原则：
- 所有 HTTP 都走 httpx.MockTransport / 假响应，不访问真实 GitHub；
- 更新目录固定在 tmp_path 下的 LOCALAPPDATA；
- 不启动真实 PowerShell、不替换当前 exe、不打开真实浏览器、不启动真实后台线程；
- 每个用例使用独立的模块状态、取消事件与线程占位，结束后由 monkeypatch 还原。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from downloadkit import updater
from downloadkit.updater import UpdateError, UpdateNotFound

_INITIAL_STATE = dict(updater._STATE)
_ORIGINAL_PROXY_FOR_UPDATE = updater._proxy_for_update

API_URL = "https://updates.example.test/repos/an-qiong1/downloadkit/releases/latest"
CHECKSUM_URL = "https://updates.example.test/assets/downloadkit_v9.9.9.exe.sha256"
EXE_NAME = "downloadkit_v9.9.9.exe"
EXE_URL = "https://updates.example.test/downloads/" + EXE_NAME
EXE_SHA = "0123456789abcdef" * 4  # 64 位十六进制


@pytest.fixture(autouse=True)
def _isolate_updater(monkeypatch, tmp_path):
    for name in ("DOWNLOADKIT_EDITION", "DOWNLOADKIT_UPDATE_API", "DOWNLOADKIT_RELEASE_PAGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setattr(updater, "_STATE", dict(_INITIAL_STATE))
    monkeypatch.setattr(updater, "_DOWNLOAD_CANCEL", threading.Event())
    monkeypatch.setattr(updater, "_DOWNLOAD_THREAD", None)
    monkeypatch.setattr(updater, "_RATE_LIMIT_UNTIL", 0.0)
    monkeypatch.setattr(updater, "_sleep_before_retry", lambda seconds: None)
    # 默认不读取真实用户配置/系统代理；需要验证代理传递的用例自行覆盖。
    monkeypatch.setattr(updater, "_proxy_for_update", lambda config=None: None)
    yield


class _FakeThread:
    """只记录构造参数与 start 调用，不真正运行 target。"""

    instances: list["_FakeThread"] = []

    def __init__(self, target=None, args=(), kwargs=None, daemon=None, name=None):
        self.target = target
        self.args = args
        self.kwargs = kwargs or {}
        self.daemon = daemon
        self.name = name
        self.started = False
        type(self).instances.append(self)

    def start(self):
        self.started = True

    def join(self, timeout=None):
        pass


class _FakePopen:
    calls: list["_FakePopen"] = []

    def __init__(self, args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        type(self).calls.append(self)


def _set_frozen(monkeypatch, exe_path: Path) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_path))


def _frozen_exe(monkeypatch, tmp_path: Path, build_info: dict | None = None) -> Path:
    dist = tmp_path / "dist"
    dist.mkdir(exist_ok=True)
    exe = dist / "DownloadKit.exe"
    if build_info is not None:
        (dist / "BUILD_INFO.json").write_text(
            json.dumps(build_info, ensure_ascii=False), encoding="utf-8"
        )
    _set_frozen(monkeypatch, exe)
    return exe


def _write_pyproject(root: Path, version: str) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        '[project]\nname = "downloadkit"\nversion = "' + version + '"\n',
        encoding="utf-8",
    )


def _install_transport(monkeypatch, handler, capture: list | None = None) -> None:
    """把 updater._http_client 换成走 MockTransport 的真实 httpx.Client。"""

    def factory(timeout, proxy):
        if capture is not None:
            capture.append({"timeout": timeout, "proxy": proxy})
        return httpx.Client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            follow_redirects=True,
        )

    monkeypatch.setattr(updater, "_http_client", factory)


def _use_fake_api(monkeypatch, current: str = "0.9.0") -> None:
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", API_URL)
    monkeypatch.setattr(updater, "get_current_version", lambda: current)


def _release_payload(tag: str = "v9.9.9", **overrides) -> dict:
    version = tag.lstrip("vV")
    payload = {
        "tag_name": tag,
        "name": f"DownloadKit v{version}",
        "body": "- 修复若干问题\n- 新增自动更新",
        "html_url": f"https://updates.example.test/releases/tag/{tag}",
        "published_at": "2026-12-20T12:00:00Z",
        "assets": [
            {
                "name": f"downloadkit_v{version}.exe",
                "browser_download_url": f"https://updates.example.test/downloads/downloadkit_v{version}.exe",
                "size": 123456,
            },
            {
                "name": f"downloadkit_v{version}.exe.sha256",
                "url": CHECKSUM_URL,
                "size": 100,
            },
            {
                "name": f"DownloadKit_v{version}_portable.zip",
                "browser_download_url": f"https://updates.example.test/downloads/DownloadKit_v{version}_portable.zip",
                "size": 999,
            },
        ],
    }
    payload.update(overrides)
    return payload


def _release_handler(release, sha_text: str | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == API_URL:
            payload = release() if callable(release) else release
            return httpx.Response(200, json=payload)
        if url == CHECKSUM_URL:
            text = sha_text if sha_text is not None else f"{EXE_SHA}  {EXE_NAME}\n"
            return httpx.Response(200, text=text)
        raise AssertionError(f"测试未预期的网络请求：{url}")

    return handler


# ------------------------------------------------------------------
# 版本解析 / 比较
# ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("1.2.3", ((1, 2, 3), (2, 0))),
        ("v1.2.3", ((1, 2, 3), (2, 0))),
        ("V2.0.0", ((2, 0, 0), (2, 0))),
        ("1.2", ((1, 2, 0), (2, 0))),
        ("1", ((1, 0, 0), (2, 0))),
        (" 0.9.0 ", ((0, 9, 0), (2, 0))),
        ("1.2.3.4", ((1, 2, 3, 4), (2, 0))),
        ("1.2.3-rc1", ((1, 2, 3), (0, 1))),
        ("1.2.3-beta.2", ((1, 2, 3), (-1, 2))),
        ("1.2.3alpha", ((1, 2, 3), (-2, 0))),
        ("2.0.0-dev1", ((2, 0, 0), (-4, 1))),
        ("1.2.3-pre", ((1, 2, 3), (-3, 0))),
        ("1.0.0+5", ((1, 0, 0), (2, 0))),
        ("1.0.0.1", ((1, 0, 0, 1), (2, 0))),
    ],
)
def test_parse_version_valid(text, expected):
    assert updater.parse_version(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        None,
        "abc",
        "v",
        "V",
        "version-1.0",
        "release-1.0.0",
        "1..2",
        "1.x.0",
        "-1.0.0",
        "1,2,3",
        "v-1.0.0",
    ],
)
def test_parse_version_invalid_returns_none(text):
    assert updater.parse_version(text) is None


@pytest.mark.parametrize(
    ("latest", "current", "expected"),
    [
        ("0.10.0", "0.9.0", True),
        ("1.0.0", "0.9.9", True),
        ("v1.2.4", "1.2.3", True),
        ("1.2.3", "1.2.3", False),
        ("1.2.0", "1.2", False),
        ("1.2.3", "1.2.4", False),
        ("0.10.0", "0.10.0-rc1", True),
        ("1.0.0-rc1", "0.9.0", True),
        ("1.0.0-rc1", "1.0.0", False),
        ("1.0.0", "1.0.0-rc1", True),
        ("1.0.0-beta", "1.0.0-alpha", True),
        ("1.0.0-rc2", "1.0.0-rc1", True),
        ("1.0.0-rc1", "1.0.0-rc2", False),
        ("1.0.0-rc1", "1.0.0-beta2", True),
        ("1.0.0-beta2", "1.0.0-beta10", False),
    ],
)
def test_is_newer_version_semver_cases(latest, current, expected):
    assert updater.is_newer_version(latest, current) is expected


@pytest.mark.parametrize(
    ("latest", "current"),
    [
        ("", "1.0.0"),
        ("1.0.0", ""),
        ("abc", "1.0.0"),
        (None, "1.0.0"),
        ("2.0.0", "not-a-version"),
        ("1.0.0", None),
    ],
)
def test_is_newer_version_invalid_inputs_are_false(latest, current):
    assert updater.is_newer_version(latest, current) is False


# ------------------------------------------------------------------
# BUILD_INFO / edition / current version / version info
# ------------------------------------------------------------------


def test_read_build_info_source_reads_project_root_utf8_sig(monkeypatch, tmp_path):
    info = {
        "version": "1.2.3",
        "commit": "abc123",
        "build_time": "2026-12-20 10:00:00",
        "edition": "lite",
    }
    (tmp_path / "BUILD_INFO.json").write_text(
        json.dumps(info, ensure_ascii=False), encoding="utf-8-sig"
    )
    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path)
    assert updater.is_frozen() is False
    assert updater.read_build_info() == info


def test_read_build_info_frozen_reads_build_info_next_to_exe(monkeypatch, tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    info = {"version": "2.0.0", "edition": "lite", "commit": "deadbeef"}
    (dist / "BUILD_INFO.json").write_text(json.dumps(info), encoding="utf-8-sig")
    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path / "unrelated-repo")
    _set_frozen(monkeypatch, dist / "DownloadKit.exe")
    assert updater.is_frozen() is True
    assert updater.read_build_info() == info


@pytest.mark.parametrize(
    "content",
    [None, "{not-json", "[]", '"just-a-string"', "null", "123"],
)
def test_read_build_info_missing_or_malformed_returns_empty_dict(
    monkeypatch, tmp_path, content
):
    if content is not None:
        (tmp_path / "BUILD_INFO.json").write_text(content, encoding="utf-8")
    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path)
    assert updater.read_build_info() == {}


def test_current_edition_source_defaults_full_even_if_build_info_says_lite(
    monkeypatch, tmp_path
):
    (tmp_path / "BUILD_INFO.json").write_text(
        json.dumps({"edition": "lite"}), encoding="utf-8"
    )
    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path)
    assert updater.current_edition() == "full"


def test_current_edition_env_overrides_frozen_build_info(monkeypatch, tmp_path):
    _frozen_exe(monkeypatch, tmp_path, {"edition": "lite"})
    assert updater.current_edition() == "lite"
    monkeypatch.setenv("DOWNLOADKIT_EDITION", " FULL ")
    assert updater.current_edition() == "full"
    monkeypatch.setenv("DOWNLOADKIT_EDITION", "lite")
    assert updater.current_edition() == "lite"


@pytest.mark.parametrize("env_value", ["pro", "", "   ", "fullish"])
def test_current_edition_invalid_env_falls_back_to_build_info(
    monkeypatch, tmp_path, env_value
):
    _frozen_exe(monkeypatch, tmp_path, {"edition": "lite"})
    monkeypatch.setenv("DOWNLOADKIT_EDITION", env_value)
    assert updater.current_edition() == "lite"


@pytest.mark.parametrize("build_info", [None, {}, {"edition": ""}, {"edition": "weird"}])
def test_current_edition_frozen_defaults_full(monkeypatch, tmp_path, build_info):
    _frozen_exe(monkeypatch, tmp_path, build_info)
    assert updater.current_edition() == "full"


def test_get_current_version_source_prefers_pyproject(monkeypatch, tmp_path):
    _write_pyproject(tmp_path, "1.2.3")
    (tmp_path / "BUILD_INFO.json").write_text(
        json.dumps({"version": "9.9.9"}), encoding="utf-8"
    )
    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path)
    assert updater.get_current_version() == "1.2.3"


def test_get_current_version_source_falls_back_to_build_info_then_package_version(
    monkeypatch, tmp_path
):
    import downloadkit

    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path)
    assert updater.get_current_version() == downloadkit.__version__
    (tmp_path / "pyproject.toml").write_text("not = [valid toml", encoding="utf-8")
    (tmp_path / "BUILD_INFO.json").write_text(
        json.dumps({"version": "0.5.0"}), encoding="utf-8"
    )
    assert updater.get_current_version() == "0.5.0"


def test_get_current_version_frozen_reads_exe_side_build_info(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    _write_pyproject(repo, "0.0.1")
    (repo / "BUILD_INFO.json").write_text(
        json.dumps({"version": "0.0.2"}), encoding="utf-8"
    )
    monkeypatch.setattr(updater, "_project_root", lambda: repo)
    _frozen_exe(
        monkeypatch,
        tmp_path,
        {"version": "3.4.5", "commit": "cafebabe", "build_time": "2026-12-20 21:25:38"},
    )
    assert updater.get_current_version() == "3.4.5"


def test_get_current_version_frozen_missing_build_info_ignores_source_pyproject(
    monkeypatch, tmp_path
):
    import downloadkit

    repo = tmp_path / "repo"
    _write_pyproject(repo, "9.9.9")
    monkeypatch.setattr(updater, "_project_root", lambda: repo)
    _frozen_exe(monkeypatch, tmp_path, None)
    assert updater.get_current_version() == downloadkit.__version__


def test_get_version_info_frozen_reports_build_metadata(monkeypatch, tmp_path):
    _frozen_exe(
        monkeypatch,
        tmp_path,
        {
            "version": "3.4.5",
            "commit": "cafebabe",
            "build_time": "2026-12-20 21:25:38",
            "edition": "lite",
        },
    )
    assert updater.get_version_info() == {
        "version": "3.4.5",
        "commit": "cafebabe",
        "build_time": "2026-12-20 21:25:38",
        "edition": "lite",
        "frozen": True,
    }


def test_get_version_info_source_reports_unknowns(monkeypatch, tmp_path):
    _write_pyproject(tmp_path, "0.9.0")
    (tmp_path / "BUILD_INFO.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path)
    assert updater.get_version_info() == {
        "version": "0.9.0",
        "commit": "unknown",
        "build_time": "unknown",
        "edition": "full",
        "frozen": False,
    }


def test_get_version_info_source_keeps_build_metadata(monkeypatch, tmp_path):
    _write_pyproject(tmp_path, "0.9.0")
    (tmp_path / "BUILD_INFO.json").write_text(
        json.dumps({"version": "9.9.9", "commit": "abc", "build_time": "t0"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(updater, "_project_root", lambda: tmp_path)
    assert updater.get_version_info() == {
        "version": "0.9.0",
        "commit": "abc",
        "build_time": "t0",
        "edition": "full",
        "frozen": False,
    }


# ------------------------------------------------------------------
# URL / 代理小工具
# ------------------------------------------------------------------


def test_update_url_helpers_defaults_and_env_override(monkeypatch):
    assert updater._update_api_url() == updater.DEFAULT_UPDATE_API
    assert updater._release_page_url() == updater.DEFAULT_RELEASE_PAGE
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", "  https://updates.example.test/custom/latest  ")
    monkeypatch.setenv("DOWNLOADKIT_RELEASE_PAGE", "  https://updates.example.test/custom/releases  ")
    assert updater._update_api_url() == "https://updates.example.test/custom/latest"
    assert updater._release_page_url() == "https://updates.example.test/custom/releases"
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", "")
    monkeypatch.setenv("DOWNLOADKIT_RELEASE_PAGE", "   ")
    assert updater._update_api_url() == updater.DEFAULT_UPDATE_API
    assert updater._release_page_url() == updater.DEFAULT_RELEASE_PAGE


def test_updates_dir_uses_localappdata(tmp_path):
    assert updater._updates_dir() == tmp_path / "localappdata" / "DownloadKit" / "updates"


def test_proxy_for_update_uses_update_platform_config_or_load_config(monkeypatch):
    calls = []

    def fake_proxy(platform, config=None):
        calls.append((platform, config))
        return "http://127.0.0.1:7890"

    monkeypatch.setattr(updater, "get_proxy_for_platform", fake_proxy)
    cfg = {"proxy": {"mode": "manual", "update": "http://127.0.0.1:7890"}}
    assert _ORIGINAL_PROXY_FOR_UPDATE(cfg) == "http://127.0.0.1:7890"
    assert calls == [("update", cfg)]

    loaded = {"proxy": {"mode": "system"}}
    monkeypatch.setattr(updater, "load_config", lambda: loaded)
    calls.clear()
    assert _ORIGINAL_PROXY_FOR_UPDATE() == "http://127.0.0.1:7890"
    assert calls == [("update", loaded)]

    def boom(platform, config=None):
        raise RuntimeError("proxy broken")

    monkeypatch.setattr(updater, "get_proxy_for_platform", boom)
    assert _ORIGINAL_PROXY_FOR_UPDATE(cfg) is None


# ------------------------------------------------------------------
# fetch_latest_release
# ------------------------------------------------------------------


def test_fetch_latest_release_success_and_request_contract(monkeypatch):
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", API_URL)
    monkeypatch.setattr(updater, "get_current_version", lambda: "7.7.7")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"tag_name": "v1.2.3", "assets": []})

    captured = []
    _install_transport(monkeypatch, handler, captured)
    data = updater.fetch_latest_release(timeout=3.5, proxy="http://127.0.0.1:7890")
    assert data == {"tag_name": "v1.2.3", "assets": []}
    assert len(seen) == 1
    assert seen[0].method == "GET"
    assert str(seen[0].url) == API_URL
    assert seen[0].headers["user-agent"] == "DownloadKit-Updater/7.7.7"
    assert seen[0].headers["accept"] == "application/vnd.github+json"
    assert captured == [{"timeout": 3.5, "proxy": "http://127.0.0.1:7890"}]


def test_fetch_latest_release_explicit_api_url_overrides_env(monkeypatch):
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", API_URL)
    explicit = "https://explicit.example.test/releases/latest"
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={"tag_name": "v2.0.0"})

    _install_transport(monkeypatch, handler)
    data = updater.fetch_latest_release(api_url=explicit, proxy=None)
    assert data == {"tag_name": "v2.0.0"}
    assert seen == [explicit]


def test_fetch_latest_release_404_is_update_not_found(monkeypatch):
    _install_transport(
        monkeypatch, lambda req: httpx.Response(404, json={"message": "Not Found"})
    )
    with pytest.raises(UpdateNotFound) as excinfo:
        updater.fetch_latest_release()
    assert isinstance(excinfo.value, UpdateError)
    assert str(excinfo.value) == "暂未找到已发布的版本"


@pytest.mark.parametrize(
    ("status", "fragment"),
    [
        (403, "更新源访问受限（可能是请求过频），请稍后再试"),
        (429, "更新源访问受限（可能是请求过频），请稍后再试"),
        (401, "检查更新失败（HTTP 401）"),
        (500, "检查更新失败（HTTP 500）"),
        (502, "检查更新失败（HTTP 502）"),
    ],
)
def test_fetch_latest_release_http_errors_become_update_error(
    monkeypatch, status, fragment
):
    _install_transport(
        monkeypatch, lambda req, s=status: httpx.Response(s, json={"message": "x"})
    )
    with pytest.raises(UpdateError) as excinfo:
        updater.fetch_latest_release()
    assert not isinstance(excinfo.value, UpdateNotFound)
    assert str(excinfo.value) == fragment


@pytest.mark.parametrize("exc_type", [httpx.ReadTimeout, httpx.ConnectTimeout])
def test_fetch_latest_release_timeout_become_update_error(monkeypatch, exc_type):
    def handler(request):
        raise exc_type("timed out", request=request)

    _install_transport(monkeypatch, handler)
    with pytest.raises(UpdateError) as excinfo:
        updater.fetch_latest_release()
    assert str(excinfo.value) == "检查更新超时，请检查网络或代理设置"
    assert excinfo.value.__cause__ is not None


@pytest.mark.parametrize(
    ("factory", "cause_type", "fragment"),
    [
        (
            lambda req: httpx.ConnectError("connection refused", request=req),
            httpx.ConnectError,
            "connection refused",
        ),
        (lambda req: RuntimeError("boom"), RuntimeError, "boom"),
    ],
)
def test_fetch_latest_release_general_exceptions_become_update_error(
    monkeypatch, factory, cause_type, fragment
):
    def handler(request):
        raise factory(request)

    _install_transport(monkeypatch, handler)
    with pytest.raises(UpdateError) as excinfo:
        updater.fetch_latest_release()
    assert str(excinfo.value).startswith("检查更新失败：")
    assert fragment in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, cause_type)


def test_fetch_latest_release_invalid_json_become_update_error(monkeypatch):
    _install_transport(
        monkeypatch,
        lambda req: httpx.Response(
            200, text="<html>not json</html>", headers={"content-type": "text/html"}
        ),
    )
    with pytest.raises(UpdateError) as excinfo:
        updater.fetch_latest_release()
    assert str(excinfo.value) == "更新接口返回格式异常"
    assert excinfo.value.__cause__ is not None


@pytest.mark.parametrize("payload", [["v1.0.0"], "v1.0.0", 123, None])
def test_fetch_latest_release_non_dict_json_become_update_error(monkeypatch, payload):
    _install_transport(
        monkeypatch, lambda req, p=payload: httpx.Response(200, json=p)
    )
    with pytest.raises(UpdateError) as excinfo:
        updater.fetch_latest_release()
    assert str(excinfo.value) == "更新接口返回格式异常"


# ------------------------------------------------------------------
# 资产选择
# ------------------------------------------------------------------


def test_pick_exe_asset_full_prefers_version_matched_full_exe():
    assets = [
        {"name": "downloadkit_v0.9.0.exe", "browser_download_url": "https://dl.test/old.exe"},
        {"name": "DownloadKit_v0.10.0_portable.zip", "browser_download_url": "https://dl.test/portable.zip"},
        {"name": "downloadkit_v0.10.0.exe.sha256", "browser_download_url": "https://dl.test/exe.sha256"},
        {"name": "downloadkit_v0.10.0_lite.exe", "browser_download_url": "https://dl.test/lite.exe"},
        {"name": "downloadkit_v0.10.0.exe", "browser_download_url": "https://dl.test/full.exe"},
        "garbage",
        None,
    ]
    picked = updater._pick_exe_asset(assets, "0.10.0", "full")
    assert picked is not None
    assert picked["name"] == "downloadkit_v0.10.0.exe"
    assert picked["browser_download_url"] == "https://dl.test/full.exe"


def test_pick_exe_asset_extension_and_version_match_are_case_insensitive():
    assets = [
        {"name": "DownloadKit_v0.10.0_portable.zip"},
        {"name": "DownloadKit_V0.10.0.EXE", "browser_download_url": "https://dl.test/case.exe"},
    ]
    picked = updater._pick_exe_asset(assets, "0.10.0", "full")
    assert picked is not None
    assert picked["browser_download_url"] == "https://dl.test/case.exe"


@pytest.mark.parametrize(
    "assets",
    [
        None,
        [],
        [
            {"name": "downloadkit_v0.10.0_portable.zip"},
            {"name": "downloadkit_v0.10.0.exe.sha256"},
            {"name": "downloadkit_v0.10.0"},
            {"name": ""},
            "downloadkit_v0.10.0.exe",
            123,
        ],
    ],
)
def test_pick_exe_asset_excludes_non_exe_and_non_dict(assets):
    assert updater._pick_exe_asset(assets, "0.10.0", "full") is None


def test_pick_exe_asset_full_excludes_exe_with_mismatched_version():
    """回归：Release 标 v0.10.0 但只有旧版 exe 时不能把旧版当新版下载安装。"""
    assets = [
        {"name": "downloadkit_v0.9.0.exe", "browser_download_url": "https://dl.test/old.exe"}
    ]
    assert updater._pick_exe_asset(assets, "0.10.0", "full") is None


def test_pick_exe_asset_full_ignores_other_version_and_keeps_matching():
    assets = [
        {"name": "downloadkit_v0.8.0.exe", "browser_download_url": "https://dl.test/v080.exe"},
        {"name": "downloadkit_v0.10.0.exe", "browser_download_url": "https://dl.test/v0100.exe"},
        {"name": "downloadkit_v0.10.1.exe", "browser_download_url": "https://dl.test/v0101.exe"},
    ]
    picked = updater._pick_exe_asset(assets, "0.10.0", "full")
    assert picked is not None
    assert picked["browser_download_url"] == "https://dl.test/v0100.exe"


def test_pick_exe_asset_full_allows_versionless_fallback_exe_name():
    assets = [
        {"name": "downloadkit-setup.exe", "browser_download_url": "https://dl.test/setup.exe"}
    ]
    picked = updater._pick_exe_asset(assets, "0.10.0", "full")
    assert picked is not None
    assert picked["browser_download_url"] == "https://dl.test/setup.exe"


def test_pick_exe_asset_lite_edition_prefers_lite_build():
    assets = [
        {"name": "downloadkit_v0.10.0.exe", "browser_download_url": "https://dl.test/full.exe"},
        {"name": "downloadkit_v0.10.0_lite.exe", "browser_download_url": "https://dl.test/lite.exe"},
    ]
    picked = updater._pick_exe_asset(assets, "0.10.0", "lite")
    assert picked is not None
    assert picked["browser_download_url"] == "https://dl.test/lite.exe"


def test_pick_exe_asset_lite_edition_recognizes_chinese_lite_name():
    assets = [
        {"name": "DownloadKit_0.10.0_full.exe", "browser_download_url": "https://dl.test/full.exe"},
        {"name": "DownloadKit_0.10.0_轻量.exe", "browser_download_url": "https://dl.test/lite-cn.exe"},
    ]
    picked = updater._pick_exe_asset(assets, "0.10.0", "lite")
    assert picked is not None
    assert picked["browser_download_url"] == "https://dl.test/lite-cn.exe"


# ------------------------------------------------------------------
# 校验文件解析
# ------------------------------------------------------------------


def test_find_sha256_target_specific_file_with_filename(monkeypatch):
    sha = "AB" * 32
    target_url = "https://updates.example.test/assets/downloadkit_v9.9.9.exe.sha256"
    seen = []

    def handler(request):
        seen.append(str(request.url))
        assert str(request.url) == target_url
        return httpx.Response(200, text=f"{sha}  {EXE_NAME}\n")

    captured = []
    _install_transport(monkeypatch, handler, captured)
    assets = [
        {"name": "DownloadKit_v9.9.9_portable.zip.sha256", "url": "https://updates.example.test/assets/zip.sha256"},
        {"name": EXE_NAME + ".sha256", "url": target_url},
        {"name": "downloadkit_v9.9.9_lite.exe.sha256", "url": "https://updates.example.test/assets/lite.sha256"},
    ]
    result = updater._find_sha256_from_release_assets(
        assets, EXE_NAME, proxy="http://127.0.0.1:7890"
    )
    assert result == sha.lower()
    assert seen == [target_url]
    assert captured == [{"timeout": 10.0, "proxy": "http://127.0.0.1:7890"}]


def test_find_sha256_bare_hash_in_target_file_among_multiple_checksum_assets(monkeypatch):
    """回归：目标专属 .sha256 只有一行裸哈希、且 release 里有多个校验附件时也要取到。"""
    exe_sha = "1" * 64
    zip_sha = "2" * 64
    exe_url = "https://updates.example.test/assets/exe.sha256"
    zip_url = "https://updates.example.test/assets/zip.sha256"
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if str(request.url) == exe_url:
            return httpx.Response(200, text=exe_sha + "\n")
        if str(request.url) == zip_url:
            return httpx.Response(200, text=zip_sha + "\n")
        return httpx.Response(404)

    _install_transport(monkeypatch, handler)
    assets = [
        {"name": EXE_NAME + ".sha256", "url": exe_url},
        {"name": "DownloadKit_v9.9.9_portable.zip.sha256", "url": zip_url},
    ]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == exe_sha
    assert calls == [exe_url]


def test_find_sha256_from_sha256sums_picks_line_matching_target(monkeypatch):
    """回归：SHA256SUMS.txt 列出多个文件且 zip 在前时，不能把 zip 的哈希当 exe 的。"""
    exe_sha = "a" * 64
    zip_sha = "b" * 64
    text = f"{zip_sha}  DownloadKit_v9.9.9_portable.zip\n{exe_sha}  {EXE_NAME}\n"
    _install_transport(monkeypatch, lambda req: httpx.Response(200, text=text))
    assets = [{"name": "SHA256SUMS.txt", "url": "https://updates.example.test/assets/SHA256SUMS.txt"}]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == exe_sha


def test_find_sha256_from_sha256sums_is_case_insensitive_and_binary_marker(monkeypatch):
    exe_sha = "AB" * 32
    text = f"{exe_sha} *{EXE_NAME.upper()}\n"
    _install_transport(monkeypatch, lambda req: httpx.Response(200, text=text))
    assets = [{"name": "sha256sums.txt", "url": "https://updates.example.test/assets/sums.txt"}]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == exe_sha.lower()


def test_find_sha256_from_manifest_not_listing_target_returns_empty(monkeypatch):
    """回归：清单只列了别的文件时不能借用第一条哈希。"""
    text = f"{'b' * 64}  DownloadKit_v9.9.9_portable.zip\n"
    _install_transport(monkeypatch, lambda req: httpx.Response(200, text=text))
    assets = [{"name": "SHA256SUMS.txt", "url": "https://updates.example.test/assets/SHA256SUMS.txt"}]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == ""


@pytest.mark.parametrize("asset_name", ["SHA256SUMS.txt", "checksums.txt", "SHA256SUMS"])
def test_find_sha256_single_bare_hash_manifest_is_accepted(monkeypatch, asset_name):
    sha = "c" * 64
    _install_transport(monkeypatch, lambda req: httpx.Response(200, text=sha + "\n"))
    assets = [{"name": asset_name, "url": "https://updates.example.test/assets/sums"}]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == sha


def test_find_sha256_skips_failed_manifest_or_target_file_and_tries_next(monkeypatch):
    exe_sha = "d" * 64
    target_url = "https://updates.example.test/assets/exe.sha256"
    sums_url = "https://updates.example.test/assets/SHA256SUMS.txt"

    def handler(request):
        if str(request.url) == target_url:
            return httpx.Response(500, text="server error")
        if str(request.url) == sums_url:
            return httpx.Response(
                200,
                text=f"{'e' * 64}  other.zip\n{exe_sha}  {EXE_NAME}\n",
            )
        raise AssertionError(f"意外请求 {request.url}")

    _install_transport(monkeypatch, handler)
    assets = [
        {"name": EXE_NAME + ".sha256", "url": target_url},
        {"name": "SHA256SUMS.txt", "url": sums_url},
    ]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == exe_sha


def test_find_sha256_skips_network_error_checksum_and_tries_next(monkeypatch):
    exe_sha = "f" * 64
    target_url = "https://updates.example.test/assets/exe.sha256"
    sums_url = "https://updates.example.test/assets/SHA256SUMS.txt"

    def handler(request):
        if str(request.url) == target_url:
            raise httpx.ConnectError("connection refused", request=request)
        if str(request.url) == sums_url:
            return httpx.Response(200, text=f"{exe_sha}  {EXE_NAME}\n")
        raise AssertionError(f"意外请求 {request.url}")

    _install_transport(monkeypatch, handler)
    assets = [
        {"name": EXE_NAME + ".sha256", "url": target_url},
        {"name": "SHA256SUMS.txt", "url": sums_url},
    ]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == exe_sha


def test_find_sha256_empty_target_makes_no_request(monkeypatch):
    def handler(request):
        raise AssertionError("target 为空时不应发请求")

    _install_transport(monkeypatch, handler)
    assets = [{"name": ".sha256", "url": "https://updates.example.test/assets/sums"}]
    assert updater._find_sha256_from_release_assets(assets, "") == ""


def test_find_sha256_no_usable_checksum_assets_returns_empty(monkeypatch):
    def handler(request):
        raise AssertionError("没有可用校验附件时不应发请求")

    _install_transport(monkeypatch, handler)
    assets = [
        {"name": EXE_NAME, "url": EXE_URL},
        {"name": "notes.txt", "url": "https://updates.example.test/assets/notes.txt"},
        {"name": "SHA256SUMS.txt"},
        "garbage",
        None,
    ]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == ""


def test_find_sha256_all_checksum_fetches_fail_returns_empty(monkeypatch):
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    _install_transport(monkeypatch, handler)
    assets = [{"name": "SHA256SUMS.txt", "url": "https://updates.example.test/assets/SHA256SUMS.txt"}]
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == ""


# ------------------------------------------------------------------
# check_for_update
# ------------------------------------------------------------------


def test_check_for_update_available_full_flow(monkeypatch):
    _use_fake_api(monkeypatch)
    release = _release_payload("v9.9.9")
    _install_transport(monkeypatch, _release_handler(release))
    snap = updater.check_for_update()
    assert snap["status"] == "available"
    assert snap["current_version"] == "0.9.0"
    assert snap["latest_version"] == "9.9.9"
    assert snap["release_name"] == "DownloadKit v9.9.9"
    assert snap["release_notes"] == "- 修复若干问题\n- 新增自动更新"
    assert snap["release_url"] == "https://updates.example.test/releases/tag/v9.9.9"
    assert snap["published_at"] == "2026-12-20T12:00:00Z"
    assert snap["asset_name"] == EXE_NAME
    assert snap["asset_url"] == EXE_URL
    assert snap["asset_size"] == 123456
    assert snap["asset_sha256"] == EXE_SHA
    assert snap["verification_mode"] == "sha256"
    assert snap["from_cache"] is False
    assert snap["update_available"] is True
    assert snap["can_self_update"] is False
    assert snap["frozen"] is False
    assert snap["edition"] == "full"
    assert snap["error"] == ""
    assert snap["message"] == "发现新版本 v9.9.9（当前 v0.9.0）"
    assert snap["last_checked"] > 0
    assert snap["downloaded_path"] == ""
    assert snap["downloaded_version"] == ""
    assert snap["progress"] == 0.0
    assert snap["downloaded_bytes"] == 0


def test_check_for_update_frozen_marks_self_update_capable(monkeypatch, tmp_path):
    _frozen_exe(monkeypatch, tmp_path, {"version": "0.9.0", "edition": "full"})
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", API_URL)
    _install_transport(monkeypatch, _release_handler(_release_payload("v9.9.9")))
    snap = updater.check_for_update()
    assert snap["status"] == "available"
    assert snap["current_version"] == "0.9.0"
    assert snap["frozen"] is True
    assert snap["edition"] == "full"
    assert snap["update_available"] is True
    assert snap["can_self_update"] is True


@pytest.mark.parametrize("tag", ["v0.9.0", "0.9.0", "v0.8.9"])
def test_check_for_update_same_or_older_marks_up_to_date(monkeypatch, tmp_path, tag):
    _use_fake_api(monkeypatch)
    release = _release_payload(tag)
    _install_transport(monkeypatch, _release_handler(release))
    stale = tmp_path / "stale.exe"
    stale.write_bytes(b"MZstale")
    updater._set_state(
        status="available",
        update_available=True,
        downloaded_path=str(stale),
        downloaded_version="0.9.0",
        progress=0.8,
        downloaded_bytes=99,
        error="old error",
    )
    snap = updater.check_for_update()
    assert snap["status"] == "up_to_date"
    assert snap["update_available"] is False
    assert snap["can_self_update"] is False
    assert snap["latest_version"] == tag.lstrip("vV")
    assert snap["error"] == ""
    assert snap["message"] == "当前已是最新版本 v0.9.0"
    assert snap["last_checked"] > 0
    assert snap["downloaded_path"] == ""
    assert snap["downloaded_version"] == ""
    assert snap["progress"] == 0.0
    assert snap["downloaded_bytes"] == 0


def test_check_for_update_no_release_clears_stale_release_state(monkeypatch):
    _use_fake_api(monkeypatch)
    _install_transport(
        monkeypatch, lambda req: httpx.Response(404, json={"message": "Not Found"})
    )
    updater._set_state(
        status="available",
        update_available=True,
        latest_version="0.8.0",
        release_name="旧发布",
        release_notes="旧说明",
        published_at="2026-01-01T00:00:00Z",
        asset_name="old.exe",
        asset_url="https://updates.example.test/old.exe",
        asset_size=10,
        asset_sha256="a" * 64,
        downloaded_path="C:/old.exe",
        downloaded_version="0.8.0",
        progress=0.5,
        downloaded_bytes=5,
        error="旧错误",
    )
    snap = updater.check_for_update()
    assert snap["status"] == "up_to_date"
    assert snap["update_available"] is False
    assert snap["can_self_update"] is False
    assert snap["latest_version"] == ""
    assert snap["release_name"] == ""
    assert snap["release_notes"] == ""
    assert snap["published_at"] == ""
    assert snap["asset_name"] == ""
    assert snap["asset_url"] == ""
    assert snap["asset_size"] == 0
    assert snap["asset_sha256"] == ""
    assert snap["downloaded_path"] == ""
    assert snap["downloaded_version"] == ""
    assert snap["progress"] == 0.0
    assert snap["downloaded_bytes"] == 0
    assert snap["error"] == ""
    assert snap["message"] == "暂未找到已发布的版本（发布页暂为空）"
    assert snap["last_checked"] > 0
    assert snap["current_version"] == "0.9.0"


@pytest.mark.parametrize(
    ("http_status", "expected_error"),
    [
        (500, "检查更新失败（HTTP 500）"),
        (403, "更新源访问受限（可能是请求过频），请稍后再试"),
        (None, "检查更新超时，请检查网络或代理设置"),
    ],
)
def test_check_for_update_maps_fetch_errors_to_error_state(
    monkeypatch, http_status, expected_error
):
    _use_fake_api(monkeypatch)
    if http_status is None:

        def handler(request):
            raise httpx.ReadTimeout("timed out", request=request)

    else:

        def handler(request, status=http_status):
            return httpx.Response(status, json={"message": "x"})

    _install_transport(monkeypatch, handler)
    snap = updater.check_for_update()
    assert snap["status"] == "error"
    assert snap["error"] == expected_error
    assert snap["message"] == expected_error
    assert snap["update_available"] is False
    assert snap["last_checked"] > 0


def test_check_for_update_catches_unexpected_fetch_exception(monkeypatch):
    _use_fake_api(monkeypatch)

    def boom(timeout=10.0, proxy=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(updater, "fetch_latest_release", boom)
    snap = updater.check_for_update()
    assert snap["status"] == "error"
    assert snap["error"] == "检查更新失败：boom"
    assert snap["message"] == "检查更新失败：boom"
    assert snap["last_checked"] > 0


def test_check_for_update_stores_update_error_without_extra_prefix(monkeypatch):
    _use_fake_api(monkeypatch)
    message = "更新源访问受限（可能是请求过频），请稍后再试"

    def boom(timeout=10.0, proxy=None):
        raise UpdateError(message)

    monkeypatch.setattr(updater, "fetch_latest_release", boom)
    snap = updater.check_for_update()
    assert snap["status"] == "error"
    assert snap["error"] == message
    assert snap["message"] == message


@pytest.mark.parametrize(
    "release",
    [
        {},
        {"tag_name": "", "name": "", "assets": []},
        {"tag_name": "v"},
        {"tag_name": None, "name": None},
    ],
)
def test_check_for_update_missing_version_is_error(monkeypatch, release):
    _use_fake_api(monkeypatch)
    _install_transport(monkeypatch, lambda req, r=release: httpx.Response(200, json=r))
    snap = updater.check_for_update()
    assert snap["status"] == "error"
    assert snap["error"] == "发布信息缺少版本号"
    assert snap["message"] == "发布信息缺少版本号"
    assert snap["update_available"] is False
    assert snap["last_checked"] > 0


def test_check_for_update_falls_back_to_release_name_and_release_page_env(monkeypatch):
    _use_fake_api(monkeypatch)
    monkeypatch.setenv("DOWNLOADKIT_RELEASE_PAGE", "https://releases.example.test/latest")
    release = {
        "name": "v9.9.9",
        "body": "notes",
        "assets": [
            {"name": EXE_NAME, "browser_download_url": EXE_URL, "size": "5"},
        ],
    }
    _install_transport(monkeypatch, _release_handler(release))
    snap = updater.check_for_update()
    assert snap["status"] == "available"
    assert snap["latest_version"] == "9.9.9"
    assert snap["release_name"] == "v9.9.9"
    assert snap["release_url"] == "https://releases.example.test/latest"
    assert snap["asset_name"] == EXE_NAME
    assert snap["asset_url"] == EXE_URL
    assert snap["asset_size"] == 5
    assert snap["asset_sha256"] == ""
    assert snap["update_available"] is True


def test_check_for_update_without_exe_asset_keeps_update_but_not_self_updatable(
    monkeypatch, tmp_path
):
    _frozen_exe(monkeypatch, tmp_path, {"version": "0.9.0"})
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", API_URL)
    release = _release_payload(
        "v9.9.9",
        assets=[{"name": "DownloadKit_v9.9.9_portable.zip", "browser_download_url": "https://dl.test/p.zip", "size": 9}],
    )
    _install_transport(monkeypatch, _release_handler(release))
    snap = updater.check_for_update()
    assert snap["status"] == "available"
    assert snap["update_available"] is True
    assert snap["asset_name"] == ""
    assert snap["asset_url"] == ""
    assert snap["asset_size"] == 0
    assert snap["asset_sha256"] == ""
    assert snap["can_self_update"] is False
    assert snap["frozen"] is True


def test_check_for_update_keeps_matching_downloaded_package(monkeypatch, tmp_path):
    _use_fake_api(monkeypatch)
    cache = tmp_path / "cached_update.exe"
    cache.write_bytes(b"MZold")
    updater._set_state(
        status="downloaded",
        update_available=True,
        latest_version="9.9.9",
        downloaded_path=str(cache),
        downloaded_version="9.9.9",
        progress=1.0,
        downloaded_bytes=len(b"MZold"),
        message="新版本已下载，点击「重启并更新」完成升级",
    )
    _install_transport(monkeypatch, _release_handler(_release_payload("v9.9.9")))
    snap = updater.check_for_update()
    assert snap["status"] == "downloaded"
    assert snap["update_available"] is True
    assert snap["latest_version"] == "9.9.9"
    assert snap["downloaded_path"] == str(cache)
    assert snap["downloaded_version"] == "9.9.9"
    assert snap["progress"] == 1.0
    assert snap["downloaded_bytes"] == len(b"MZold")
    assert "已下载" in snap["message"]
    assert "可重启更新" in snap["message"]


def test_check_for_update_newer_release_discards_old_downloaded_package(monkeypatch, tmp_path):
    _use_fake_api(monkeypatch)
    cache = tmp_path / "cached_update.exe"
    cache.write_bytes(b"MZold")
    updater._set_state(
        status="downloaded",
        update_available=True,
        latest_version="9.9.9",
        downloaded_path=str(cache),
        downloaded_version="9.9.9",
        progress=1.0,
        downloaded_bytes=len(b"MZold"),
    )
    release = _release_payload("v9.9.10")
    _install_transport(
        monkeypatch,
        _release_handler(release, f"{EXE_SHA}  downloadkit_v9.9.10.exe\n"),
    )
    snap = updater.check_for_update()
    assert snap["status"] == "available"
    assert snap["latest_version"] == "9.9.10"
    assert snap["update_available"] is True
    assert snap["downloaded_path"] == ""
    assert snap["downloaded_version"] == ""
    assert snap["progress"] == 0.0
    assert snap["downloaded_bytes"] == 0
    assert snap["message"] == "发现新版本 v9.9.10（当前 v0.9.0）"


def test_check_for_update_reoffers_when_matching_cached_file_missing(monkeypatch, tmp_path):
    _use_fake_api(monkeypatch)
    updater._set_state(
        status="downloaded",
        update_available=True,
        latest_version="9.9.9",
        downloaded_path=str(tmp_path / "gone.exe"),
        downloaded_version="9.9.9",
        progress=1.0,
        downloaded_bytes=10,
    )
    _install_transport(monkeypatch, _release_handler(_release_payload("v9.9.9")))
    snap = updater.check_for_update()
    assert snap["status"] == "available"
    assert snap["downloaded_path"] == ""
    assert snap["downloaded_version"] == ""
    assert snap["progress"] == 0.0
    assert snap["downloaded_bytes"] == 0
    assert snap["message"] == "发现新版本 v9.9.9（当前 v0.9.0）"


@pytest.mark.parametrize("busy", ["checking", "downloading", "installing"])
def test_check_for_update_skips_when_busy(monkeypatch, busy):
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", API_URL)
    monkeypatch.setattr(
        updater, "fetch_latest_release", lambda **kw: pytest.fail("busy 状态不应发请求")
    )
    updater._set_state(status=busy, message="进行中", latest_version="1.0.0")
    snap = updater.check_for_update()
    assert snap["status"] == busy
    assert snap["message"] == "进行中"
    assert snap["latest_version"] == "1.0.0"


def test_check_for_update_forwards_config_proxy_to_release_and_checksum(monkeypatch):
    _use_fake_api(monkeypatch)
    config = {"proxy": {"mode": "manual", "update": "http://127.0.0.1:7890"}}
    seen_configs = []

    def fake_proxy(config=None):
        seen_configs.append(config)
        return "http://127.0.0.1:7890"

    monkeypatch.setattr(updater, "_proxy_for_update", fake_proxy)
    captured = []
    _install_transport(monkeypatch, _release_handler(_release_payload("v9.9.9")), captured)
    snap = updater.check_for_update(config=config, timeout=4.5)
    assert snap["status"] == "available"
    assert seen_configs == [config]
    assert len(captured) == 2  # release API + 校验文件
    assert all(item["proxy"] == "http://127.0.0.1:7890" for item in captured)
    assert captured[0]["timeout"] == 4.5
    assert captured[1]["timeout"] == 10.0


def test_check_for_update_reuses_fresh_cache_without_second_request(monkeypatch):
    _use_fake_api(monkeypatch)
    calls = []
    release = _release_payload("v9.9.9")

    def handler(request):
        calls.append(str(request.url))
        return _release_handler(release)(request)

    _install_transport(monkeypatch, handler)
    first = updater.check_for_update()
    second = updater.check_for_update()
    assert first["from_cache"] is False
    assert second["from_cache"] is True
    assert second["status"] == "available"
    assert second["asset_sha256"] == EXE_SHA
    assert len(calls) == 2  # 首次 release API + 校验和；第二次命中缓存不发请求


def test_check_for_update_force_skips_fresh_cache_but_respects_backoff(monkeypatch):
    _use_fake_api(monkeypatch)
    calls = []
    release = _release_payload("v9.9.9")

    def handler(request):
        calls.append(str(request.url))
        return _release_handler(release)(request)

    _install_transport(monkeypatch, handler)
    first = updater.check_for_update()
    second = updater.check_for_update(force=True)
    assert first["from_cache"] is False
    assert second["from_cache"] is False
    assert second["status"] == "available"
    assert len(calls) == 4  # 手动 force 重新请求 release + 校验和

    updater._RATE_LIMIT_UNTIL = time.time() + 60
    during_backoff = updater.check_for_update(force=True)
    assert during_backoff["from_cache"] is True
    assert during_backoff["retry_after"] > 0
    assert len(calls) == 4  # 退避期内即使 force 也不打更新源


def test_check_for_update_refetches_after_cache_ttl_expires(monkeypatch):
    _use_fake_api(monkeypatch)
    calls = []
    release = _release_payload("v9.9.9")

    def handler(request):
        calls.append(str(request.url))
        return _release_handler(release)(request)

    _install_transport(monkeypatch, handler)
    updater.check_for_update()
    updater._STATE["_cache_at"] = 0.0  # 模拟缓存过期
    second = updater.check_for_update()
    assert second["from_cache"] is False
    assert len(calls) == 4  # 第二次重新请求 release + 校验和


def test_check_for_update_429_uses_backoff_and_stale_cache_fallback(monkeypatch):
    _use_fake_api(monkeypatch)
    mode = {"value": "ok", "calls": 0}
    release = _release_payload("v9.9.9")

    def handler(request):
        mode["calls"] += 1
        if mode["value"] == "429":
            return httpx.Response(429, headers={"Retry-After": "42"}, json={"message": "rate limited"})
        if mode["value"] == "fail":
            raise AssertionError("退避期间不应再请求更新源")
        return _release_handler(release)(request)

    _install_transport(monkeypatch, handler)
    first = updater.check_for_update()
    assert first["from_cache"] is False
    updater._STATE["_cache_at"] = 0.0  # 让缓存过期，迫使下一次实际请求
    mode["value"] = "429"
    fallback = updater.check_for_update()
    assert fallback["status"] == "available"
    assert fallback["from_cache"] is True
    assert fallback["asset_sha256"] == EXE_SHA
    assert fallback["retry_after"] > 0
    calls_after_429 = mode["calls"]
    assert calls_after_429 == 3  # 1 次成功 release+checksum + 1 次 429 release

    mode["value"] = "fail"
    during_backoff = updater.check_for_update()
    assert during_backoff["from_cache"] is True
    assert during_backoff["status"] == "available"
    assert mode["calls"] == calls_after_429


def test_check_for_update_429_without_cache_errors_and_blocks_retry(monkeypatch):
    _use_fake_api(monkeypatch)
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(
                403,
                headers={"X-RateLimit-Reset": str(int(__import__("time").time()) + 120)},
                json={"message": "rate limited"},
            )
        raise AssertionError("退避期间不应再请求更新源")

    _install_transport(monkeypatch, handler)
    first = updater.check_for_update()
    assert first["status"] == "error"
    assert first["message"] == "更新源访问受限（可能是请求过频），请稍后再试"
    assert first["retry_after"] > 0
    assert first["from_cache"] is False
    second = updater.check_for_update()
    assert second["status"] == "error"
    assert second["retry_after"] > 0
    assert len(calls) == 1


def test_find_sha256_retries_transient_429_then_succeeds(monkeypatch):
    sleeps = []
    monkeypatch.setattr(updater, "_sleep_before_retry", sleeps.append)
    calls = []
    assets = [{"name": EXE_NAME + ".sha256", "url": CHECKSUM_URL}]

    def handler(request):
        calls.append(str(request.url))
        if len(calls) < 3:
            return httpx.Response(429, text="rate limited")
        return httpx.Response(200, text=f"{EXE_SHA}  {EXE_NAME}\n")

    _install_transport(monkeypatch, handler)
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == EXE_SHA
    assert len(calls) == 3
    assert sleeps == [0.25, 0.5]


def test_find_sha256_network_errors_retry_up_to_limit(monkeypatch):
    sleeps = []
    monkeypatch.setattr(updater, "_sleep_before_retry", sleeps.append)
    calls = []
    assets = [{"name": "SHA256SUMS.txt", "url": CHECKSUM_URL}]

    def handler(request):
        calls.append(str(request.url))
        raise httpx.ConnectError("offline", request=request)

    _install_transport(monkeypatch, handler)
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == ""
    assert len(calls) == updater.SHA256_FETCH_ATTEMPTS
    assert len(sleeps) == updater.SHA256_FETCH_ATTEMPTS - 1


def test_find_sha256_does_not_retry_404(monkeypatch):
    sleeps = []
    monkeypatch.setattr(updater, "_sleep_before_retry", sleeps.append)
    calls = []
    assets = [{"name": EXE_NAME + ".sha256", "url": CHECKSUM_URL}]

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(404, text="not found")

    _install_transport(monkeypatch, handler)
    assert updater._find_sha256_from_release_assets(assets, EXE_NAME) == ""
    assert len(calls) == 1
    assert sleeps == []


def test_check_for_update_reports_size_pe_when_sha_unavailable(monkeypatch):
    _use_fake_api(monkeypatch)
    release = _release_payload(
        "v9.9.9",
        assets=[{"name": EXE_NAME, "browser_download_url": EXE_URL, "size": 123}],
    )
    _install_transport(monkeypatch, _release_handler(release))
    snap = updater.check_for_update()
    assert snap["asset_sha256"] == ""
    assert snap["verification_mode"] == "size_pe"
    assert snap["asset_url"] == EXE_URL


# ------------------------------------------------------------------
# start_download
# ------------------------------------------------------------------


def test_start_download_frozen_spawns_worker_with_expected_args(monkeypatch, tmp_path):
    _FakeThread.instances.clear()
    monkeypatch.setattr(updater.threading, "Thread", _FakeThread)
    monkeypatch.setattr(
        updater, "_proxy_for_update", lambda config=None: "http://127.0.0.1:7890"
    )
    _set_frozen(monkeypatch, tmp_path / "app" / "DownloadKit.exe")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    updater._set_state(
        status="available",
        update_available=True,
        asset_name=EXE_NAME,
        asset_url=EXE_URL,
        asset_size=32,
        asset_sha256=EXE_SHA,
        latest_version="9.9.9",
    )
    updater._DOWNLOAD_CANCEL.set()  # start_download 必须清掉上一轮残留取消标记
    snap = updater.start_download()
    updates_dir = tmp_path / "localappdata" / "DownloadKit" / "updates"
    target = updates_dir / EXE_NAME
    part = updates_dir / (EXE_NAME + ".part")
    assert snap["status"] == "downloading"
    assert snap["progress"] == 0.0
    assert snap["downloaded_bytes"] == 0
    assert snap["downloaded_path"] == ""
    assert snap["downloaded_version"] == ""
    assert snap["error"] == ""
    assert snap["message"] == "正在下载新版本 v9.9.9…"
    assert snap["current_version"] == "0.9.0"
    assert snap["frozen"] is True
    assert snap["edition"] == "full"
    assert snap["can_self_update"] is True
    assert updater._DOWNLOAD_CANCEL.is_set() is False
    assert len(_FakeThread.instances) == 1
    thread = _FakeThread.instances[0]
    assert thread.started is True
    assert thread.daemon is True
    assert thread.name == "downloadkit-update"
    assert thread.target is updater._download_worker
    assert thread.args == (EXE_URL, target, part, 32, EXE_SHA, "http://127.0.0.1:7890")
    assert updater._DOWNLOAD_THREAD is thread
    assert not updates_dir.exists()  # 线程是假的：没有真实写盘


@pytest.mark.parametrize(
    ("asset_name", "expected_name"),
    [
        (EXE_NAME, EXE_NAME),
        ("DownloadKit.EXE", "DownloadKit.EXE"),
        ("../../evil.exe", "evil.exe"),
        (r"C:\temp\nested\DownloadKit.exe", "DownloadKit.exe"),
        ("payload.bin", "payload.bin.exe"),
        ("payload", "payload.exe"),
        ("", "downloadkit_v9.9.9.exe"),
        ("sub/dir/downloadkit_v9.9.9.exe", "downloadkit_v9.9.9.exe"),
    ],
)
def test_start_download_sanitizes_asset_name(
    monkeypatch, tmp_path, asset_name, expected_name
):
    _FakeThread.instances.clear()
    monkeypatch.setattr(updater.threading, "Thread", _FakeThread)
    _set_frozen(monkeypatch, tmp_path / "app" / "DownloadKit.exe")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    updater._set_state(
        status="available",
        update_available=True,
        asset_name=asset_name,
        asset_url=EXE_URL,
        asset_size=10,
        asset_sha256="",
        latest_version="9.9.9",
    )
    updater.start_download()
    updates_dir = tmp_path / "localappdata" / "DownloadKit" / "updates"
    assert len(_FakeThread.instances) == 1
    asset_url, target, part, size, sha, proxy = _FakeThread.instances[0].args
    assert asset_url == EXE_URL
    assert target == updates_dir / expected_name
    assert part == updates_dir / (expected_name + ".part")
    assert (size, sha, proxy) == (10, "", None)


def test_start_download_source_mode_refuses_without_side_effects(monkeypatch, tmp_path):
    _FakeThread.instances.clear()
    monkeypatch.setattr(updater.threading, "Thread", _FakeThread)
    monkeypatch.setattr(
        updater, "_proxy_for_update", lambda config=None: pytest.fail("不应解析代理")
    )
    updater._set_state(
        update_available=True,
        asset_url=EXE_URL,
        asset_name=EXE_NAME,
        latest_version="9.9.9",
    )
    with pytest.raises(UpdateError) as excinfo:
        updater.start_download()
    assert str(excinfo.value) == "源码运行模式不支持自动下载替换，请打开发布页手动下载"
    assert _FakeThread.instances == []
    assert updater._STATE["status"] == "idle"
    assert not (tmp_path / "localappdata").exists()


def test_start_download_rejects_while_installing(monkeypatch, tmp_path):
    _FakeThread.instances.clear()
    monkeypatch.setattr(updater.threading, "Thread", _FakeThread)
    _set_frozen(monkeypatch, tmp_path / "app" / "DownloadKit.exe")
    updater._set_state(status="installing")
    with pytest.raises(UpdateError) as excinfo:
        updater.start_download()
    assert str(excinfo.value) == "正在安装更新，请稍候"
    assert _FakeThread.instances == []


def test_start_download_while_already_downloading_returns_snapshot(monkeypatch, tmp_path):
    _FakeThread.instances.clear()
    monkeypatch.setattr(updater.threading, "Thread", _FakeThread)
    _set_frozen(monkeypatch, tmp_path / "app" / "DownloadKit.exe")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    updater._set_state(
        status="downloading",
        message="正在下载新版本 v9.9.9…",
        progress=0.4,
        downloaded_bytes=40,
        update_available=True,
        asset_url=EXE_URL,
        latest_version="9.9.9",
    )
    snap = updater.start_download()
    assert snap["status"] == "downloading"
    assert snap["progress"] == 0.4
    assert snap["downloaded_bytes"] == 40
    assert snap["message"] == "正在下载新版本 v9.9.9…"
    assert _FakeThread.instances == []
    assert updater._DOWNLOAD_THREAD is None


@pytest.mark.parametrize(
    ("check_result", "expected_message"),
    [
        (
            {"status": "up_to_date", "update_available": False},
            "当前没有可下载的新版本",
        ),
        (
            {
                "status": "error",
                "update_available": False,
                "error": "检查更新超时，请检查网络或代理设置",
            },
            "检查更新超时，请检查网络或代理设置",
        ),
    ],
)
def test_start_download_without_available_update_checks_and_maps_errors(
    monkeypatch, tmp_path, check_result, expected_message
):
    _FakeThread.instances.clear()
    monkeypatch.setattr(updater.threading, "Thread", _FakeThread)
    _set_frozen(monkeypatch, tmp_path / "app" / "DownloadKit.exe")
    calls = []

    def fake_check(timeout=10.0):
        calls.append(timeout)
        return dict(check_result)

    monkeypatch.setattr(updater, "check_for_update", fake_check)
    with pytest.raises(UpdateError) as excinfo:
        updater.start_download(timeout=2.5)
    assert str(excinfo.value) == expected_message
    assert calls == [2.5]
    assert _FakeThread.instances == []
    assert updater._STATE["status"] == "idle"


def test_start_download_raises_when_release_has_no_downloadable_exe_asset(
    monkeypatch, tmp_path
):
    _FakeThread.instances.clear()
    monkeypatch.setattr(updater.threading, "Thread", _FakeThread)
    _set_frozen(monkeypatch, tmp_path / "app" / "DownloadKit.exe")
    updater._set_state(
        status="available",
        update_available=True,
        asset_url="",
        asset_name="",
        latest_version="9.9.9",
    )
    check_calls = []

    def fake_check(timeout=10.0):
        check_calls.append(timeout)
        return {"status": "available", "update_available": True, "asset_url": ""}

    monkeypatch.setattr(updater, "check_for_update", fake_check)
    with pytest.raises(UpdateError) as excinfo:
        updater.start_download()
    assert str(excinfo.value) == "发布页没有提供可下载的 exe 安装包"
    assert check_calls == [10.0]
    assert _FakeThread.instances == []


# ------------------------------------------------------------------
# _download_worker / cancel_download
# ------------------------------------------------------------------


def _worker_paths(tmp_path: Path) -> tuple[Path, Path]:
    target = tmp_path / "localappdata" / "DownloadKit" / "updates" / EXE_NAME
    return target, target.with_name(target.name + ".part")


def test_download_worker_streams_to_disk_and_verifies(monkeypatch, tmp_path):
    payload = b"MZ" + b"\x90" * 4096 + b"tail"
    sha = hashlib.sha256(payload).hexdigest()
    target, part = _worker_paths(tmp_path)
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "1.2.3")
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(
            200, content=payload, headers={"content-length": str(len(payload))}
        )

    captured = []
    _install_transport(monkeypatch, handler, captured)
    updater._download_worker(
        EXE_URL, target, part, len(payload), sha, "http://127.0.0.1:7890"
    )
    state = updater._STATE
    assert state["status"] == "downloaded"
    assert state["progress"] == 1.0
    assert state["downloaded_bytes"] == len(payload)
    assert state["downloaded_path"] == str(target)
    assert state["downloaded_version"] == "9.9.9"
    assert state["asset_sha256"] == sha
    assert state["error"] == ""
    assert "新版本已下载" in state["message"]
    assert "重启并更新" in state["message"]
    assert target.read_bytes() == payload
    assert not part.exists()
    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert str(requests[0].url) == EXE_URL
    assert requests[0].headers["user-agent"] == "DownloadKit-Updater/1.2.3"
    timeout = captured[0]["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.read == updater.DOWNLOAD_READ_TIMEOUT
    assert timeout.connect == updater.DOWNLOAD_CONNECT_TIMEOUT
    assert captured[0]["proxy"] == "http://127.0.0.1:7890"


def test_download_worker_without_hash_accepts_mz_and_reports_no_hash(monkeypatch, tmp_path):
    payload = b"MZ" + b"payload-bytes"
    target, part = _worker_paths(tmp_path)
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    captured = []
    _install_transport(
        monkeypatch,
        lambda req: httpx.Response(
            200, content=payload, headers={"content-length": str(len(payload))}
        ),
        captured,
    )
    updater._download_worker(EXE_URL, target, part, 0, "", None)
    state = updater._STATE
    assert state["status"] == "downloaded"
    assert state["asset_sha256"] == ""
    assert updater.get_status_snapshot()["verification_mode"] == "size_pe"
    assert state["downloaded_bytes"] == len(payload)
    assert state["progress"] == 1.0
    assert target.read_bytes() == payload
    assert not part.exists()
    assert captured[0]["proxy"] is None


def test_download_worker_accepts_uppercase_expected_sha(monkeypatch, tmp_path):
    payload = b"MZ" + b"uppercase-sha"
    sha = hashlib.sha256(payload).hexdigest()
    target, part = _worker_paths(tmp_path)
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    _install_transport(monkeypatch, lambda req: httpx.Response(200, content=payload))
    updater._download_worker(EXE_URL, target, part, len(payload), sha.upper(), None)
    assert updater._STATE["status"] == "downloaded"
    assert updater._STATE["asset_sha256"] == sha.upper()
    assert target.read_bytes() == payload


def test_download_worker_rejects_size_mismatch_and_cleans_part(monkeypatch, tmp_path):
    payload = b"MZ" + b"x" * 20
    target, part = _worker_paths(tmp_path)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"OLD-VERSION")
    part.write_bytes(b"stale-part")
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    _install_transport(monkeypatch, lambda req: httpx.Response(200, content=payload))
    updater._download_worker(EXE_URL, target, part, len(payload) + 7, "", None)
    state = updater._STATE
    assert state["status"] == "error"
    assert state["error"] == state["message"]
    assert "更新包大小不一致" in state["error"]
    assert "已取消安装" in state["error"]
    assert not part.exists()
    assert target.read_bytes() == b"OLD-VERSION"
    assert state["downloaded_path"] == ""
    assert state["downloaded_version"] == ""


def test_download_worker_rejects_sha_mismatch_and_preserves_existing_target(
    monkeypatch, tmp_path
):
    payload = b"MZ" + b"y" * 100
    target, part = _worker_paths(tmp_path)
    target.parent.mkdir(parents=True)
    target.write_bytes(b"OLD-VERSION")
    wrong_sha = hashlib.sha256(b"other-content").hexdigest()
    assert wrong_sha != hashlib.sha256(payload).hexdigest()
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    _install_transport(monkeypatch, lambda req: httpx.Response(200, content=payload))
    updater._download_worker(EXE_URL, target, part, len(payload), wrong_sha, None)
    state = updater._STATE
    assert state["status"] == "error"
    assert state["error"] == "更新包校验失败（SHA256 不匹配），已删除下载文件"
    assert state["message"] == state["error"]
    assert not part.exists()
    assert target.read_bytes() == b"OLD-VERSION"
    assert state["downloaded_path"] == ""
    assert state["downloaded_version"] == ""
    assert state["progress"] != 1.0


@pytest.mark.parametrize("payload", [b"PK\x03\x04not-a-pe", b"M", b""])
def test_download_worker_rejects_non_pe_payload(monkeypatch, tmp_path, payload):
    sha = hashlib.sha256(payload).hexdigest()
    target, part = _worker_paths(tmp_path)
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    _install_transport(monkeypatch, lambda req: httpx.Response(200, content=payload))
    updater._download_worker(EXE_URL, target, part, len(payload), sha, None)
    state = updater._STATE
    assert state["status"] == "error"
    assert state["error"] == "下载的更新包不是有效的 Windows 程序，已删除"
    assert state["message"] == state["error"]
    assert not part.exists()
    assert not target.exists()
    assert state["downloaded_path"] == ""


@pytest.mark.parametrize("status", [404, 500, 503])
def test_download_worker_maps_http_error_and_cleans_stale_part(
    monkeypatch, tmp_path, status
):
    target, part = _worker_paths(tmp_path)
    target.parent.mkdir(parents=True)
    part.write_bytes(b"stale-part")
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    _install_transport(monkeypatch, lambda req, s=status: httpx.Response(s, content=b"nope"))
    updater._download_worker(EXE_URL, target, part, 100, "", None)
    state = updater._STATE
    assert state["status"] == "error"
    assert state["error"] == f"下载更新失败（HTTP {status}）"
    assert state["message"] == state["error"]
    assert not part.exists()
    assert not target.exists()


def test_download_worker_cleans_part_on_stream_failure(monkeypatch, tmp_path):
    payload = b"MZ" + b"z" * 10
    target, part = _worker_paths(tmp_path)
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")

    def handler(request):
        def gen():
            yield payload[:6]
            raise httpx.ReadError("connection dropped", request=request)

        return httpx.Response(
            200, content=gen(), headers={"content-length": str(len(payload))}
        )

    _install_transport(monkeypatch, handler)
    updater._download_worker(
        EXE_URL, target, part, len(payload), hashlib.sha256(payload).hexdigest(), None
    )
    state = updater._STATE
    assert state["status"] == "error"
    assert state["error"].startswith("下载更新失败：")
    assert "connection dropped" in state["error"]
    assert state["message"] == state["error"]
    assert not part.exists()
    assert not target.exists()


def test_download_worker_cancel_mid_stream_cleans_part_and_returns_available(
    monkeypatch, tmp_path
):
    payload = b"MZ" + bytes(range(40))
    target, part = _worker_paths(tmp_path)
    updater._set_state(status="downloading", latest_version="9.9.9")
    monkeypatch.setattr(updater, "DOWNLOAD_CHUNK_SIZE", 8)
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    cancel = updater._DOWNLOAD_CANCEL
    pulled = []

    def handler(request):
        def gen():
            yield payload[:8]
            pulled.append("after-first-chunk")
            cancel.set()
            yield payload[8:16]
            pulled.append("after-second-chunk")
            yield payload[16:]

        return httpx.Response(
            200, content=gen(), headers={"content-length": str(len(payload))}
        )

    _install_transport(monkeypatch, handler)
    updater._download_worker(
        EXE_URL, target, part, len(payload), hashlib.sha256(payload).hexdigest(), None
    )
    state = updater._STATE
    assert state["status"] == "available"
    assert state["progress"] == 0.0
    assert state["downloaded_bytes"] == 0
    assert state["message"] == "已取消下载"
    assert state["error"] == ""
    assert state["downloaded_path"] == ""
    assert cancel.is_set() is True
    assert not target.exists()
    assert not part.exists()
    assert pulled == ["after-first-chunk"]


def test_download_worker_cancel_after_stream_without_chunks(monkeypatch, tmp_path):
    target, part = _worker_paths(tmp_path)
    updater._set_state(status="downloading", latest_version="9.9.9")
    updater._DOWNLOAD_CANCEL.set()
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    _install_transport(
        monkeypatch,
        lambda req: httpx.Response(200, content=b"", headers={"content-length": "0"}),
    )
    updater._download_worker(EXE_URL, target, part, 0, "", None)
    state = updater._STATE
    assert state["status"] == "available"
    assert state["progress"] == 0.0
    assert state["downloaded_bytes"] == 0
    assert state["message"] == "已取消下载"
    assert state["error"] == ""
    assert not target.exists()
    assert not part.exists()


def test_cancel_download_sets_event_only_while_downloading(monkeypatch):
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    updater._set_state(status="downloading", message="正在下载新版本 v9.9.9…")
    snap = updater.cancel_download()
    assert updater._DOWNLOAD_CANCEL.is_set() is True
    assert snap["status"] == "downloading"
    assert snap["message"] == "正在取消下载…"
    updater._DOWNLOAD_CANCEL.clear()
    updater._set_state(status="idle", message="空闲")
    snap = updater.cancel_download()
    assert updater._DOWNLOAD_CANCEL.is_set() is False
    assert snap["status"] == "idle"
    assert snap["message"] == "空闲"


def test_wait_download_joins_current_thread_and_returns_snapshot(monkeypatch):
    joined = []

    class _Thread:
        def join(self, timeout=None):
            joined.append(timeout)

    monkeypatch.setattr(updater, "_DOWNLOAD_THREAD", _Thread())
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    snap = updater.wait_download(timeout=0.25)
    assert joined == [0.25]
    assert snap["status"] == "idle"
    monkeypatch.setattr(updater, "_DOWNLOAD_THREAD", None)
    assert updater.wait_download(timeout=0.25)["status"] == "idle"
    assert joined == [0.25]


# ------------------------------------------------------------------
# 状态快照 / reset_state_for_tests / open_release_page
# ------------------------------------------------------------------


def test_status_snapshot_reports_runtime_fields_and_is_a_copy(monkeypatch, tmp_path):
    _set_frozen(monkeypatch, tmp_path / "dist" / "DownloadKit.exe")
    (tmp_path / "dist").mkdir(parents=True, exist_ok=True)
    (tmp_path / "dist" / "BUILD_INFO.json").write_text(
        json.dumps({"version": "2.3.4", "edition": "full"}), encoding="utf-8"
    )
    updater._set_state(status="available", update_available=True, asset_url=EXE_URL)
    snap = updater.get_status_snapshot()
    assert snap["current_version"] == "2.3.4"
    assert snap["frozen"] is True
    assert snap["edition"] == "full"
    assert snap["can_self_update"] is True
    snap["status"] = "tampered"
    snap["latest_version"] = "hacked"
    assert updater._STATE["status"] == "available"
    assert updater._STATE["latest_version"] == ""


def test_can_self_update_requires_available_url_and_frozen(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    updater._set_state(update_available=True, asset_url=EXE_URL)
    assert updater.get_status_snapshot()["can_self_update"] is False
    _set_frozen(monkeypatch, tmp_path / "dist" / "DownloadKit.exe")
    assert updater.get_status_snapshot()["can_self_update"] is True
    updater._set_state(asset_url="")
    assert updater.get_status_snapshot()["can_self_update"] is False
    updater._set_state(asset_url=EXE_URL, update_available=False)
    assert updater.get_status_snapshot()["can_self_update"] is False


@pytest.mark.parametrize(
    ("update_available", "expected_status"),
    [(True, "available"), (False, "idle")],
)
def test_snapshot_detects_deleted_download_cache(
    monkeypatch, tmp_path, update_available, expected_status
):
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    updater._set_state(
        status="downloaded",
        update_available=update_available,
        asset_url=EXE_URL if update_available else "",
        downloaded_path=str(tmp_path / "gone.exe"),
        downloaded_version="9.9.9",
        progress=1.0,
        downloaded_bytes=123,
        message="新版本已下载，点击「重启并更新」完成升级",
    )
    snap = updater.get_status_snapshot()
    assert snap["status"] == expected_status
    assert snap["downloaded_path"] == ""
    assert snap["downloaded_version"] == ""
    assert snap["progress"] == 0.0
    assert snap["downloaded_bytes"] == 0
    assert snap["message"] == "更新缓存文件不存在，请重新下载"
    assert snap["can_self_update"] is False
    assert updater._STATE["status"] == expected_status
    assert updater._STATE["downloaded_path"] == ""


def test_snapshot_keeps_downloaded_state_while_cache_exists(monkeypatch, tmp_path):
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    cache = tmp_path / "cached.exe"
    cache.write_bytes(b"MZcache")
    updater._set_state(
        status="downloaded",
        downloaded_path=str(cache),
        downloaded_version="9.9.9",
        progress=1.0,
        downloaded_bytes=7,
        update_available=True,
        asset_url=EXE_URL,
        message="新版本已下载，点击「重启并更新」完成升级",
    )
    snap = updater.get_status_snapshot()
    assert snap["status"] == "downloaded"
    assert snap["downloaded_path"] == str(cache)
    assert snap["downloaded_version"] == "9.9.9"
    assert snap["progress"] == 1.0
    assert snap["downloaded_bytes"] == 7
    assert snap["message"] == "新版本已下载，点击「重启并更新」完成升级"


def test_reset_state_for_tests_clears_runtime_fields_and_cancel_event(monkeypatch):
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    updater._STATE.update(
        {
            "status": "downloading",
            "current_version": "stale",
            "latest_version": "9.9.9",
            "release_name": "x",
            "release_notes": "notes",
            "release_url": "https://bad.example.test",
            "published_at": "2026-12-20T00:00:00Z",
            "asset_name": "a.exe",
            "asset_url": "https://bad.example.test/a.exe",
            "asset_size": 123,
            "asset_sha256": "f" * 64,
            "verification_mode": "sha256",
            "downloaded_path": "C:/x/a.exe",
            "downloaded_version": "9.9.9",
            "downloaded_bytes": 5,
            "progress": 0.5,
            "update_available": True,
            "can_self_update": True,
            "frozen": True,
            "edition": "lite",
            "error": "err",
            "message": "msg",
            "last_checked": 123.0,
        }
    )
    updater._DOWNLOAD_CANCEL.set()
    updater.reset_state_for_tests()
    snap = updater.get_status_snapshot()
    expected = {
        "status": "idle",
        "latest_version": "",
        "release_name": "",
        "release_notes": "",
        "release_url": updater.DEFAULT_RELEASE_PAGE,
        "published_at": "",
        "asset_name": "",
        "asset_url": "",
        "asset_size": 0,
        "asset_sha256": "",
        "verification_mode": "",
        "downloaded_path": "",
        "downloaded_version": "",
        "downloaded_bytes": 0,
        "progress": 0.0,
        "update_available": False,
        "can_self_update": False,
        "error": "",
        "message": "",
        "last_checked": 0.0,
    }
    for key, value in expected.items():
        assert snap[key] == value, key
    assert snap["current_version"] == "0.9.0"
    assert snap["frozen"] is False
    assert snap["edition"] == "full"
    assert updater._DOWNLOAD_CANCEL.is_set() is False
    assert updater._STATE["_cache_at"] == 0.0
    assert updater._STATE["_cached_fields"] == {}
    assert updater._RATE_LIMIT_UNTIL == 0.0


def test_reset_state_for_tests_uses_release_page_env(monkeypatch):
    monkeypatch.setenv("DOWNLOADKIT_RELEASE_PAGE", "https://releases.example.test/latest")
    updater._set_state(status="error", release_url="https://bad.example.test")
    updater.reset_state_for_tests()
    assert updater._STATE["status"] == "idle"
    assert updater._STATE["release_url"] == "https://releases.example.test/latest"


def test_open_release_page_uses_state_url_then_explicit_url(monkeypatch):
    opened = []
    monkeypatch.setattr(updater.webbrowser, "open", lambda url: opened.append(url) or True)
    updater._set_state(release_url="https://updates.example.test/releases/tag/v9.9.9")
    assert updater.open_release_page() == {
        "ok": True,
        "url": "https://updates.example.test/releases/tag/v9.9.9",
        "message": "已打开新版本发布页",
    }
    assert opened == ["https://updates.example.test/releases/tag/v9.9.9"]
    result = updater.open_release_page("https://explicit.example.test/release")
    assert result["ok"] is True
    assert result["url"] == "https://explicit.example.test/release"
    assert opened[-1] == "https://explicit.example.test/release"


def test_open_release_page_falls_back_to_default_page_when_browser_refuses(monkeypatch):
    monkeypatch.setattr(updater.webbrowser, "open", lambda url: False)
    updater._set_state(release_url="")
    result = updater.open_release_page()
    assert result["ok"] is False
    assert result["url"] == updater.DEFAULT_RELEASE_PAGE
    assert "无法自动打开浏览器" in result["message"]
    assert updater.DEFAULT_RELEASE_PAGE in result["message"]


def test_open_release_page_handles_browser_exception(monkeypatch):
    def boom(url):
        raise RuntimeError("no browser")

    monkeypatch.setattr(updater.webbrowser, "open", boom)
    target = "https://explicit.example.test/release"
    result = updater.open_release_page(target)
    assert result["ok"] is False
    assert result["url"] == target
    assert "无法自动打开浏览器" in result["message"]
    assert target in result["message"]


# ------------------------------------------------------------------
# PowerShell 替换脚本 / install_update
# ------------------------------------------------------------------


def test_ps_quote_escapes_single_quotes_and_keeps_backslashes():
    assert updater._ps_quote(r"C:\Program Files\DownloadKit\DownloadKit.exe") == (
        r"'C:\Program Files\DownloadKit\DownloadKit.exe'"
    )
    assert updater._ps_quote(r"C:\O'Brien\it's.exe") == r"'C:\O''Brien\it''s.exe'"


def test_build_apply_script_contains_wait_backup_retry_and_rollback():
    exe = r"C:\Users\Alice\AppData\Local\Programs\DownloadKit\DownloadKit.exe"
    new = r"C:\Users\Alice\AppData\Local\DownloadKit\updates\downloadkit_v9.9.9.exe"
    script = updater.build_apply_script(exe, new, 4321)
    lines = script.splitlines()
    assert script.endswith("\n")
    assert lines[0] == "$ErrorActionPreference = 'SilentlyContinue'"
    assert "$oldPid = 4321" in lines
    # 等待旧进程退出（带 30 秒超时，避免无限挂起），额外留出文件句柄释放时间
    assert "try { Wait-Process -Id $oldPid -Timeout 30 -ErrorAction SilentlyContinue } catch {}" in lines
    assert "Start-Sleep -Milliseconds 800" in lines
    assert f"$exe = '{exe}'" in lines
    assert f"$new = '{new}'" in lines
    assert '$backup = "$exe.old"' in lines
    # 顺序：等旧进程 -> 备份旧 exe 为 .old -> 尝试替换
    idx_wait = script.index("Wait-Process -Id $oldPid")
    idx_backup = script.index("Copy-Item -LiteralPath $exe -Destination $backup")
    idx_replace = script.index("Copy-Item -LiteralPath $new -Destination $exe")
    assert idx_wait < idx_backup < idx_replace
    # 备份旧版：存在才复制，且备份失败不致命
    assert (
        "if (Test-Path -LiteralPath $exe) { Copy-Item -LiteralPath $exe -Destination $backup -Force -ErrorAction SilentlyContinue }"
        in lines
    )
    # 替换失败重试保护：最多 20 次、每次失败等 700ms，只有 Copy-Item 成功才 break
    assert "for ($i = 0; $i -lt 20; $i++) {" in lines
    assert "    Copy-Item -LiteralPath $new -Destination $exe -Force -ErrorAction Stop" in lines
    assert "  } catch { Start-Sleep -Milliseconds 700 }" in lines
    assert "    $ok = $true" in lines
    assert "    break" in lines
    # 成功分支：删更新包、启动新 exe、exit 0
    success_start = script.index("if ($ok) {")
    rollback_cond = "if (-not (Test-Path -LiteralPath $exe) -and (Test-Path -LiteralPath $backup)) {"
    rollback_start = script.index(rollback_cond)
    assert success_start < rollback_start
    success_block = script[success_start:rollback_start]
    assert "  Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue" in success_block
    assert "  Start-Process -FilePath $exe" in success_block
    assert "  exit 0" in success_block
    # 回退分支：仅当当前 exe 丢失且 .old 还在时用 .old 恢复并启动
    rollback_block = script[rollback_start:]
    assert "  Copy-Item -LiteralPath $backup -Destination $exe -Force -ErrorAction SilentlyContinue" in rollback_block
    assert "  Start-Process -FilePath $exe" in rollback_block
    assert rollback_block.rstrip().endswith("exit 1")
    # 失败时不能删除唯一备份
    assert "Remove-Item -LiteralPath $backup" not in script


def test_build_apply_script_escapes_paths_with_single_quotes():
    exe = r"C:\Users\O'Brien\DownloadKit\DownloadKit.exe"
    new = r"C:\Users\O'Brien\AppData\Local\DownloadKit\updates\new.exe"
    script = updater.build_apply_script(exe, new, 7)
    assert "$oldPid = 7" in script.splitlines()
    assert r"$exe = 'C:\Users\O''Brien\DownloadKit\DownloadKit.exe'" in script.splitlines()
    assert (
        r"$new = 'C:\Users\O''Brien\AppData\Local\DownloadKit\updates\new.exe'"
        in script.splitlines()
    )


def _prepare_install(
    monkeypatch,
    tmp_path: Path,
    payload: bytes | None = None,
    *,
    sha: str | None = None,
    current_name: str = "DownloadKit.exe",
):
    payload = payload if payload is not None else b"MZ" + b"new-exe-bytes"
    app_dir = tmp_path / "app"
    app_dir.mkdir(parents=True, exist_ok=True)
    current_exe = app_dir / current_name
    current_exe.write_bytes(b"MZ-old")
    _set_frozen(monkeypatch, current_exe)
    updates_dir = tmp_path / "localappdata" / "DownloadKit" / "updates"
    updates_dir.mkdir(parents=True, exist_ok=True)
    new_path = updates_dir / EXE_NAME
    new_path.write_bytes(payload)
    actual_sha = hashlib.sha256(payload).hexdigest()
    updater._set_state(
        status="downloaded",
        downloaded_path=str(new_path),
        downloaded_version="9.9.9",
        latest_version="9.9.9",
        asset_sha256=actual_sha if sha is None else sha,
        update_available=True,
        asset_url=EXE_URL,
        progress=1.0,
        downloaded_bytes=len(payload),
        message="新版本已下载，点击「重启并更新」完成升级",
    )
    return current_exe, new_path, actual_sha


def test_install_update_frozen_writes_script_and_launches_powershell(monkeypatch, tmp_path):
    current_exe, new_path, _ = _prepare_install(monkeypatch, tmp_path)
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    result = updater.install_update()
    updates_dir = tmp_path / "localappdata" / "DownloadKit" / "updates"
    script_path = updates_dir / f"apply_update_{os.getpid()}.ps1"
    assert result["ok"] is True
    assert result["script_path"] == str(script_path)
    assert result["status"] == "installing"
    assert result["message"] == "正在替换程序并重启…"
    assert result["error"] == ""
    assert result["downloaded_path"] == str(new_path)
    # 脚本落盘：UTF-8 BOM + CRLF，内容与 build_apply_script 一致
    raw = script_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    body = raw[3:]
    assert b"\r\n" in body
    assert body.count(b"\n") == body.count(b"\r\n")
    text = raw.decode("utf-8-sig")
    expected = updater.build_apply_script(
        str(current_exe.resolve()), str(new_path.resolve()), os.getpid(),
        version="9.9.9",
    )
    assert text.replace("\r\n", "\n") == expected
    assert '$backup = "$exe.old"' in text
    assert f"$exe = '{current_exe.resolve()}'" in text
    assert f"$new = '{new_path.resolve()}'" in text
    assert f"$oldPid = {os.getpid()}" in text
    # 只 mock 启动 PowerShell；脚本绝不能在测试里真正执行
    assert len(_FakePopen.calls) == 1
    proc = _FakePopen.calls[0]
    assert proc.args == [
        "powershell.exe",
        "-NoProfile",
        "-ExecutionPolicy",
        "Bypass",
        "-WindowStyle",
        "Hidden",
        "-File",
        str(script_path),
    ]
    assert proc.kwargs["cwd"] == str(updates_dir)
    assert proc.kwargs["close_fds"] is True
    assert proc.kwargs["creationflags"] == (
        subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    )
    # 当前 exe 与更新包都未被测试触碰
    assert current_exe.read_bytes() == b"MZ-old"
    assert new_path.read_bytes().startswith(b"MZ")


def test_install_update_accepts_explicit_downloaded_path(monkeypatch, tmp_path):
    _, new_path, sha = _prepare_install(monkeypatch, tmp_path)
    updater._set_state(downloaded_path="", asset_sha256=sha)
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    result = updater.install_update(str(new_path))
    assert result["ok"] is True
    assert len(_FakePopen.calls) == 1
    script_text = Path(result["script_path"]).read_text(encoding="utf-8-sig")
    assert f"$new = '{new_path.resolve()}'" in script_text
    assert "$backup = \"$exe.old\"" in script_text


def test_install_update_while_installing_returns_snapshot_without_relaunch(
    monkeypatch, tmp_path
):
    _prepare_install(monkeypatch, tmp_path)
    updater._set_state(status="installing", message="正在替换程序并重启…")
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    result = updater.install_update()
    assert result["status"] == "installing"
    assert result["message"] == "正在替换程序并重启…"
    assert "ok" not in result
    assert "script_path" not in result
    assert _FakePopen.calls == []
    script_path = (
        tmp_path
        / "localappdata"
        / "DownloadKit"
        / "updates"
        / f"apply_update_{os.getpid()}.ps1"
    )
    assert not script_path.exists()


def test_install_update_source_mode_refuses(monkeypatch, tmp_path):
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    new_path = tmp_path / "new.exe"
    new_path.write_bytes(b"MZnew")
    updater._set_state(downloaded_path=str(new_path), asset_sha256="")
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert str(excinfo.value) == "源码运行模式不支持自动替换，请打开发布页手动下载"
    assert _FakePopen.calls == []
    assert not (tmp_path / "localappdata" / "DownloadKit" / "updates").exists()
    assert new_path.read_bytes() == b"MZnew"


def test_install_update_missing_package_raises(monkeypatch, tmp_path):
    _set_frozen(monkeypatch, tmp_path / "app" / "DownloadKit.exe")
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert str(excinfo.value) == "更新包尚未下载或文件已丢失，请重新下载"
    updater._set_state(downloaded_path=str(tmp_path / "gone.exe"))
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert str(excinfo.value) == "更新包尚未下载或文件已丢失，请重新下载"
    assert _FakePopen.calls == []
    assert not (tmp_path / "localappdata").exists()


def test_install_update_refuses_replacing_current_exe_with_itself(monkeypatch, tmp_path):
    app_dir = tmp_path / "app"
    app_dir.mkdir()
    current = app_dir / "DownloadKit.exe"
    current.write_bytes(b"MZ-same")
    _set_frozen(monkeypatch, current)
    updater._set_state(
        status="downloaded",
        downloaded_path=str(current),
        asset_sha256=hashlib.sha256(b"MZ-same").hexdigest(),
    )
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert str(excinfo.value) == "更新包路径与当前程序相同，无法替换"
    assert _FakePopen.calls == []
    assert current.read_bytes() == b"MZ-same"
    assert not (tmp_path / "localappdata").exists()


def test_install_update_rejects_sha_mismatch(monkeypatch, tmp_path):
    current_exe, new_path, _ = _prepare_install(monkeypatch, tmp_path)
    wrong_sha = "0" * 64 if hashlib.sha256(new_path.read_bytes()).hexdigest() != "0" * 64 else "1" * 64
    updater._set_state(asset_sha256=wrong_sha)
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert str(excinfo.value) == "更新包校验失败，请重新下载"
    assert _FakePopen.calls == []
    updates_dir = tmp_path / "localappdata" / "DownloadKit" / "updates"
    assert not list(updates_dir.glob("apply_update_*.ps1"))
    assert current_exe.read_bytes() == b"MZ-old"
    assert new_path.read_bytes().startswith(b"MZ")
    assert updater._STATE["status"] == "downloaded"


def test_install_update_rejects_size_mismatch(monkeypatch, tmp_path):
    current_exe, new_path, _ = _prepare_install(monkeypatch, tmp_path)
    updater._set_state(asset_size=new_path.stat().st_size + 1)
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert str(excinfo.value) == "更新包大小不一致，请重新下载"
    assert _FakePopen.calls == []
    updates_dir = tmp_path / "localappdata" / "DownloadKit" / "updates"
    assert not list(updates_dir.glob("apply_update_*.ps1"))
    assert current_exe.read_bytes() == b"MZ-old"
    assert updater._STATE["status"] == "downloaded"


def test_install_update_rejects_non_pe_package(monkeypatch, tmp_path):
    current_exe, new_path, _ = _prepare_install(
        monkeypatch, tmp_path, payload=b"PK\x03\x04not-pe"
    )
    _FakePopen.calls.clear()
    monkeypatch.setattr(updater.subprocess, "Popen", _FakePopen)
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert str(excinfo.value) == "更新包不是有效的 Windows 程序"
    assert _FakePopen.calls == []
    updates_dir = tmp_path / "localappdata" / "DownloadKit" / "updates"
    assert not list(updates_dir.glob("apply_update_*.ps1"))
    assert current_exe.read_bytes() == b"MZ-old"
    assert new_path.read_bytes() == b"PK\x03\x04not-pe"
    assert updater._STATE["status"] == "downloaded"


def test_install_update_reports_launch_failure(monkeypatch, tmp_path):
    current_exe, new_path, _ = _prepare_install(monkeypatch, tmp_path)

    def boom(args, **kwargs):
        raise OSError("拒绝访问")

    monkeypatch.setattr(updater.subprocess, "Popen", boom)
    with pytest.raises(UpdateError) as excinfo:
        updater.install_update()
    assert "启动更新程序失败：" in str(excinfo.value)
    assert "拒绝访问" in str(excinfo.value)
    assert isinstance(excinfo.value.__cause__, OSError)
    assert updater._STATE["status"] == "downloaded"
    assert updater._STATE["error"] == ""
    assert current_exe.read_bytes() == b"MZ-old"
    assert new_path.read_bytes().startswith(b"MZ")


def test_build_apply_script_updates_build_info_version():
    """修复回归：替换脚本必须同步写 BUILD_INFO.json 的 version，
    否则打包态版本号永远停在旧版、反复提示更新。"""
    exe = r"C:\Program Files\DownloadKit\DownloadKit.exe"
    new = r"C:\Users\Alice\AppData\Local\DownloadKit\updates\new.exe"
    script = updater.build_apply_script(exe, new, 99, version="0.9.1")
    assert "BUILD_INFO.json" in script
    assert "$info.version = '0.9.1'" in script
    assert "ConvertFrom-Json" in script
    # 成功块里、启动新 exe 之前更新版本号
    success_start = script.index("if ($ok) {")
    rollback_start = script.index(
        "if (-not (Test-Path -LiteralPath $exe) -and (Test-Path -LiteralPath $backup)) {")
    success_block = script[success_start:rollback_start]
    assert success_block.index("$info.version") < success_block.index("Start-Process -FilePath $exe")


def test_build_apply_script_without_version_unchanged():
    """不传 version 时保持旧行为（测试/源码态兼容）。"""
    exe = r"C:\Program Files\DownloadKit\DownloadKit.exe"
    new = r"C:\Users\Alice\Downloads\new.exe"
    script = updater.build_apply_script(exe, new, 99)
    assert "BUILD_INFO.json" not in script


def test_status_snapshot_keeps_frozen_when_cache_file_missing(monkeypatch, tmp_path):
    """回归：删了更新缓存后那次快照不能把 frozen 误报成 False。"""
    exe = tmp_path / "DownloadKit.exe"
    exe.write_bytes(b"MZ")
    _set_frozen(monkeypatch, exe)
    missing = tmp_path / "gone.exe"
    updater._set_state(
        status="downloaded", update_available=True,
        asset_url=EXE_URL, downloaded_path=str(missing),
    )
    snap = updater.get_status_snapshot()
    assert snap["frozen"] is True
    assert snap["status"] == "available"
    assert snap["can_self_update"] is True
