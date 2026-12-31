# -*- coding: utf-8 -*-
"""启动失败根因 + 重复启动体验 的回归钉（2026-12-20）。

覆盖三件事：
1. server.startup_event 里绝不能再对 download_queue 做函数内局部 import ——
   那会让整个函数作用域把它当局部变量，使第 448 行 set_max_concurrent 抛
   UnboundLocalError，startup 必炸（本次「后端 15 秒未监听」的真因）。
2. 窗口唤醒钩子 set_window_focus_hook / request_window_focus 与
   POST /api/window/focus 路由行为正确。
3. run.py 二次启动不再弹「已在运行」拦路框，改为唤出已有窗口；
   _wake_via_service / wake_existing_instance 的回退链正确。
"""
import io
import json
import re
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import run  # noqa: E402


@pytest.fixture()
def isolated_home(monkeypatch):
    tmp = Path(tempfile.mkdtemp(prefix="launch_exp_test_"))
    monkeypatch.setenv("HOME", str(tmp))
    # Windows 的 Path.home() 优先读 USERPROFILE，两个都要设才真正隔离
    monkeypatch.setenv("USERPROFILE", str(tmp))
    return tmp


def test_run_log_is_isolated_to_pytest_tmp_path(tmp_path):
    """P3-3：测试期间 run.log 只能写 tmp_path，不得触碰仓库根目录日志。"""
    import run

    root_log = ROOT / "downloadkit.log"
    before = root_log.stat().st_mtime_ns if root_log.exists() else None
    log_path = run._log_path()
    assert log_path == tmp_path / "downloadkit.log"
    run.log("pytest log isolation probe")
    assert log_path.is_file()
    assert "pytest log isolation probe" in log_path.read_text(encoding="utf-8")
    after = root_log.stat().st_mtime_ns if root_log.exists() else None
    assert after == before, "测试写入 run.log 时污染了仓库根目录 downloadkit.log"


# ---------- 1. startup 防回潮 ----------

def test_startup_event_has_no_local_import_of_download_queue():
    """函数体内不得再出现 download_queue 的局部 import（会遮蔽全局名）。"""
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    m = re.search(r"async def startup_event\(\):(.*?)\n@app\.on_event", src, re.S)
    assert m, "没匹配到 startup_event 函数体"
    body = m.group(1)
    assert "from downloadkit.download_queue import download_queue" not in body, (
        "startup_event 里又写了 download_queue 的局部 import —— "
        "会让第 448 行 UnboundLocalError，启动必炸"
    )


def test_health_route_exists():
    """service.json 声明的 /health 必须真实存在，否则插件探活误判。"""
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    assert '@app.get("/health")' in src


# ---------- 2. 窗口唤醒钩子 ----------

def test_window_focus_hook_roundtrip():
    import server

    server.set_window_focus_hook(None)
    assert server.request_window_focus() is False

    calls = []
    server.set_window_focus_hook(lambda: calls.append(1))
    assert server.request_window_focus() is True
    assert calls == [1]

    # 钩子抛错也不冒泡，返回 False
    def boom():
        raise RuntimeError("x")

    server.set_window_focus_hook(boom)
    assert server.request_window_focus() is False

    server.set_window_focus_hook(None)  # 复原，别污染其它测试


def test_window_focus_route():
    from fastapi.testclient import TestClient
    import server

    # 不用 with，避免触发 lifespan startup（会起浏览器/后台任务）；
    # base_url 用 127.0.0.1，否则被 LocalOnlyMiddleware 以非本机 Host 拦成 403
    client = TestClient(server.app, base_url="http://127.0.0.1")

    server.set_window_focus_hook(None)
    r = client.post("/api/window/focus")
    assert r.status_code == 200
    assert r.json()["ok"] is False

    hit = []
    server.set_window_focus_hook(lambda: hit.append(1))
    r = client.post("/api/window/focus")
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert hit == [1]

    server.set_window_focus_hook(None)


# ---------- 3. 二次启动唤出窗口、不弹窗 ----------

def test_main_no_already_running_dialog():
    """run.py 里不得再有「已在运行」拦路弹窗（用户明确要求直接唤出）。"""
    src = (ROOT / "run.py").read_text(encoding="utf-8")
    assert "DownloadKit - 已在运行" not in src
    assert "本程序同一时间只允许开一个实例" not in src


def test_wake_via_service_success(monkeypatch, isolated_home):
    run._write_service_state(8799)
    monkeypatch.setattr(run, "check_port", lambda p: True)

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    monkeypatch.setattr(run.urllib.request, "urlopen", lambda *a, **k: Resp())
    assert run._wake_via_service() is True


def test_wake_via_service_no_service_json(monkeypatch, isolated_home):
    # 没有 service.json → 读不到 → False，交给 Win32 兜底
    monkeypatch.setattr(run, "check_port", lambda p: True)
    assert run._wake_via_service() is False


def test_stale_service_json_is_ignored_and_cleaned(monkeypatch, isolated_home):
    """僵尸 service.json（PID 已退出、端口残留）不得被当成活跃实例，并应自动清理。

    强杀 / 断电退出会留下旧记录；若照单全收，新启动会被带偏到僵尸端口，
    用户看到「打开新软件没数据」。这是 2026-12-21 的实测故障；2026-12-23 验收
    要求读到僵尸记录时同时清理，不再残留。
    """
    import json

    state = run._service_state_path()
    state.write_text(json.dumps({
        "pid": 99999999, "port": 8766, "host": "127.0.0.1",
        "url": "http://127.0.0.1:8766",
    }), encoding="utf-8")
    monkeypatch.setattr(run, "check_port", lambda p: True)
    assert run.read_service_state(validate=True) is None
    assert not state.exists(), "僵尸 service.json 应被自动清理"
    # 清理后唤醒与转发都按无活跃实例处理
    assert run._wake_via_service() is False
    assert run._forward_shell_action({"action": "download_clipboard"}) is False


def test_cleanup_stale_service_state_cleans_dead_pid_and_closed_port(
    monkeypatch, isolated_home
):
    import json

    state = run._service_state_path()
    # 不存在 → none
    assert run.cleanup_stale_service_state() == "none"

    # 损坏 JSON → invalid 并删除
    state.write_text("{broken", encoding="utf-8")
    assert run.cleanup_stale_service_state() == "invalid"
    assert not state.exists()

    # PID 已退出 → stale_pid 并删除
    state.write_text(json.dumps({"pid": 99999999, "port": 8765}), encoding="utf-8")
    assert run.cleanup_stale_service_state() == "stale_pid"
    assert not state.exists()

    # PID 存活但端口未监听 → port_closed 并删除
    import os
    state.write_text(json.dumps({"pid": os.getpid(), "port": 8765}), encoding="utf-8")
    monkeypatch.setattr(run, "check_port", lambda p: False)
    assert run.cleanup_stale_service_state() == "port_closed"
    assert not state.exists()

    # PID 存活且端口在监听 → alive，保留
    state.write_text(json.dumps({"pid": os.getpid(), "port": 8765}), encoding="utf-8")
    monkeypatch.setattr(run, "check_port", lambda p: True)
    assert run.cleanup_stale_service_state() == "alive"
    assert state.exists()


def test_pid_alive_checks_current_process(monkeypatch):
    import os
    assert run._pid_alive(os.getpid()) is True
    assert run._pid_alive(99999999) is False
    for bad in (None, "", "abc", -1, 0):
        assert run._pid_alive(bad) is False


def test_window_icon_path_prefers_meipass(monkeypatch, isolated_home):
    """打包态从 _MEIPASS 取 ico，源码态回退项目根；都没有则返回 None。"""
    import sys as _sys

    fake_meipass = Path(isolated_home) / "meipass"
    fake_meipass.mkdir()
    ico = fake_meipass / "downloadkit.ico"
    ico.write_bytes(b"\x00\x00\x01\x00")
    monkeypatch.setattr(_sys, "_MEIPASS", str(fake_meipass), raising=False)
    monkeypatch.setattr(run, "__file__", str(Path(isolated_home) / "none" / "run.py"))
    assert run._window_icon_path() == str(ico)


def test_create_window_icon_only_when_supported(monkeypatch, isolated_home):
    """当前 pywebview 的 create_window 不支持 icon 参数，绝不传入。

    2026-12-21 事故：无条件传 icon 导致
    TypeError: create_window() got an unexpected keyword argument 'icon'，
    软件启动失败。Windows 任务栏图标默认取 exe 内嵌图标，无需传参。
    """
    import sys as _sys

    ico = Path(isolated_home) / "downloadkit.ico"
    ico.write_bytes(b"\x00\x00\x01\x00")
    monkeypatch.setattr(_sys, "_MEIPASS", str(isolated_home), raising=False)
    monkeypatch.setattr(run, "__file__", str(Path(isolated_home) / "run.py"))

    # 当前环境：不支持 icon → 不传，能正常启动
    kwargs = run._build_window_kwargs("http://127.0.0.1:8765", 10, 20, supports_icon=False)
    assert "icon" not in kwargs
    assert kwargs["title"] == run.WINDOW_TITLE
    assert kwargs["url"] == "http://127.0.0.1:8765"

    # 假想支持 icon 的版本：才会带图标参数
    kwargs2 = run._build_window_kwargs("http://x", 1, 2, supports_icon=True)
    assert kwargs2.get("icon") == str(ico)

    # main() 里用 inspect 动态探测，写死 supports_icon=False 已回潮保护
    src = (ROOT / "run.py").read_text(encoding="utf-8")
    assert "inspect.signature(webview.create_window).parameters" in src
    assert "supports_icon=supports_icon" in src


def test_window_kwargs_without_icon(monkeypatch, isolated_home):
    """没有 ico 时即使版本支持也不塞 icon。"""
    monkeypatch.setattr(run, "_window_icon_path", lambda: None)
    kwargs = run._build_window_kwargs("http://x", None, None, supports_icon=True)
    assert "icon" not in kwargs


def test_wake_via_service_route_absent_returns_false(monkeypatch, isolated_home):
    """旧版实例没有该路由（404）→ False，回退 Win32；日志须标明「旧版实例」。"""
    logs = []
    monkeypatch.setattr(run, "log", lambda msg: logs.append(str(msg)))
    run._write_service_state(8799)
    monkeypatch.setattr(run, "check_port", lambda p: True)

    def raise_404(*a, **k):
        raise run.urllib.error.HTTPError(
            "http://x/api/window/focus", 404, "Not Found", {}, io.BytesIO(b""))

    monkeypatch.setattr(run.urllib.request, "urlopen", raise_404)
    assert run._wake_via_service() is False
    assert run._last_instance_issue["kind"] == "old_version_404"
    assert any("旧版" in line and "HTTP 404" in line for line in logs), logs
    assert not any("没有活跃实例" in line for line in logs), logs


def test_wake_404_query_version_identifies_old_build(monkeypatch, isolated_home):
    """404 时进一步探 /api/version，日志与提示能带上旧版版本号。"""
    logs = []
    monkeypatch.setattr(run, "log", lambda msg: logs.append(str(msg)))
    run._write_service_state(8799)
    monkeypatch.setattr(run, "check_port", lambda p: True)

    class VersionResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"version": "0.9.0"}'

    def fake_urlopen(req, *a, **k):
        url = getattr(req, "full_url", str(req))
        if url.endswith("/api/version"):
            return VersionResp()
        raise run.urllib.error.HTTPError(
            url, 404, "Not Found", {}, io.BytesIO(b""))

    monkeypatch.setattr(run.urllib.request, "urlopen", fake_urlopen)
    assert run._wake_via_service() is False
    assert run._last_instance_issue == {
        "kind": "old_version_404", "port": 8799, "version": "0.9.0"}
    shown = []
    monkeypatch.setattr(run, "show_error_dialog",
                        lambda title, msg: shown.append((title, msg)))
    run._notify_existing_instance_failure()
    assert shown and "旧版" in shown[0][1] and "0.9.0" in shown[0][1]
    assert "结束旧的 downloadkit 进程" in shown[0][1]


def test_wake_timeout_is_classified(monkeypatch, isolated_home):
    logs = []
    monkeypatch.setattr(run, "log", lambda msg: logs.append(str(msg)))
    run._write_service_state(8799)
    monkeypatch.setattr(run, "check_port", lambda p: True)

    def raise_timeout(*a, **k):
        raise TimeoutError("timed out")

    monkeypatch.setattr(run.urllib.request, "urlopen", raise_timeout)
    assert run._wake_via_service() is False
    assert run._last_instance_issue["kind"] == "timeout"
    assert any("请求超时" in line for line in logs), logs
    shown = []
    monkeypatch.setattr(run, "show_error_dialog",
                        lambda title, msg: shown.append((title, msg)))
    run._notify_existing_instance_failure(action_failed=True)
    assert shown and "右键动作未能转发" in shown[0][1]


def test_forward_shell_action_404_marks_old_instance(monkeypatch, isolated_home):
    logs = []
    monkeypatch.setattr(run, "log", lambda msg: logs.append(str(msg)))
    run._write_service_state(8799)
    monkeypatch.setattr(run, "check_port", lambda p: True)

    def raise_404(*a, **k):
        raise run.urllib.error.HTTPError(
            "http://x/api/shell/action", 404, "Not Found", {}, io.BytesIO(b""))

    monkeypatch.setattr(run.urllib.request, "urlopen", raise_404)
    assert run._forward_shell_action({"action": "download_clipboard"}) is False
    assert run._last_instance_issue["kind"] == "old_version_404"
    assert any("旧版" in line and "/api/shell/action" in line for line in logs), logs


def test_main_prompts_when_wake_fails_instead_of_silent_exit():
    """二次启动失败不能再静默退出：main 必须调用可感知提示。"""
    src = (ROOT / "run.py").read_text(encoding="utf-8")
    assert src.count("_notify_existing_instance_failure()") >= 1
    assert "_notify_existing_instance_failure(action_failed=True)" in src
    assert "未能唤出已有窗口（可能为无界面后台实例），静默退出" not in src


def test_wake_existing_instance_falls_back_to_win32(monkeypatch):
    monkeypatch.setattr(run, "_wake_via_service", lambda: False)
    win32 = []
    monkeypatch.setattr(
        run, "focus_existing_window", lambda: win32.append(1) or True)
    assert run.wake_existing_instance() is True
    assert win32 == [1]


def test_wake_existing_instance_prefers_http(monkeypatch):
    monkeypatch.setattr(run, "_wake_via_service", lambda: True)
    monkeypatch.setattr(
        run, "focus_existing_window",
        lambda: pytest.fail("HTTP 成功时不该再走 Win32"))
    assert run.wake_existing_instance() is True
