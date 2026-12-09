"""平台扫码登录路由（douyin / netease）。

从 server.py 拆出：登录态查询、扫码启动/取消、退出、二维码图片。
业务全在 downloadkit.douyin / downloadkit.netease_login。
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

router = APIRouter()


class DouyinLoginStartRequest(BaseModel):
    timeout: int = 300  # 等待扫码的最长秒数


@router.get("/api/douyin/login/status")
async def api_douyin_login_status():
    """查询抖音登录态（只读 cookie，<100ms，可放心高频调用）"""
    from downloadkit.douyin import douyin_login_status
    try:
        return await douyin_login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@router.post("/api/douyin/login/start")
async def api_douyin_login_start(req: DouyinLoginStartRequest):
    """启动抖音扫码登录

    会弹出一个 Chromium 窗口让用户扫码。本接口立即返回，
    前端用 /api/douyin/login/status 轮询进度。
    """
    from downloadkit.douyin import douyin_start_login
    try:
        result = await douyin_start_login(timeout=req.timeout)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")

    # ok=False 是业务性拒绝（如下载中），用 409 让前端能区分「失败」和「被拒」。
    # already_logged / already_running 是「无需再登录」，不是拒绝 ——
    # 它们的 ok=True，不会走到这里，前端另有分支处理。
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@router.post("/api/douyin/login/cancel")
async def api_douyin_login_cancel():
    """取消正在进行的登录流程"""
    from downloadkit.douyin import douyin_cancel_login
    try:
        return await douyin_cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@router.post("/api/douyin/logout")
async def api_douyin_logout():
    """退出抖音登录"""
    from downloadkit.douyin import douyin_logout
    try:
        result = await douyin_logout()
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


# ------------------------------------------------------------------
# 网易云扫码登录
# ------------------------------------------------------------------
# 与抖音/B站不同：网易云不需要 Playwright 浏览器窗口。DLK 用 MDA 的 venv
# 调 scripts/mda_login.py（pyncm 生成二维码 → 轮询 → 写 MUSIC_U 到 MDA 的
# DPAPI）。本组接口起/停/查，二维码图片通过静态文件返回给前端 <img>。

class NeteaseLoginStartRequest(BaseModel):
    timeout: int = 300


@router.get("/api/netease/login/status")
async def api_netease_login_status():
    """查询网易云登录态（走 MDA account 子进程，+ 流程快照）"""
    from downloadkit.netease_login import netease_login_status
    try:
        return await netease_login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@router.post("/api/netease/login/start")
async def api_netease_login_start(req: NeteaseLoginStartRequest):
    """启动网易云扫码登录（MDA 子进程生成二维码，立即返回）"""
    from downloadkit.netease_login import netease_start_login
    try:
        result = await netease_start_login(timeout=req.timeout)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@router.post("/api/netease/login/cancel")
async def api_netease_login_cancel():
    """取消正在进行中的网易云登录"""
    from downloadkit.netease_login import netease_cancel_login
    try:
        return await netease_cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@router.post("/api/netease/logout")
async def api_netease_logout():
    """退出网易云登录（清空 MDA 凭据里的 MUSIC_U）"""
    from downloadkit.netease_login import netease_logout
    try:
        result = await netease_logout()
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@router.get("/api/netease/login/qr-image")
async def api_netease_login_qr_image():
    """返回当前扫码二维码 PNG（前端 <img src> 直接引用）。
    文件不存在/未就绪 → 404，前端轮询到 qr_ready 再加载。
    """
    from downloadkit.netease_login import qr_image_path
    p = qr_image_path()
    if p is None:
        raise HTTPException(404, "二维码尚未就绪")
    return FileResponse(p, media_type="image/png")

