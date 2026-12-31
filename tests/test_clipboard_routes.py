# -*- coding: utf-8 -*-
"""剪贴板感知路由 /api/clipboard/* 与设置页剪贴板开关。

隔离约定：
- 不 import server（会初始化真实 ~/.downloadkit 的数据库/队列）；用最小 FastAPI app
  只挂载被测 router，TestClient 不进 with，不触发任何 lifespan/startup 钩子；
- 剪贴板读取全局替换成显式替身或「一调用就失败」的闸门；
- 设置路由的 save_config/load_config 全部替换为内存实现，并在导入前隔离用户目录。
"""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from downloadkit import clipboard_monitor as cm
from downloadkit.routes.clipboard import router as clipboard_router

ROOT = Path(__file__).resolve().parents[1]
DOUYIN_URL = "https://v.douyin.com/iRNBho6/"
BILI_SHARE = "分享视频 https://www.bilibili.com/video/BV1xx411c7mD 给你"


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=5000.0)
    monkeypatch.setattr(cm, "time", SimpleNamespace(time=lambda: clock.now))
    return clock


@pytest.fixture
def monitor(monkeypatch, clock):
    """把路由看到的全局 clipboard_monitor 换成内存实例，start 不建线程。"""
    monkeypatch.setattr(cm.ClipboardMonitor, "start", lambda self: None)

    def _boom():
        raise AssertionError("路由测试禁止读取真实剪贴板")

    monkeypatch.setattr(cm, "read_clipboard_text", _boom)
    instance = cm.ClipboardMonitor()
    monkeypatch.setattr(cm, "clipboard_monitor", instance)
    return instance


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(clipboard_router)
    # 不用 with：不跑 lifespan/startup，只走路由本身
    return TestClient(app)


# ======================================================================
# 1. /api/clipboard/*
# ======================================================================


def test_pending_when_disabled_has_no_suggestion(client, monitor):
    r = client.get("/api/clipboard/pending")
    assert r.status_code == 200
    assert r.json() == {
        "ok": True,
        "enabled": False,
        "available": sys.platform.startswith("win"),
        "suggestion": None,
    }
    # 关闭时不产生建议
    assert monitor.check_once(DOUYIN_URL) is None
    assert client.get("/api/clipboard/pending").json()["suggestion"] is None


def test_pending_returns_latest_suggestion(client, monitor):
    monitor.set_enabled(True)
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None
    r = client.get("/api/clipboard/pending")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["enabled"] is True
    assert body["available"] == sys.platform.startswith("win")
    assert body["suggestion"] == suggestion
    assert body["suggestion"]["url"] == DOUYIN_URL


def test_accept_returns_suggestion_then_expires(client, monitor):
    monitor.set_enabled(True)
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None

    r = client.post(f"/api/clipboard/{suggestion['id']}/accept")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["suggestion"] == suggestion

    # 已消费：pending 清空，同一 id 再接受返回 404 可读文案
    assert client.get("/api/clipboard/pending").json()["suggestion"] is None
    again = client.post(f"/api/clipboard/{suggestion['id']}/accept")
    assert again.status_code == 404
    assert again.json()["detail"] == "这条剪贴板建议已失效"


def test_accept_wrong_id_returns_404_and_keeps_pending(client, monitor):
    monitor.set_enabled(True)
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None

    r = client.post("/api/clipboard/cb_not_exists/accept")
    assert r.status_code == 404
    assert r.json()["detail"] == "这条剪贴板建议已失效"
    pending = client.get("/api/clipboard/pending").json()
    assert pending["suggestion"]["id"] == suggestion["id"]


def test_dismiss_is_idempotent_and_clears_pending(client, monitor):
    monitor.set_enabled(True)
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None

    r = client.post(f"/api/clipboard/{suggestion['id']}/dismiss")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    assert client.get("/api/clipboard/pending").json()["suggestion"] is None
    # 重复忽略/不存在的 id：仍 200，但 ok=False
    again = client.post(f"/api/clipboard/{suggestion['id']}/dismiss")
    assert again.status_code == 200
    assert again.json() == {"ok": False}


def test_dismiss_wrong_id_keeps_pending(client, monitor):
    monitor.set_enabled(True)
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None
    r = client.post("/api/clipboard/cb_wrong/dismiss")
    assert r.status_code == 200
    assert r.json() == {"ok": False}
    assert client.get("/api/clipboard/pending").json()["suggestion"]["id"] == suggestion["id"]


def test_pending_expires_after_ttl(client, monitor, clock):
    monitor.set_enabled(True)
    clock.now = 5010.0
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None
    clock.now = 5010.0 + cm.SUGGESTION_TTL_SEC + 0.001
    body = client.get("/api/clipboard/pending").json()
    assert body["enabled"] is True
    assert body["suggestion"] is None


def test_expired_suggestion_cannot_be_accepted_via_route(client, monitor, clock):
    """TTL 过期后直接点接受（页面缓存了旧 id、没先轮询）也必须 404，而不是接受过期链接。"""
    monitor.set_enabled(True)
    clock.now = 5020.0
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None
    clock.now = 5020.0 + cm.SUGGESTION_TTL_SEC + 0.001

    r = client.post(f"/api/clipboard/{suggestion['id']}/accept")
    assert r.status_code == 404
    assert r.json()["detail"] == "这条剪贴板建议已失效"
    assert client.get("/api/clipboard/pending").json()["suggestion"] is None


def test_read_route_removed_with_context_menu(client, monitor):
    """/api/clipboard/read 只服务资源管理器右键「下载剪贴板链接」，已随右键菜单一起移除。"""
    r = client.post("/api/clipboard/read")
    assert r.status_code in (404, 405)
    assert client.get("/api/clipboard/pending").json()["suggestion"] is None


# ======================================================================
# 2. 设置页里的即时开关
# ======================================================================


@pytest.fixture
def settings_env(tmp_path, monkeypatch):
    """隔离导入/调用 settings 路由：不读真实配置、不初始化真实历史库。"""
    for var in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(tmp_path))

    had_settings = "downloadkit.routes.settings" in sys.modules
    if not had_settings:
        # settings.py 顶层会实例化 download_history/download_queue（打开 ~/.downloadkit/*.db）；
        # 这里只为路由注入无副作用占位，测试结束就移除模块，绝不污染其它测试。
        if "downloadkit.history" not in sys.modules:
            stub_history = types.ModuleType("downloadkit.history")
            stub_history.download_history = SimpleNamespace(
                update_max_records=lambda n: None
            )
            monkeypatch.setitem(sys.modules, "downloadkit.history", stub_history)
        if "downloadkit.download_queue" not in sys.modules:
            stub_queue = types.ModuleType("downloadkit.download_queue")
            stub_queue.download_queue = SimpleNamespace(
                set_max_concurrent=lambda n: 3
            )
            monkeypatch.setitem(sys.modules, "downloadkit.download_queue", stub_queue)

    settings_module = (
        sys.modules["downloadkit.routes.settings"]
        if had_settings
        else importlib.import_module("downloadkit.routes.settings")
    )

    state = {"general": {"clipboard_watch": True}}
    saved = []

    def fake_save(config):
        saved.append(config)
        for section, values in config.items():
            if isinstance(values, dict):
                state.setdefault(section, {}).update(values)
            else:
                state[section] = values

    def fake_load():
        return {
            key: (dict(value) if isinstance(value, dict) else value)
            for key, value in state.items()
        }

    monkeypatch.setattr(settings_module, "save_config", fake_save)
    monkeypatch.setattr(settings_module, "load_config", fake_load)
    try:
        yield SimpleNamespace(module=settings_module, saved=saved, state=state)
    finally:
        if not had_settings:
            # 不把带假依赖/临时状态的模块留给后续测试
            sys.modules.pop("downloadkit.routes.settings", None)


def _settings_client(settings_module):
    app = FastAPI()
    app.include_router(settings_module.router)
    return TestClient(app)


def test_settings_update_toggles_clipboard_watch_immediately(settings_env, monitor):
    client = _settings_client(settings_env.module)
    monitor.set_enabled(True)
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None and monitor.get_pending() is not None

    r = client.post("/api/settings/update", json={"general": {"clipboard_watch": False}})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok"
    assert r.json()["settings"]["general"]["clipboard_watch"] is False
    assert settings_env.saved == [{"general": {"clipboard_watch": False}}]
    assert settings_env.state["general"]["clipboard_watch"] is False
    # 立即生效：已开启的监听被关掉，待确认建议清除，不再产生新建议
    assert monitor.enabled is False
    assert monitor.get_pending() is None
    assert monitor.check_once(BILI_SHARE) is None

    r = client.post("/api/settings/update", json={"general": {"clipboard_watch": True}})
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["general"]["clipboard_watch"] is True
    assert settings_env.state["general"]["clipboard_watch"] is True
    assert monitor.enabled is True
    assert settings_env.saved[-1] == {"general": {"clipboard_watch": True}}


# ======================================================================
# 3. 路由挂载顺序与右键链路已移除（只读源码，不 import server）
# ======================================================================


def test_server_registers_clipboard_router_before_static_mount():
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "from downloadkit.routes.clipboard import router as clipboard_router" in src
    include_at = src.index("app.include_router(clipboard_router)")
    mount_at = src.index('app.mount("/", StaticFiles')
    assert include_at < mount_at, "剪贴板路由必须注册在静态兜底挂载之前，否则会被吞成 404/405"
    # 2026-12-31 移除资源管理器右键菜单：/api/shell/* 与启动同步 HKCU 不得回归
    assert "/api/shell" not in src
    assert "shell_integration" not in src
    assert "system_context_menu" not in src
