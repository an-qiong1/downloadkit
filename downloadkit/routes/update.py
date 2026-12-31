# -*- coding: utf-8 -*-
"""自动更新路由（/api/update/*）。"""
import asyncio
import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException

from downloadkit import updater

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/api/update/status")
async def api_update_status():
    try:
        return updater.get_status_snapshot()
    except Exception as exc:  # noqa: BLE001
        logger.exception("查询更新状态失败")
        raise HTTPException(500, f"查询更新状态失败：{exc}")


@router.post("/api/update/check")
async def api_update_check():
    try:
        # 这个接口只对应前端手动「检查更新」：跳过成功结果 TTL 缓存，
        # 但 updater 内部的 429/403 退避窗口仍然生效。
        return await asyncio.to_thread(updater.check_for_update, force=True)
    except Exception as exc:  # noqa: BLE001
        logger.exception("检查更新失败")
        raise HTTPException(500, f"检查更新失败：{exc}")


@router.post("/api/update/download")
async def api_update_download():
    try:
        return await asyncio.to_thread(updater.start_download)
    except updater.UpdateError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("下载更新失败")
        raise HTTPException(500, f"下载更新失败：{exc}")


@router.post("/api/update/cancel")
async def api_update_cancel():
    return updater.cancel_download()


async def _exit_for_update():
    """给响应留出发送时间后退出当前进程，让替换脚本接管。"""
    await asyncio.sleep(0.5)
    try:
        from server import request_app_exit
        request_app_exit()
    except Exception:
        import os
        os._exit(0)


@router.post("/api/update/install")
async def api_update_install(background_tasks: BackgroundTasks):
    try:
        result = await asyncio.to_thread(updater.install_update)
    except updater.UpdateError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("安装更新失败")
        raise HTTPException(500, f"安装更新失败：{exc}")
    if result.get("ok"):
        background_tasks.add_task(_exit_for_update)
    return result


@router.post("/api/update/open-release")
async def api_update_open_release():
    return updater.open_release_page()
