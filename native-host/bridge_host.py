# -*- coding: utf-8 -*-
"""DownloadKit native messaging host（Windows）。

职责：浏览器插件请求「启动 DownloadKit 后台服务」时，
用 pythonw.exe 静默拉起 run.py --headless，并等待服务端口就绪，
把结果写回浏览器。

协议：Chrome/Edge 原生消息（stdin 前 4 字节小端长度 + UTF-8 JSON，
stdout 同格式回一条）。本 host 是「一次性」：收一条消息、处理、回一条、退出，
生命周期短，不占用常驻句柄。

pythonw 兼容：不依赖 sys.stdout/sys.stdin（pythonw 下无效），
一律用 os.read/os.write 在 fd 0/1 上操作管道字节。

安装：见 install_host.bat（写 HKCU 注册表 + 派生扩展 ID）。
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

# 项目根目录定位：
#  - 源码模式：本文件在 <root>/native-host/bridge_host.py → 上两级
#  - frozen (PyInstaller onefile)：exe 在 <root>/native-host/dist/bridge_host.exe → 上两级
if getattr(sys, "frozen", False):
    _ROOT = Path(sys.executable).resolve().parent.parent.parent
else:
    _ROOT = Path(__file__).resolve().parent.parent
RUN_PY = _ROOT / "run.py"
VERSIONED_PYTHONW = _ROOT / ".venv" / "Scripts" / "pythonw.exe"
DIST_EXE = _ROOT / "dist" / "downloadkit.exe"
PORT = 8765
HEALTH_PATH = "/openapi.json"
READY_TIMEOUT_S = 30  # 首次启动可能要下浏览器/登录态，放宽


def _read_message():
    """从 fd 0 读一条 native messaging 消息，返回 dict 或 None。"""
    header = os.read(0, 4)
    if not header or len(header) < 4:
        return None
    length = int.from_bytes(header, "little")
    payload = b""
    while len(payload) < length:
        chunk = os.read(0, length - len(payload))
        if not chunk:
            return None
        payload += chunk
    try:
        return json.loads(payload.decode("utf-8"))
    except Exception:
        return None


def _write_message(obj):
    """向 fd 1 写一条 native messaging 消息。"""
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    os.write(1, len(payload).to_bytes(4, "little") + payload)


def _port_alive():
    """探测本地服务端口是否已就绪。"""
    import socket

    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.5):
            return True
    except OSError:
        return False


def _launch_service():
    """启动 run.py --headless（若尚未运行则不重复拉起）。"""
    if _port_alive():
        return {"status": "already_running", "port": PORT}

    if not RUN_PY.is_file():
        return {"status": "error", "error": f"找不到 run.py: {RUN_PY}"}

    # 启动器选择（frozen 时 _ROOT 已指向项目根，两套路径都有效）：
    #  1. 项目虚拟环境 pythonw（源码/开发模式）
    #  2. dist/downloadkit.exe（纯便携包：只有两个 exe，无 venv）
    launcher = None
    launcher_is_exe = False  # True = 打包主程序（自身即入口，不带 run.py 参数）
    if getattr(sys, "frozen", False):
        # 便携包：downloadkit.exe 与 bridge_host.exe 同目录（dist/）
        nearby = Path(sys.executable).resolve().parent / "downloadkit.exe"
        if nearby.is_file():
            launcher, launcher_is_exe = [nearby], True
    if launcher is None and VERSIONED_PYTHONW.is_file():
        launcher = [VERSIONED_PYTHONW]
    if launcher is None:
        alt = VERSIONED_PYTHONW.with_name("python.exe")
        if alt.is_file():
            launcher = [alt]
    if launcher is None:
        if DIST_EXE.is_file():
            launcher, launcher_is_exe = [DIST_EXE], True
        else:
            return {"status": "error", "error": f"找不到可启动程序（.venv 与 dist 均缺失）: { _ROOT}"}

    creationflags = 0
    for f in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS", "CREATE_NO_WINDOW"):
        creationflags |= getattr(subprocess, f, 0)

    try:
        cmd = [*launcher, "--headless"] if launcher_is_exe else [*launcher, str(RUN_PY), "--headless"]
        subprocess.Popen(
            cmd,
            cwd=str(_ROOT),
            creationflags=creationflags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as e:  # noqa: BLE001
        return {"status": "error", "error": f"启动失败: {e}"}

    # 等待端口就绪（单实例锁：已有实例时新进程会静默退出，等它即可）
    deadline = time.time() + READY_TIMEOUT_S
    while time.time() < deadline:
        if _port_alive():
            return {"status": "started", "port": PORT}
        time.sleep(0.5)
    return {"status": "error", "error": "服务启动超时（请查看项目目录 downloadkit.log）"}


def main():
    msg = _read_message()
    # 无消息 = 浏览器直接退出/探测失败，静默结束
    action = (msg or {}).get("type")
    if action == "ping":
        _write_message({"ok": True, "kind": "ping", "root": str(_ROOT)})
    elif action == "launch":
        result = _launch_service()
        _write_message({"ok": result["status"] != "error", **result})
    else:
        _write_message({"ok": False, "error": "unknown action", "action": action})


if __name__ == "__main__":
    main()