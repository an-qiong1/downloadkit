"""网易云登录模块 `downloadkit/netease_login.py` 的单元测试。

重点：状态机、子进程 JSON 事件解析、_read_line 的二进制解码、二维码路径。
不触发真实扫码/真实子进程（避免依赖 MDA 运行时的网络与凭据）。
"""
import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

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