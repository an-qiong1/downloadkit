# -*- coding: utf-8 -*-
"""剪贴板感知 + 系统右键动作路由（M3）。"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from downloadkit import clipboard_monitor as clipboard_mod
from downloadkit import shell_integration

router = APIRouter()


class ShellActionRequest(BaseModel):
    action: str = ""
    path: str = ""


class OpenPathRequest(BaseModel):
    path: str = ""


@router.get("/api/clipboard/pending")
async def api_clipboard_pending():
    """前端轮询：当前是否有待确认的剪贴板链接建议（只给一条，不落盘）。"""
    return {
        "ok": True,
        "enabled": clipboard_mod.clipboard_monitor.enabled,
        "available": clipboard_mod.clipboard_monitor.available,
        "suggestion": clipboard_mod.clipboard_monitor.get_pending(),
    }


@router.post("/api/clipboard/{suggestion_id}/accept")
async def api_clipboard_accept(suggestion_id: str):
    suggestion = clipboard_mod.clipboard_monitor.accept(suggestion_id)
    if not suggestion:
        raise HTTPException(404, "这条剪贴板建议已失效")
    return {"ok": True, "suggestion": suggestion}


@router.post("/api/clipboard/{suggestion_id}/dismiss")
async def api_clipboard_dismiss(suggestion_id: str):
    return {"ok": clipboard_mod.clipboard_monitor.dismiss(suggestion_id)}


@router.post("/api/clipboard/read")
async def api_clipboard_read():
    """系统右键「下载剪贴板链接」即时读取当前剪贴板。"""
    suggestion = clipboard_mod.clipboard_monitor.read_current_suggestion()
    return {"ok": True, "suggestion": suggestion}


@router.post("/api/shell/action")
async def api_shell_action(req: ShellActionRequest):
    """第二实例把右键动作转发给运行中的主实例。"""
    accepted = shell_integration.push_action(req.model_dump())
    if not accepted:
        raise HTTPException(400, "无效的系统右键动作")
    return {"ok": True}


@router.get("/api/shell/pending")
async def api_shell_pending():
    """前端轮询取走一个系统右键动作。"""
    return {"ok": True, "action": shell_integration.pop_pending_action()}


@router.post("/api/shell/open")
async def api_shell_open(req: OpenPathRequest):
    return shell_integration.open_in_explorer(req.path)
