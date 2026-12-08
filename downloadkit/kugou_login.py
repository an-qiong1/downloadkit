"""酷狗扫码登录 —— DLK 后端状态机（纯 httpx 实现，不依赖 MDA）。

与网易云不同：网易云的登录态（MUSIC_U）存在 MDA 的 DPAPI bundle 里，要借 MDA
python 子进程读写；酷狗 MDA 根本不支持（只认 netease/qq），所以这里 DLK 自己
用官方接口扫码：login-user.kugou.com/v2/qrcode 出码（直接返回 base64 PNG），
轮询 get_userinfo_qrcode 到 status=4 拿 token+userid，存到本地 cookie 文件。

签名口径与上游 MakcRe/KuGouMusicApi 对齐，已封装在 platforms/kugou.py：
  fetch_login_qrcode / poll_login_qrcode / register_device / get_account_playlists

前端接口（server.py 注册）：
  GET  /api/kugou/login/status    查登录态（+ 流程快照）
  POST /api/kugou/login/start     启动扫码登录（立即返回，前端轮询）
  POST /api/kugou/login/cancel    取消
  POST /api/kugou/logout          退出登录
  GET  /api/kugou/login/qr-image  返回当前二维码 PNG（img src 用）
  GET  /api/kugou/playlists       拉「我的歌单」（含曲目），供同步/展示

登录态存储：~/.downloadkit/cookies/kugou.json
  {"token","userid","guid","mid","dfid","saved_at"}
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

LOGIN_IDLE = "idle"
LOGIN_STARTING = "starting"
LOGIN_WAITING = "waiting"
LOGIN_SUCCESS = "success"
LOGIN_FAILED = "failed"
LOGIN_TIMEOUT = "timeout"
LOGIN_CANCELLED = "cancelled"

_DEFAULT_TIMEOUT = 300

_COOKIE_DIR = Path.home() / ".downloadkit" / "cookies"
_COOKIE_FILE = _COOKIE_DIR / "kugou.json"
_QR_DIR = _COOKIE_DIR / "tmp"


# ── 登录态持久化 ──────────────────────────────────────────────
def load_account() -> dict:
    """读取已保存的酷狗账号（token/userid/device）。无则返回 {}。"""
    try:
        if _COOKIE_FILE.is_file():
            data = json.loads(_COOKIE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("token"):
                return data
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[kugou-login] 读 cookie 失败: {e}")
    return {}


def save_account(token: str, userid: str, dev: dict) -> None:
    _COOKIE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "token": token,
        "userid": userid,
        "guid": dev.get("guid", ""),
        "mid": dev.get("mid", ""),
        "dfid": dev.get("dfid", "-"),
        "saved_at": int(time.time()),
    }
    tmp = _COOKIE_FILE.with_suffix(".tmp")
    try:
        tmp.chmod(0o600)  # Windows 上近似 noop，失败也无妨
    except Exception:  # noqa: BLE001
        pass
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        tmp.replace(_COOKIE_FILE)
    except Exception:
        _COOKIE_FILE.write_bytes(tmp.read_bytes())
        tmp.unlink(missing_ok=True)


def clear_account() -> None:
    _COOKIE_FILE.unlink(missing_ok=True)


def is_logged_in() -> bool:
    return bool(load_account().get("token"))


# ── 登录流程状态（进程内单例，进程重启以磁盘 cookie 为准）────────────
class _LoginState:
    def __init__(self):
        self.status = LOGIN_IDLE
        self.message = ""
        self.started_at = 0.0
        self.qr_image: Optional[Path] = None
        self.result: Optional[dict] = None

    def snapshot(self) -> dict:
        elapsed = 0
        if self.started_at and self.status in (LOGIN_STARTING, LOGIN_WAITING):
            elapsed = int(time.time() - self.started_at)
        return {
            "status": self.status,
            "message": self.message,
            "elapsed": elapsed,
            "login_running": self.status in (LOGIN_STARTING, LOGIN_WAITING),
            "qr_ready": self.qr_image is not None and self.qr_image.is_file(),
        }


_state = _LoginState()
_login_task: Optional[asyncio.Task] = None
_cancel_event = asyncio.Event()


def _write_qr(base64_data: str) -> Optional[Path]:
    """把接口返回的 base64 PNG 写成文件，供 /qr-image 引用。"""
    if not base64_data:
        return None
    import base64 as b64
    raw = base64_data.split(",", 1)[-1] if "," in base64_data else base64_data
    try:
        png = b64.b64decode(raw)
    except Exception:  # noqa: BLE001
        return None
    _QR_DIR.mkdir(parents=True, exist_ok=True)
    path = _QR_DIR / f"kugou-login-{int(time.time())}.png"
    path.write_bytes(png)
    # 清理旧的（只留最近 5 张）
    try:
        olds = sorted(_QR_DIR.glob("kugou-login-*.png"), key=lambda p: p.stat().st_mtime)
        for o in olds[:-5]:
            o.unlink(missing_ok=True)
    except Exception:  # noqa: BLE001
        pass
    return path


async def _run_flow(timeout: int) -> None:
    from downloadkit.platforms import kugou as kg

    _state.status = LOGIN_STARTING
    _state.message = "正在生成二维码…"
    _state.started_at = time.time()
    _state.qr_image = None
    _state.result = None
    _cancel_event.clear()

    dev = kg._new_device()
    await kg.register_device(dev)  # 尽力拿 dfid，失败用 "-"

    got = await kg.fetch_login_qrcode(dev)
    if not got:
        _state.status = LOGIN_FAILED
        _state.message = "生成二维码失败，请稍后重试（可能是网络或风控）。"
        return
    _state.qr_image = _write_qr(got.get("qr_png_base64", ""))
    _state.status = LOGIN_WAITING
    _state.message = "请用酷狗音乐 App 扫码并确认登录"

    key = got["key"]
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and not _cancel_event.is_set():
            res = await kg.poll_login_qrcode(dev, key)
            st = res.get("status")
            if st == 4:
                token = res.get("token", "")
                userid = res.get("userid", "")
                if token:
                    save_account(token, userid, dev)
                    _state.result = {"token": token, "userid": userid}
                    _state.status = LOGIN_SUCCESS
                    _state.message = "登录成功"
                    _reset_probe_cache()
                    return
                _state.status = LOGIN_FAILED
                _state.message = "登录成功但未拿到 token，请重试。"
                return
            if st == 0:
                _state.status = LOGIN_TIMEOUT
                _state.message = "二维码已过期，请重新发起登录。"
                return
            _state.message = res.get("message", "等待扫码")
            await asyncio.sleep(2)
        if _cancel_event.is_set():
            return
        _state.status = LOGIN_TIMEOUT
        _state.message = "等待扫码超时"
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[kugou-login] 流程异常: {type(e).__name__}: {e}")
        if _state.status not in (LOGIN_SUCCESS, LOGIN_CANCELLED):
            _state.status = LOGIN_FAILED
            _state.message = f"登录流程出错: {type(e).__name__}: {e}"


def _reset_probe_cache() -> None:
    try:
        from .downloader import reset_vip_probe_cache
        reset_vip_probe_cache()
    except Exception:  # noqa: BLE001
        pass


# ── 对外接口（供 server.py 调用）────────────────────────────────
async def kugou_start_login(timeout: int = _DEFAULT_TIMEOUT) -> dict:
    global _login_task
    if _login_task is not None and not _login_task.done():
        return {"ok": True, "already_running": True, **_state.snapshot()}
    _login_task = asyncio.create_task(_run_flow(timeout))
    return {"ok": True, **_state.snapshot()}


async def kugou_cancel_login() -> dict:
    global _login_task
    _cancel_event.set()
    if _login_task is not None and not _login_task.done():
        _login_task.cancel()
    _login_task = None
    _state.status = LOGIN_CANCELLED
    _state.message = "已取消登录"
    return {"ok": True, **_state.snapshot()}


def kugou_login_status() -> dict:
    snap = _state.snapshot()
    if snap["status"] == LOGIN_IDLE and is_logged_in():
        snap["status"] = LOGIN_SUCCESS
    return {"logged_in": is_logged_in(), "provider": "kugou", "detail": "", **snap}


async def kugou_logout() -> dict:
    await kugou_cancel_login()
    _state.status = LOGIN_IDLE
    clear_account()
    _reset_probe_cache()
    return {"ok": True}


def qr_image_path() -> Optional[Path]:
    p = _state.qr_image
    if p and p.is_file():
        return p
    return None


async def fetch_playlist_tracks(collection_id: str) -> dict:
    """展开一个酷狗歌单的曲目（界面点开时用）。"""
    from downloadkit.platforms import kugou as kg

    acc = load_account()
    if not acc.get("token"):
        return {"success": False, "error_code": "not_logged_in",
                "error": "酷狗还没登录：设置 → 账号登录 → 酷狗「扫码登录」。"}
    dev = {"guid": acc.get("guid", ""), "mid": acc.get("mid", ""),
           "dfid": acc.get("dfid", "-")}
    if not dev["mid"]:
        dev = kg._new_device()
    songs = await kg._fetch_playlist_tracks(dev, acc["token"],
                                            acc.get("userid", ""), collection_id)
    return {"success": True, "provider": "kugou",
            "id": collection_id, "songs": songs, "total": len(songs)}


async def fetch_account_playlists(with_tracks: bool = True) -> dict:
    """读已登录账号的酷狗歌单（列表 + 曲目）。未登录返回 not_logged_in。"""
    from downloadkit.platforms import kugou as kg

    acc = load_account()
    if not acc.get("token"):
        return {"success": False, "error_code": "not_logged_in",
                "error": "酷狗还没登录：设置 → 账号登录 → 酷狗「扫码登录」。"}
    dev = {"guid": acc.get("guid", ""), "mid": acc.get("mid", ""),
           "dfid": acc.get("dfid", "-")}
    if not dev["mid"]:
        dev = kg._new_device()
    return await kg.get_account_playlists(dev, acc["token"], acc.get("userid", ""),
                                          with_tracks=with_tracks)
