# -*- coding: utf-8 -*-
"""媒体工具（ffmpeg / ffprobe）路由（M4）：/api/tools/ffmpeg/*。"""
import asyncio
import logging
import subprocess

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from downloadkit import ffmpeg_manager
from downloadkit.utils import CREATE_NO_WINDOW

logger = logging.getLogger(__name__)
router = APIRouter()


class SelectFFmpegRequest(BaseModel):
    ffmpeg_path: str = ""
    ffprobe_path: str = ""


@router.get("/api/tools/ffmpeg/status")
async def api_ffmpeg_status():
    try:
        return ffmpeg_manager.get_status()
    except Exception as exc:  # noqa: BLE001
        logger.exception("查询 ffmpeg 状态失败")
        raise HTTPException(500, f"查询 ffmpeg 状态失败：{exc}")


@router.post("/api/tools/ffmpeg/download")
async def api_ffmpeg_download():
    try:
        return ffmpeg_manager.start_download()
    except ffmpeg_manager.FFmpegToolError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("启动 ffmpeg 下载失败")
        raise HTTPException(500, f"启动 ffmpeg 下载失败：{exc}")


@router.post("/api/tools/ffmpeg/cancel")
async def api_ffmpeg_cancel():
    return ffmpeg_manager.cancel_download()


@router.post("/api/tools/ffmpeg/select")
async def api_ffmpeg_select(req: SelectFFmpegRequest):
    try:
        return ffmpeg_manager.set_manual_paths(req.ffmpeg_path, req.ffprobe_path)
    except ffmpeg_manager.FFmpegToolError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:  # noqa: BLE001
        logger.exception("保存 ffmpeg 路径失败")
        raise HTTPException(500, f"保存 ffmpeg 路径失败：{exc}")


@router.post("/api/tools/ffmpeg/pick")
async def api_ffmpeg_pick():
    """弹 Windows 文件选择框选择本地 ffmpeg.exe（用户取消返回 cancelled）。"""
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$dlg = New-Object System.Windows.Forms.OpenFileDialog;"
        "$dlg.Title = '选择 ffmpeg.exe';"
        "$dlg.Filter = 'ffmpeg.exe|ffmpeg.exe|可执行文件|*.exe';"
        "$dlg.CheckFileExists = $true;"
        "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {"
        "  Write-Output $dlg.FileName"
        "}"
    )

    def _run():
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_script],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW, timeout=120,
        )

    try:
        proc = await asyncio.to_thread(_run)
    except FileNotFoundError:
        return {"ok": False, "error": "找不到 powershell.exe，请确认系统已安装"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "选择超时（120 秒）"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"启动选择框失败：{exc}"}
    if proc.returncode != 0:
        return {"ok": False, "error": f"PowerShell 异常退出（{proc.returncode}）：{(proc.stderr or '').strip()}"}
    selected = (proc.stdout or "").strip().splitlines()
    path = selected[-1].strip() if selected else ""
    if not path:
        return {"ok": False, "cancelled": True}
    return {"ok": True, "path": path}
