# -*- coding: utf-8 -*-
"""浏览器插件准备 / 打开扩展页路由（/api/plugin/*）。

对应设置页「关于 → 浏览器插件」：
  GET  /api/plugin/status          查询内置/已安装版本、host 与注册表状态
  POST /api/plugin/prepare         一键释放插件 + 安装 host + 写注册表
  POST /api/plugin/open-dir        打开已释放的插件目录
  POST /api/plugin/open-extensions 打开 Edge / Chrome 扩展管理页（不静默加载扩展）
"""
import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from downloadkit import plugin_installer

logger = logging.getLogger(__name__)

router = APIRouter()


class OpenExtensionsRequest(BaseModel):
    browser: str = ""


@router.get("/api/plugin/status")
async def api_plugin_status():
    try:
        return plugin_installer.get_status()
    except Exception as exc:
        logger.exception("查询浏览器插件状态失败")
        raise HTTPException(500, f"查询插件状态失败：{exc}")


@router.post("/api/plugin/prepare")
async def api_plugin_prepare():
    try:
        return plugin_installer.prepare_plugin()
    except plugin_installer.PluginSetupError as exc:
        raise HTTPException(500, str(exc))
    except Exception as exc:
        logger.exception("准备浏览器插件失败")
        raise HTTPException(500, f"准备插件失败：{exc}")


@router.post("/api/plugin/open-dir")
async def api_plugin_open_dir():
    return plugin_installer.open_plugin_dir()


@router.post("/api/plugin/open-extensions")
async def api_plugin_open_extensions(req: OpenExtensionsRequest | None = None):
    browser = req.browser if req is not None else ""
    return plugin_installer.open_extensions_page(browser)
