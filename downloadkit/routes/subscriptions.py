"""创作者订阅路由（/api/subscriptions*）。

从 server.py 拆出：订阅增删改查、轮询配置、作品检查。
顺序敏感：静态子路由（poller / check-all / preview）必须注册在
`/api/subscriptions/{sec_uid}` 参数路由之前，否则被路径参数吃掉。
业务逻辑全在 downloadkit.subscription_service / poller。
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional

import logging

logger = logging.getLogger(__name__)

router = APIRouter()


class AddSubscriptionRequest(BaseModel):
    url: str
    fetch_profile: bool = True   # False = 只存 ID，不抓昵称头像（省一次页面加载）


class ToggleSubscriptionRequest(BaseModel):
    enabled: bool


@router.get("/api/subscriptions")
async def api_subscriptions_list():
    """列出全部订阅的创作者 + 总览统计"""
    from downloadkit.subscription_service import list_subscriptions
    try:
        return await list_subscriptions()
    except Exception as e:
        raise HTTPException(500, f"读取订阅列表失败：{e}")


@router.post("/api/subscriptions")
async def api_subscriptions_add(req: AddSubscriptionRequest):
    """订阅一个创作者

    传主页链接、短链或 sec_uid 都行。
    未登录抖音时返回 401，提示去设置页登录。
    """
    from downloadkit.douyin_browser import RateLimited
    from downloadkit.subscription_service import (
        LoginRequired, add_subscription,
    )
    try:
        rec = await add_subscription(req.url, fetch_profile=req.fetch_profile)
    except LoginRequired as e:
        return JSONResponse(status_code=401, content={"ok": False, "error": str(e)})
    except RateLimited as e:
        # 短链撞上验证码中间页：429 让前端原样展示，用户等窗口过
        # 或直接贴主页链接（主页不走短链域，不受这个限流影响）
        return JSONResponse(status_code=429, content={"ok": False, "error": str(e)})
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.error(f"添加订阅失败: {e}", exc_info=True)
        raise HTTPException(500, f"添加订阅失败：{e}")
    return {"ok": True, "creator": rec}


@router.delete("/api/subscriptions/{sec_uid}")
async def api_subscriptions_remove(sec_uid: str):
    """取消订阅。已发现的作品记录保留，重新加回不会重复下载。"""
    from downloadkit.subscription_service import remove_subscription
    try:
        ok = await remove_subscription(sec_uid)
    except Exception as e:
        raise HTTPException(500, f"取消订阅失败：{e}")
    if not ok:
        raise HTTPException(404, "没有订阅这个创作者")
    return {"ok": True}


@router.post("/api/subscriptions/{sec_uid}/toggle")
async def api_subscriptions_toggle(sec_uid: str, req: ToggleSubscriptionRequest):
    """暂停 / 恢复某个创作者的轮询"""
    from downloadkit.subscription_service import toggle_subscription
    try:
        return {"ok": True, "creator": await toggle_subscription(sec_uid, req.enabled)}
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, f"操作失败：{e}")


# ---------------- 下载范围（P2-1） ----------------

class ScopeSubscriptionRequest(BaseModel):
    scope: str                      # only_new / backfill_n / all
    param: str = ""                 # 仅 backfill_n 用的 N


@router.post("/api/subscriptions/{sec_uid}/scope")
async def api_subscriptions_scope(sec_uid: str, req: ScopeSubscriptionRequest):
    """设置某创作者的下载范围

    改完下次检查生效，不会立刻开任务。取值非法返回 400，
    创作者不存在返回 404 —— 都是业务状态，不抛 500。
    """
    from downloadkit.subscription_service import update_scope
    try:
        rec = await update_scope(sec_uid, req.scope, req.param)
    except ValueError as e:
        # 「没有订阅这个创作者」和「取值非法」都是 ValueError，
        # 按文案区分状态码太脆，这里统一 400 并把原因讲清楚
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"设置下载范围失败：{e}")
    return {"ok": True, "creator": rec}


# ---------------- 自动轮询（A5） ----------------
#
# ⚠ 必须注册在下面的 `/api/subscriptions/{sec_uid}` **之前**。
#   FastAPI 按注册顺序匹配，放后面的话 GET /poller 会被 `{sec_uid}`
#   这个路径参数先吃掉，返回 404「没有订阅这个创作者」（实测踩过）。
#   所有不带路径参数的静态子路由都要排在参数化路由前面。

class PollerConfigRequest(BaseModel):
    """轮询配置，None = 不改"""
    enabled: Optional[bool] = None
    mode: Optional[str] = None            # interval | daily_at（P2-2 双模式）
    daily_at: Optional[str] = None        # "HH:MM"，仅 daily_at 模式用
    interval_minutes: Optional[int] = None
    max_new_per_check: Optional[int] = None
    jitter_percent: Optional[int] = None


@router.get("/api/subscriptions/poller")
async def api_subscriptions_poller():
    """轮询状态（开关、下次执行时间、退避情况、上轮结果）"""
    from downloadkit import poller
    try:
        return poller.status()
    except Exception as e:
        logger.error(f"读取轮询状态失败: {e}", exc_info=True)
        raise HTTPException(500, f"读取失败：{e}")


@router.post("/api/subscriptions/poller")
async def api_subscriptions_poller_config(req: PollerConfigRequest):
    """开关/调整自动轮询。只更新传入的字段"""
    from downloadkit import poller
    try:
        # 先关再开要重置状态，避免「关掉再打开」还卡在旧的退避里
        before = poller.load_settings().get("enabled")
        settings = poller.save_settings(
            enabled=req.enabled,
            mode=req.mode,
            daily_at=req.daily_at,
            interval_minutes=req.interval_minutes,
            max_new_per_check=req.max_new_per_check,
            jitter_percent=req.jitter_percent,
        )
        after = settings.get("enabled")
        if before is False and after is True:
            poller.reset_for_enable()
        return {"status": "ok", "settings": settings, "poller": poller.status()}
    except Exception as e:
        logger.error(f"更新轮询配置失败: {e}", exc_info=True)
        raise HTTPException(500, f"更新失败：{e}")


@router.post("/api/subscriptions/{sec_uid}/refresh")
async def api_subscriptions_refresh(sec_uid: str):
    """只补抓创作者的头像/昵称，不抓作品、不建基线、不入队。

    订阅时没抓到头像的旧记录用这个入口补一张，避免卡片一直显示占位。
    """
    from downloadkit.subscription_service import (
        LoginRequired, refresh_creator_avatar,
    )
    try:
        avatar = await refresh_creator_avatar(sec_uid)
        return {"ok": True, "avatar": avatar}
    except LoginRequired as e:
        raise HTTPException(401, str(e))
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        logger.error(f"补抓头像失败: {e}", exc_info=True)
        raise HTTPException(500, f"补抓失败：{e}")


@router.get("/api/subscriptions/{sec_uid}")
async def api_subscriptions_detail(sec_uid: str, limit: int = 50):
    """单个创作者详情 + 已发现的作品列表"""
    from downloadkit.subscription_service import get_creator_detail
    try:
        return await get_creator_detail(sec_uid, limit=limit)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, f"读取详情失败：{e}")


@router.post("/api/subscriptions/{sec_uid}/open-folder")
async def api_subscriptions_open_folder(sec_uid: str):
    """在资源管理器里打开该作者的下载目录"""
    from downloadkit.subscription_service import open_creator_folder
    try:
        return open_creator_folder(sec_uid)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        logger.error(f"打开下载目录失败: {e}", exc_info=True)
        raise HTTPException(500, f"打开下载目录失败：{e}")


class PreviewCreatorRequest(BaseModel):
    url: str
    max_scrolls: int = 3


class CheckCreatorRequest(BaseModel):
    download: bool = True       # False = 只检测不入队
    max_new: int = 3            # 本次最多入队几个，0 = 不限制
    max_scrolls: int = 3


@router.post("/api/subscriptions/{sec_uid}/check")
async def api_subscriptions_check(sec_uid: str, req: CheckCreatorRequest):
    """检查单个创作者有没有新作品

    ⚠ 首次检查只建立基线：把现有作品全部标记为「已见」但一个都不下载。
      之后只下载基线之后新增的作品。这是订阅功能的默认语义，
      不是临时限制——订阅一个 500 视频的博主不该把 500 个全下下来。
    """
    from downloadkit import subscription as store
    from downloadkit.subscription_service import (
        LoginRequired, RateLimited, check_creator,
    )
    try:
        return await check_creator(
            sec_uid,
            download=req.download,
            max_new=req.max_new,
            max_scrolls=req.max_scrolls,
        )
    except RateLimited as e:
        # 抖音触发风控，让前端提示「稍后再试」而不是当成 500 故障
        store.mark_creator_result(sec_uid, f"失败：{e}")
        return JSONResponse(status_code=429, content={"ok": False, "error": str(e)})
    except LoginRequired as e:
        store.mark_creator_result(sec_uid, f"失败：{e}")
        return JSONResponse(status_code=401, content={"ok": False, "error": str(e)})
    except ValueError as e:
        # 404「没有订阅」也走到 mark，函数对不存在的行静默返回 False
        store.mark_creator_result(sec_uid, f"失败：{e}")
        raise HTTPException(404, str(e))
    except Exception as e:
        logger.error(f"检查订阅失败: {e}", exc_info=True)
        store.mark_creator_result(sec_uid, f"失败：{e}")
        raise HTTPException(500, f"检查失败：{e}")


class CheckAllRequest(BaseModel):
    download: bool = True
    max_new: int = 3
    # P2-3 手动检查策略：scope 空 = 跟随各创作者自己设置的下载范围；
    # 给值则本轮临时覆盖（不落库）。backfill_n 必须配合法的 scope_param。
    scope: Optional[str] = None
    scope_param: str = ""


@router.post("/api/subscriptions/check-all")
async def api_subscriptions_check_all(req: CheckAllRequest):
    """检查所有启用的订阅（串行，避免撞抖音限流）

    走 poller.run_round(manual=True) 而不是直接调 check_all：
    自动轮询和手动点击共用同一把锁，两轮绝不会同时抓主页。
    手动触发不计入退避，用户说了算。
    """
    from downloadkit import poller
    from downloadkit.subscription import validate_scope
    try:
        # scope 校验放在这里而不是 run_round 里：非法值要 400 中文报错
        # 挡在开跑之前，不能等抓完主页才发现策略写错了
        scope, scope_param = "", ""
        if req.scope is not None:
            scope, scope_param = validate_scope(req.scope, req.scope_param)
        return await poller.run_round(
            manual=True,
            download=req.download,
            max_new=req.max_new,
            scope=scope,
            scope_param=scope_param,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.error(f"批量检查失败: {e}", exc_info=True)
        raise HTTPException(500, f"批量检查失败：{e}")


@router.post("/api/subscriptions/preview")
async def api_subscriptions_preview(req: PreviewCreatorRequest):
    """订阅前预览：抓一次主页看有多少作品，但不入库"""
    from downloadkit.douyin_browser import RateLimited
    from downloadkit.subscription_service import LoginRequired, preview_creator
    try:
        return await preview_creator(req.url, max_scrolls=req.max_scrolls)
    except LoginRequired as e:
        return JSONResponse(status_code=401, content={"ok": False, "error": str(e)})
    except RateLimited as e:
        return JSONResponse(status_code=429, content={"ok": False, "error": str(e)})
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.error(f"预览创作者失败: {e}", exc_info=True)
        raise HTTPException(500, f"预览失败：{e}")

