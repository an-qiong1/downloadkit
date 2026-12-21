# -*- coding: utf-8 -*-
"""M4 /api/tools/ffmpeg/* 路由契约测试。

全部隔离在 tmp_path / 内存假配置里：
- 不读写真实用户配置，不写真实工具目录；
- 不启动真实后台下载线程、不触网（_http_client 默认直接拒绝）；
- 文件选择框路由通过 monkeypatch subprocess.run 模拟，绝不弹真实对话框或调用 PowerShell。
"""
from __future__ import annotations

import copy
import subprocess
import sys
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from downloadkit import ffmpeg_manager as fm
from downloadkit.routes import tools as tools_routes

STATUS_URL = "/api/tools/ffmpeg/status"
DOWNLOAD_URL = "/api/tools/ffmpeg/download"
CANCEL_URL = "/api/tools/ffmpeg/cancel"
SELECT_URL = "/api/tools/ffmpeg/select"
PICK_URL = "/api/tools/ffmpeg/pick"


def _forbidden_http(*args, **kwargs):
    raise AssertionError("路由测试禁止真实网络访问")


@pytest.fixture(autouse=True)
def route_env(monkeypatch, tmp_path):
    bundle = tmp_path / "app"
    bundle.mkdir()
    system_bin = tmp_path / "system-bin"
    system_bin.mkdir()
    tools = tmp_path / "tools"
    env = SimpleNamespace(
        tmp_path=tmp_path,
        tools=tools,
        bundle=bundle,
        system_bin=system_bin,
        config={"general": {}},
        saved=[],
    )

    def fake_load():
        return copy.deepcopy(env.config)

    def fake_save(payload):
        env.saved.append(copy.deepcopy(payload))
        for section, values in payload.items():
            if isinstance(values, dict):
                env.config.setdefault(section, {}).update(copy.deepcopy(values))
            else:
                env.config[section] = copy.deepcopy(values)

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(bundle / "DownloadKit.exe"))
    monkeypatch.setenv("PATH", str(system_bin))
    monkeypatch.setenv("DOWNLOADKIT_TOOLS_DIR", str(tools))
    for var in (
        "DOWNLOADKIT_FFMPEG_ZIP_URL",
        "DOWNLOADKIT_FFMPEG_SHA256_URL",
        "DOWNLOADKIT_FFMPEG_ALLOW_NONWIN",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(fm, "load_config", fake_load)
    monkeypatch.setattr(fm, "save_config", fake_save)
    monkeypatch.setattr(fm, "_proxy_for_tools", lambda: None)
    monkeypatch.setattr(fm, "_http_client", _forbidden_http)
    monkeypatch.setattr(fm, "_THREAD", None, raising=False)

    fm.reset_state_for_tests()
    yield env
    fm.reset_state_for_tests()


@pytest.fixture
def client(route_env):
    app = FastAPI()
    app.include_router(tools_routes.router)
    with TestClient(app) as test_client:
        yield test_client


def _write_exe(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"MZ" + b"\x00" * 2048)


def _raising(exc):
    def boom(*args, **kwargs):
        raise exc

    return boom


def test_tools_router_registers_expected_endpoints():
    methods_by_path = {
        route.path: set(getattr(route, "methods", None) or ())
        for route in tools_routes.router.routes
    }
    assert methods_by_path[STATUS_URL] == {"GET"}
    for path in (DOWNLOAD_URL, CANCEL_URL, SELECT_URL, PICK_URL):
        assert methods_by_path[path] == {"POST"}


# ──────────────────────────────────────────────────────────────────────
# /status
# ──────────────────────────────────────────────────────────────────────


def test_status_route_returns_real_manager_payload(client, route_env):
    resp = client.get(STATUS_URL)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["ready"] is False
    assert data["ffmpeg_available"] is False
    assert data["ffprobe_available"] is False
    assert data["ffmpeg_source"] == ""
    assert data["managed_dir"] == str(route_env.tools)
    assert data["download"]["status"] == "idle"
    assert data["message"] == "未检测到 ffmpeg，需要合并/转码时可一键下载"

    for name in ("ffmpeg", "ffprobe"):
        _write_exe(route_env.tools / fm._tool_exe_name(name))
    ready = client.get(STATUS_URL).json()
    assert ready["ok"] is True
    assert ready["ready"] is True
    assert ready["ffmpeg_source"] == "managed"
    assert ready["ffprobe_source"] == "managed"
    assert ready["message"] == "ffmpeg 可用（按需下载缓存）"


def test_status_route_maps_unexpected_error_to_500(monkeypatch, client):
    monkeypatch.setattr(
        tools_routes.ffmpeg_manager, "get_status", _raising(RuntimeError("boom"))
    )
    resp = client.get(STATUS_URL)
    assert resp.status_code == 500
    assert resp.json()["detail"] == "查询 ffmpeg 状态失败：boom"


# ──────────────────────────────────────────────────────────────────────
# /download
# ──────────────────────────────────────────────────────────────────────


def test_download_route_returns_manager_result(monkeypatch, client):
    called = []
    payload = {"ok": True, "download": {"status": "downloading", "progress": 0.0}}

    def fake_start():
        called.append(True)
        return payload

    monkeypatch.setattr(tools_routes.ffmpeg_manager, "start_download", fake_start)
    resp = client.post(DOWNLOAD_URL)
    assert resp.status_code == 200
    assert resp.json() == payload
    assert called == [True]


def test_download_route_maps_tool_error_to_400(monkeypatch, client):
    msg = "按需下载目前仅提供 Windows 版 ffmpeg；其它系统请安装 ffmpeg 到系统 PATH"
    monkeypatch.setattr(
        tools_routes.ffmpeg_manager,
        "start_download",
        _raising(fm.FFmpegToolError(msg)),
    )
    resp = client.post(DOWNLOAD_URL)
    assert resp.status_code == 400
    assert resp.json() == {"detail": msg}


def test_download_route_maps_unexpected_error_to_500(monkeypatch, client):
    monkeypatch.setattr(
        tools_routes.ffmpeg_manager, "start_download", _raising(RuntimeError("boom"))
    )
    resp = client.post(DOWNLOAD_URL)
    assert resp.status_code == 500
    assert resp.json()["detail"] == "启动 ffmpeg 下载失败：boom"


def test_download_route_with_real_manager_only_spawns_mocked_worker_thread(
    monkeypatch, client, route_env
):
    """真实路由 + 真实 start_download，但线程类被替换：不跑 worker、不联网。"""
    created = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None):
            self.target = target
            self.daemon = daemon
            self.name = name
            self.started = False
            created.append(self)

        def start(self):
            self.started = True

    monkeypatch.setattr(fm, "threading", SimpleNamespace(Thread=FakeThread))
    resp = client.post(DOWNLOAD_URL)
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["download"]["status"] == "downloading"
    assert len(created) == 1
    worker = created[0]
    assert worker.target is fm._download_worker
    assert worker.daemon is True
    assert worker.name == "downloadkit-ffmpeg"
    assert worker.started is True


# ──────────────────────────────────────────────────────────────────────
# /cancel
# ──────────────────────────────────────────────────────────────────────


def test_cancel_route_is_inert_when_idle_and_requests_cancel_when_active(client):
    idle = client.post(CANCEL_URL)
    assert idle.status_code == 200
    assert idle.json()["download"]["status"] == "idle"
    assert fm._CANCEL_EVENT.is_set() is False

    fm._set_state(status="downloading", progress=0.4)
    active = client.post(CANCEL_URL)
    assert active.status_code == 200
    data = active.json()
    assert data["download"]["status"] == "downloading"
    assert data["download"]["message"] == "正在取消下载…"
    assert fm._CANCEL_EVENT.is_set() is True


# ──────────────────────────────────────────────────────────────────────
# /select
# ──────────────────────────────────────────────────────────────────────


def test_select_route_saves_manual_paths_and_returns_status(client, route_env):
    manual = route_env.tmp_path / "manual"
    ff = manual / fm._tool_exe_name("ffmpeg")
    fp = manual / fm._tool_exe_name("ffprobe")
    _write_exe(ff)
    _write_exe(fp)

    resp = client.post(
        SELECT_URL, json={"ffmpeg_path": str(ff), "ffprobe_path": str(fp)}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["ffmpeg_source"] == "manual"
    assert data["ffprobe_source"] == "manual"
    assert data["ready"] is True
    assert data["ffmpeg_path"] == str(ff.resolve())
    assert data["ffprobe_path"] == str(fp.resolve())
    assert "已使用手动指定的 ffmpeg" in data["message"]
    assert route_env.saved[-1] == {
        "general": {
            "ffmpeg_path": str(ff.resolve()),
            "ffprobe_path": str(fp.resolve()),
        }
    }


def test_select_route_accepts_directory_form(client, route_env):
    manual = route_env.tmp_path / "manual"
    _write_exe(manual / fm._tool_exe_name("ffmpeg"))
    _write_exe(manual / fm._tool_exe_name("ffprobe"))
    resp = client.post(SELECT_URL, json={"ffmpeg_path": str(manual)})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["ffmpeg_source"] == "manual"
    assert data["ffprobe_source"] == "manual"
    assert data["ready"] is True
    saved = route_env.saved[-1]["general"]
    assert saved["ffmpeg_path"] == str((manual / fm._tool_exe_name("ffmpeg")).resolve())
    assert saved["ffprobe_path"] == str((manual / fm._tool_exe_name("ffprobe")).resolve())


def test_select_route_empty_json_clears_manual_paths(client, route_env):
    route_env.config = {
        "general": {
            "ffmpeg_path": str(route_env.tmp_path / "old" / "ffmpeg.exe"),
            "ffprobe_path": str(route_env.tmp_path / "old" / "ffprobe.exe"),
        }
    }
    resp = client.post(SELECT_URL, json={})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["message"] == "已清除手动指定的 ffmpeg 路径"
    assert data["manual_ffmpeg_path"] == ""
    assert data["manual_ffprobe_path"] == ""
    assert route_env.saved[-1] == {
        "general": {"ffmpeg_path": "", "ffprobe_path": ""}
    }


def test_select_route_rejects_invalid_paths_with_400(client, route_env):
    missing_ff = route_env.tmp_path / "gone" / "ffmpeg.exe"
    resp = client.post(SELECT_URL, json={"ffmpeg_path": str(missing_ff)})
    assert resp.status_code == 400
    assert "找不到 ffmpeg 文件" in resp.json()["detail"]
    assert route_env.saved == []

    ff = route_env.tmp_path / "manual" / fm._tool_exe_name("ffmpeg")
    _write_exe(ff)
    missing_fp = route_env.tmp_path / "gone" / "ffprobe.exe"
    resp = client.post(
        SELECT_URL, json={"ffmpeg_path": str(ff), "ffprobe_path": str(missing_fp)}
    )
    assert resp.status_code == 400
    assert "找不到 ffprobe 文件" in resp.json()["detail"]
    assert route_env.saved == []


def test_select_route_maps_unexpected_error_to_500(monkeypatch, client):
    monkeypatch.setattr(
        tools_routes.ffmpeg_manager,
        "set_manual_paths",
        _raising(RuntimeError("boom")),
    )
    resp = client.post(SELECT_URL, json={"ffmpeg_path": "irrelevant"})
    assert resp.status_code == 500
    assert resp.json()["detail"] == "保存 ffmpeg 路径失败：boom"


# ──────────────────────────────────────────────────────────────────────
# /pick（mock subprocess.run，绝不真正调用 PowerShell / 文件选择框）
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (
            "ok",
            {"ok": True, "path": r"C:\Tools\ffmpeg\bin\ffmpeg.exe"},
        ),
        ("cancelled", {"ok": False, "cancelled": True}),
        (
            "bad_exit",
            {"ok": False, "error": "PowerShell 异常退出（3）：access denied"},
        ),
        (
            "not_found",
            {"ok": False, "error": "找不到 powershell.exe，请确认系统已安装"},
        ),
        ("timeout", {"ok": False, "error": "选择超时（120 秒）"}),
        ("other", {"ok": False, "error": "启动选择框失败：kaboom"}),
    ],
)
def test_pick_route_handles_dialog_outcomes_without_real_powershell(
    monkeypatch, client, outcome, expected
):
    calls = []
    picked = r"C:\Tools\ffmpeg\bin\ffmpeg.exe"

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if outcome == "ok":
            return SimpleNamespace(
                returncode=0, stdout=f"some noise line\r\n{picked}\r\n", stderr=""
            )
        if outcome == "cancelled":
            return SimpleNamespace(returncode=0, stdout=" \r\n", stderr="")
        if outcome == "bad_exit":
            return SimpleNamespace(returncode=3, stdout="", stderr=" access denied \r\n")
        if outcome == "not_found":
            raise FileNotFoundError(2, "No such file or directory", "powershell.exe")
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(cmd="powershell.exe", timeout=120)
        raise RuntimeError("kaboom")

    monkeypatch.setattr(tools_routes.subprocess, "run", fake_run)
    resp = client.post(PICK_URL)
    assert resp.status_code == 200
    assert resp.json() == expected
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert cmd[:4] == ["powershell.exe", "-NoProfile", "-STA", "-Command"]
    assert "System.Windows.Forms.OpenFileDialog" in cmd[4]
    assert "ffmpeg.exe" in cmd[4]
    assert kwargs["capture_output"] is True
    assert kwargs["text"] is True
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "replace"
    assert kwargs["creationflags"] == tools_routes.CREATE_NO_WINDOW
    assert kwargs["timeout"] == 120
