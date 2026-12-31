# -*- coding: utf-8 -*-
"""剪贴板感知路由（/api/clipboard/*）。

只做「复制链接后轻提示 → 用户点立即下载才解析」，不自动下载、不落盘。
"""
from fastapi import APIRouter, HTTPException

from downloadkit import clipboard_monitor as clipboard_mod

router = APIRouter()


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
