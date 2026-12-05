"""B站扫码登录（Playwright 持久化 profile 方案）

为什么不用「从浏览器读 Cookie」：
    Edge / Chrome 从 127 版起对 Cookie 启用了 App-Bound 加密，
    browser_cookie3 读取会直接抛
    `This operation requires admin. Please run as admin.`
    —— 用户明明在浏览器里登录成功了，程序却读不到，看起来完全
    就是「B站登录用不了」。要求用户以管理员身份运行既不现实也不安全。

方案（与抖音 douyin_browser 同构）：
    用 Playwright 开一个有头 Chromium 窗口，打开 B站扫码登录页，
    用户在窗口里用 B站 App 扫码；登录成功后 Cookie 直接落在
    程序自己的 profile 目录里，我们把它导成一条 Cookie 字符串
    交给 bilibili 模块 —— 完全绕开系统浏览器的加密。

    登录态导出后写进 config 的 cookie.bilibili_path 指向的文件，
    这样 bilibili.get_headers_with_cookie() 的第一优先级就能命中，
    且下次启动不用重新扫。

profile 目录故意与抖音分开（bilibili_profile / douyin_profile）：
    两者登录态互不相干，共用一个 profile 会让任一平台退出登录
    把另一个也带崩，且两个登录窗口不能并行。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

BILIBILI_LOGIN_URL = "https://passport.bilibili.com/login"
BILIBILI_HOME = "https://www.bilibili.com/"

# 判定「已登录」需要的 cookie。SESSDATA 是核心凭证，
# bili_jct 是写操作（点赞等）用的 CSRF token，DedeUserID 是 uid。
# 三者齐了才算真登录 —— 只看到 SESSDATA 半截的情况（例如过期残留）
# 不作为已登录。
LOGIN_COOKIE_NAMES = ("SESSDATA", "bili_jct", "DedeUserID")

# 登录流程状态（与 douyin 那套保持一致的四态）
LOGIN_IDLE = "idle"
LOGIN_WAITING = "waiting"
LOGIN_SUCCESS = "success"
LOGIN_FAILED = "failed"
LOGIN_TIMEOUT = "timeout"
LOGIN_CANCELLED = "cancelled"

_login_state: dict = {
    "status": LOGIN_IDLE,
    "message": "",
    "started_at": 0.0,
    "started_mono": 0.0,
    "scan_deadline_mono": 0.0,
    "elapsed": 0,
    "detail": "",
}
_login_task: Optional[asyncio.Task] = None
_login_start_lock: Optional[asyncio.Lock] = None  # 2026-10-20 P1-7: 防止双击并发

# 「落盘 cookie 名字齐全」不等于真登录：cookie 可能已过期。
# 加一次轻量 nav API 探测确认真登录，短 TTL 缓存避免频繁打接口。
_NAV_TTL = 30.0
_nav_cache: dict = {"at": 0.0, "logged_in": False}


def _get_login_start_lock() -> asyncio.Lock:
    """惰性创建锁（避免 import 时绑定事件循环）"""
    global _login_start_lock
    if _login_start_lock is None:
        _login_start_lock = asyncio.Lock()
    return _login_start_lock


# ----------------------------------------------------------------------
# 状态快照
# ----------------------------------------------------------------------

def _login_snapshot() -> dict:
    snap = {k: v for k, v in _login_state.items()
            if k not in ("started_mono", "scan_deadline_mono")}
    if snap["status"] == LOGIN_WAITING:
        snap["elapsed"] = int(time.time() - snap["started_at"])
    return snap


def is_login_running() -> bool:
    return _login_task is not None and not _login_task.done()


def _login_message(deadline: float) -> str:
    left = max(0, int(deadline - time.monotonic()))
    return f"请在弹出的浏览器窗口里扫码登录 B站（还剩 {left} 秒）"


# ----------------------------------------------------------------------
# profile 与 Cookie 文件
# ----------------------------------------------------------------------

def _default_profile() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "DownloadKit" / "bilibili_profile"
    return Path.home() / ".downloadkit" / "bilibili_profile"


def _cookie_file() -> Path:
    """导出给 bilibili 模块读取的 Cookie 文件。

    用 JSON 格式：read_cookie_from_file() 认这一种，且不像 Netscape
    那样要求 tab 分隔，跨平台更稳。
    """
    return Path.home() / ".downloadkit" / "cookies" / "bilibili.json"


def _write_cookie_file(cookies: dict) -> str:
    """把 cookie 字典落盘，并尽量把路径记进 config。

    返回写入的文件路径（字符串）。写配置失败只记日志不抛 ——
    文件本身已经能被子模块的「默认路径」兜到。
    """
    path = _cookie_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(cookies, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    logger.info(f"[BiliLogin] Cookie 已写入 {path}（{len(cookies)} 项）")

    try:
        from .utils import save_config
        save_config({"cookie": {"bilibili_path": str(path)}})
    except Exception as e:
        logger.debug(f"[BiliLogin] 记录 cookie.bilibili_path 失败（不影响读取）: {e}")

    return str(path)


def _cookies_to_dict(cookies: list) -> dict:
    """Playwright 的 cookie 列表 → {name: value}（只留 B站域名下的）"""
    out = {}
    for c in cookies:
        name = c.get("name")
        domain = (c.get("domain") or "").lstrip(".")
        if not name or "bilibili.com" not in domain:
            continue
        val = c.get("value") or ""
        if val:
            out[name] = val
    return out


# ----------------------------------------------------------------------
# 浏览器启动（每次登录独立开关，不常驻）
# ----------------------------------------------------------------------

async def _launch(pw, profile: Path, headless: bool):
    """启动 persistent context：系统 Edge 优先，Playwright 自带 Chromium 兜底。

    与 douyin_browser._launch 同一套策略：channel 的可执行路径交给
    Playwright 自己维护，这里只传 channel 名。
    """
    args = [
        "--disable-blink-features=AutomationControlled",
        "--no-sandbox",
        "--disable-dev-shm-usage",
    ]
    last_err: Optional[BaseException] = None
    for channel in ("msedge", None):
        label = channel or "chromium"
        try:
            return await pw.chromium.launch_persistent_context(
                user_data_dir=str(profile),
                headless=headless,
                locale="zh-CN",
                viewport={"width": 1280, "height": 860},
                args=args,
                **({"channel": channel} if channel else {}),
            )
        except Exception as e:  # noqa: BLE001 — 逐个内核试到能用为止
            last_err = e
            logger.warning(f"[BiliLogin] 以 channel={label} 启动失败，回退: {e}")

    raise RuntimeError(
        "B站登录浏览器启动失败：系统 Edge 与 Playwright 自带 Chromium 都不可用。"
        "Windows 请确认已安装 Microsoft Edge；"
        "Docker/Linux 请执行 `playwright install chromium`。"
    ) from last_err


async def _collect_login_cookies(ctx) -> dict:
    try:
        raw = await ctx.cookies()
    except Exception as e:
        logger.warning(f"[BiliLogin] 读取 cookie 失败: {e}")
        return {}
    return _cookies_to_dict(raw)


def _has_login_cookie(cookies: dict) -> bool:
    return all(cookies.get(n) for n in LOGIN_COOKIE_NAMES)


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------

async def _run_login(timeout: int) -> None:
    """登录流程主体。

    计时口径与抖音一致：timeout 是「窗口就绪后留给用户扫码的时间」，
    浏览器冷启动不计入（打包版实测冷启动 3~9 秒，算进去会让窗口
    刚出现就超时）。
    """
    global _login_task

    pw = None
    ctx = None
    try:
        profile = _default_profile()
        profile.mkdir(parents=True, exist_ok=True)

        _login_state["message"] = "正在准备浏览器…"
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()

        _login_state["message"] = "正在打开浏览器窗口…"
        ctx = await _launch(pw, profile, headless=False)

        page = await ctx.new_page()
        await page.goto(BILIBILI_LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
        try:
            await page.bring_to_front()
        except Exception:
            pass

        # 窗口就绪 → 从这里才开始算扫码时间
        scan_deadline = time.monotonic() + timeout
        _login_state["scan_deadline_mono"] = scan_deadline
        _login_state["message"] = _login_message(scan_deadline)
        logger.info(f"[BiliLogin] 登录窗口已打开，等待扫码（{timeout} 秒）")

        tick = 0
        while time.monotonic() < scan_deadline:
            cookies = await _collect_login_cookies(ctx)
            if _has_login_cookie(cookies):
                path = _write_cookie_file(cookies)
                # 让 bilibili 模块丢掉内存里的旧 cookie
                try:
                    from .bilibili import clear_cookie_cache
                    clear_cookie_cache()
                except Exception as e:
                    logger.debug(f"[BiliLogin] 清理 bilibili cookie 缓存失败: {e}")

                nick = await _fetch_nickname(ctx)
                detail = nick or cookies.get("DedeUserID", "")
                _login_state.update(
                    status=LOGIN_SUCCESS,
                    message=f"登录成功（{detail}）" if detail else "登录成功",
                    detail=detail,
                    elapsed=int(time.time() - _login_state["started_at"]),
                )
                logger.info(f"[BiliLogin] 登录成功 — {detail} → {path}")
                return

            tick += 1
            _login_state["elapsed"] = int(time.time() - _login_state["started_at"])
            if tick % 3 == 0:
                _login_state["message"] = _login_message(scan_deadline)
            await asyncio.sleep(2)

        _login_state.update(
            status=LOGIN_TIMEOUT,
            message=f"{timeout} 秒内没有完成登录，已关闭登录窗口，请重试",
            elapsed=int(time.time() - _login_state["started_at"]),
        )
        logger.warning("[BiliLogin] 等待扫码超时")

    except asyncio.CancelledError:
        _login_state.update(status=LOGIN_CANCELLED, message="已取消登录")
        logger.info("[BiliLogin] 登录流程被取消")
        raise
    except Exception as e:
        logger.error(f"[BiliLogin] 登录流程出错: {e}", exc_info=True)
        _login_state.update(status=LOGIN_FAILED, message=f"登录失败：{e}")
    finally:
        if ctx is not None:
            try:
                await ctx.close()
            except Exception as e:
                logger.debug(f"[BiliLogin] 关闭登录窗口失败: {e}")
        if pw is not None:
            try:
                await pw.stop()
            except Exception as e:
                logger.debug(f"[BiliLogin] 停止 Playwright 失败: {e}")
        _login_task = None


async def _fetch_nickname(ctx) -> str:
    """尽量取个昵称给前端显示；取不到就返回空（不影响登录结果）"""
    try:
        page = await ctx.new_page()
        res = await page.evaluate(
            """async () => {
                try {
                    const r = await fetch('https://api.bilibili.com/x/web-interface/nav',
                                          {credentials: 'include'});
                    const j = await r.json();
                    if (j && j.data && j.data.uname) return j.data.uname;
                    return '';
                } catch (e) { return ''; }
            }"""
        )
        await page.close()
        return str(res or "").strip()
    except Exception as e:
        logger.debug(f"[BiliLogin] 取昵称失败（忽略）: {e}")
        return ""


# ----------------------------------------------------------------------
# 对外 API（server.py 调用）
# ----------------------------------------------------------------------

async def start_login(timeout: int = 300) -> dict:
    """启动扫码登录；已登录则直接返回 already_logged（不弹窗）"""
    global _login_task

    if is_login_running():
        return {"ok": True, "already_running": True, **_login_snapshot()}

    # 已登录就别走「弹窗 → 秒关」：用户看到窗口闪一下就没了，
    # 会以为登录坏了（抖音那边踩过同样的坑）。
    probe = await login_status()
    if probe.get("logged_in"):
        return {
            "ok": True,
            "already_logged": True,
            "detail": probe.get("detail", ""),
            **_login_snapshot(),
        }

    # 2026-10-20 审查 P1-7：probe 后到启动任务之间有时间窗口，
    # 用户双击会创建两个登录流程。加锁防止并发。
    async with _get_login_start_lock():
        # 锁内再检查一次，防止并发双击
        if is_login_running():
            return {"ok": True, "already_running": True, **_login_snapshot()}
        
        probe2 = await login_status()
        if probe2.get("logged_in"):
            return {
                "ok": True,
                "already_logged": True,
                "detail": probe2.get("detail", ""),
                **_login_snapshot(),
            }

        _login_state.update(
            status=LOGIN_WAITING,
            message="正在准备浏览器…",
            started_at=time.time(),
            started_mono=time.monotonic(),
            scan_deadline_mono=0.0,
            elapsed=0,
            detail="",
        )
        _login_task = asyncio.create_task(_run_login(timeout))
        logger.info("[BiliLogin] 已启动 B站登录流程")
        return {"ok": True, **_login_snapshot()}


async def cancel_login() -> dict:
    if not is_login_running():
        return {"ok": True, "already_stopped": True, **_login_snapshot()}
    _login_task.cancel()
    for _ in range(30):
        await asyncio.sleep(0.1)
        if not is_login_running():
            break
    return {"ok": True, **_login_snapshot()}


async def nav_confirms_login() -> bool:
    """用 nav 接口确认落盘 cookie 是否真的还有效。

    TTL 缓存：短时内重复查询（前端轮询）不重复打接口。
    任何异常/超时/非登录响应一律 False —— 宁可让用户重新扫，也不假成功。
    """
    now = time.monotonic()
    if _nav_cache["logged_in"] and now - _nav_cache["at"] < _NAV_TTL:
        return True

    logged_in = False
    try:
        import httpx
        from .bilibili import get_headers_with_cookie
        headers = get_headers_with_cookie()
        async with httpx.AsyncClient(timeout=5, headers=headers, trust_env=False) as client:
            resp = await client.get("https://api.bilibili.com/x/web-interface/nav")
        data = resp.json()
        # code==0 且 data.isLogin==true 才是真登录；-101 表示未登录
        logged_in = bool(data.get("code") == 0
                         and (data.get("data") or {}).get("isLogin") is True)
    except Exception as e:
        logger.debug(f"[BiliLogin] nav 探测登录态失败（按未登录处理）: {e}")
        logged_in = False

    _nav_cache.update(at=now, logged_in=logged_in)
    return logged_in


def clear_nav_cache() -> None:
    """退出登录时清掉 nav 缓存，避免短时间内又判成已登录。"""
    _nav_cache.update(at=0.0, logged_in=False)


async def login_status() -> dict:
    """查询 B站登录态。

    判定顺序：
      1. 登录流程正在跑 → 以流程状态为准
      2. 读已落盘的 cookie 文件（登录成功后写的）→ 有核心 cookie 即已登录
      3. 都没有 → 未登录
    """
    result = {
        "logged_in": False,
        "login_running": is_login_running(),
        "detail": "",
        **_login_snapshot(),
    }

    if result["login_running"]:
        if result["status"] == LOGIN_SUCCESS:
            result["logged_in"] = True
        return result

    if result["status"] == LOGIN_SUCCESS:
        result["logged_in"] = True
        return result

    # 从落盘文件判定（重启程序后也走这条）
    try:
        from .utils import read_cookie_from_file
        raw = read_cookie_from_file(str(_cookie_file()))
        if raw:
            names = {p.split("=", 1)[0].strip() for p in raw.split(";") if "=" in p}
            if all(n in names for n in LOGIN_COOKIE_NAMES):
                # cookie 名字齐全只说明「存过」，过期/被踢后名字还在。
                # 必须用 nav 接口确认 isLogin，修「假成功」。
                if await nav_confirms_login():
                    result["logged_in"] = True
                    result["detail"] = "已保存 B站登录态"
                else:
                    result["logged_in"] = False
                    result["detail"] = "登录态已失效，请重新扫码登录"
                return result
            result["detail"] = "登录文件存在但缺少核心 cookie，建议重新登录"
    except Exception as e:
        result["detail"] = f"读取登录态失败：{e}"

    return result


async def logout() -> dict:
    """退出登录：删掉落盘的 cookie 文件 + 清 bilibili 模块缓存"""
    if is_login_running():
        return {"ok": False, "error": "登录流程进行中，请先取消再退出"}

    removed = False
    path = _cookie_file()
    try:
        if path.exists():
            path.unlink()
            removed = True
    except Exception as e:
        return {"ok": False, "error": f"删除登录文件失败：{e}"}

    try:
        from .bilibili import clear_cookie_cache
        clear_cookie_cache()
    except Exception as e:
        logger.debug(f"[BiliLogin] 清理 cookie 缓存失败: {e}")
    clear_nav_cache()

    _login_state.update(
        status=LOGIN_IDLE, message="已退出登录",
        started_at=0.0, started_mono=0.0, scan_deadline_mono=0.0,
        elapsed=0, detail="",
    )
    logger.info(f"[BiliLogin] 已退出登录（删除文件: {removed}）")
    return {"ok": True, "removed": removed, **_login_snapshot()}
