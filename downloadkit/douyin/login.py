"""抖音扫码登录：进程内登录状态、探测/启动/取消/退出与后台登录流程。"""
import asyncio
import time

from ..logger import get_logger

logger = get_logger("douyin")

from . import _state

def _login_snapshot() -> dict:
    """给前端看的登录流程状态快照（waiting 时实时算已用秒数）"""
    snap = {k: v for k, v in _state._login_state.items()
            if k not in ("started_mono", "scan_deadline_mono")}
    if snap["status"] == _state.LOGIN_WAITING:
        snap["elapsed"] = int(time.time() - snap["started_at"])
    return snap


def is_login_running() -> bool:
    """登录流程是否正在跑"""
    return _state._login_task is not None and not _state._login_task.done()


def _login_message(deadline: float) -> str:
    """扫码提示文案，带实时剩余秒数（deadline 必须来自单调钟）"""
    left = max(0, int(deadline - time.monotonic()))
    return f"请在弹出的浏览器窗口里扫码登录抖音（还剩 {left} 秒）"


def _active_download_count() -> int:
    """在跑 + 排队的下载任务数（登录要独占 profile，不能和它们并行）"""
    try:
        from ..download_queue import download_queue
        st = download_queue.get_queue_status()
        return int(st.get("downloading", 0)) + int(st.get("pending", 0))
    except Exception as e:
        logger.debug(f"[Login] 读取队列状态失败，按 0 处理: {e}")
        return 0


async def douyin_login_status() -> dict:
    """
    查询抖音登录态（走抖音自己的接口判定，权威）

    不能只看 cookie：未登录访客抖音也会发占位 sessionid
    （实测 4 个 cookie 全是同一个哈希值），只看 cookie 会误判。

    Returns:
        {logged_in, login_running, status, message, elapsed, detail}
    """
    result: dict = {
        "logged_in": False,
        "login_running": is_login_running(),
        "detail": "",
        **_login_snapshot(),
    }

    browser = _state._browser_instance
    if browser is None:
        # 登录流程会为了腾出 profile 关掉后台无头实例。
        # 万一还没重启回来，别把「刚登录成功」误报成「未登录」——
        # 实测踩过：扫码成功后 status 返回 logged_in=false，
        # 界面上立刻又变回未登录，用户会以为扫码没生效。
        if _state._login_state.get("status") == _state.LOGIN_SUCCESS:
            result["logged_in"] = True
            result["detail"] = "（登录流程已确认，后台浏览器稍后恢复）"
        else:
            result["message"] = result["message"] or "后台浏览器未启动，请稍候重试"
        return result

    try:
        logged, detail = await browser.check_login_via_api()
        result["logged_in"] = logged
        result["detail"] = detail
    except Exception as e:
        logger.warning(f"[Login] 读取登录态失败: {e}")
        result["message"] = f"读取登录态失败：{e}"
    return result


def _notify_login_restored() -> None:
    """登录态已恢复：通知订阅轮询清失效标记并自动补跑一轮。

    通知失败不能影响登录结果（poller 只做状态/调度，不抛业务异常）。
    """
    try:
        from .. import poller
        poller.on_login_success()
    except Exception as e:
        logger.warning(f"[Login] 通知订阅重试失败（不影响登录）: {e}")


async def douyin_start_login(timeout: int = 300) -> dict:
    """
    启动抖音扫码登录（转后台任务，立即返回，不阻塞接口）

    Args:
        timeout: 等待扫码的最长秒数

    Returns:
        {ok, status, message, elapsed}；ok=False 时 error 说明原因
    """

    if is_login_running():
        return {"ok": True, "already_running": True, **_login_snapshot()}

    busy = _active_download_count()
    if busy:
        return {
            "ok": False,
            "error": f"当前有 {busy} 个下载任务在进行，请等下载结束后再登录。"
                     "（登录窗口和下载共用同一个浏览器配置，不能并行）",
            **_login_snapshot(),
        }

    # 订阅自动轮询正在抓主页时也不能开登录窗 —— 它和下载一样占着
    # 同一个 Chromium profile。检查和下面的状态更新之间没有 await，
    # 所以轮询那边「检查登录状态 → 置 running」这段同样无 await，
    # 两边不会在同一个事件循环里互相穿过。
    from .. import poller
    if poller.is_round_running():
        return {
            "ok": False,
            "error": "正在自动检查订阅更新，等这一轮结束再登录。"
                     "（约十几秒，可稍后重试）",
            **_login_snapshot(),
        }

    # 已经是登录态就别再走「弹窗 → 秒关」的流程了。
    # 实测：用户已登录时点「扫码登录」，headful 窗口刚打开、
    # check_login_via_api() 第一次就返回 logged=True，窗口立刻被关掉 ——
    # 用户看到的是「闪一下就没了，也没让我扫」，很像坏了。
    # 这里直接回 already_logged，前端据此提示「当前已登录」而不是误报失败。
    #
    # ⚠️ 这个探测必须放在 busy / poller 两道检查**之后**：探测本身要在
    # pages[0] 上导航/发请求，而订阅下载（_download_once）和登录探测
    # 共用 pages[0] —— 放在前面的话，「下载中/轮询中点扫码登录」会先
    # 碰一把浏览器再去被拒绝，探测纯属白做还可能干扰在跑的任务。
    try:
        probe = await douyin_login_status()
        if probe.get("logged_in"):
            # 已经是登录态：若订阅轮询还挂着失效标记，顺带恢复并补跑
            _notify_login_restored()
            return {
                "ok": True,
                "already_logged": True,
                "detail": probe.get("detail", ""),
                **_login_snapshot(),
            }
    except Exception as e:
        # 探测失败不阻断登录：可能正是登录态坏了才需要重扫
        logger.debug(f"[Login] 启动前探测登录态失败（继续走扫码）: {e}")

    # ⚠️ probe 是个 await（0.1~2s），打破了上面「检查与置状态之间无
    # await」的原子性——这期间订阅轮询可能恰好醒来开跑、或来了新下载。
    # 不复查的话，登录流程会在轮询正在抓主页时 close_browser()，
    # 直接掐断它。复查与 _state._login_state.update 之间同样无 await，
    # 原子性论证继续成立（见上面 poller 检查处的注释）。
    if is_login_running():
        return {"ok": True, "already_running": True, **_login_snapshot()}
    if _active_download_count():
        return {
            "ok": False,
            "error": "探测登录态期间来了新的下载任务，请等下载结束后再登录。",
            **_login_snapshot(),
        }
    if poller.is_round_running():
        return {
            "ok": False,
            "error": "探测登录态期间订阅轮询开始了，等这一轮结束再登录。",
            **_login_snapshot(),
        }

    _state._login_state.update(
        status=_state.LOGIN_WAITING,
        message="正在准备浏览器…",
        started_at=time.time(),         # 墙钟：给前端显示已用秒数
        started_mono=time.monotonic(),  # 单调钟：记录流程起点
        scan_deadline_mono=0.0,         # 窗口就绪后才填，见 _run_login
        elapsed=0,
    )
    _state._login_task = asyncio.create_task(_run_login(timeout))
    logger.info("[Login] 已启动抖音登录流程")
    return {"ok": True, **_login_snapshot()}


async def _run_login(timeout: int) -> None:
    """登录流程主体（跑在后台任务里）

    计时口径（2026-10-19 修正）：
        timeout 承诺的是「窗口出现后，留给用户扫码的时间」。
        早先 deadline = 流程启动时刻 + timeout，把「关无头实例 + 冷启动
        Chromium + 打开抖音首页」这几秒也算进去了 —— 打包版实测这几步
        要 3~9 秒，于是窗口刚显示出来就只剩一半时间，用户感觉「点了没
        反应 / 一会就超时」。

        现在分两段算：
          · 启动阶段：给固定预算 LOGIN_LAUNCH_BUDGET 秒，超了直接报错
          · 扫码阶段：窗口就绪后才开始计 timeout 秒
        前端显示的 elapsed 仍是「从点击到现在」的真实秒数（用户要看的是
        自己等了多久），但「还剩 N 秒」只数扫码那一段。
    """
    from ..douyin_browser import DouyinBrowser
    from . import get_browser as _get_browser
    from . import close_browser as _close_browser
    from . import clear_cookie_cache as _clear_cookie_cache

    headful = None
    try:
        # 1. 先释放 profile 占用。
        #    Chromium 关闭后不会立刻释放 SingletonLock，留一点余量。
        _state._login_state["message"] = "正在释放后台浏览器…"
        await _close_browser()
        await asyncio.sleep(1.5)

        # 2. 开有头窗口
        _state._login_state["message"] = "正在打开浏览器窗口…"
        headful = DouyinBrowser(headless=False)
        await headful.start()
        await headful.open_login_page()

        # 3. 窗口就绪 → 从这里才开始算扫码时间
        scan_deadline = time.monotonic() + timeout
        _state._login_state["scan_deadline_mono"] = scan_deadline
        _state._login_state["message"] = _login_message(scan_deadline)
        logger.info(f"[Login] 登录窗口已打开，等待扫码（{timeout} 秒）")

        tick = 0
        while time.monotonic() < scan_deadline:
            # 用接口判定而不是 cookie：未登录访客也有占位 sessionid，
            # 只看 cookie 会一进来就误判成「已登录」。
            try:
                logged, detail = await headful.check_login_via_api()
            except Exception as e:
                # 用户把窗口关了，或浏览器崩了
                _state._login_state.update(
                    status=_state.LOGIN_FAILED,
                    message="登录窗口已被关闭或网络异常，请重新点击「登录抖音」",
                )
                logger.warning(f"[Login] 探测登录态失败: {e}")
                return

            if logged:
                elapsed = int(time.time() - _state._login_state["started_at"])

                # 先关有头窗口把 profile 让出来。
                # Chromium 独占 profile 目录，不关的话下面 get_browser()
                # 拉起的无头实例会和它抢同一份数据。
                if headful is not None:
                    try:
                        await headful.close()
                    except Exception as e:
                        logger.debug(f"[Login] 提前关闭登录窗口失败: {e}")
                    headful = None

                # 重新拉起后台无头实例。登录流程一开始为了腾 profile
                # 把它关了，不拉回来的话：
                #   1. /login/status 因为拿不到浏览器会误报「未登录」
                #      （实测登录成功后立刻返回 logged_in=false）
                #   2. 用户登录完还得等下一次调用才启动 Chromium
                # 代价约 2~3 秒，发生在扫码成功之后，不影响扫码体验。
                verify, vdetail = True, "（登录流程已确认，未能复核）"
                try:
                    await _get_browser()
                    verify, vdetail = await _state._browser_instance.check_login_via_api()
                except Exception as e:
                    logger.warning(f"[Login] 登录后恢复后台浏览器失败: {e}")

                # 登录成功后 cookie 已更新，清掉旧缓存让下次解析重新加载
                _clear_cookie_cache()

                _state._login_state.update(
                    status=_state.LOGIN_SUCCESS,
                    message=f"登录成功（{vdetail}）",
                    elapsed=elapsed,
                )
                logger.info(f"[Login] 抖音登录成功 — {vdetail}（复核 {verify}）")
                # 登录恢复后通知订阅轮询：清掉失效标记并立即重试上一轮失败检查。
                _notify_login_restored()
                return

            tick += 1
            _state._login_state["elapsed"] = int(time.time() - _state._login_state["started_at"])
            # 每约 9 秒刷新一次剩余时间提示
            if tick % 3 == 0:
                _state._login_state["message"] = _login_message(scan_deadline)
            await asyncio.sleep(3)

        _state._login_state.update(
            status=_state.LOGIN_TIMEOUT,
            message=f"{timeout} 秒内没有完成登录，已关闭登录窗口，请重试",
            elapsed=int(time.time() - _state._login_state["started_at"]),
        )
        logger.warning("[Login] 等待扫码超时")

    except asyncio.CancelledError:
        _state._login_state.update(
            status=_state.LOGIN_CANCELLED, message="已取消登录",
        )
        logger.info("[Login] 登录流程被取消")
        raise
    except Exception as e:
        logger.error(f"[Login] 登录流程出错: {e}", exc_info=True)
        _state._login_state.update(status=_state.LOGIN_FAILED, message=f"登录失败：{e}")
    finally:
        if headful is not None:
            try:
                # shield：取消信号传导到此时 close 也不能被打断，否则
                # profile SingletonLock 不释放，后续无法再起无头实例（P2-5）
                await asyncio.shield(headful.close())
            except Exception as e:
                logger.debug(f"[Login] 关闭登录窗口失败: {e}")
        _state._login_task = None


async def douyin_cancel_login() -> dict:
    """取消正在进行的登录流程"""
    if not is_login_running():
        return {"ok": True, "already_stopped": True, **_login_snapshot()}

    _state._login_task.cancel()
    for _ in range(30):          # 最多等 3 秒让取消生效
        await asyncio.sleep(0.1)
        if not is_login_running():
            break
    return {"ok": True, **_login_snapshot()}


async def douyin_logout() -> dict:
    """退出抖音登录（清掉 profile 里的登录 cookie）"""
    from . import clear_cookie_cache as _clear_cookie_cache
    if is_login_running():
        return {"ok": False, "error": "登录流程进行中，请先取消再退出"}

    browser = _state._browser_instance
    if browser is None:
        return {"ok": False, "error": "后台浏览器未启动，无法退出登录"}

    try:
        cleared = await browser.clear_login_cookies()
    except Exception as e:
        logger.error(f"[Login] 退出登录失败: {e}")
        return {"ok": False, "error": f"退出登录失败：{e}"}

    # 同步清掉进程内的 cookie 缓存，否则下次解析仍会命中退出前的旧 cookie
    _clear_cookie_cache()

    _state._login_state.update(
        status=_state.LOGIN_IDLE, message="已退出登录",
        started_at=0.0, started_mono=0.0, scan_deadline_mono=0.0, elapsed=0,
    )
    logger.info(f"[Login] 已退出登录（清除 {cleared} 条 cookie）")
    return {"ok": True, "cleared": cleared, **_login_snapshot()}
