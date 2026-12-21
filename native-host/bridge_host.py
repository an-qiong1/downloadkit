# -*- coding: utf-8 -*-
"""DownloadKit native messaging host（Windows）。

职责：浏览器插件请求「启动 DownloadKit 后台服务」时，
静默拉起 run.py --headless / downloadkit exe --headless，并等待服务端口就绪，
把结果写回浏览器。

协议：Chrome/Edge 原生消息（stdin 前 4 字节小端长度 + UTF-8 JSON，
stdout 同格式回一条）。本 host 是「一次性」：收一条消息、处理、回一条、退出，
生命周期短，不占用常驻句柄。

pythonw 兼容：不依赖 sys.stdout/sys.stdin（pythonw 下无效），
一律用 os.read/os.write 在 fd 0/1 上操作管道字节。

安装：见 install_host.bat（开发仓库注册）；插件分发包自带 install.bat / install.ps1
      （复制 native host 到 %LOCALAPPDATA%\\DownloadKit 并写 HKCU 注册表）。
"""

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

# 目录定位：
#  - 源码模式：本文件在 <root>/native-host/bridge_host.py → 上两级
#  - frozen (PyInstaller onefile)：exe 在 <root>/native-host/dist/bridge_host.exe → 上两级
#  - 安装版：exe 在 %LOCALAPPDATA%\DownloadKit\native-host\dist\bridge_host.exe，
#    桌面版 / 源码根位置由同目录 launcher.json（安装器写入）指定
if getattr(sys, "frozen", False):
    _EXE_DIR = Path(sys.executable).resolve().parent
    _ROOT = _EXE_DIR.parent.parent
else:
    _EXE_DIR = Path(__file__).resolve().parent
    _ROOT = _EXE_DIR.parent
RUN_PY = _ROOT / "run.py"
VERSIONED_PYTHONW = _ROOT / ".venv" / "Scripts" / "pythonw.exe"
DIST_EXE = _ROOT / "dist" / "downloadkit.exe"
PORT = 8765  # 默认端口；实际端口优先从 ~/.downloadkit/service.json 读（run.py 会 8765→8800 顺延）
HEALTH_PATH = "/openapi.json"
READY_TIMEOUT_S = 30  # 首次启动可能要下浏览器/登录态，放宽


def _read_launcher_config():
    """读取 launcher.json（安装器写入的同目录/上级配置）；读不到返回 {}。"""
    paths = []
    env_path = os.environ.get("DOWNLOADKIT_LAUNCHER")
    if env_path:
        paths.append(Path(env_path))
    paths.append(_EXE_DIR / "launcher.json")
    if _EXE_DIR.name.lower() == "dist":
        paths.append(_EXE_DIR.parent / "launcher.json")
    for p in paths:
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return {}


def _candidate_roots(cfg):
    """按优先级列出可能包含 run.py/.venv 或 dist/downloadkit*.exe 的根目录。"""
    roots = []

    def add(value):
        if not value:
            return
        try:
            p = Path(value).expanduser()
        except Exception:
            return
        if p not in roots:
            roots.append(p)

    add(cfg.get("root"))
    add(os.environ.get("DOWNLOADKIT_HOME"))
    add(_ROOT)
    if getattr(sys, "frozen", False):
        add(_EXE_DIR)
        add(_EXE_DIR.parent)
    return roots


def _find_desktop_exes(folder):
    """找 folder 下的 downloadkit.exe / downloadkit_v*.exe（新到旧）。"""
    if not folder.is_dir():
        return []
    out = []
    for pat in ("downloadkit.exe", "downloadkit_v*.exe"):
        out.extend(folder.glob(pat))
    out = [p for p in out if p.is_file()]
    return sorted(set(out), key=lambda p: p.stat().st_mtime, reverse=True)


def _iter_launchers(cfg):
    """生成候选 (cmd, cwd, 来源)；调用方取第一个即可。"""
    # 0) 安装器 launcher.json 或环境变量显式指定的桌面版 exe
    explicit = []
    if cfg.get("desktop_exe"):
        explicit.append(cfg["desktop_exe"])
    if os.environ.get("DOWNLOADKIT_EXE"):
        explicit.append(os.environ["DOWNLOADKIT_EXE"])
    for raw in explicit:
        try:
            exe = Path(raw).expanduser()
        except Exception:
            continue
        if exe.is_file():
            yield [str(exe), "--headless"], exe.parent, "config"

    # 1) 源码根（.venv pythonw + run.py）或打包目录（dist/downloadkit*.exe）
    for root in _candidate_roots(cfg):
        run_py = root / "run.py"
        if run_py.is_file():
            for name in ("pythonw.exe", "python.exe"):
                py = root / ".venv" / "Scripts" / name
                if py.is_file():
                    yield [str(py), str(run_py), "--headless"], root, "source"
                    break
        seen = set()
        for folder in (root / "dist", root):
            for exe in _find_desktop_exes(folder):
                key = str(exe).lower()
                if key in seen:
                    continue
                seen.add(key)
                yield [str(exe), "--headless"], exe.parent, "desktop-exe"

    # 2) 桌面安装版默认位置（Inno Setup: {localappdata}\Programs\downloadkit）
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for rel in (r"Programs\downloadkit\downloadkit.exe",
                    r"Programs\DownloadKit\downloadkit.exe",
                    r"DownloadKit\downloadkit.exe"):
            exe = Path(local) / rel
            if exe.is_file():
                yield [str(exe), "--headless"], exe.parent, "installed"


def _service_port():
    """读 run.py 落盘的真实端口；读不到退回默认 8765。

    原实现死认 8765 + 纯 TCP connect：8765 被别的程序占用会误判"服务已运行"
    （扩展连到错误程序）；或 DownloadKit 已顺延到 8766 却判定没开、重复拉起
    （单实例互斥让新进程静默退出→等 30s 超时）。
    """
    try:
        state = json.loads((Path.home() / ".downloadkit" / "service.json").read_text(encoding="utf-8"))
        port = int(state.get("port", 0))
        return port if 1 <= port <= 65535 else PORT
    except Exception:
        return PORT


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


def _port_alive(port=None):
    """探测本地服务是否真的是 DownloadKit（HTTP 健康检查，非纯 TCP connect）。

    纯 connect 会把占用 8765 的任意程序误判成"DownloadKit 已运行"。
    """
    import urllib.request

    port = port or _service_port()
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}{HEALTH_PATH}", timeout=1.0
        ) as resp:
            return resp.status == 200
    except Exception:
        return False


def _connected_marker_path():
    """扩展连接标记文件：~/.downloadkit/plugin_connected.json。"""
    return Path.home() / ".downloadkit" / "plugin_connected.json"


def _detect_browser_name(user_agent=""):
    """从扩展上报的 UA 粗略识别浏览器（只用于展示和按浏览器记录连接）。"""
    text = (user_agent or "").lower()
    if "edg/" in text or "edge/" in text:
        return "edge"
    if "opr/" in text:
        return "opera"
    if "firefox/" in text:
        return "firefox"
    if "chrome/" in text or "chromium/" in text:
        return "chrome"
    return "browser"


def _record_connected(version="", user_agent=""):
    """记录一次扩展启动握手；返回识别出的浏览器名。

    文件结构：
      {"connections": {"edge": {"version": "0.5.2", "connected_at": "...", "ua": "..."}},
       "updated_at": "..."}
    与桌面端 /api/plugin/status 共用该文件，用来判断插件是否真的装进了浏览器。
    """
    path = _connected_marker_path()
    browser = _detect_browser_name(user_agent)
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    data = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    connections = data.get("connections")
    if not isinstance(connections, dict):
        connections = {}
    connections[browser] = {
        "version": str(version or ""),
        "connected_at": now,
        "ua": str(user_agent or "")[:300],
    }
    data["connections"] = connections
    data["updated_at"] = now
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return browser


def _launch_service():
    """启动 headless 服务（若尚未运行则不重复拉起）；支持源码根/便携版/安装版。"""
    real_port = _service_port()
    if _port_alive(real_port):
        return {"status": "already_running", "port": real_port}

    # 启动器选择见 _iter_launchers：显式桌面 exe → 源码 .venv + run.py →
    # dist/downloadkit*.exe → 桌面安装版默认路径。
    launcher = None
    launcher_cwd = _ROOT
    for cmd, cwd, _source in _iter_launchers(_read_launcher_config()):
        launcher, launcher_cwd = cmd, cwd
        break
    if launcher is None:
        return {"status": "error",
                "error": f"找不到可启动程序（.venv、dist 与桌面版均缺失）: {_ROOT}"}

    creationflags = 0
    for f in ("CREATE_NEW_PROCESS_GROUP", "DETACHED_PROCESS", "CREATE_NO_WINDOW"):
        creationflags |= getattr(subprocess, f, 0)

    try:
        subprocess.Popen(
            launcher,
            cwd=str(launcher_cwd),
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
        # 服务启动后真实端口写进 service.json（可能已顺延到 8766~8800），
        # 这里按状态文件探测并回传真实端口，别再死报 8765。
        now_port = _service_port()
        if _port_alive(now_port):
            return {"status": "started", "port": now_port}
        time.sleep(0.5)
    return {"status": "error", "error": "服务启动超时（请查看项目目录 downloadkit.log）"}


def main():
    msg = _read_message()
    # 无消息 = 浏览器直接退出/探测失败，静默结束
    action = (msg or {}).get("type")
    if action == "ping":
        _write_message({"ok": True, "kind": "ping", "root": str(_ROOT)})
    elif action == "hello":
        version = str((msg or {}).get("v") or (msg or {}).get("version") or "")
        user_agent = str((msg or {}).get("ua") or "")
        try:
            browser = _record_connected(version, user_agent)
            recorded = True
        except Exception as exc:  # noqa: BLE001
            browser = ""
            recorded = False
            error = str(exc)
        else:
            error = ""
        _write_message({
            "ok": recorded,
            "kind": "hello",
            "browser": browser,
            "recorded": recorded,
            **({"error": error} if error else {}),
        })
    elif action == "launch":
        result = _launch_service()
        _write_message({"ok": result["status"] != "error", **result})
    else:
        _write_message({"ok": False, "error": "unknown action", "action": action})


if __name__ == "__main__":
    main()
