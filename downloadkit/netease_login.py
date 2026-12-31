"""网易云扫码登录 —— DLK 后端状态机（子进程方案）。

**为什么用子进程**：MDA 的凭据用 Windows DPAPI 存在 MDA 自己的存储里，
DownloadKit 与 MDA 共用这份凭据（详见 platforms/mda.py）。生成二维码、
轮询扫码要用 pyncm/qrcode，而 DLK 的 .venv **故意不装**这些（避免 bloated、
避免和 MDA 的版本打架），MDA 的 venv 里全都有。所以这里用 **MDA 的 python**
以子进程方式跑 `scripts/mda_login.py`，两者通过 stdout 的 JSON 行通信。

前端接口（server.py 注册）：
  GET  /api/netease/login/status   查登录态（走 MDA account 子进程 + 流程快照）
  POST /api/netease/login/start    启动扫码登录（立即返回，前端轮询）
  POST /api/netease/login/cancel   取消
  POST /api/netease/logout         退出登录（走 scripts/mda_login.py --clear）
  GET  /api/netease/login/qr-image 返回当前二维码 PNG（img src 用）

**GPL 边界**：DLK 不 port MDA 的 DPAPI/扫码实现。扫码登录走
`scripts/mda_login.py`（用 **MDA 自己的 python** 跑，import pyncm 和它的
credentials——子进程调用）；登录态查询走 MDA 的 `account` 命令（子进程）；
退出登录走 `scripts/mda_login.py --clear`。DLK 只 orchestrate 子进程。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ── 状态常量 ─────────────────────────────────────────────
LOGIN_IDLE = "idle"
LOGIN_STARTING = "starting"   # 正在启动子进程/生成二维码
LOGIN_WAITING = "waiting"     # 二维码已就绪，等用户扫码
LOGIN_SUCCESS = "success"
LOGIN_FAILED = "failed"
LOGIN_TIMEOUT = "timeout"
LOGIN_CANCELLED = "cancelled"

# 默认扫码超时（秒，可由前端覆盖）
_DEFAULT_TIMEOUT = 300
# 子进程单行读取超时
_LINE_TIMEOUT = 30

# 二维码临时目录
_QR_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") \
    / "DownloadKit" / "tmp"


class _LoginState:
    """网易云登录流程状态（进程内单例，进程重启即重置，状态以 DPAPI 为准）。"""

    def __init__(self):
        self.status = LOGIN_IDLE
        self.message = ""
        self.started_at = 0.0
        self.started_mono = 0.0
        self.qr_image: Optional[Path] = None
        self.result: Optional[dict] = None

    def snapshot(self) -> dict:
        running = self.status in (LOGIN_STARTING, LOGIN_WAITING)
        elapsed = 0
        if self.started_at and running:
            elapsed = int(time.time() - self.started_at)
        return {
            "status": self.status,
            "message": self.message,
            "elapsed": elapsed,
            "login_running": running,
            # 只有流程还在跑时才可能"二维码就绪"；流程结束后一律 false，
            # 避免前端登录成功后仍按旧的 qr_ready 重新显示二维码。
            "qr_ready": running and self.qr_image is not None and self.qr_image.is_file(),
        }


_state = _LoginState()
_login_task: Optional[asyncio.Task] = None
_proc: Optional[subprocess.Popen] = None


def _clear_qr() -> None:
    """流程结束（成功/失败/超时/取消）后清掉二维码。

    两件事：① `_state.qr_image` 置空，`snapshot().qr_ready` 与 `/login/qr-image`
    立刻失效；② 删临时 PNG，不留旧码在磁盘上被下一次登录/页面刷新重新加载。
    这是「网易云扫码登录成功后二维码不消失」的后端兜底：即使前端某一轮
    轮询错过了终态，也不会再有可显示的二维码。
    """
    p = _state.qr_image
    _state.qr_image = None
    if p:
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


# ── 登录态查询（走 MDA account 子进程，不碰 DPAPI） ──────────
def is_logged_in() -> bool:
    """是否已登录（委托给 MDA 的 account 命令，权威判定）。"""
    try:
        from downloadkit.platforms.mda import call_mda
        data = call_mda(["account", "--provider", "netease"])
    except Exception:  # noqa: BLE001
        return False
    for acc in data.get("accounts") or []:
        if acc.get("provider") == "netease":
            auth = acc.get("auth") or {}
            # 不能只看 credential_present（有没有 MUSIC_U）：
            # 凭据在但已失效（过期/被踢）时 MDA 仍报 present=True，
            # 必须同时 authenticated=True 才算真登录，修「假成功」。
            if (auth.get("credential_present") is True
                    and auth.get("authenticated") is True):
                return True
    return False


# ── 子进程 ──────────────────────────────────────────────
def _find_login_script() -> Optional[Path]:
    """定位 scripts/mda_login.py。

    两种场景：
      - 源码运行：在仓库 scripts/ 下（相对本模块上两级）。
      - PyInstaller 打包：脚本作为数据文件放进包，运行时会解包到
        sys._MEIPASS，路径是 <bundle>/scripts/mda_login.py。
    """
    # 1) PyInstaller 冻结运行时（onefile 临时解包目录）
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", ""))
        if base.is_dir():
            cand = base / "scripts" / "mda_login.py"
            if cand.is_file():
                return cand
    # 2) 源码 / 常规安装：仓库根/scripts/ 下
    cand = Path(__file__).resolve().parent.parent / "scripts" / "mda_login.py"
    if cand.is_file():
        return cand
    # 3) 兜底：可执行文件旁边（便携包把脚本放在 exe 同目录的 scripts\ 下）
    if getattr(sys, "frozen", False) and Path(sys.executable).parent.is_dir():
        exe_side = Path(sys.executable).parent / "scripts" / "mda_login.py"
        if exe_side.is_file():
            return exe_side
    return None


def _py_argv() -> Optional[list[str]]:
    """构造 [python, script] 子进程参数。复用 mda.py 的运行时探测。"""
    from downloadkit.platforms.mda import MDARuntime
    rt = MDARuntime.detect()
    if not rt.available or not rt.python:
        return None
    script = _find_login_script()
    if script is None:
        return None
    return [str(rt.python), str(script)]


def _mda_env() -> dict:
    """子进程环境：把 MDA 的 run.py 父目录加进 PYTHONPATH，
    这样 scripts/mda_login.py 能 import 到 music_assistant（pyncm 等）。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    from downloadkit.platforms.mda import MDARuntime
    rt = MDARuntime.detect()
    if rt.available and rt.run:
        env["PYTHONPATH"] = str(rt.run.parent) + os.pathsep + env.get("PYTHONPATH", "")
    return env


async def _start_flow(timeout: int) -> dict:
    global _login_task, _proc
    if _login_task is not None and not _login_task.done():
        return {"ok": True, "already_running": True, **_state.snapshot()}

    argv = _py_argv()
    if argv is None:
        return {"ok": False,
                "error": "未找到网易云登录组件：MDA 未安装或 scripts/mda_login.py 缺失。"
                         "（见主页说明）可重新安装 MDA 后重试。",
                **_state.snapshot()}

    _QR_DIR.mkdir(parents=True, exist_ok=True)
    qr_path = _QR_DIR / f"netease-login-{int(time.time())}.png"

    # 重置状态
    _clear_qr()  # 上一轮残留的旧二维码先删掉，避免新流程复用旧文件
    _state.status = LOGIN_STARTING
    _state.message = "正在生成二维码…"
    _state.started_at = time.time()
    _state.started_mono = time.monotonic()
    _state.result = None

    _login_task = asyncio.create_task(
        _run_flow(argv, timeout, qr_path))
    return {"ok": True, **_state.snapshot()}


async def _run_flow(argv, timeout: int, qr_path: Path) -> None:
    global _proc
    env = _mda_env()
    try:
        _proc = subprocess.Popen(
            [*argv, "--timeout", str(timeout), "--qr-dir", str(qr_path)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, cwd=str(qr_path.parent), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:  # noqa: BLE001
        _state.status = LOGIN_FAILED
        _state.message = f"启动登录失败: {type(e).__name__}: {e}"
        return

    stderr_lines: list[str] = []
    try:
        deadline = time.monotonic() + timeout + 10
        while True:
            line = await asyncio.wait_for(
                _read_line(_proc), timeout=max(1.0, deadline - time.monotonic()))
            if line is None:  # EOF
                break
            line = line.strip()
            if not line:
                continue
            if not line.startswith("{"):
                stderr_lines.append(line)
                continue
            try:
                evt = json.loads(line)
            except (ValueError, TypeError):
                stderr_lines.append(line)
                continue
            _handle_event(evt)
            # 成功/失败/超时 → 结束
            if _state.status in (LOGIN_SUCCESS, LOGIN_FAILED, LOGIN_TIMEOUT):
                break
        # 子进程提前退出（EOF）但没给出终态事件：兜底收口为失败，
        # 否则状态会永远停在 waiting/login_running=true，前端定时器停不下来、
        # 二维码也一直挂着不消失。
        if _state.status in (LOGIN_STARTING, LOGIN_WAITING):
            _state.status = LOGIN_FAILED
            _state.message = "登录流程已中断（登录组件提前退出），请重试"
    except asyncio.TimeoutError:
        _kill_proc()
        if _state.status not in (LOGIN_SUCCESS, LOGIN_FAILED):
            _state.status = LOGIN_TIMEOUT
            _state.message = "等待扫码超时"
        return
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[netease-login] 读取子进程出错: {type(e).__name__}: {e}")
        _kill_proc()
        if _state.status not in (LOGIN_SUCCESS, LOGIN_FAILED, LOGIN_TIMEOUT):
            _state.status = LOGIN_FAILED
            _state.message = f"登录流程出错: {type(e).__name__}: {e}"
        return
    finally:
        _kill_proc()
        # 任何终态（成功/失败/超时/取消/异常）都清掉二维码：状态不再报 qr_ready，
        # 临时 PNG 一并删除，界面和接口都不再可能拿到旧二维码。
        if _state.status not in (LOGIN_STARTING, LOGIN_WAITING):
            _clear_qr()


async def _read_line(proc) -> Optional[str]:
    """读 stdout 一行（同步缓冲，用线程跑避免阻塞事件循环）。

    stdout 是二进制缓冲（Popen 未开 encoding），readline 返回 bytes，
    这里解码成 str，否则后面 startswith("{") 会报 TypeError。
    """
    loop = asyncio.get_running_loop()
    raw = await loop.run_in_executor(None, proc.stdout.readline)
    if not raw:  # b"" == EOF
        return None
    return raw.decode("utf-8", errors="replace")


def _kill_proc():
    global _proc
    if _proc is not None and _proc.poll() is None:
        try:
            _proc.terminate()
        except Exception:  # noqa: BLE001
            pass
    _proc = None


def _handle_event(evt: dict) -> None:
    stage = evt.get("stage")
    if stage == "start":
        _state.status = LOGIN_WAITING
        _state.message = "请用网易云音乐 App 扫码登录"
        _state.qr_image = Path(evt.get("qr_image") or "")
    elif stage == "state":
        code = evt.get("code")
        _state.message = evt.get("message") or "等待扫码"
        if code == 802:
            _state.status = LOGIN_WAITING  # 已扫码待确认，仍算等待
    elif stage == "saved":
        _state.result = evt
        _state.status = LOGIN_SUCCESS
        _state.message = "登录成功"
        # 登录成功即收掉二维码：不再报 qr_ready，也删临时 PNG
        _clear_qr()
        # 登录态变了 → 下载链 VIP 判定缓存 + status 探测缓存都作废，
        # 否则最长 5 分钟内新歌还在按「未登录」跑，白等一次第三方源。
        _reset_vip_cache()
        _invalidate_status_cache()
    # success=False 的 start/state/saved 或直接 error
    if not evt.get("success") and _state.status not in (LOGIN_SUCCESS, LOGIN_FAILED):
        _state.status = LOGIN_FAILED
        _state.message = evt.get("error") or "登录失败"
        _clear_qr()


# ── 对外接口（供 server.py 调用） ─────────────────────────
def _reset_vip_cache() -> None:
    """让下载链重新判定登录态（登录成功 / 退出后各调一次）。"""
    try:
        from .downloader import reset_vip_probe_cache
        reset_vip_probe_cache()
    except Exception:  # noqa: BLE001 - 增益路径，不能因它影响登录本身
        pass


# ── 登录态探测缓存（2026-12-08 启动加速） ──────────────────────
# 原实现每次 status 都同步跑一次 MDA account 子进程（实测 2~4.6s），而且
# 是同步调用直接堵住 uvicorn 的 event loop —— 前端打开歌单页先请求 status
# 再拉歌单，两件事被串成 ~6s，表现为「打开软件要等几秒才显示歌单」。
# 现在：① 用 asyncio.to_thread 丢到线程池，不堵 event loop；② TTL 缓存，
# 短时间内（含登录流程轮询）复用结论；③ 登录成功/退出时主动作废缓存，
# 保证正确性。
_STATUS_TTL_SEC = 8
_status_probe = {"ts": 0.0, "ok": False}


def _invalidate_status_cache() -> None:
    _status_probe["ts"] = 0.0


async def _probe_logged_in() -> bool:
    """带 TTL 的登录态探测，线程池执行，不堵事件循环。"""
    now = time.monotonic()
    if _status_probe["ts"] and now - _status_probe["ts"] < _STATUS_TTL_SEC:
        return bool(_status_probe["ok"])
    try:
        ok = bool(await asyncio.to_thread(is_logged_in))
    except Exception:  # noqa: BLE001
        ok = False
    _status_probe["ts"] = now
    _status_probe["ok"] = ok
    return ok


async def netease_login_status() -> dict:
    """查登录态 + 流程快照（子进程探测放线程池 + TTL 缓存，不堵事件循环）。"""
    return {
        "logged_in": await _probe_logged_in(),
        "detail": "",
        "provider": "netease",
        **_state.snapshot(),
    }


async def netease_start_login(timeout: int = _DEFAULT_TIMEOUT) -> dict:
    """启动扫码登录（立即返回，前端轮询 /login/status）。"""
    return await _start_flow(timeout)


async def netease_cancel_login() -> dict:
    """取消正在进行的登录。"""
    global _login_task
    _kill_proc()
    _state.status = LOGIN_CANCELLED
    _state.message = "已取消登录"
    _clear_qr()
    if _login_task is not None:
        _login_task.cancel()
        _login_task = None
    return {"ok": True, **netease_login_sync_snapshot()}


def netease_login_sync_snapshot() -> dict:
    return _state.snapshot()


async def netease_logout() -> dict:
    """退出登录：走 scripts/mda_login.py --clear 清空 MUSIC_U（子进程）。"""
    result = await _run_clear()
    # 登录态变了：作废下载链 VIP 判定 + status 探测缓存，退出后立刻不再尝试 VIP。
    if result.get("ok"):
        _reset_vip_cache()
        _invalidate_status_cache()
    return result


async def _run_clear() -> dict:
    """以子进程方式跑 scripts/mda_login.py --clear。"""
    argv = _py_argv()
    if argv is None:
        return {"ok": False,
                "error": "未找到网易云登录组件：MDA 未安装或 scripts/mda_login.py 缺失。"}
    env = _mda_env()
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv, "--clear",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=40)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"退出失败: {type(e).__name__}: {e}"}
    text = (stdout or b"").decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(text)
        return {"ok": bool(data.get("ok")), **data}
    except (ValueError, TypeError):
        return {"ok": False, "error": f"退出失败（无法解析结果）: {text[-200:]}"}


def qr_image_path() -> Optional[Path]:
    """当前二维码文件路径（流程不在运行中或二维码不存在返回 None）。"""
    if _state.status not in (LOGIN_STARTING, LOGIN_WAITING):
        return None
    p = _state.qr_image
    if p and p.is_file():
        return p
    return None


# ── 读账号歌单（界面「我的歌单 → 账号歌单」区用，复用 MDA 子进程）──────
# 登录态 MUSIC_U 在 MDA 的 DPAPI 里，只有 MDA 的 venv 能解，所以读账号歌单
# 必须借 MDA python 跑 scripts/mda_account_playlists.py 子进程（与
# scripts/netease_account_sync.py 同一套约定，只读不写账号）。
_ACCOUNT_SCRIPT_NAME = "mda_account_playlists.py"


def _find_account_script() -> Optional[Path]:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", ""))
        c = base / "scripts" / _ACCOUNT_SCRIPT_NAME
        if c.is_file():
            return c
    c = Path(__file__).resolve().parent.parent / "scripts" / _ACCOUNT_SCRIPT_NAME
    if c.is_file():
        return c
    if getattr(sys, "frozen", False) and Path(sys.executable).parent.is_dir():
        c2 = Path(sys.executable).parent / "scripts" / _ACCOUNT_SCRIPT_NAME
        if c2.is_file():
            return c2
    return None


async def _run_account_script(extra: list[str]) -> dict:
    """跑 mda_account_playlists.py 子进程，返回它 stdout 最后一行 JSON。"""
    from downloadkit.platforms.mda import MDARuntime
    rt = MDARuntime.detect()
    if not rt.available or not rt.python:
        return {"success": False, "error_code": "no_runtime",
                "error": "未找到网易云登录组件（音乐下载助手未安装）。"}
    script = _find_account_script()
    if script is None:
        return {"success": False, "error_code": "no_script",
                "error": f"缺少 {_ACCOUNT_SCRIPT_NAME}。"}
    env = _mda_env()
    try:
        proc = await asyncio.create_subprocess_exec(
            *[str(rt.python), str(script), *extra],
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=env, cwd=str(script.parent),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out, errb = await asyncio.wait_for(proc.communicate(), timeout=300)
    except asyncio.TimeoutError:
        return {"success": False, "error_code": "timeout", "error": "读取超时（稍后重试）"}
    except Exception as e:  # noqa: BLE001
        return {"success": False, "error_code": "spawn_failed",
                "error": f"启动读取进程失败: {type(e).__name__}: {e}"}
    text = (out or b"").decode("utf-8", "replace").strip()
    payload = None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if payload is None:
        tail = ((errb or b"").decode("utf-8", "replace") or text)[-300:].strip()
        return {"success": False, "error_code": "parse_failed",
                "error": f"读取网易云歌单失败（rc={proc.returncode}）：{tail}"}
    return payload


async def netease_account_playlists(with_tracks: bool = False) -> dict:
    """列网易云账号歌单（默认不展开曲目，快）。未登录透传子进程的 not_logged_in。"""
    return await _run_account_script(["--tracks"] if with_tracks else [])


async def netease_playlist_tracks(playlist_id: str) -> dict:
    """展开网易云单个歌单的曲目（界面点开时用）。

    子进程返回的是嵌套结构 {"playlists":[{id,name,track_count,songs}]}，
    这里摊平成 {success, id, name, songs, total}，与酷狗那侧口径一致，
    免得前端为两个平台各写一套解析。
    """
    raw = await _run_account_script(["--playlist", str(playlist_id), "--tracks"])
    if not raw.get("success"):
        return raw
    pls = raw.get("playlists") or []
    one = pls[0] if pls else {}
    songs = one.get("songs") or []
    return {"success": True, "provider": "netease",
            "id": str(one.get("id") or playlist_id),
            "name": one.get("name", ""),
            "songs": songs, "total": len(songs)}
