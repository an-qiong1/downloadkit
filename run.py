"""One-click launcher for downloadkit desktop app.

Starts the FastAPI server in-process (no subprocess — works with PyInstaller)
and opens a native pywebview window pointing at it. No browser required.

PyInstaller-compatible: no console window in windowed mode, all uvicorn
sys.stdout / sys.stderr issues handled.
"""

import atexit
import copy
import ctypes
import json
import logging
import logging.handlers
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

HOST = "127.0.0.1"
PORT = 8765
WINDOW_TITLE = "DownloadKit"
# 2026-09-27 用户反馈：1280×800 在 1080p（系统缩放 125%）下几乎占满屏，
# 而且 pywebview 不给 x/y 时窗口默认落在屏幕左上角。改小一号并居中。
WINDOW_WIDTH = 1120
WINDOW_HEIGHT = 700
# 拖到比这个更小，240px 侧边栏 + 内容区就排不开了
WINDOW_MIN_WIDTH = 1000
WINDOW_MIN_HEIGHT = 640
WEBVIEW2_DOWNLOAD_URL = (
    "https://developer.microsoft.com/en-us/microsoft-edge/webview2/"
)

# 启动必需的三方依赖（缺任何一个都不能跑）
REQUIRED_MODULES = ("uvicorn", "fastapi", "webview")

# 防止反复重启的环境变量标记
RELAUNCH_FLAG = "DOWNLOADKIT_VENV_RELAUNCHED"


# ---------- 虚拟环境自举 ----------

def missing_modules() -> list:
    """返回当前解释器里缺失的必需依赖名（空列表表示齐全）。"""
    import importlib.util

    missing = []
    for name in REQUIRED_MODULES:
        try:
            if importlib.util.find_spec(name) is None:
                missing.append(name)
        except (ImportError, ValueError):
            missing.append(name)
    return missing


def venv_python(interactive: bool) -> Path | None:
    """定位项目 .venv 里的解释器，找不到返回 None。"""
    root = Path(__file__).resolve().parent
    scripts = root / ".venv" / "Scripts"
    # 有控制台用 python.exe（保留报错输出），否则用 pythonw.exe（不弹黑窗）
    for name in ("python.exe", "pythonw.exe") if interactive else ("pythonw.exe", "python.exe"):
        exe = scripts / name
        if exe.is_file():
            return exe
    return None


def relaunch_in_venv() -> bool:
    """依赖不全时，自动改用 .venv 的解释器重新启动自己。

    为什么需要这段：
      Windows 双击 .py 文件走的是「全局 Python」（如
      C:\\Users\\<用户>\\AppData\\Local\\Programs\\Python\\Python3xx\\python.exe），
      而不是项目的 .venv。全局环境里没装 uvicorn/fastapi/pywebview，
      双击 run.py 必然报 ModuleNotFoundError。
      这里做一次自举，让用户双击 run.py 就能跑，不用记命令。

    Returns:
        True  = 已启动新进程，本进程应立即退出
        False = 无需/无法切换，继续正常启动
    """
    if getattr(sys, "frozen", False):
        return False  # 打包后 sys.executable 就是本体，无虚拟环境概念

    if os.environ.get(RELAUNCH_FLAG) == "1":
        return False  # 已经切换过一次，别死循环

    try:
        missing = missing_modules()
    except Exception:
        return False
    if not missing:
        return False  # 当前解释器就是对的

    # 有真实控制台就保留它，方便看报错
    interactive = False
    try:
        interactive = bool(sys.stdout) and sys.stdout.isatty()
    except Exception:
        interactive = False

    exe = venv_python(interactive)
    if exe is None:
        return False

    try:
        if exe.resolve() == Path(sys.executable).resolve():
            return False  # 已经是 .venv 的解释器了，说明 .venv 本身缺依赖
    except OSError:
        pass

    env = os.environ.copy()
    env[RELAUNCH_FLAG] = "1"
    flags = 0
    if not interactive:
        # 双击场景：脱离当前控制台，父窗口关闭不影响子进程
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )

    log(f"依赖缺失 {missing}，改用虚拟环境重启: {exe}")
    try:
        # 透传命令行参数：start-headless.bat 可能带 --headless，
        # 自举重启后不能把参数弄丢
        subprocess.Popen(
            [str(exe), str(Path(__file__).resolve())] + sys.argv[1:],
            env=env,
            cwd=str(Path(__file__).resolve().parent),
            creationflags=flags,
        )
    except Exception:
        log(f"虚拟环境重启失败:\n{traceback.format_exc()}")
        return False
    return True


def report_missing_deps(missing: list) -> None:
    """依赖缺失时给出可照着做的中文提示，而不是裸露的 ModuleNotFoundError。"""
    root = Path(__file__).resolve().parent
    venv = root / ".venv"
    if not venv.is_dir():
        msg = (
            f"缺少运行依赖：{', '.join(missing)}\n\n"
            "并且没有找到项目的虚拟环境 .venv。\n\n"
            "请在项目文件夹里按住 Shift 右键 →「在此处打开 PowerShell 窗口」，"
            "然后依次执行：\n\n"
            "  python -m venv .venv\n"
            "  .venv\\Scripts\\pip install -e \".[media,dev,douyin,desktop]\"\n"
            "  .venv\\Scripts\\python -m playwright install chromium\n"
        )
    else:
        msg = (
            f"虚拟环境缺少依赖：{', '.join(missing)}\n\n"
            "请在项目文件夹里按住 Shift 右键 →「在此处打开 PowerShell 窗口」，"
            "然后执行：\n\n"
            "  .venv\\Scripts\\pip install -e \".[media,dev,douyin,desktop]\"\n"
            "  .venv\\Scripts\\python -m playwright install chromium\n"
        )
    show_error_dialog("DownloadKit - 缺少依赖", msg)


# ---------- file logging (windowed mode has no console) ----------

def _log_path() -> Path:
    """Log file location: next to the EXE (or in CWD for dev runs)."""
    if getattr(sys, "frozen", False):
        # PyInstaller onefile: sys.executable points to the EXE
        return Path(sys.executable).parent / "downloadkit.log"
    return Path.cwd() / "downloadkit.log"


# 日志轮转：downloadkit.log 此前只增不减，长跑会无限膨胀。
# 单文件超 _LOG_MAX_BYTES 就切一份，保留 _LOG_BACKUP_COUNT 份（约 25MB 上限）。
_LOG_MAX_BYTES = 5 * 1024 * 1024
_LOG_BACKUP_COUNT = 5
_LOG_FILE_HANDLER = None  # 共享的轮转处理器，惰性创建


def _app_log_handler() -> logging.handlers.RotatingFileHandler:
    """返回共享的轮转文件处理器（惰性创建）。

    log()（启动/生命周期日志）与 attach_app_file_log（应用日志）必须复用
    同一个实例：同一文件挂两个句柄时，轮转会把文件 rename，旧句柄仍指向
    旧 inode，导致后续日志写进已改名的备份、新文件收不到内容。
    """
    global _LOG_FILE_HANDLER
    if _LOG_FILE_HANDLER is None:
        path = _log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            str(path), maxBytes=_LOG_MAX_BYTES,
            backupCount=_LOG_BACKUP_COUNT, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "[%(asctime)s] %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
        _LOG_FILE_HANDLER = handler
    return _LOG_FILE_HANDLER


def log(msg: str) -> None:
    """追加一行带时间戳的日志到 downloadkit.log（轮转，best-effort，绝不抛错）。"""
    try:
        handler = _app_log_handler()
        record = logging.LogRecord(
            name="downloadkit.boot", level=logging.INFO,
            pathname=__file__, lineno=0, msg=msg, args=(), exc_info=None)
        handler.emit(record)
    except Exception:
        pass  # logging must never crash the app


# ---------- helpers ----------

def check_port(port: int) -> bool:
    """Return True if port is already listening."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(1)
    result = sock.connect_ex((HOST, port))
    sock.close()
    return result == 0


# ---------- 服务状态文件（R4-2） ----------

def _service_state_path() -> Path:
    """状态文件统一放 ~/.downloadkit/service.json（与 agent 注册表同级）。"""
    d = Path.home() / ".downloadkit"
    d.mkdir(parents=True, exist_ok=True)
    return d / "service.json"


def _package_version() -> str:
    """当前软件版本号：与 /api/version 同源（downloadkit.__version__）。

    2026-12-23 验收 P3-1：此前这里写的是 `__version__ if "__version__" in globals()`，
    但 run.py 从没定义过 __version__，service.json 的 version 永远为空串。
    """
    try:
        from downloadkit import __version__
        return str(__version__ or "")
    except Exception:
        return ""


# 最近一次唤起/转发失败的原因：main() 据此弹出能区分「旧版实例 / 超时 / 无实例」的提示
_last_instance_issue = {"kind": "", "port": 0, "version": ""}


def _set_instance_issue(kind: str, port=0, version: str = "") -> None:
    try:
        port_num = int(port or 0)
    except (TypeError, ValueError):
        port_num = 0
    _last_instance_issue.update(kind=str(kind or ""), port=port_num,
                                version=str(version or ""))


def _write_service_state(port: int) -> None:
    """启动成功后把实际端口、PID、启动时间、健康检查 URL 落盘。

    插件 / DSH 脚本 / 托盘统一读这里，不再各自扫端口（R4-2 要求）。
    用临时文件 + os.replace 原子替换，避免读到写一半的文件。
    """
    state = {
        "pid": os.getpid(),
        "port": port,
        "host": HOST,
        "url": f"http://{HOST}:{port}",
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "version": _package_version(),
        "health_check": f"http://{HOST}:{port}/health",
    }
    p = _service_state_path()
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False),
                   encoding="utf-8", newline="")
    os.replace(tmp, p)


def _remove_service_state(force: bool = False) -> None:
    """退出时删除状态文件，防止插件读到僵尸端口。只删本进程写的那份。"""
    p = _service_state_path()
    if not force:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("pid") not in (None, os.getpid()):
                return
        except (OSError, ValueError):
            pass
    try:
        p.unlink(missing_ok=True)
    except OSError:
        pass


def _discard_service_state(reason: str) -> bool:
    """删除失效的 service.json（僵尸记录），返回是否真的删掉了文件。"""
    p = _service_state_path()
    try:
        if not p.exists():
            return False
        p.unlink()
    except OSError:
        return False
    log(f"已清理僵尸 service.json: {reason}")
    return True


def cleanup_stale_service_state() -> str:
    """启动时检查 ~/.downloadkit/service.json，僵尸记录自动清理。

    返回：none / invalid / stale_pid / port_closed / alive。
    PID 仍存活时不在这里删（可能是正在启动的实例，端口尚未监听），交给
    单实例流程处理；只有 PID 不存在或端口确实没监听才视为僵尸记录。
    """
    p = _service_state_path()
    if not p.exists():
        return "none"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        _discard_service_state("文件损坏")
        return "invalid"
    if not isinstance(data, dict):
        _discard_service_state("内容不是 JSON 对象")
        return "invalid"
    pid = data.get("pid")
    if not _pid_alive(pid):
        _discard_service_state(f"PID {pid} 已不存在")
        return "stale_pid"
    try:
        port = int(data.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    if port <= 0 or not check_port(port):
        _discard_service_state(f"端口 {port} 未监听")
        return "port_closed"
    return "alive"


def _pid_alive(pid) -> bool:
    """判断 PID 是否仍是活进程（跨平台 best-effort）。

    强杀 / 断电退出时 service.json 会残留，里面记着已经不存在的 PID 和端口。
    唤醒、转发、探活如果照单全收，会拿僵尸端口去连，把新启动带偏。
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform.startswith("win"):
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            kernel32.CloseHandle(handle)
            return True
        except Exception:
            return True  # 判不准就当活着，避免误伤
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_service_state(validate: bool = True) -> dict | None:
    """读 service.json；validate=True 时丢弃僵尸记录（进程已退出）并顺手清理文件。"""
    try:
        data = json.loads(_service_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if validate and not _pid_alive(data.get("pid")):
        _discard_service_state(f"PID {data.get('pid')} 已不存在")
        return None
    return data


def _query_instance_version(port: int, data: dict | None = None) -> str:
    """尽量拿到对端实例真实版本号：优先探 /api/version，读不到再用 service.json。"""
    try:
        with urllib.request.urlopen(
            f"http://{HOST}:{port}/api/version", timeout=1
        ) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        if isinstance(body, dict):
            v = str(body.get("version") or "").strip()
            if v:
                return v
    except Exception:
        pass
    if isinstance(data, dict):
        return str(data.get("version") or "").strip()
    return ""


def find_available_port(start_port: int = 8765, max_port: int = 8800) -> int:
    for port in range(start_port, max_port + 1):
        if not check_port(port):
            return port
    raise RuntimeError(f"No available port in {start_port}-{max_port}")


def _is_own_process(name: str, cmdline: str) -> bool:
    """残留进程是不是 DownloadKit 自己（打桩给单测）。

    两种形态：打包后的 DownloadKit*.exe；源码运行的 python.exe run.py。
    别的程序占端口（比如 8800 的开发预览服务器）不能误杀。
    """
    name = (name or "").lower()
    cmdline = (cmdline or "").lower()
    if "downloadkit" in name:
        return True
    if name.startswith("python") and "run.py" in cmdline:
        return True
    return False


def _force_kill_port(port: int) -> list[int]:
    """强杀占着 port 的 DownloadKit 残留进程（僵尸进程兜底）。

    2026-12-31 方案 A T1：强杀/崩溃后遗留的同名进程会占着 8765，
    单实例互斥锁随进程退出已释放，但端口没释放，新实例只能顺延端口。
    这里只杀自己人（见 _is_own_process），杀完返回被杀的 PID 列表；
    psutil 缺失或枚举失败返回 []，调用方照旧走 find_available_port。
    """
    try:
        import psutil
    except Exception:
        log("psutil 不可用，跳过端口残留进程清理")
        return []
    me = os.getpid()
    pids: set[int] = set()
    try:
        for conn in psutil.net_connections(kind="inet"):
            try:
                if (conn.pid and conn.status == psutil.CONN_LISTEN
                        and conn.laddr and conn.laddr.port == port):
                    pids.add(conn.pid)
            except Exception:
                continue
    except Exception as e:
        log(f"端口 {port} 占用枚举失败: {e}")
        return []
    pids.discard(me)

    killed: list[int] = []
    for pid in sorted(pids):
        try:
            proc = psutil.Process(pid)
            name = proc.name() or ""
            cmdline = " ".join(proc.cmdline() or [])
        except Exception:
            continue
        if not _is_own_process(name, cmdline):
            log(f"端口 {port} 被其他程序占用（pid={pid}, {name}），不处理")
            continue
        try:
            for child in proc.children(recursive=True):
                try:
                    child.kill()
                except Exception:
                    pass
            proc.kill()
            killed.append(pid)
            log(f"端口 {port} 残留进程已强杀: pid={pid} ({name})")
        except Exception as e:
            log(f"强杀端口 {port} 残留进程失败: pid={pid} {e}")
    try:
        psutil.wait_procs([psutil.Process(p) for p in killed], timeout=2)
    except Exception:
        pass
    return killed


def is_webview2_installed() -> bool:
    """Check if Microsoft Edge WebView2 Runtime is installed on this machine.

    WebView2 is the Chromium-based runtime that pywebview's `edgechromium`
    backend uses to render the desktop window. It is pre-installed on
    Windows 10 1809+ and Windows 11.
    """
    candidates = [
        Path(r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application"),
        Path(r"C:\Program Files\Microsoft\EdgeWebView\Application"),
    ]
    for p in candidates:
        if p.exists() and any(p.iterdir()):
            log(f"WebView2 check: found at {p}")
            return True
    # Fallback: registry check
    try:
        import winreg
        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"),
        ]
        for hkey, sub in reg_paths:
            try:
                with winreg.OpenKey(hkey, sub) as k:
                    winreg.QueryValueEx(k, "pv")
                    log("WebView2 check: found in registry")
                    return True
            except OSError:
                continue
    except Exception:
        pass
    log("WebView2 check: NOT FOUND")
    return False


def show_error_dialog(title: str, message: str) -> None:
    """Show a native Windows MessageBox (works in windowed PyInstaller EXE)."""
    log(f"show_error_dialog: {title}")
    ctypes.windll.user32.MessageBoxW(0, message, title, 0x40 | 0x1)  # 0x40=info, 0x1=OK


class _LogFileWriter:
    """windowed EXE 里 sys.stdout / sys.stderr 是 None。

    uvicorn 默认 log_config 的 handler 是 StreamHandler(ext://sys.stderr)，
    dictConfig 在 Config 构造时按「当时」的 sys.stderr 解析 stream——
    拿到 None 后，startup 失败的整段 traceback 被写进一个 stream=None 的
    handler 静默丢掉，表现为「弹启动失败但日志里查不到原因」。
    用一个按路径追加的伪文件顶上 sys.stderr，uvicorn 的错误就能落盘。
    用短期 open（非长期句柄），不与共享轮转 handler 抢 inode。
    """

    def write(self, s):
        try:
            if s:
                text = s if s.endswith("\n") else s + "\n"
                with open(_log_path(), "a", encoding="utf-8") as f:
                    f.write(text)
        except Exception:
            pass  # 日志兜底绝不抛错
        return len(s) if s else 0

    def flush(self):
        pass

    def isatty(self):
        return False


def ensure_streams_for_logging() -> None:
    """windowed 模式下把 None 的 stdout/stderr 接到日志文件（幂等）。"""
    try:
        if sys.stdout is None:
            sys.stdout = _LogFileWriter()
        if sys.stderr is None:
            sys.stderr = _LogFileWriter()
    except Exception:
        pass


# ---------- 单实例保护 ----------

# 命名互斥体，进程崩溃时由系统自动释放，不会留下死锁
_MUTEX_NAME = "Local\\DownloadKit_SingleInstance_v1"
_mutex_handle = None


def acquire_single_instance() -> bool:
    """尝试抢占单实例锁。

    为什么要这个：
      下面 pick_port 遇到端口占用会换一个端口继续开，所以连双击两次
      就会开出两个窗口、两个 uvicorn、两个 Playwright Chromium。
      而 Chromium 独占 profile 目录（SingletonLock），
      两个实例抢同一份 profile 会让登录和下载互相破坏。

    Returns:
        True  = 抢到了锁，本实例是第一个
        False = 已有实例在跑
    """
    global _mutex_handle
    try:
        kernel32 = ctypes.windll.kernel32
        # CreateMutexW(安全属性, 初始拥有者=False, 名字)
        handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
        if not handle:
            # 拿不到锁就别拦着用户，退回旧行为
            log("单实例锁创建失败，跳过检查")
            return True
        _mutex_handle = handle
        # 183 = ERROR_ALREADY_EXISTS
        already = kernel32.GetLastError() == 183
        log(f"单实例检查: {'已在运行' if already else '首个实例'}")
        return not already
    except Exception as e:
        log(f"单实例检查异常，跳过: {e}")
        return True


def focus_existing_window() -> bool:
    """把已在运行的窗口顶到前台，省得用户以为没启动"""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if not hwnd:
            return False
        user32.ShowWindow(hwnd, 9)      # SW_RESTORE，先从最小化恢复
        user32.SetForegroundWindow(hwnd)
        log(f"已把已有窗口置前: HWND={hwnd}")
        return True
    except Exception as e:
        log(f"置前已有窗口失败: {e}")
        return False


def _wake_via_service() -> bool:
    """通过运行中实例的 HTTP 接口让它自己 show 主窗口。

    比 Win32 置前更可靠：headless 实例的窗口是 hidden 创建的，
    由 pywebview 自己处理跨线程 show 与前台切换最稳。
    读 service.json 拿实际端口（可能已顺延到 8766~8800）。
    旧版实例没有该路由会 404（日志明确标成「旧版实例」），返回 False 交给 Win32 兜底。
    """
    data = read_service_state(validate=True)
    if not data:
        _set_instance_issue("no_state")
        log("HTTP 唤醒失败: 没有活跃实例（service.json 缺失或已失效）")
        return False
    port = int(data.get("port") or PORT)
    if not check_port(port):
        _discard_service_state(f"端口 {port} 未监听")
        _set_instance_issue("port_closed", port)
        log(f"HTTP 唤醒失败: 端口 {port} 未监听（已清理失效 service.json）")
        return False
    req = urllib.request.Request(
        f"http://{HOST}:{port}/api/window/focus",
        data=b"{}",
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        ok = bool(body.get("ok"))
        if ok:
            _set_instance_issue("")
        else:
            _set_instance_issue("hook_failed", port, _query_instance_version(port, data))
        log(f"HTTP 唤醒已有实例: port={port} ok={ok}")
        return ok
    except urllib.error.HTTPError as e:
        if e.code == 404:
            # 旧版实例的静态兜底会吞掉未知 POST 路由返回 404：要区别于「无活跃实例」
            version = _query_instance_version(port, data)
            _set_instance_issue("old_version_404", port, version)
            ver_text = f" v{version}" if version else ""
            log(f"HTTP 唤醒失败: 检测到旧版 DownloadKit 实例{ver_text}（端口 {port}）"
                "不支持 /api/window/focus（HTTP 404），改用 Win32 窗口置前兜底")
        else:
            _set_instance_issue("http_error", port)
            log(f"HTTP 唤醒失败: 端口 {port} 返回 HTTP {e.code}")
        return False
    except Exception as e:
        reason = getattr(e, "reason", e)
        is_timeout = isinstance(reason, (TimeoutError, socket.timeout)) or \
            "timed out" in str(e).lower()
        _set_instance_issue("timeout" if is_timeout else "other", port)
        log(f"HTTP 唤醒失败: {'请求超时' if is_timeout else e}（端口 {port}）")
        return False


def wake_existing_instance() -> bool:
    """把已在运行的实例唤到前台：先 HTTP show，失败退回 Win32 置前。"""
    if _wake_via_service():
        return True
    return focus_existing_window()


def _notify_existing_instance_failure() -> None:
    """二次启动失败（唤不起已有实例）时给出可感知提示，不再静默退出。"""
    info = dict(_last_instance_issue)
    kind = info.get("kind") or ""
    port = info.get("port") or 0
    version = info.get("version") or ""
    ver_text = f" v{version}" if version else ""
    if kind == "old_version_404":
        detail = (
            f"检测到旧版 DownloadKit 实例{ver_text}正在运行（端口 {port}），"
            "旧版没有窗口唤醒/动作转发接口（HTTP 404）。"
        )
        _cur_ver = _package_version()
        advice = (
            "请先在任务管理器中结束旧的 downloadkit 进程，"
            f"再重新启动本程序（{('v' + _cur_ver) if _cur_ver else '当前版本'}）。"
        )
    elif kind in ("timeout", "http_error", "other", "hook_failed"):
        detail = f"已有 DownloadKit 实例正在运行（端口 {port}），但唤醒请求没有得到正常响应。"
        advice = "请稍后重试；若仍无反应，请在任务管理器中结束旧的 downloadkit 进程后重新启动。"
    elif kind in ("no_state", "stale_pid", "port_closed"):
        detail = "没有找到正在运行的 DownloadKit 实例（service.json 缺失或已失效）。"
        advice = "请重新启动 DownloadKit。"
    else:
        detail = "另一个 DownloadKit 实例已在运行，但未能唤起它的窗口。"
        advice = "请在任务栏或托盘中查找 DownloadKit 窗口，或结束旧进程后重新启动。"
    msg = f"未能唤起已有窗口：\n\n{detail}\n\n{advice}"
    log("提示用户: " + msg.replace("\n", " "))
    try:
        show_error_dialog("DownloadKit - 无法唤起已有实例", msg)
    except Exception:
        pass


def center_xy(width: int, height: int) -> tuple:
    """算出主工作区正中的 (x, y)；任何一步失败都返回 (None, None)

    返回 None 时不给 create_window 传 x/y，让系统用默认位置 ——
    居中是锦上添花，绝不能因为算不出来就把窗口开失败。

    用 SPI_GETWORKAREA 而不是屏幕分辨率：工作区已经扣掉任务栏，
    居中才不会被任务栏压掉一条边。多显示器按主屏算
    （不传 x/y 时 pywebview 本来也是落在主屏）。
    """
    try:
        class RECT(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        SPI_GETWORKAREA = 0x0030
        rect = RECT()
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_GETWORKAREA, 0, ctypes.byref(rect), 0
        )
        if not ok:
            return None, None
        wa_w = rect.right - rect.left
        wa_h = rect.bottom - rect.top
        if wa_w <= width or wa_h <= height:
            # 窗口不比工作区小，居中没有意义，交给系统默认位置
            return None, None
        x = rect.left + (wa_w - width) // 2
        y = rect.top + (wa_h - height) // 2
        log(f"窗口居中: 工作区 {wa_w}x{wa_h} → x={x}, y={y}")
        return x, y
    except Exception as e:
        log(f"计算窗口位置失败，用系统默认位置: {e}")
        return None, None


def _uvicorn_http_impl() -> str:
    """方案 A T4：有 httptools 就用 C 解析器（启动/请求更快），没有回落 auto。"""
    try:
        import httptools  # noqa: F401
        return "httptools"
    except Exception:
        return "auto"


def _preload_webview() -> bool:
    """方案 A T4：预热 WebView2（有 preload API 才调）。

    PLAN_NATIVE_FEEL_A.md 原写 webview.WebView.preload()，但本机
    pywebview 6.2.1 没有任何 preload API（dir(webview) 无 preload）。
    这里做成「有就调用、没有就跳过并记日志」，将来 pywebview 补上了自动生效。
    """
    try:
        import webview
        preload = getattr(webview, "preload", None)
        if preload is None:
            preload = getattr(getattr(webview, "WebView", None), "preload", None)
        if callable(preload):
            preload()
            log("webview 预热完成")
            return True
        log("pywebview 无 preload API，跳过预热")
    except Exception:
        log(f"webview 预热失败（忽略）:\n{traceback.format_exc()}")
    return False


def make_uvicorn_log_config():
    """Build a uvicorn log_config that won't touch sys.stdout/sys.stderr.isatty().

    In windowed PyInstaller EXEs, sys.stdout and sys.stderr are None, which
    makes uvicorn's default `use_colors=None` (→ sys.stdout.isatty()) crash.
    We force `use_colors=False` for every formatter, even ones that don't
    declare it in the default config (e.g. uvicorn's `access` formatter).
    """
    import uvicorn.config as uvicorn_config
    cfg = copy.deepcopy(uvicorn_config.LOGGING_CONFIG)
    if "formatters" in cfg:
        for name, fmt in cfg["formatters"].items():
            if isinstance(fmt, dict):
                fmt["use_colors"] = False
    return cfg


def attach_app_file_log():
    """把应用日志（server / downloadkit.* logger）接到 downloadkit.log。

    windowed EXE 里 sys.stderr 是 None，uvicorn 的 log_config 又只配置
    uvicorn.* loggers，于是 middleware 的 [API] 耗时行、generic 的
    [Generic] 阶段行、下载器的开始/完成行全部丢失——排障时只剩启动日志。
    挂到 root logger：所有应用 logger 默认 propagate 到 root，一处覆盖。

    复用 log() 的同一个轮转处理器（见 _app_log_handler），避免同文件多句柄
    在轮转后写错 inode。
    """
    try:
        handler = _app_log_handler()
        root = logging.getLogger()
        # 同一个轮转处理器已挂过就不重复挂（防多次调用写双份）
        if handler not in root.handlers:
            root.addHandler(handler)
        if root.level == logging.NOTSET or root.level > logging.INFO:
            root.setLevel(logging.INFO)
        # httpx 的 INFO 访问日志会把完整请求 URL 写进本文件，含抖音的
        # msToken / a_bogus / webid 等签名与设备指纹（第三轮审查 P1/P2）。
        # 这些不是账号密码，但也不该落盘；压到 WARNING 只留错误。
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)
        log(f"app file log attached: {_log_path()}")
    except Exception as e:
        log(f"attach app file log failed: {e}")


# ---------- main ----------

# ------------------------------------------------------------------
# 托盘图标（仅当「关闭窗口时最小化到托盘」开启时才创建）
# ------------------------------------------------------------------
# 为什么不是无条件创建：关闭 = 直接退出时，托盘图标纯属多余，会在任务栏
# 留一个用户不知道怎么关的图标；而「关闭 = 隐藏」时必须有图标，
# 否则窗口一关就再也叫不回来，等于把程序卡死。
_tray_state = {"icon": None, "really_quit": False}


def _close_to_tray_enabled() -> bool:
    """读配置。每次关窗口都读一次，这样改完设置不用重启就生效。"""
    try:
        from downloadkit.utils import load_config
        return bool(load_config().get("general", {}).get("close_to_tray", False))
    except Exception:
        # 读不到就按关闭处理：宁可直接退出，也不能进入一个
        # 没有托盘图标的「隐藏模式」把窗口弄丢
        return False


def _window_icon_path():
    """窗口/任务栏图标用的 ico 路径（打包态从 _MEIPASS 取，源码态从项目根取）。

    pywebview 的 create_window 不传 icon 时，Windows 任务栏会显示默认的
    WebView2/空白图标，而不是软件自己的图标；这里统一给出 ico 路径。
    """
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "downloadkit.ico")
    here = Path(__file__).resolve().parent
    candidates.append(here / "downloadkit.ico")
    candidates.append(here / "dist" / "downloadkit.ico")
    for p in candidates:
        try:
            if p.is_file():
                return str(p)
        except OSError:
            pass
    return None


class _WindowApi:
    """自定义标题栏用的 js_api（前端 window.pywebview.api.*）。

    注意：pywebview 会反射 js_api 的所有公开属性并递归暴露给前端，
    所以窗口引用必须放私有属性（下划线开头会被跳过），
    否则会把 WinForms 窗口对象整棵树递归展开，日志刷爆。
    """

    def __init__(self):
        self._window = None

    def _attach(self, window):
        self._window = window

    def minimize(self):
        try:
            self._window.minimize()
        except Exception:
            log(f"标题栏最小化失败:\n{traceback.format_exc()}")

    def toggle_maximize(self) -> bool:
        """最大化 / 还原切换，返回切换后的状态（前端据此换按钮图标）。"""
        try:
            if _window_is_maximized(self._window):
                self._window.restore()
                return False
            self._window.maximize()
            return True
        except Exception:
            log(f"标题栏最大化切换失败:\n{traceback.format_exc()}")
            return False

    def close(self):
        """等同点系统 X：走 closing 事件（托盘模式收进后台，否则退出）。"""
        try:
            self._window.destroy()
        except Exception:
            log(f"标题栏关闭失败:\n{traceback.format_exc()}")


def _window_hwnd(window) -> int | None:
    """取 pywebview 窗口的 Win32 HWND（winforms 后端 native 就是 BrowserForm）。"""
    try:
        return int(window.native.Handle.ToInt64())
    except Exception:
        pass
    try:
        hwnd = ctypes.windll.user32.FindWindowW(None, WINDOW_TITLE)
        return int(hwnd) or None
    except Exception:
        return None


def _window_is_maximized(window) -> bool:
    """用 Win32 IsZoomed 读真实最大化状态（用户 Win+↑ 等系统操作也能对上）。"""
    try:
        hwnd = _window_hwnd(window)
        if hwnd and sys.platform == "win32":
            u32 = ctypes.windll.user32
            u32.IsZoomed.argtypes = [ctypes.c_void_p]
            u32.IsZoomed.restype = ctypes.c_int
            return bool(u32.IsZoomed(ctypes.c_void_p(hwnd)))
    except Exception:
        pass
    return False


class _DKRect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _DKMonitorInfo(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_uint), ("rcMonitor", _DKRect),
                ("rcWork", _DKRect), ("dwFlags", ctypes.c_uint)]


class _DKNcCalcSizeParams(ctypes.Structure):
    _fields_ = [("rgrc", _DKRect * 3), ("lppt", ctypes.c_void_p),
                ("lpwpos", ctypes.c_void_p)]


# 子类化回调必须被引用住：被 GC 后窗口消息会打到野指针上
_frameless_hooks: dict = {}


def _apply_frameless_resize(hwnd: int, border: int = 6) -> bool:
    """给无边框窗口补回边缘拖拽缩放（方案 A T3）。

    pywebview 6.x 的 winforms 后端把 frameless 设成 FormBorderStyle.None，
    系统缩放边框随之消失，窗口拉不大也缩不小。这里：
      1. 补上 WS_THICKFRAME / WS_MAXIMIZEBOX / WS_MINIMIZEBOX 样式；
      2. 子类化 WndProc：WM_NCCALCSIZE 返回 0（不画系统边框，客户区铺满），
         最大化时按显示器工作区收边（否则内容会顶出屏幕）；
         WM_NCHITTEST 在四边/四角 border 像素内返回 HT* 命中码，其余 HTCLIENT。
    失败只记日志（窗口仍可用，只是不能拖边缩放）。
    """
    if sys.platform != "win32":
        return False
    if hwnd in _frameless_hooks:
        return True
    try:
        user32 = ctypes.windll.user32
        is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
        get_long = user32.GetWindowLongPtrW if is_64 else user32.GetWindowLongW
        set_long = user32.SetWindowLongPtrW if is_64 else user32.SetWindowLongW
        get_long.restype = ctypes.c_ssize_t
        get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
        set_long.restype = ctypes.c_ssize_t
        set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        call_proc = user32.CallWindowProcW
        call_proc.restype = ctypes.c_ssize_t
        call_proc.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint,
                              ctypes.c_size_t, ctypes.c_ssize_t]
        user32.IsZoomed.argtypes = [ctypes.c_void_p]
        user32.IsZoomed.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DKRect)]
        user32.GetWindowRect.restype = ctypes.c_int
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_DKMonitorInfo)]
        user32.GetMonitorInfoW.restype = ctypes.c_int
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        user32.SetWindowPos.restype = ctypes.c_int
    except Exception as e:
        log(f"frameless resize: 取 Win32 API 失败 {e}")
        return False

    GWL_STYLE, GWL_WNDPROC = -16, -4
    WS_THICKFRAME, WS_MAXIMIZEBOX, WS_MINIMIZEBOX = 0x00040000, 0x00010000, 0x00020000
    WM_NCCALCSIZE, WM_NCHITTEST = 0x0083, 0x0084
    HTCLIENT = 1
    SWP_FRAMECHANGED_NOSIZE_NOMOVE_NOZORDER = 0x0020 | 0x0001 | 0x0002 | 0x0004

    old_proc = get_long(ctypes.c_void_p(hwnd), GWL_WNDPROC)
    if not old_proc:
        log("frameless resize: 取原 WndProc 失败")
        return False

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                                 ctypes.c_size_t, ctypes.c_ssize_t)

    def _wndproc(h, msg, wparam, lparam):
        try:
            if msg == WM_NCCALCSIZE and wparam:
                if user32.IsZoomed(h):
                    mon = user32.MonitorFromWindow(h, 2)  # MONITOR_DEFAULTTONEAREST
                    mi = _DKMonitorInfo()
                    mi.cbSize = ctypes.sizeof(_DKMonitorInfo)
                    if mon and user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                        params = ctypes.cast(lparam, ctypes.POINTER(_DKNcCalcSizeParams)).contents
                        params.rgrc[0].left = mi.rcWork.left
                        params.rgrc[0].top = mi.rcWork.top
                        params.rgrc[0].right = mi.rcWork.right
                        params.rgrc[0].bottom = mi.rcWork.bottom
                return 0
            if msg == WM_NCHITTEST:
                if user32.IsZoomed(h):
                    return HTCLIENT
                rc = _DKRect()
                if not user32.GetWindowRect(h, ctypes.byref(rc)):
                    return HTCLIENT
                x = ctypes.c_short(lparam & 0xFFFF).value
                y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
                left = x < rc.left + border
                right = x >= rc.right - border
                top = y < rc.top + border
                bottom = y >= rc.bottom - border
                if top and left:
                    return 13   # HTTOPLEFT
                if top and right:
                    return 14   # HTTOPRIGHT
                if bottom and left:
                    return 16   # HTBOTTOMLEFT
                if bottom and right:
                    return 17   # HTBOTTOMRIGHT
                if left:
                    return 10   # HTLEFT
                if right:
                    return 11   # HTRIGHT
                if top:
                    return 12   # HTTOP
                if bottom:
                    return 15   # HTBOTTOM
                return HTCLIENT
            return call_proc(old_proc, h, msg, wparam, lparam)
        except Exception:
            return call_proc(old_proc, h, msg, wparam, lparam)

    try:
        new_proc = WNDPROC(_wndproc)
        style = get_long(ctypes.c_void_p(hwnd), GWL_STYLE)
        set_long(ctypes.c_void_p(hwnd), GWL_STYLE,
                 style | WS_THICKFRAME | WS_MAXIMIZEBOX | WS_MINIMIZEBOX)
        set_long(ctypes.c_void_p(hwnd), GWL_WNDPROC,
                 ctypes.cast(new_proc, ctypes.c_void_p).value)
        user32.SetWindowPos(ctypes.c_void_p(hwnd), None, 0, 0, 0, 0,
                            SWP_FRAMECHANGED_NOSIZE_NOMOVE_NOZORDER)
    except Exception as e:
        log(f"frameless resize: 安装失败 {e}")
        return False
    _frameless_hooks[hwnd] = (old_proc, new_proc)
    log("frameless resize hook installed")
    return True


def _build_window_kwargs(url: str, x, y, hidden: bool = False,
                         supports_icon: bool = False, js_api=None) -> dict:
    """组装 pywebview.create_window 的参数。

    icon 仅在 create_window 明确支持时才传 —— 本机 pywebview 5.x 的
    create_window 没有 icon 参数，贸然传会 TypeError 导致启动失败。
    Windows 上窗口/任务栏图标默认取 exe 内嵌图标，exe 已带 6 帧 ico。

    方案 A T3：frameless=True 自绘标题栏（前端 .dk-titlebar）；
    easy_drag=False 不让整窗可拖，只认标题栏上的 .pywebview-drag-region，
    正文里的选择/拖拽不受影响。缩放由 _apply_frameless_resize 兜底。
    """
    kwargs = dict(
        title=WINDOW_TITLE,
        url=url,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        x=x,
        y=y,
        min_size=(WINDOW_MIN_WIDTH, WINDOW_MIN_HEIGHT),
        resizable=True,
        frameless=True,
        easy_drag=False,
        confirm_close=False,
        hidden=hidden,  # headless = 创建即隐藏，托盘可随时唤出
    )
    if js_api is not None:
        kwargs["js_api"] = js_api
    if supports_icon:
        icon = _window_icon_path()
        if icon:
            kwargs["icon"] = icon
    return kwargs


def _tray_image():
    """托盘图标：优先用包里的 ico，找不到就现场画一个。

    画兜底图标是因为——图标难看只是难看，程序起不来是不能用，
    这两件事不是一个量级。
    """
    from PIL import Image, ImageDraw

    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "downloadkit.ico")
    here = Path(__file__).resolve().parent
    candidates.append(here / "downloadkit.ico")
    candidates.append(here / "dist" / "downloadkit.ico")

    for p in candidates:
        if p.is_file():
            try:
                return Image.open(p)
            except Exception:
                log(f"托盘图标读取失败 {p}: {traceback.format_exc()}")

    # 没有 ico：蓝底圆角 + 白色播放三角
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 60, 60], radius=14, fill=(37, 99, 235, 255))
    d.polygon([(25, 20), (46, 32), (25, 44)], fill=(255, 255, 255, 255))
    return img


def open_download_dir():
    """托盘「打开下载目录」的实现。

    独立成顶层函数是为了让单测能够着：闭包里的动作 mock 不到，
    抽出来后 monkeypatch os.startfile 就能断言打开的路径。
    """
    path = "~/Downloads/DownloadKit"
    try:
        from downloadkit.utils import load_config
        path = load_config().get("general", {}).get("download_dir", path)
    except Exception:
        pass  # 配置读不出来就开默认目录，别把整个动作带失败
    full = os.path.expanduser(path)
    try:
        os.makedirs(full, exist_ok=True)   # 目录还没建过也得能开
    except OSError:
        pass
    log(f"托盘：打开下载目录 {full}")
    os.startfile(full)


def check_subscription_update(icon, port):
    """托盘「检查订阅更新」的后台线程体。

    托盘菜单回调不能阻塞 —— 等网络的那几秒卡的是整个右键菜单，
    所以请求放这里、由调用方开线程跑。结果用气泡通知回给用户：
    托盘场景下没有别的反馈渠道，没通知 = 点了没反应。

    port 走参数而不是读全局 PORT：main() 里端口是动态选的，测试
    时也不能拿真实端口去发请求。
    """
    try:
        req = urllib.request.Request(
            f"http://{HOST}:{port}/api/subscriptions/check-all",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=180) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        # 后端把结果组织好了中文 message（「发现 N 个新作品，入队 M 个」/
        # skipped 各分支也自带），直接转给气泡，别在托盘层拼第二套文案
        msg = data.get("message") if isinstance(data, dict) else None
        icon.notify(msg or "检查完成", "DownloadKit")
        log(f"托盘：订阅检查完成 {msg or ''}")
    except Exception as e:
        icon.notify(f"检查失败：{e}", "DownloadKit")
        log(f"托盘：订阅检查失败 {e}")


def _start_tray(window) -> bool:
    """后台线程跑托盘图标；失败返回 False，调用方降级为「关闭即退出」。"""
    try:
        import pystray
    except Exception:
        log("pystray 不可用，托盘功能关闭")
        return False

    def _show(icon=None, item=None):
        try:
            window.show()
        except Exception:
            log(f"托盘「显示窗口」失败:\n{traceback.format_exc()}")

    def _open_dir(icon=None, item=None):
        try:
            open_download_dir()
        except Exception:
            log(f"托盘「打开下载目录」失败:\n{traceback.format_exc()}")

    def _check_subs(icon=None, item=None):
        # 回调跑在托盘 UI 线程，绝不能在里面等网络 —— 起线程，
        # 气泡通知由线程里发
        threading.Thread(
            target=check_subscription_update,
            args=(icon, PORT),
            daemon=True,
            name="tray-check",
        ).start()

    def _quit(icon, item=None):
        # 托盘「彻底退出」：与「关闭窗口=隐藏到托盘」明确区分，点了必真退
        log("托盘：彻底退出")
        _tray_state["really_quit"] = True
        try:
            # 走窗口销毁，触发 closed -> uvicorn should_exit -> 进程退出，
            # 与用户点 X 的退出路径完全一致，不另开一条收尾逻辑
            window.destroy()
        except Exception:
            log(f"托盘「彻底退出」失败:\n{traceback.format_exc()}")
        try:
            icon.stop()
        except Exception:
            pass

    try:
        icon = pystray.Icon(
            "downloadkit",
            _tray_image(),
            "DownloadKit",
            pystray.Menu(
                pystray.MenuItem("显示主窗口", _show, default=True),
                pystray.MenuItem("打开下载目录", _open_dir),
                pystray.MenuItem("检查订阅更新", _check_subs),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("彻底退出", _quit),
            ),
        )
    except Exception:
        log(f"托盘图标创建失败:\n{traceback.format_exc()}")
        return False

    def _run():
        try:
            icon.run()
        except Exception:
            log(f"托盘线程异常:\n{traceback.format_exc()}")

    _tray_state["icon"] = icon
    threading.Thread(target=_run, daemon=True, name="tray").start()
    log("托盘图标已启动")
    return True


def main():
    global PORT
    # headless 模式：服务常驻但不显示主窗口（插件直接调用服务下载）。
    # 判定放最前面，单实例保护等后续分支都要用它。
    #   python run.py --headless
    # 窗口仍会创建（托盘「显示主窗口」要 window.show()），只是默认隐藏。
    HEADLESS = "--headless" in sys.argv[1:]
    # 先把 None 的 stdout/stderr 接到日志文件，后续 uvicorn 的 startup
    # 报错（含 traceback）才有地方落盘，否则 windowed 下全被丢掉。
    ensure_streams_for_logging()
    log("=== downloadkit starting ===")
    log(f"headless: {HEADLESS}")
    log(f"sys.executable: {sys.executable}")
    log(f"frozen: {getattr(sys, 'frozen', False)}")
    log(f"sys.stdout: {sys.stdout}, sys.stderr: {sys.stderr}")

    # 0. 单实例保护。必须在任何重活（起浏览器、开端口）之前做。
    if not acquire_single_instance():
        if HEADLESS:
            # headless 是后台常驻形态，重复启动 = 用户/插件又拉了一次，
            # 实例已在跑，静默退出即可（窗口都不可见，弹窗置前没意义）。
            log("headless: 已有实例在跑，本次启动直接退出")
            sys.exit(0)
        # 已有实例在跑：直接把它的主窗口唤到前台，不再弹「已在运行 / 不能重复
        # 打开」拦路框（2026-12-20 用户反馈）。HTTP 与 Win32 置前都失败时
        # （典型是旧版实例占端口/无响应）必须弹出可感知提示，不能静默退出。
        log("已有实例在跑，唤出它的窗口后退出")
        woke = wake_existing_instance()
        if not woke:
            log("未能唤出已有窗口，弹出提示后退出")
            _notify_existing_instance_failure()
        sys.exit(0)

    # 0.5 僵尸 service.json 自动清理：已拿到单实例锁，此时文件里的记录
    # 不可能属于活着的本版本实例（PID 已退出 / 端口未监听），清掉避免残留。
    try:
        state = cleanup_stale_service_state()
        if state != "none":
            log(f"启动清理 service.json: {state}")
    except Exception:
        log(f"启动清理 service.json 失败:\n{traceback.format_exc()}")

    # 1. Pre-flight: check WebView2 (only matters when we actually need a window)
    if not is_webview2_installed():
        if HEADLESS:
            # headless 纯服务模式不依赖窗口：缺 WebView2 也能后台跑下载服务，
            # 只是没有主界面可显示（托盘「显示主窗口」会提示无窗口）。
            log("WebView2 missing; headless continues without window")
        else:
            log("WebView2 missing, showing error dialog")
            msg = (
                "您的电脑缺少 Microsoft Edge WebView2 组件，无法启动下载窗口。\n\n"
                "WebView2 是 Windows 10/11 自带的组件，绝大部分电脑已自动安装。"
                "若本机检测不到，请按以下步骤操作：\n\n"
                "1. 点击 [确定] 后会打开微软官方下载页\n"
                "2. 下载 \"Evergreen Standalone Installer\" (约 80MB)\n"
                "3. 双击安装\n"
                "4. 重新运行本程序\n"
            )
            show_error_dialog("DownloadKit - 缺少必要组件", msg)
            try:
                webbrowser.open(WEBVIEW2_DOWNLOAD_URL)
            except Exception:
                pass
            sys.exit(1)
    log("WebView2 OK")

    # 2. Pick a port
    #    端口被占时先尝试清掉自己的残留进程（强杀后遗留的同名/run.py 进程），
    #    清不掉再顺延端口。uvicorn 的 bind_socket 已固定 setsockopt(SO_REUSEADDR)，
    #    不会被 TIME_WAIT 卡住，所以这里不需要再传 socket_options。
    if check_port(PORT):
        log(f"Port {PORT} in use, trying to clear stale DownloadKit process")
        killed = _force_kill_port(PORT)
        if killed:
            wait_until = time.time() + 3
            while time.time() < wait_until and check_port(PORT):
                time.sleep(0.1)
    if check_port(PORT):
        log(f"Port {PORT} still in use, finding another")
        PORT = find_available_port()
        log(f"Using port {PORT}")

    URL = f"http://{HOST}:{PORT}"
    log(f"Target URL: {URL}")

    # 3. Set up import path so `import server` works in onefile mode
    project_dir = Path(__file__).parent
    sys.path.insert(0, str(project_dir))
    log(f"project_dir: {project_dir}")

    # 4. Import server
    try:
        log("Importing uvicorn...")
        import uvicorn
        log("uvicorn imported")
        import server  # noqa: F401 — ensures server.app exists
        log(f"server module loaded: {server.__file__ if hasattr(server, '__file__') else '?'}")
    except ModuleNotFoundError as e:
        # 依赖缺失：给中文可操作提示，而不是裸露的英文报错
        log(f"ModuleNotFoundError: {e}")
        missing = missing_modules()
        if missing:
            report_missing_deps(missing)
        else:
            show_error_dialog(
                "DownloadKit - 启动失败",
                f"缺少模块 {e.name}。\n\n"
                "请在项目文件夹里按住 Shift 右键 →「在此处打开 PowerShell 窗口」，"
                "然后执行：\n\n"
                "  .venv\\Scripts\\pip install -e \".[media,dev,douyin,desktop]\"\n",
            )
        sys.exit(1)
    except Exception:
        log(f"Import error:\n{traceback.format_exc()}")
        show_error_dialog("DownloadKit - 启动失败", f"加载 server 模块失败：\n{traceback.format_exc()[:800]}")
        sys.exit(1)

    # 5. Build uvicorn config with patched log_config (no isatty)
    attach_app_file_log()
    log("Building custom log_config...")
    try:
        log_config = make_uvicorn_log_config()
        log("log_config built")
    except Exception:
        log(f"log_config error:\n{traceback.format_exc()}")
        show_error_dialog("DownloadKit - 启动失败", f"构造日志配置失败：\n{traceback.format_exc()[:800]}")
        sys.exit(1)

    log("Creating uvicorn Config...")
    try:
        config = uvicorn.Config(
            server.app,
            host=HOST,
            port=PORT,
            log_level="warning",
            reload=False,
            log_config=log_config,
            # 方案 A T4：C 解析器 + 显式 asyncio 事件循环 + 明确打开 lifespan
            http=_uvicorn_http_impl(),
            loop="asyncio",
            lifespan="on",
        )
        log("uvicorn Config created")
    except Exception:
        log(f"uvicorn.Config error:\n{traceback.format_exc()}")
        show_error_dialog("DownloadKit - 启动失败", f"uvicorn 初始化失败：\n{traceback.format_exc()[:800]}")
        sys.exit(1)

    try:
        server_obj = uvicorn.Server(config)
        log("uvicorn Server object created")
    except Exception:
        log(f"uvicorn.Server error:\n{traceback.format_exc()}")
        show_error_dialog("DownloadKit - 启动失败", f"uvicorn Server 创建失败：\n{traceback.format_exc()[:800]}")
        sys.exit(1)

    # 6. Start uvicorn in a background thread
    def _run_server():
        try:
            log("uvicorn: starting")
            server_obj.run()
        except Exception:
            log(f"uvicorn crashed:\n{traceback.format_exc()}")
        finally:
            log("uvicorn: stopped")

    server_thread = threading.Thread(target=_run_server, daemon=True, name="uvicorn")
    server_thread.start()
    log("uvicorn thread started")

    # 7. Wait until uvicorn is actually listening
    deadline = time.time() + 15
    while time.time() < deadline:
        if check_port(PORT):
            log(f"Port {PORT} is listening")
            break
        time.sleep(0.05)  # T4：原来 0.2s 一跳，最坏白等 0.2s
    else:
        log(f"Server failed to listen on {URL} within 15s")
        show_error_dialog("DownloadKit - 启动失败", f"后端服务在 15 秒内未监听 {URL}")
        sys.exit(1)

    # 7.5 服务状态落盘（R4-2）：只在端口真正监听后写，避免启动中途失败留下僵尸
    # service.json；插件/DSH 脚本/托盘都从这里读实际端口与 PID。退出时删除。
    try:
        _write_service_state(PORT)
        atexit.register(_remove_service_state)
        log(f"service.json written (port={PORT}, pid={os.getpid()}, "
            f"version={_package_version()})")
    except Exception:
        log(f"service.json write failed: {traceback.format_exc()}")

    print(f"downloadkit server ready at {URL}")

    # 8. Open native window
    log("Creating pywebview window...")
    try:
        import webview
        # 只有当前 pywebview 版本的 create_window 支持 icon 才传，否则跳过，
        # 避免 TypeError: unexpected keyword argument 'icon' 导致启动失败。
        try:
            import inspect
            supports_icon = "icon" in inspect.signature(webview.create_window).parameters
        except Exception:
            supports_icon = False
        win_x, win_y = center_xy(WINDOW_WIDTH, WINDOW_HEIGHT)
        window_api = _WindowApi()
        window = webview.create_window(
            **_build_window_kwargs(URL, win_x, win_y, hidden=HEADLESS,
                                   supports_icon=supports_icon, js_api=window_api))
        window_api._attach(window)
        # 方案 A T3：无边框窗口补回边缘缩放（frameless 下 winforms 没有缩放边框）
        def _hook_frameless_resize():
            hwnd = _window_hwnd(window)
            if hwnd:
                _apply_frameless_resize(hwnd)

        window.events.shown += _hook_frameless_resize
        log("pywebview window created" + (" (hidden, headless)" if HEADLESS else ""))
    except Exception:
        log(f"pywebview window error:\n{traceback.format_exc()}")
        show_error_dialog("DownloadKit - 启动失败", f"创建桌面窗口失败：\n{traceback.format_exc()[:800]}")
        sys.exit(1)

    # 8.5 托盘：headless 模式必须常驻托盘（窗口藏起来了，托盘是唯一入口）；
    #    非 headless 维持原逻辑——只看「关闭=最小化到托盘」开关
    if HEADLESS or _close_to_tray_enabled():
        if _start_tray(window):
            log("托盘已启动" + ("（headless 常驻）" if HEADLESS else ""))
        else:
            log("托盘启动失败，降级为「关闭窗口即退出」")

    # 关闭窗口时：托盘模式收进后台，否则通知 uvicorn 停止（原行为）
    def _on_closing():
        if _tray_state["really_quit"]:
            return True  # 托盘菜单点了「退出」，放行关闭
        if _tray_state["icon"] is not None:
            try:
                # 只隐藏不销毁：webview.start() 要等所有窗口关闭才返回，
                # 隐藏后它继续阻塞 = 进程常驻，后台轮询照常跑
                window.hide()
                log("窗口已收到托盘，后台继续运行")
                return False  # 取消本次关闭
            except Exception:
                log(f"隐藏窗口失败，按正常退出处理:\n{traceback.format_exc()}")
                return True  # 隐藏不成就退出，别留下一个关不掉的僵尸窗口
        return True  # 没开托盘：关闭 = 退出（保持原行为）

    def _on_closed():
        log("Window closed by user")
        server_obj.should_exit = True

    window.events.closing += _on_closing
    window.events.closed += _on_closed
    # 自动更新替换程序前，由后端调用它关闭窗口，走正常退出与清理流程。
    # 关键：必须先置 really_quit=True 再 destroy —— 否则开启「关闭=最小化到
    # 托盘」或 headless 常驻时，_on_closing 会把 destroy 拦截成 hide，进程
    # 不退出，替换脚本 Wait-Process 超时后 exe 仍被占用，更新静默失败。
    def _exit_for_update():
        _tray_state["really_quit"] = True
        try:
            window.destroy()
        except Exception:
            log(f"更新退出调用 window.destroy 失败:\n{traceback.format_exc()}")
            server_obj.should_exit = True

    try:
        server.set_exit_hook(_exit_for_update)
    except Exception as e:
        log(f"注册自动更新退出钩子失败（不影响使用）: {e}")
    # 注册窗口唤醒钩子：二次启动的新进程 POST /api/window/focus 时，
    # 由本实例调用 window.show() 把主窗口唤回前台。
    try:
        server.set_window_focus_hook(window.show)
        log("已注册窗口唤醒钩子")
    except Exception as e:
        log(f"注册窗口唤醒钩子失败（不影响使用）: {e}")

    # 方案 A T4：预热 WebView（pywebview 有 preload API 才生效）
    _preload_webview()

    # webview.start() blocks until all windows are closed
    log("webview.start() - blocking until window closes")
    try:
        webview.start()
    except Exception:
        log(f"webview.start() error:\n{traceback.format_exc()}")
    log("webview.start() returned")

    # 托盘收尾：正常关闭路径下图标线程可能还活着，显式停掉再走
    if _tray_state["icon"] is not None:
        try:
            _tray_state["icon"].stop()
        except Exception:
            pass
        _tray_state["icon"] = None

    # 9. 服务状态文件清理：端口/PID 已失效，删掉避免插件读到僵尸端口
    try:
        _remove_service_state()
        log("service.json removed")
    except Exception:
        log(f"service.json remove failed: {traceback.format_exc()}")

    # 10. After window closes, give uvicorn up to 3s to shut down cleanly
    server_obj.should_exit = True
    server_thread.join(timeout=3)
    log("=== downloadkit exiting ===")
    sys.exit(0)


if __name__ == "__main__":
    # 双击 .py 会用全局 Python，先自举切到 .venv
    if relaunch_in_venv():
        sys.exit(0)
    main()
