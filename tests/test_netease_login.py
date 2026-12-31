"""网易云登录模块 `downloadkit/netease_login.py` 的单元测试。

重点：状态机、子进程 JSON 事件解析、_read_line 的二进制解码、二维码路径。
不触发真实扫码/真实子进程（避免依赖 MDA 运行时的网络与凭据）。
"""
import asyncio
import io
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit import netease_login as nl


class TestHandleEvent:
    """子进程 JSON 事件 → 状态的解析。"""

    def test_start_event_sets_waiting(self):
        state = nl._state
        state.status = nl.LOGIN_STARTING
        evt = {"success": True, "stage": "start",
               "qr_image": r"C:\tmp\a.png", "qr_url": "http://x"}
        nl._handle_event(evt)
        assert state.status == nl.LOGIN_WAITING
        assert state.qr_image == Path(r"C:\tmp\a.png")

    def test_state_802_message(self):
        state = nl._state
        nl._handle_event({"success": True, "stage": "state", "code": 802,
                          "message": "已扫码请确认"})
        assert state.message == "已扫码请确认"
        assert state.status == nl.LOGIN_WAITING

    def test_saved_event_success(self):
        state = nl._state
        evt = {"success": True, "stage": "saved", "music_u_len": 674}
        nl._handle_event(evt)
        assert state.status == nl.LOGIN_SUCCESS
        assert state.result is not None

    def test_failure_sets_failed(self):
        state = nl._state
        state.status = nl.LOGIN_WAITING  # 从干净状态开始
        nl._handle_event({"success": False, "stage": "state",
                          "error": "二维码过期，请重试"})
        assert state.status == nl.LOGIN_FAILED
        assert "二维码过期" in state.message

    def test_failure_does_not_override_success(self):
        # 已经 success 的流程，迟到的失败事件不能把状态打回 failed
        state = nl._state
        state.status = nl.LOGIN_SUCCESS
        nl._handle_event({"success": False, "stage": "state", "error": "x"})
        assert state.status == nl.LOGIN_SUCCESS


class TestReadLine:
    async def test_decodes_bytes(self):
        proc = MagicMock()
        proc.stdout = MagicMock()
        proc.stdout.readline = lambda: b'{"stage": "start", "success": true}\n'
        line = await nl._read_line(proc)
        assert isinstance(line, str)
        assert json.loads(line)["stage"] == "start"

    async def test_eof_returns_none(self):
        proc = MagicMock()
        proc.stdout = MagicMock()
        proc.stdout.readline = lambda: b""
        assert await nl._read_line(proc) is None


class TestStartFlow:
    async def test_returns_error_when_no_component(self, monkeypatch):
        # 无 MDA 运行时 / 无脚本 → 返回 ok=False + 说明
        monkeypatch.setattr(nl, "_py_argv", lambda: None)
        state = nl._state
        state.status = nl.LOGIN_IDLE
        r = await nl._start_flow(60)
        assert r["ok"] is False
        assert "MDA" in r["error"]


class TestStatus:
    def test_login_status_shape(self):
        nl._state.status = nl.LOGIN_WAITING
        nl._state.qr_image = Path("/x/a.png")
        snap = nl._state.snapshot()
        assert snap["status"] == nl.LOGIN_WAITING
        assert snap["login_running"] is True
        assert "qr_ready" in snap
        assert "elapsed" in snap


# ── 2026-12-31：扫码登录成功后二维码必须消失 ──────────────────────
class _FakePopen:
    """伪子进程：stdout 预置 JSON 事件行，读到 EOF 即结束。"""

    def __init__(self, data: bytes):
        self.stdout = io.BytesIO(data)
        self._rc = None

    def poll(self):
        return self._rc

    def terminate(self):
        self._rc = -15


class TestQrCleanupOnFinish:
    """登录成功/失败/中断后：qr_ready 变 false、临时 PNG 被删、qr_image_path 返回 None。"""

    def test_saved_event_clears_qr(self, tmp_path):
        qr = tmp_path / "ne.png"
        qr.write_bytes(b"png")
        nl._state.status = nl.LOGIN_WAITING
        nl._state.qr_image = qr
        nl._handle_event({"success": True, "stage": "saved"})
        snap = nl._state.snapshot()
        assert snap["status"] == nl.LOGIN_SUCCESS
        assert snap["login_running"] is False
        assert snap["qr_ready"] is False
        assert nl._state.qr_image is None
        assert not qr.exists()
        assert nl.qr_image_path() is None

    def test_qr_ready_false_when_not_running(self, tmp_path):
        qr = tmp_path / "ne2.png"
        qr.write_bytes(b"png")
        nl._state.status = nl.LOGIN_SUCCESS
        nl._state.qr_image = qr
        snap = nl._state.snapshot()
        assert snap["qr_ready"] is False, "终态不许再报 qr_ready"
        assert nl.qr_image_path() is None
        qr.unlink(missing_ok=True)
        nl._state.qr_image = None

    async def test_flow_eof_while_waiting_marks_failed_and_clears_qr(
            self, tmp_path, monkeypatch):
        """子进程未发终态就退出（EOF）→ 状态兜底为 failed，不再卡在 waiting"""
        qr = tmp_path / "ne3.png"
        qr.write_bytes(b"png")
        data = (json.dumps({"success": True, "stage": "start",
                            "qr_image": str(qr)}) + "\n").encode()
        monkeypatch.setattr(nl.subprocess, "Popen", lambda *a, **k: _FakePopen(data))
        monkeypatch.setattr(nl, "_mda_env", lambda: {})
        nl._state.status = nl.LOGIN_IDLE
        nl._state.qr_image = None
        await nl._run_flow(["python", "x.py"], 5, qr)
        snap = nl._state.snapshot()
        assert snap["status"] == nl.LOGIN_FAILED
        assert snap["login_running"] is False, "不能永远停在 login_running=true"
        assert snap["qr_ready"] is False
        assert "中断" in snap["message"]
        assert nl._state.qr_image is None
        assert not qr.exists()

    async def test_flow_success_clears_qr(self, tmp_path, monkeypatch):
        """完整成功事件流：saved 后二维码清掉、状态 success、轮询可停"""
        qr = tmp_path / "ne4.png"
        qr.write_bytes(b"png")
        events = [
            {"success": True, "stage": "start", "qr_image": str(qr)},
            {"success": True, "stage": "state", "code": 801, "message": "等待扫码"},
            {"success": True, "stage": "state", "code": 803, "message": "登录成功"},
            {"success": True, "stage": "saved"},
        ]
        data = ("\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n").encode()
        monkeypatch.setattr(nl.subprocess, "Popen", lambda *a, **k: _FakePopen(data))
        monkeypatch.setattr(nl, "_mda_env", lambda: {})
        monkeypatch.setattr(nl, "_reset_vip_cache", lambda: None)
        monkeypatch.setattr(nl, "_invalidate_status_cache", lambda: None)
        nl._state.status = nl.LOGIN_IDLE
        nl._state.qr_image = None
        await nl._run_flow(["python", "x.py"], 5, qr)
        snap = nl._state.snapshot()
        assert snap["status"] == nl.LOGIN_SUCCESS
        assert snap["login_running"] is False
        assert snap["qr_ready"] is False
        assert nl._state.qr_image is None
        assert not qr.exists()


def test_frontend_js_stops_and_hides_on_login_success():
    """前端兜底：logged_in 分支停止轮询并收起二维码；refresh 非运行态也隐藏"""
    js = (Path(__file__).resolve().parent.parent / "downloadkit" / "static"
          / "js" / "netease-login.js").read_text(encoding="utf-8")
    logged_block = js[js.index("if (d.logged_in) {"):js.index("setButtons('busy');")]
    assert "stopPolling()" in logged_block, "已登录分支必须停掉轮询"
    assert "showQr(false)" in logged_block, "已登录分支必须收起二维码"
    refresh_block = js[js.index("function refresh()"):js.index("function startLogin()")]
    assert "showQr(false)" in refresh_block, "refresh 非运行态要清掉残留二维码"
