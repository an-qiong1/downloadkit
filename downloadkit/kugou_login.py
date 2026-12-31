"""酷狗扫码登录 —— DLK 后端状态机（纯 httpx 实现，不依赖 MDA）。

酷狗普通版（标准版）与概念版的 VIP 权益不互通（2026-12-31 实测）：
  - 标准版渠道 appid=1005，概念版渠道 appid=3116；
  - 同一个酷狗账号的 token，用错渠道请求 VIP 曲会返回无权益；
  - 因此这里做成两个独立渠道登录（standard / concept），各自出码、轮询、
    保存 token，下载取流时优先用对应渠道。

登录态存储：~/.downloadkit/cookies/kugou.json（v2 多账号格式）
  {
    "version": 2,
    "active": "concept",
    "accounts": {
      "standard": {"token","userid","guid","mid","dfid","login_appid","saved_at"},
      "concept":  {...}
    }
  }
旧版平铺单账号文件自动兼容读取（按 login_appid 归入对应渠道）。

前端接口（server.py 注册）：
  GET  /api/kugou/login/status    查登录态（+ 各渠道状态 + 流程快照）
  POST /api/kugou/login/start     启动扫码登录（body: {channel, timeout}）
  POST /api/kugou/login/cancel    取消
  POST /api/kugou/logout          退出登录（body: {channel} 仅退某渠道，不传全退）
  GET  /api/kugou/login/qr-image  返回当前二维码 PNG（img src 用）
  GET  /api/kugou/playlists       拉「我的歌单」（含曲目），供同步/展示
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

# 渠道定义：appid 与扫码 App 必须匹配（普通版 1005 / 概念版 3116）
CHANNELS = {
    "standard": {
        "appid": 1005,
        "label": "酷狗音乐",
        "hint": "请用酷狗音乐 App 扫码并确认登录",
    },
    "concept": {
        "appid": 3116,
        "label": "酷狗概念版",
        "hint": "请用酷狗概念版 App 扫码并确认登录（概念版 VIP 走本渠道）",
    },
}
_DEFAULT_CHANNEL = "standard"


def norm_channel(channel: object) -> str:
    ch = str(channel or "").strip().lower()
    return ch if ch in CHANNELS else _DEFAULT_CHANNEL


def _channel_from_account(acc: dict) -> str:
    try:
        if int(acc.get("login_appid") or 0) == CHANNELS["concept"]["appid"]:
            return "concept"
    except (TypeError, ValueError):
        pass
    return "standard"


# ── 登录态持久化 ──────────────────────────────────────────────
def _read_store() -> dict:
    """读取多账号存储，返回 {"active": str, "accounts": {channel: account}}。"""
    empty = {"active": "", "accounts": {}}
    try:
        if not _COOKIE_FILE.is_file():
            return empty
        data = json.loads(_COOKIE_FILE.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[kugou-login] 读 cookie 失败: {e}")
        return empty
    if not isinstance(data, dict):
        return empty

    accounts = data.get("accounts")
    if isinstance(accounts, dict):
        clean = {}
        for ch, meta in CHANNELS.items():
            a = accounts.get(ch)
            if isinstance(a, dict) and a.get("token"):
                a = dict(a)
                a["login_appid"] = meta["appid"]
                clean[ch] = a
        active = data.get("active") if data.get("active") in clean else (
            next((ch for ch in CHANNELS if ch in clean), ""))
        return {"active": active, "accounts": clean}

    # 旧版平铺格式：单账号
    if data.get("token"):
        ch = _channel_from_account(data)
        a = dict(data)
        a["login_appid"] = CHANNELS[ch]["appid"]
        return {"active": ch, "accounts": {ch: a}}
    return empty


def _write_store(store: dict) -> None:
    accounts = store.get("accounts") or {}
    if not accounts:
        _COOKIE_FILE.unlink(missing_ok=True)
        return
    payload = {
        "version": 2,
        "active": store.get("active") if store.get("active") in accounts else next(iter(accounts)),
        "accounts": accounts,
    }
    _COOKIE_DIR.mkdir(parents=True, exist_ok=True)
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


def load_accounts() -> list[dict]:
    """全部已登录渠道的账号列表（active 排最前），每项带 channel 字段。"""
    store = _read_store()
    accounts = store.get("accounts") or {}
    order = []
    if store.get("active") in accounts:
        order.append(store["active"])
    order.extend(ch for ch in CHANNELS if ch in accounts and ch not in order)
    out = []
    for ch in order:
        acc = dict(accounts[ch])
        acc["channel"] = ch
        out.append(acc)
    return out


def load_account(channel: str | None = None) -> dict:
    """读取酷狗账号。channel 指定则只读该渠道；不指定返回当前活跃账号。"""
    store = _read_store()
    accounts = store.get("accounts") or {}
    if channel:
        ch = norm_channel(channel)
        return dict(accounts.get(ch) or {})
    active = store.get("active")
    if active in accounts:
        return dict(accounts[active])
    for ch in CHANNELS:
        if ch in accounts:
            return dict(accounts[ch])
    return {}


def save_account(token: str, userid: str, dev: dict, channel: str | None = None) -> None:
    """保存某渠道账号。channel 缺省时按 dev.login_appid 推断（默认 standard）。"""
    ch = norm_channel(channel) if channel else _channel_from_account(dev)
    store = _read_store()
    accounts = store.setdefault("accounts", {})
    accounts[ch] = {
        "token": token,
        "userid": userid,
        "guid": dev.get("guid", ""),
        "mid": dev.get("mid", ""),
        "dfid": dev.get("dfid", "-"),
        "login_appid": CHANNELS[ch]["appid"],
        "saved_at": int(time.time()),
    }
    store["active"] = ch
    _write_store(store)


def clear_account(channel: str | None = None) -> None:
    """退出登录：传入 channel 只清该渠道，否则清空全部。"""
    if not channel:
        _COOKIE_FILE.unlink(missing_ok=True)
        return
    ch = norm_channel(channel)
    store = _read_store()
    accounts = store.get("accounts") or {}
    accounts.pop(ch, None)
    store["accounts"] = accounts
    if accounts:
        store["active"] = next(iter(accounts))
        _write_store(store)
    else:
        _COOKIE_FILE.unlink(missing_ok=True)


def is_logged_in(channel: str | None = None) -> bool:
    return bool(load_account(channel).get("token"))


# ── 登录流程状态（进程内单例，进程重启以磁盘 cookie 为准）────────────
class _LoginState:
    def __init__(self):
        self.status = LOGIN_IDLE
        self.message = ""
        self.started_at = 0.0
        self.qr_image: Optional[Path] = None
        self.result: Optional[dict] = None
        self.channel = _DEFAULT_CHANNEL

    def snapshot(self) -> dict:
        elapsed = 0
        if self.started_at and self.status in (LOGIN_STARTING, LOGIN_WAITING):
            elapsed = int(time.time() - self.started_at)
        return {
            "status": self.status,
            "message": self.message,
            "elapsed": elapsed,
            "channel": self.channel,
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


async def _run_flow(timeout: int, channel: str) -> None:
    from downloadkit.platforms import kugou as kg

    channel = norm_channel(channel)
    _state.status = LOGIN_STARTING
    _state.channel = channel
    _state.message = "正在生成二维码…"
    _state.started_at = time.time()
    _state.qr_image = None
    _state.result = None
    _cancel_event.clear()

    dev = kg._new_device()
    await kg.register_device(dev)  # 尽力拿 dfid，失败用 "-"

    got = await kg.fetch_login_qrcode(dev, channel=channel)
    if not got:
        _state.status = LOGIN_FAILED
        _state.message = f"生成{CHANNELS[channel]['label']}二维码失败，请稍后重试（可能是网络或风控）。"
        return
    _state.qr_image = _write_qr(got.get("qr_png_base64", ""))
    _state.status = LOGIN_WAITING
    _state.message = CHANNELS[channel]["hint"]

    key = got["key"]
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and not _cancel_event.is_set():
            res = await kg.poll_login_qrcode(dev, key, channel=channel)
            st = res.get("status")
            if st == 4:
                token = res.get("token", "")
                userid = res.get("userid", "")
                if token:
                    save_account(token, userid, dev, channel=channel)
                    _state.result = {"token": token, "userid": userid, "channel": channel}
                    _state.status = LOGIN_SUCCESS
                    _state.message = f"{CHANNELS[channel]['label']}登录成功"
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
async def kugou_start_login(timeout: int = _DEFAULT_TIMEOUT,
                            channel: str = _DEFAULT_CHANNEL) -> dict:
    global _login_task
    channel = norm_channel(channel)
    if _login_task is not None and not _login_task.done():
        return {"ok": True, "already_running": True, **_state.snapshot()}
    # 同步切到 starting：异步任务真正跑起来前，前端立刻轮询 status 也不会
    # 看到 login_running=false 而误以为流程已结束。
    _state.status = LOGIN_STARTING
    _state.channel = channel
    _state.message = "正在生成二维码…"
    _state.started_at = time.time()
    _state.qr_image = None
    _state.result = None
    _cancel_event.clear()
    _login_task = asyncio.create_task(_run_flow(timeout, channel))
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
    store = _read_store()
    accounts = store.get("accounts") or {}
    channels = {}
    for ch, meta in CHANNELS.items():
        acc = accounts.get(ch) or {}
        channels[ch] = {
            "logged_in": bool(acc.get("token")),
            "userid": acc.get("userid", ""),
            "login_appid": meta["appid"],
            "label": meta["label"],
        }
    any_logged = any(v["logged_in"] for v in channels.values())
    if snap["status"] == LOGIN_IDLE and any_logged:
        snap["status"] = LOGIN_SUCCESS
    return {
        "logged_in": any_logged,
        "provider": "kugou",
        "detail": "",
        "active": store.get("active", ""),
        "channels": channels,
        **snap,
    }


async def kugou_logout(channel: str | None = None) -> dict:
    await kugou_cancel_login()
    _state.status = LOGIN_IDLE
    clear_account(channel)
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
