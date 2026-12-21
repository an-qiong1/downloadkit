# -*- coding: utf-8 -*-
"""M3 路由：/api/clipboard/*、/api/shell/* 以及设置页里的两个即时开关。

隔离约定：
- 不 import server（会初始化真实 ~/.downloadkit 的数据库/队列）；用最小 FastAPI app
  只挂载被测 router，TestClient 不进 with，不触发任何 lifespan/startup 钩子；
- 剪贴板读取全局替换成显式替身或「一调用就失败」的闸门；
- 注册表用 tests.test_shell_integration 里的内存 FakeWinReg；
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
from downloadkit import shell_integration as si
from downloadkit.routes.clipboard_shell import router as clipboard_shell_router
from tests.test_shell_integration import (
    ENTRY_SPECS,
    ICON,
    PREFIX,
    FakeWinReg,
)

ROOT = Path(__file__).resolve().parents[1]
DOUYIN_URL = "https://v.douyin.com/iRNBho6/"
BILI_SHARE = "分享视频 https://www.bilibili.com/video/BV1xx411c7mD 给你"
FAKE_NOW = 1_700_000_000.0


@pytest.fixture(autouse=True)
def _clean_shell_actions(monkeypatch):
    """动作队列是模块级全局列表；每个用例前后清空，并固定时间戳。"""
    monkeypatch.setattr(si, "_now", lambda: FAKE_NOW)
    with si._actions_lock:
        si._pending_actions.clear()
    yield
    with si._actions_lock:
        si._pending_actions.clear()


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
    app.include_router(clipboard_shell_router)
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


def test_read_route_returns_suggestion_without_pending(client, monitor, monkeypatch):
    monkeypatch.setattr(cm, "read_clipboard_text", lambda: BILI_SHARE)
    r = client.post("/api/clipboard/read")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    suggestion = body["suggestion"]
    assert suggestion["url"] == "https://www.bilibili.com/video/BV1xx411c7mD"
    assert suggestion["platform"] == "bilibili"
    assert suggestion["platform_label"] == "B站"
    assert suggestion["kind"] == "video"
    assert suggestion["title"] == "B站链接"
    assert suggestion["detected_at"] == 5000.0
    # 即时读取直接给前端触发解析，不落成后台待确认建议
    assert client.get("/api/clipboard/pending").json()["suggestion"] is None
    assert monitor.get_pending() is None


def test_read_route_ignores_unrelated_text_and_read_failure(client, monitor, monkeypatch):
    monkeypatch.setattr(cm, "read_clipboard_text", lambda: "普通文本 " + r"C:\a\b.mp4")
    r = client.post("/api/clipboard/read")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "suggestion": None}

    monkeypatch.setattr(cm, "read_clipboard_text", lambda: None)
    r = client.post("/api/clipboard/read")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "suggestion": None}
    assert client.get("/api/clipboard/pending").json()["suggestion"] is None


# ======================================================================
# 2. /api/shell/*：动作队列 + 打开位置
# ======================================================================


def test_shell_action_open_path_roundtrip_consumed_once(client):
    path = r"C:\My Folder\报告 1 (final).mp4"
    r = client.post("/api/shell/action", json={"action": "open_path", "path": path})
    assert r.status_code == 200
    assert r.json() == {"ok": True}

    first = client.get("/api/shell/pending")
    assert first.status_code == 200
    assert first.json() == {
        "ok": True,
        "action": {"action": "open_path", "path": path, "ts": FAKE_NOW},
    }
    # 一次性消费
    second = client.get("/api/shell/pending")
    assert second.status_code == 200
    assert second.json() == {"ok": True, "action": None}


def test_shell_action_download_clipboard_ignores_path(client):
    r = client.post(
        "/api/shell/action",
        json={"action": "download_clipboard", "path": r"C:\should\be\ignored"},
    )
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    body = client.get("/api/shell/pending").json()
    assert body == {
        "ok": True,
        "action": {"action": "download_clipboard", "ts": FAKE_NOW},
    }
    assert "path" not in body["action"]
    assert client.get("/api/shell/pending").json()["action"] is None


def test_shell_actions_are_delivered_fifo(client):
    assert client.post("/api/shell/action", json={"action": "download_clipboard"}).status_code == 200
    assert client.post(
        "/api/shell/action", json={"action": "open_path", "path": r"C:\a b\c.txt"}
    ).status_code == 200
    assert client.get("/api/shell/pending").json()["action"] == {
        "action": "download_clipboard",
        "ts": FAKE_NOW,
    }
    assert client.get("/api/shell/pending").json()["action"] == {
        "action": "open_path",
        "path": r"C:\a b\c.txt",
        "ts": FAKE_NOW,
    }
    assert client.get("/api/shell/pending").json()["action"] is None


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"action": ""},
        {"action": "unknown"},
        {"action": "open_path"},
        {"action": "open_path", "path": "   "},
        {"action": "open_path", "path": None},
        {"action": "download_clipboard; rm -rf"},
    ],
)
def test_shell_action_rejects_invalid_payloads(client, payload):
    r = client.post("/api/shell/action", json=payload)
    # 400 = 路由层判为无效动作；422 = FastAPI/Pydantic 请求模型校验失败（如 path=null）。
    # 两者都是明确拒绝，且都不能把动作塞进队列。
    assert r.status_code in (400, 422)
    if r.status_code == 400:
        assert r.json()["detail"] == "无效的系统右键动作"
    assert client.get("/api/shell/pending").json() == {"ok": True, "action": None}


def test_shell_open_route_opens_existing_directory_without_real_gui(
    client, tmp_path, monkeypatch
):
    target = tmp_path / "My Folder 目录"
    target.mkdir()
    opened = []
    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(si.os, "startfile", lambda p: opened.append(p), raising=False)
    monkeypatch.setattr(
        si.subprocess,
        "Popen",
        lambda *a, **k: pytest.fail("目录应由 os.startfile 打开"),
    )
    r = client.post("/api/shell/open", json={"path": f'"{target}"'})
    assert r.status_code == 200
    assert r.json() == {
        "ok": True,
        "path": str(target.resolve()),
        "message": "已在文件管理器中打开：My Folder 目录",
    }
    assert opened == [str(target.resolve())]


def test_shell_open_route_reports_empty_and_missing_path(client, tmp_path):
    r = client.post("/api/shell/open", json={})
    assert r.status_code == 200
    assert r.json() == {"ok": False, "message": "路径为空"}

    missing = tmp_path / "nope" / "missing.txt"
    r = client.post("/api/shell/open", json={"path": str(missing)})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert "路径不存在" in body["message"]


# ======================================================================
# 3. 设置页里的即时开关（注册开关实际挂在 /api/settings/update，不在 /api/shell/*）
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

    state = {"general": {"clipboard_watch": True, "system_context_menu": True}}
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


def test_settings_update_toggles_system_context_menu_immediately(settings_env, monkeypatch):
    client = _settings_client(settings_env.module)
    fake = FakeWinReg()
    monkeypatch.setattr(si, "is_windows", lambda: True)
    monkeypatch.setattr(si, "_winreg", lambda: fake)
    monkeypatch.setattr(si, "_launcher", lambda: (PREFIX, ICON))

    r = client.post("/api/settings/update", json={"general": {"system_context_menu": True}})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok"
    assert r.json()["settings"]["general"]["system_context_menu"] is True
    assert settings_env.saved == [{"general": {"system_context_menu": True}}]
    assert si.get_status()["enabled"] is True
    for name, (rel, label, arg) in ENTRY_SPECS.items():
        full = rf"Software\Classes\{rel}"
        assert fake.node(full).values[""] == (label, fake.REG_SZ)
        assert fake.node(full).values["Icon"] == (ICON, fake.REG_SZ)
        assert fake.node(full + r"\command").values[""] == (
            f"{PREFIX} {arg}",
            fake.REG_SZ,
        )
    assert all(op[1] == fake.HKEY_CURRENT_USER for op in fake.ops)
    assert fake.flatten(fake.HKEY_LOCAL_MACHINE) == {}

    r = client.post("/api/settings/update", json={"general": {"system_context_menu": False}})
    assert r.status_code == 200, r.text
    assert r.json()["settings"]["general"]["system_context_menu"] is False
    assert settings_env.saved[-1] == {"general": {"system_context_menu": False}}
    assert si.get_status()["enabled"] is False
    for _name, (rel, _label, _arg) in ENTRY_SPECS.items():
        assert not fake.exists(rf"Software\Classes\{rel}")
    assert fake.flatten(fake.HKEY_LOCAL_MACHINE) == {}


def test_settings_update_system_menu_failure_returns_500(settings_env, monkeypatch):
    client = _settings_client(settings_env.module)
    fake = FakeWinReg()

    def fail(op, hive, path):
        if op == "SetValueEx" and path.endswith(r"*\shell\DownloadKit"):
            return OSError("拒绝写入")
        return None

    fake.fail_writes = fail
    monkeypatch.setattr(si, "is_windows", lambda: True)
    monkeypatch.setattr(si, "_winreg", lambda: fake)
    monkeypatch.setattr(si, "_launcher", lambda: (PREFIX, ICON))

    r = client.post("/api/settings/update", json={"general": {"system_context_menu": True}})
    assert r.status_code == 500
    detail = r.json()["detail"]
    assert "更新系统右键菜单失败" in detail
    assert "拒绝写入" in detail
    assert si.get_status()["enabled"] is False


def test_settings_update_system_menu_is_noop_on_non_windows(settings_env, monkeypatch):
    client = _settings_client(settings_env.module)
    monkeypatch.setattr(si, "is_windows", lambda: False)

    def _forbidden():
        raise AssertionError("非 Windows 不应打开注册表")

    monkeypatch.setattr(si, "_winreg", _forbidden)
    r = client.post("/api/settings/update", json={"general": {"system_context_menu": True}})
    assert r.status_code == 200, r.text
    assert settings_env.saved == [{"general": {"system_context_menu": True}}]
    assert settings_env.state["general"]["system_context_menu"] is True


# ======================================================================
# 4. 路由挂载顺序（只读源码，不 import server）
# ======================================================================


def test_server_registers_clipboard_shell_router_before_static_mount():
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "from downloadkit.routes.clipboard_shell import router as clipboard_shell_router" in src
    include_at = src.index("app.include_router(clipboard_shell_router)")
    mount_at = src.index('app.mount("/", StaticFiles')
    assert include_at < mount_at, "M3 路由必须注册在静态兜底挂载之前，否则会被吞成 404/405"
