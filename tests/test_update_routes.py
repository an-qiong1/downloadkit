# -*- coding: utf-8 -*-
"""M2 自动更新路由（downloadkit.routes.update）契约测试。

用只挂载 update router 的本地 FastAPI app + TestClient：
- 不导入完整 server，不触发其启动钩子/后台任务；
- 所有 updater 行为用 monkeypatch 隔离，不真实联网、不启动真实下载线程/PowerShell；
- install 路由的背景退出任务 _exit_for_update 必须 mock，绝不真的退出测试进程。
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
import types

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from downloadkit import updater
from downloadkit.routes import iter_routes
from downloadkit.routes import update as update_routes

_INITIAL_STATE = dict(updater._STATE)


@pytest.fixture(autouse=True)
def _isolate_update_routes(monkeypatch, tmp_path):
    for name in ("DOWNLOADKIT_EDITION", "DOWNLOADKIT_UPDATE_API", "DOWNLOADKIT_RELEASE_PAGE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setattr(updater, "_STATE", dict(_INITIAL_STATE))
    monkeypatch.setattr(updater, "_DOWNLOAD_CANCEL", threading.Event())
    monkeypatch.setattr(updater, "_DOWNLOAD_THREAD", None)
    monkeypatch.setattr(updater, "_RATE_LIMIT_UNTIL", 0.0)
    monkeypatch.setattr(updater, "_sleep_before_retry", lambda seconds: None)
    monkeypatch.setattr(updater, "_proxy_for_update", lambda config=None: None)
    monkeypatch.setattr(updater, "get_current_version", lambda: "0.9.0")
    yield


@pytest.fixture
def app():
    application = FastAPI()
    application.include_router(update_routes.router)
    return application


@pytest.fixture
def client(app):
    with TestClient(app) as test_client:
        yield test_client


# ------------------------------------------------------------------
# 路由注册
# ------------------------------------------------------------------


def test_update_routes_registered_with_expected_methods(app):
    route_map = {
        route.path: set(route.methods)
        for route in iter_routes(app)
        if getattr(route, "methods", None)
    }
    assert route_map["/api/update/status"] == {"GET"}
    for path in (
        "/api/update/check",
        "/api/update/download",
        "/api/update/cancel",
        "/api/update/install",
        "/api/update/open-release",
    ):
        assert route_map[path] == {"POST"}, path


# ------------------------------------------------------------------
# /api/update/status
# ------------------------------------------------------------------


def test_status_returns_updater_snapshot(client, monkeypatch):
    snapshot = {
        "status": "available",
        "latest_version": "9.9.9",
        "update_available": True,
    }
    monkeypatch.setattr(updater, "get_status_snapshot", lambda: snapshot)
    response = client.get("/api/update/status")
    assert response.status_code == 200
    assert response.json() == snapshot


def test_status_returns_real_initial_snapshot(client):
    response = client.get("/api/update/status")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "idle"
    assert data["current_version"] == "0.9.0"
    assert data["frozen"] is False
    assert data["edition"] == "full"
    assert data["update_available"] is False
    assert data["can_self_update"] is False


def test_status_maps_unexpected_error_to_500(client, monkeypatch):
    def boom():
        raise RuntimeError("状态读取失败")

    monkeypatch.setattr(updater, "get_status_snapshot", boom)
    response = client.get("/api/update/status")
    assert response.status_code == 500
    assert response.json() == {"detail": "查询更新状态失败：状态读取失败"}


# ------------------------------------------------------------------
# /api/update/check
# ------------------------------------------------------------------


def test_check_route_calls_updater_and_returns_snapshot(client, monkeypatch):
    calls = []

    def fake_check(*, force=False):
        calls.append(force)
        return {"status": "up_to_date", "message": "当前已是最新版本 v0.9.0"}

    monkeypatch.setattr(updater, "check_for_update", fake_check)
    response = client.post("/api/update/check")
    assert response.status_code == 200
    assert response.json() == {
        "status": "up_to_date",
        "message": "当前已是最新版本 v0.9.0",
    }
    assert calls == [True]  # 手动检查必须跳过 TTL 缓存


def test_check_route_maps_unexpected_error_to_500(client, monkeypatch):
    def boom(*, force=False):
        raise RuntimeError("网络层炸了")

    monkeypatch.setattr(updater, "check_for_update", boom)
    response = client.post("/api/update/check")
    assert response.status_code == 500
    assert response.json() == {"detail": "检查更新失败：网络层炸了"}


def test_check_route_end_to_end_404_is_up_to_date_without_real_network(
    client, monkeypatch
):
    api_url = "https://updates.example.test/api/latest"
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", api_url)
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(404, json={"message": "Not Found"})

    monkeypatch.setattr(
        updater,
        "_http_client",
        lambda timeout, proxy: httpx.Client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            follow_redirects=True,
        ),
    )
    response = client.post("/api/update/check")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "up_to_date"
    assert data["message"] == "暂未找到已发布的版本（发布页暂为空）"
    assert data["current_version"] == "0.9.0"
    assert data["update_available"] is False
    assert data["error"] == ""
    assert seen == [api_url]


def test_check_route_manual_check_skips_fresh_cache(client, monkeypatch):
    api_url = "https://updates.example.test/api/latest"
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", api_url)
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={
            "tag_name": "v9.9.9",
            "assets": [{
                "name": "downloadkit_v9.9.9.exe",
                "browser_download_url": "https://updates.example.test/downloads/app.exe",
                "size": 100,
            }],
        })

    monkeypatch.setattr(
        updater,
        "_http_client",
        lambda timeout, proxy: httpx.Client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            follow_redirects=True,
        ),
    )
    first = client.post("/api/update/check").json()
    second = client.post("/api/update/check").json()
    assert first["from_cache"] is False
    assert second["from_cache"] is False
    assert second["status"] == "available"
    assert len(seen) == 2  # 两次手动点击都实际检查，只被缓存 TTL 跳过


def test_check_route_manual_check_during_backoff_returns_cache_without_request(client, monkeypatch):
    api_url = "https://updates.example.test/api/latest"
    monkeypatch.setenv("DOWNLOADKIT_UPDATE_API", api_url)
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, json={
            "tag_name": "v9.9.9",
            "assets": [{
                "name": "downloadkit_v9.9.9.exe",
                "browser_download_url": "https://updates.example.test/downloads/app.exe",
                "size": 100,
            }],
        })

    monkeypatch.setattr(
        updater,
        "_http_client",
        lambda timeout, proxy: httpx.Client(
            transport=httpx.MockTransport(handler),
            timeout=timeout,
            follow_redirects=True,
        ),
    )
    first = client.post("/api/update/check").json()
    updater._RATE_LIMIT_UNTIL = time.time() + 60
    second = client.post("/api/update/check").json()
    assert first["from_cache"] is False
    assert second["from_cache"] is True
    assert second["retry_after"] > 0
    assert len(seen) == 1  # 手动检查也不能绕过 429 退避期


# ------------------------------------------------------------------
# /api/update/download
# ------------------------------------------------------------------


def test_download_route_returns_start_result(client, monkeypatch):
    calls = []

    def fake_start():
        calls.append("download")
        return {"status": "downloading", "message": "正在下载新版本 v9.9.9…"}

    monkeypatch.setattr(updater, "start_download", fake_start)
    response = client.post("/api/update/download")
    assert response.status_code == 200
    assert response.json() == {
        "status": "downloading",
        "message": "正在下载新版本 v9.9.9…",
    }
    assert calls == ["download"]


def test_download_route_maps_update_error_to_400(client, monkeypatch):
    message = "源码运行模式不支持自动下载替换，请打开发布页手动下载"

    def refuse():
        raise updater.UpdateError(message)

    monkeypatch.setattr(updater, "start_download", refuse)
    response = client.post("/api/update/download")
    assert response.status_code == 400
    assert response.json() == {"detail": message}


def test_download_route_maps_unexpected_error_to_500(client, monkeypatch):
    def boom():
        raise RuntimeError("磁盘炸了")

    monkeypatch.setattr(updater, "start_download", boom)
    response = client.post("/api/update/download")
    assert response.status_code == 500
    assert response.json() == {"detail": "下载更新失败：磁盘炸了"}


def test_download_route_source_mode_returns_real_400_without_starting_thread(client):
    response = client.post("/api/update/download")
    assert response.status_code == 400
    assert response.json() == {
        "detail": "源码运行模式不支持自动下载替换，请打开发布页手动下载"
    }
    assert updater._DOWNLOAD_THREAD is None
    assert updater._STATE["status"] == "idle"
    assert updater._DOWNLOAD_CANCEL.is_set() is False


# ------------------------------------------------------------------
# /api/update/cancel
# ------------------------------------------------------------------


def test_cancel_route_returns_snapshot_and_sets_cancel_event(client):
    updater._set_state(status="downloading", message="正在下载新版本 v9.9.9…")
    response = client.post("/api/update/cancel")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "downloading"
    assert data["message"] == "正在取消下载…"
    assert updater._DOWNLOAD_CANCEL.is_set() is True


def test_cancel_route_when_idle_keeps_state_without_setting_event(client):
    updater._set_state(status="idle", message="空闲")
    response = client.post("/api/update/cancel")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "idle"
    assert data["message"] == "空闲"
    assert updater._DOWNLOAD_CANCEL.is_set() is False


# ------------------------------------------------------------------
# /api/update/install
# ------------------------------------------------------------------


def test_install_route_schedules_exit_after_successful_install(client, monkeypatch):
    order = []

    def fake_install():
        order.append("install")
        return {"ok": True, "status": "installing", "script_path": "C:/fake/apply.ps1"}

    async def fake_exit():
        order.append("exit")

    monkeypatch.setattr(updater, "install_update", fake_install)
    monkeypatch.setattr(update_routes, "_exit_for_update", fake_exit)
    response = client.post("/api/update/install")
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "status": "installing",
        "script_path": "C:/fake/apply.ps1",
    }
    assert order == ["install", "exit"]


def test_install_route_does_not_schedule_exit_when_result_not_ok(client, monkeypatch):
    exits = []

    async def fake_exit():
        exits.append("exit")

    monkeypatch.setattr(updater, "install_update", lambda: {"ok": False, "status": "downloaded"})
    monkeypatch.setattr(update_routes, "_exit_for_update", fake_exit)
    response = client.post("/api/update/install")
    assert response.status_code == 200
    assert response.json() == {"ok": False, "status": "downloaded"}
    assert exits == []


def test_install_route_maps_update_error_to_400_without_exit(client, monkeypatch):
    exits = []

    async def fake_exit():
        exits.append("exit")

    def refuse():
        raise updater.UpdateError("更新包尚未下载或文件已丢失，请重新下载")

    monkeypatch.setattr(updater, "install_update", refuse)
    monkeypatch.setattr(update_routes, "_exit_for_update", fake_exit)
    response = client.post("/api/update/install")
    assert response.status_code == 400
    assert response.json() == {"detail": "更新包尚未下载或文件已丢失，请重新下载"}
    assert exits == []


def test_install_route_maps_unexpected_error_to_500_without_exit(client, monkeypatch):
    exits = []

    async def fake_exit():
        exits.append("exit")

    def boom():
        raise RuntimeError("boom")

    monkeypatch.setattr(updater, "install_update", boom)
    monkeypatch.setattr(update_routes, "_exit_for_update", fake_exit)
    response = client.post("/api/update/install")
    assert response.status_code == 500
    assert response.json() == {"detail": "安装更新失败：boom"}
    assert exits == []


def test_exit_for_update_sleeps_then_calls_request_app_exit(monkeypatch):
    calls = []
    sleeps = []

    async def fake_sleep(delay):
        sleeps.append(delay)

    fake_server = types.ModuleType("server")
    fake_server.request_app_exit = lambda: calls.append("exit")
    monkeypatch.setitem(sys.modules, "server", fake_server)
    monkeypatch.setattr(update_routes.asyncio, "sleep", fake_sleep)
    asyncio.run(update_routes._exit_for_update())
    assert sleeps == [0.5]
    assert calls == ["exit"]


@pytest.mark.parametrize("server_state", ["broken", "missing"])
def test_exit_for_update_falls_back_to_os_exit_when_exit_hook_unavailable(
    monkeypatch, server_state
):
    exit_codes = []

    async def fake_sleep(delay):
        pass

    if server_state == "broken":
        fake_server = types.ModuleType("server")

        def broken():
            raise RuntimeError("exit hook failed")

        fake_server.request_app_exit = broken
        monkeypatch.setitem(sys.modules, "server", fake_server)
    else:
        monkeypatch.setitem(sys.modules, "server", None)
    monkeypatch.setattr(update_routes.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(os, "_exit", lambda code: exit_codes.append(code))
    asyncio.run(update_routes._exit_for_update())
    assert exit_codes == [0]


# ------------------------------------------------------------------
# /api/update/open-release
# ------------------------------------------------------------------


def test_open_release_route_returns_updater_result(client, monkeypatch):
    calls = []

    def fake_open():
        calls.append("open")
        return {
            "ok": True,
            "url": "https://updates.example.test/releases/latest",
            "message": "已打开新版本发布页",
        }

    monkeypatch.setattr(updater, "open_release_page", fake_open)
    response = client.post("/api/update/open-release")
    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "url": "https://updates.example.test/releases/latest",
        "message": "已打开新版本发布页",
    }
    assert calls == ["open"]


def test_open_release_route_reports_browser_failure_without_opening_real_browser(
    client, monkeypatch
):
    opened = []
    monkeypatch.setattr(updater.webbrowser, "open", lambda url: opened.append(url) or False)
    updater._set_state(release_url="https://updates.example.test/releases/tag/v9.9.9")
    response = client.post("/api/update/open-release")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is False
    assert data["url"] == "https://updates.example.test/releases/tag/v9.9.9"
    assert "无法自动打开浏览器" in data["message"]
    assert data["url"] in data["message"]
    assert opened == ["https://updates.example.test/releases/tag/v9.9.9"]
