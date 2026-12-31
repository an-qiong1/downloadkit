# -*- coding: utf-8 -*-
"""在系统文件管理器里定位文件 / 打开文件夹。

当前调用方：订阅页「打开作者文件夹」（subscription_service.open_creator_folder）。
仅接受已存在的本机路径，不弹任何确认框。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def open_in_explorer(path: str) -> dict:
    """唤起资源管理器定位文件/打开文件夹（仅接受已存在的本机路径）。"""
    raw = (path or "").strip().strip('"')
    if not raw:
        return {"ok": False, "message": "路径为空"}
    target = Path(raw).expanduser()
    try:
        target = target.resolve()
    except OSError:
        pass
    if not target.exists():
        return {"ok": False, "message": f"路径不存在：{target}"}
    try:
        if sys.platform.startswith("win"):
            if target.is_dir():
                os.startfile(str(target))  # noqa: S606
            else:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(["explorer", "/select,", str(target)], creationflags=flags)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"打开位置失败：{exc}"}
    return {"ok": True, "path": str(target), "message": f"已在文件管理器中打开：{target.name or target}"}
