"""B站扫码登录路由（/api/bilibili/login*）。

从 server.py 拆出：与 douyin/netease 同构的扫码登录流程。
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

router = APIRouter()


class BilibiliLoginStartRequest(BaseModel):
    timeout: int = 300


@router.get("/api/bilibili/login/status")
async def api_bilibili_login_status():
    """查询 B站登录态（只读落盘 cookie 文件，很快）"""
    from downloadkit import bilibili_login
    try:
        return await bilibili_login.login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@router.post("/api/bilibili/login/start")
async def api_bilibili_login_start(req: BilibiliLoginStartRequest):
    """启动 B站扫码登录（立即返回，前端轮询 status）"""
    from downloadkit import bilibili_login
    try:
        result = await bilibili_login.start_login(timeout=req.timeout)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")

    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@router.post("/api/bilibili/login/cancel")
async def api_bilibili_login_cancel():
    from downloadkit import bilibili_login
    try:
        return await bilibili_login.cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@router.post("/api/bilibili/logout")
async def api_bilibili_logout():
    from downloadkit import bilibili_login
    try:
        result = await bilibili_login.logout()
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result
