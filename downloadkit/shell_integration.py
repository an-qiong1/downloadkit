# -*- coding: utf-8 -*-
"""Windows 系统右键集成（M3）+ 前端动作队列。

只写当前用户 HKCU\\Software\\Classes 下的四个 DownloadKit 菜单键，无需管理员：
  *\\shell\\DownloadKit                 文件 → 用 DownloadKit 打开所在位置
  Directory\\shell\\DownloadKit         文件夹 → 用 DownloadKit 打开
  Directory\\Background\\shell\\DownloadKit  文件夹空白处 → 用 DownloadKit 下载剪贴板链接
  DesktopBackground\\shell\\DownloadKit      桌面空白处 → 用 DownloadKit 下载剪贴板链接

命令通过 run.py 的参数 --open-path <路径> / --download-clipboard 唤起程序或
转发给已在运行的实例；前端轮询 /api/shell/pending 取动作后调用相应能力。
关闭开关时递归删除这四个键，不碰其它软件菜单。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

MENU_ROOT = r"Software\Classes"
_KEY_SPECS = (
    ("file", r"*\shell\DownloadKit", "用 DownloadKit 打开所在位置", "path_arg"),
    ("directory", r"Directory\shell\DownloadKit", "用 DownloadKit 打开", "path_arg"),
    ("directory_background", r"Directory\Background\shell\DownloadKit", "用 DownloadKit 下载剪贴板链接", "clipboard_arg"),
    ("desktop_background", r"DesktopBackground\shell\DownloadKit", "用 DownloadKit 下载剪贴板链接", "clipboard_arg"),
)

_actions_lock = threading.Lock()
_pending_actions: list[dict] = []
_MAX_ACTIONS = 20


class ShellIntegrationError(Exception):
    """系统右键注册失败（文案可直接给用户看）。"""


def is_windows() -> bool:
    return sys.platform.startswith("win")


def _winreg():
    import winreg
    return winreg


def _launcher() -> tuple[str | None, str | None]:
    """返回 (命令前缀, 图标路径)。源码态用 .venv pythonw + run.py，打包态用当前 exe。"""
    if getattr(sys, "frozen", False):
        exe = str(Path(sys.executable).resolve())
        return f'"{exe}"', exe
    root = Path(__file__).resolve().parent.parent
    run_py = root / "run.py"
    if not run_py.is_file():
        return None, None
    for name in ("pythonw.exe", "python.exe"):
        python = root / ".venv" / "Scripts" / name
        if python.is_file():
            return f'"{python}" "{run_py}"', str(python)
    exe = Path(sys.executable)
    if exe.is_file():
        return f'"{exe}" "{run_py}"', str(exe)
    return None, None


def _menu_command(prefix: str, arg_type: str) -> str:
    if arg_type == "path_arg":
        return f'{prefix} --open-path "%1"'
    return f"{prefix} --download-clipboard"


def _delete_tree(rel: str) -> None:
    wr = _winreg()
    full = rf"{MENU_ROOT}\{rel}"

    def _delete(hive, subkey: str) -> None:
        try:
            with wr.OpenKey(hive, subkey, 0, wr.KEY_READ | wr.KEY_WRITE) as key:
                # 先把子键名一次性收集全再逐个删：不能边 EnumKey(0) 边删，
                # 否则某子键删除失败（权限/占用）时它仍在 index 0，循环会永远
                # 重试同一个子键形成死循环（关闭右键菜单卡死）。
                children = []
                i = 0
                while True:
                    try:
                        children.append(wr.EnumKey(key, i))
                    except OSError:
                        break
                    i += 1
        except FileNotFoundError:
            return
        except OSError:
            return
        for child in children:
            _delete(hive, subkey + "\\" + child)
        try:
            wr.DeleteKey(hive, subkey)
        except OSError:
            pass

    _delete(wr.HKEY_CURRENT_USER, full)


def _entry_status(rel: str, expected_command: str | None = None) -> dict:
    wr = _winreg()
    full = rf"{MENU_ROOT}\{rel}"
    out = {"registered": False, "key_exists": False, "label": "", "command": "",
           "key": f"HKCU\\{full}"}
    try:
        with wr.OpenKey(wr.HKEY_CURRENT_USER, full) as key:
            label, _ = wr.QueryValueEx(key, "")
        out["key_exists"] = True
        with wr.OpenKey(wr.HKEY_CURRENT_USER, full + r"\command") as key:
            command, _ = wr.QueryValueEx(key, "")
        out["label"] = str(label or "")
        out["command"] = str(command or "")
        # 只有命令仍指向当前启动方式才算有效注册：旧版残留的 key（例如已失效的
        # old.exe 路径）不能把状态伪装成「已开启」。
        out["registered"] = bool(out["command"]) and (
            expected_command is None or out["command"] == expected_command
        )
    except OSError:
        pass
    return out


def get_status() -> dict:
    out = {"available": is_windows(), "enabled": False, "entries": {}, "launcher": ""}
    if not is_windows():
        return out
    prefix, _icon = _launcher()
    out["launcher"] = prefix or ""
    entries = {}
    for name, rel, label, arg_type in _KEY_SPECS:
        expected = _menu_command(prefix, arg_type) if prefix else None
        entries[name] = _entry_status(rel, expected)
    out["entries"] = entries
    out["enabled"] = all(item["registered"] for item in entries.values())
    return out


def set_enabled(enabled: bool) -> dict:
    """开启：写入四个 HKCU 右键菜单；关闭：递归清理这四个键。"""
    if not is_windows():
        result = get_status()
        result.update({"ok": False, "message": "系统右键集成仅支持 Windows"})
        return result
    wr = _winreg()
    if not enabled:
        for _name, rel, _label, _arg in _KEY_SPECS:
            _delete_tree(rel)
        result = get_status()
        # 回读校验：_delete_tree 内部的 DeleteKey 失败会被吞掉，不能据此
        # 恒报成功。只要还有任一菜单键残留，就如实报失败，避免前端显示
        # 「已关闭」而资源管理器菜单仍在。
        leftover = [name for name, item in (result.get("entries") or {}).items()
                    if item.get("key_exists")]
        if leftover:
            result.update({
                "ok": False,
                "message": f"关闭失败，注册表仍有残留菜单项：{', '.join(leftover)}",
            })
        else:
            result.update({"ok": True, "message": "已关闭系统右键集成"})
        return result

    prefix, icon = _launcher()
    if not prefix:
        raise ShellIntegrationError("找不到可用的启动程序（.venv 或 run.py）")
    for name, rel, label, arg_type in _KEY_SPECS:
        full = rf"{MENU_ROOT}\{rel}"
        command = _menu_command(prefix, arg_type)
        try:
            with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, full, 0, wr.KEY_SET_VALUE) as key:
                wr.SetValueEx(key, "", 0, wr.REG_SZ, label)
                if icon:
                    wr.SetValueEx(key, "Icon", 0, wr.REG_SZ, icon)
            with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, full + r"\command", 0, wr.KEY_SET_VALUE) as key:
                wr.SetValueEx(key, "", 0, wr.REG_SZ, command)
        except OSError as exc:
            # 写入失败时清掉本次可能已经创建/改写的半成品 key，避免留下空壳菜单项；
            # 其余已写入的项由状态如实报告为「未全部开启」，用户可重试。
            _delete_tree(rel)
            raise ShellIntegrationError(f"写入系统右键菜单失败（{name}）：{exc}") from exc
        stored = _entry_status(rel, command)
        if not stored["registered"] or stored["command"] != command:
            _delete_tree(rel)
            raise ShellIntegrationError(f"系统右键菜单写入校验失败（{name}）")
    result = get_status()
    result.update({"ok": True, "message": "已开启系统右键菜单（仅当前用户 HKCU，无需管理员）"})
    return result


def open_in_explorer(path: str) -> dict:
    """唤起资源管理器定位文件/打开文件夹（供右键动作使用，仅接受已存在的本机路径）。"""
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


# ------------------------------------------------------------------
# 前端动作队列（run.py / 右键转发接口写入，前端轮询取走）
# ------------------------------------------------------------------

def _normalize_action(action: dict) -> dict | None:
    if not isinstance(action, dict):
        return None
    kind = str(action.get("action") or "").strip()
    if kind == "open_path":
        path = str(action.get("path") or "").strip()
        if not path:
            return None
        return {"action": "open_path", "path": path, "ts": action.get("ts") or _now()}
    if kind == "download_clipboard":
        return {"action": "download_clipboard", "ts": action.get("ts") or _now()}
    return None


def _now() -> float:
    import time
    return time.time()


def push_action(action: dict) -> bool:
    normalized = _normalize_action(action)
    if normalized is None:
        return False
    with _actions_lock:
        _pending_actions.append(normalized)
        if len(_pending_actions) > _MAX_ACTIONS:
            del _pending_actions[: len(_pending_actions) - _MAX_ACTIONS]
    return True


def pop_pending_action() -> dict | None:
    with _actions_lock:
        if not _pending_actions:
            return None
        return _pending_actions.pop(0)
