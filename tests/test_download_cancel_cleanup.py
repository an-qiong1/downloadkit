# -*- coding: utf-8 -*-
"""下载取消时 .tmp 清理回归（Windows 文件占用坑）。

根因：旧实现在 `with open(temp_path)` 块内 `temp_path.unlink()`，
Windows 不允许删除仍被打开的文件 → 抛 PermissionError 掩盖 CancelException，
.tmp 半截文件残留、任务被误记成 failed。修复：先 break 出 with、句柄关闭后
再 unlink + raise CancelException。

本测试用本地标准库 http.server 提供支持 Range 的慢速流，完全离线、不联网、
不碰真实下载目录。负控：把修复改回块内 unlink 时，test_cancel 必红。
"""
from __future__ import annotations

import asyncio
import http.server
import re
import threading

import httpx
import pytest

from downloadkit import utils as U
import downloadkit.download_queue as DQ
from downloadkit.download_queue import DownloadQueue
from downloadkit.exceptions import CancelException

PAYLOAD = b"X" * (128 * 1024)
_ctrl = {"slow": False, "half_only_once": False, "stream_count": 0}


class _RangeHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        m = re.match(r"bytes=(\d+)-", self.headers.get("Range", ""))
        start = int(m.group(1)) if m else 0
        body = PAYLOAD[start:]
        total = len(PAYLOAD)
        is_range = bool(m)
        _ctrl["stream_count"] += 1
        half = _ctrl["half_only_once"] and _ctrl["stream_count"] == 1
        try:
            self.send_response(206 if is_range else 200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Accept-Ranges", "bytes")
            if is_range:
                self.send_header("Content-Range", f"bytes {start}-{total-1}/{total}")
            self.end_headers()
            sent = 0
            for i in range(0, len(body), 8192):
                if _ctrl["slow"]:
                    import time
                    time.sleep(0.01)
                piece = body[i:i + 8192]
                self.wfile.write(piece)
                sent += len(piece)
                if half and sent >= len(body) // 2:
                    break
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    _ctrl.update(slow=False, half_only_once=False, stream_count=0)
    yield f"http://127.0.0.1:{srv.server_address[1]}/file"
    srv.shutdown()


@pytest.fixture
def queue(monkeypatch):
    q = DownloadQueue()
    # download_file 内部 `from .download_queue import download_queue`，
    # 必须替换模块全局实例，替换 utils 模块属性无效。
    monkeypatch.setattr(DQ, "download_queue", q)
    return q


@pytest.mark.asyncio
async def test_cancel_raises_cancel_exception_and_removes_tmp(server, queue, tmp_path):
    """取消下载：必须抛 CancelException、不留产物、不留 .tmp。"""
    _ctrl["slow"] = True
    tid = "cancel_case"
    fp = tmp_path / "cancel.mp4"

    async def cancel_soon():
        await asyncio.sleep(0.005)
        queue.cancel_task(tid)

    task = asyncio.create_task(cancel_soon())
    caught = None
    async with httpx.AsyncClient() as client:
        try:
            await U.download_file(client, server, fp, task_id=tid)
        except Exception as e:
            caught = e
    await task

    assert isinstance(caught, CancelException), \
        f"取消应抛 CancelException，实际: {type(caught).__name__}: {caught}"
    assert not fp.exists(), "取消后不应有正式产物"
    assert not (tmp_path / "cancel.mp4.tmp").exists(), "取消后 .tmp 半截文件应被清理"


@pytest.mark.asyncio
async def test_resume_after_partial_stream(server, queue, tmp_path):
    """中途断流后续传：.tmp 保留已下载字节，Range 续传补齐完整文件。"""
    _ctrl["slow"] = False
    _ctrl["half_only_once"] = True
    _ctrl["stream_count"] = 0
    fp = tmp_path / "resume.mp4"
    tmp = tmp_path / "resume.mp4.tmp"

    async with httpx.AsyncClient() as client:
        with pytest.raises(Exception):
            await U.download_file(client, server, fp)
        partial = tmp.stat().st_size if tmp.exists() else 0
        assert 0 < partial < len(PAYLOAD), f"断流后 .tmp 大小异常: {partial}"
        await U.download_file(client, server, fp)

    assert fp.exists() and fp.stat().st_size == len(PAYLOAD), "续传后文件应完整"
    assert not tmp.exists(), "续传后 .tmp 应被清理"
