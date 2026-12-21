# -*- coding: utf-8 -*-
"""M3 系统右键集成 + 动作队列 + run.py 启动参数解析。

隔离约定：
- 注册表全程使用内存里的 FakeWinReg，不 import 真 winreg、不碰 HKCU/HKLM；
- 启动器路径用 monkeypatch 固定，不依赖本机 .venv 实际是否存在；
- open_in_explorer / urlopen / subprocess 全部换成记录器，不弹资源管理器、不发网络；
- 动作队列是模块级全局列表，每个用例前后都清空。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import run  # noqa: E402

from downloadkit import shell_integration as si  # noqa: E402


# ======================================================================
# 假 winreg（内存实现，只暴露 shell_integration 用到的 API）
# ======================================================================


class _RegNode:
    def __init__(self, hive: str, path: str):
        self.hive = hive
        self.path = path
        self.values: dict[str, tuple[object, int]] = {}
        self.subkeys: dict[str, _RegNode] = {}


class _RegHandle:
    def __init__(self, node: _RegNode):
        self.node = node
        self.hive = node.hive
        self.path = node.path
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True
        return False


class FakeWinReg:
    """内存注册表替身：接口语义对齐 winreg（缺键 FileNotFoundError、有子键不能删）。"""

    HKEY_CURRENT_USER = "HKEY_CURRENT_USER"
    HKEY_LOCAL_MACHINE = "HKEY_LOCAL_MACHINE"
    KEY_READ = 0x20019
    KEY_WRITE = 0x20006
    KEY_SET_VALUE = 0x0002
    KEY_CREATE_SUB_KEY = 0x0004
    REG_SZ = 1
    REG_DWORD = 4

    def __init__(self):
        self.roots = {
            self.HKEY_CURRENT_USER: _RegNode(self.HKEY_CURRENT_USER, ""),
            self.HKEY_LOCAL_MACHINE: _RegNode(self.HKEY_LOCAL_MACHINE, ""),
        }
        self.ops: list[tuple] = []
        # 可选故障注入：callable(op, hive, path) -> Exception | None
        self.fail_writes = None

    @staticmethod
    def _split(subkey: str) -> list[str]:
        return [p for p in str(subkey).replace("/", "\\").split("\\") if p]

    def _resolve(self, hive, subkey):
        if hive not in self.roots:
            raise OSError(f"invalid hive: {hive!r}")
        node = self.roots[hive]
        for part in self._split(subkey):
            child = node.subkeys.get(part)
            if child is None:
                raise FileNotFoundError(f"registry key not found: {hive}\\{subkey}")
            node = child
        return node

    def _create(self, hive, subkey):
        if hive not in self.roots:
            raise OSError(f"invalid hive: {hive!r}")
        node = self.roots[hive]
        for part in self._split(subkey):
            child = node.subkeys.get(part)
            if child is None:
                path = f"{node.path}\\{part}" if node.path else part
                child = _RegNode(hive, path)
                node.subkeys[part] = child
            node = child
        return node

    def _maybe_fail(self, op, hive, path):
        if self.fail_writes is not None:
            exc = self.fail_writes(op, hive, path)
            if exc is not None:
                raise exc

    # ---------- winreg 兼容接口 ----------

    def OpenKey(self, hive, subkey, reserved=0, access=0):
        self.ops.append(("OpenKey", hive, subkey))
        return _RegHandle(self._resolve(hive, subkey))

    def CreateKeyEx(self, hive, subkey, reserved=0, access=0, options=0):
        self.ops.append(("CreateKeyEx", hive, subkey))
        self._maybe_fail("CreateKeyEx", hive, subkey)
        return _RegHandle(self._create(hive, subkey))

    def QueryValueEx(self, key, name):
        self.ops.append(("QueryValueEx", key.hive, key.path, name))
        try:
            return key.node.values[name]
        except KeyError:
            raise FileNotFoundError(f"registry value not found: {name!r}") from None

    def SetValueEx(self, key, name, reserved, typ, value):
        self.ops.append(("SetValueEx", key.hive, key.path, name, typ, value))
        self._maybe_fail("SetValueEx", key.hive, key.path)
        if typ != self.REG_SZ:
            raise OSError(f"unsupported registry type: {typ!r}")
        if not isinstance(value, str):
            raise TypeError("REG_SZ value must be str")
        key.node.values[name] = (value, typ)

    def EnumKey(self, key, index):
        names = sorted(key.node.subkeys)
        if index < 0 or index >= len(names):
            raise OSError("no more data available")
        return names[index]

    def DeleteKey(self, hive, subkey):
        self.ops.append(("DeleteKey", hive, subkey))
        self._maybe_fail("DeleteKey", hive, subkey)
        parts = self._split(subkey)
        if not parts:
            raise OSError("cannot delete a root key")
        parent = self._resolve(hive, "\\".join(parts[:-1]))
        name = parts[-1]
        if name not in parent.subkeys:
            raise FileNotFoundError(f"registry key not found: {hive}\\{subkey}")
        target = parent.subkeys[name]
        if target.subkeys:
            raise OSError("key has subkeys")
        del parent.subkeys[name]

    # ---------- 测试辅助 ----------

    def put(self, subkey, values=None, hive=None):
        node = self._create(hive or self.HKEY_CURRENT_USER, subkey)
        for name, value in (values or {"" : ""}).items():
            node.values[name] = (value, self.REG_SZ)
        return node

    def node(self, subkey, hive=None):
        return self._resolve(hive or self.HKEY_CURRENT_USER, subkey)

    def exists(self, subkey, hive=None) -> bool:
        try:
            self._resolve(hive or self.HKEY_CURRENT_USER, subkey)
            return True
        except FileNotFoundError:
            return False

    def flatten(self, hive=None) -> dict:
        """把整棵注册表拍平成 {(路径, 值名): (值, 类型)}；空键用 (路径, None)=="KEY" 占位。"""
        out: dict = {}

        def walk(node, prefix):
            for name, pair in node.values.items():
                out[(prefix, name)] = pair
            for child_name, child in node.subkeys.items():
                child_prefix = f"{prefix}\\{child_name}" if prefix else child_name
                out[(child_prefix, None)] = "KEY"
                walk(child, child_prefix)

        walk(self.roots[hive or self.HKEY_CURRENT_USER], "")
        return out


PREFIX = '"C:\\Program Files\\DownloadKit\\pythonw.exe" "C:\\Program Files\\DownloadKit\\run.py"'
ICON = r"C:\Program Files\DownloadKit\pythonw.exe"

ENTRY_SPECS = {
    "file": (
        r"*\shell\DownloadKit",
        "用 DownloadKit 打开所在位置",
        '--open-path "%1"',
    ),
    "directory": (
        r"Directory\shell\DownloadKit",
        "用 DownloadKit 打开",
        '--open-path "%1"',
    ),
    "directory_background": (
        r"Directory\Background\shell\DownloadKit",
        "用 DownloadKit 下载剪贴板链接",
        "--download-clipboard",
    ),
    "desktop_background": (
        r"DesktopBackground\shell\DownloadKit",
        "用 DownloadKit 下载剪贴板链接",
        "--download-clipboard",
    ),
}


@pytest.fixture(autouse=True)
def _clean_action_queue():
    """动作队列是模块级全局列表，用例前后都恢复为空，绝不残留。"""
    with si._actions_lock:
        si._pending_actions.clear()
    yield
    with si._actions_lock:
        si._pending_actions.clear()


@pytest.fixture
def fake_registry():
    fake = FakeWinReg()
    # 其它软件已有菜单/注册表项：开启、关闭都不得动它们
    fake.put(r"Software\Classes\*\shell\OtherTool", {"": "Open with Other", "Icon": "other.exe"})
    fake.put(
        r"Software\Classes\*\shell\OtherTool\command",
        {"": '"other.exe" "%1"'},
    )
    fake.put(r"Software\Classes\Directory\shell\7-Zip", {"": "7-Zip"})
    fake.put(
        r"Software\Classes\Directory\shell\7-Zip\command",
        {"": '"7zFM.exe" "%1"'},
    )
    fake.put(r"Software\Classes\Directory\Background\shell\OpenTerminal", {"": "Open Terminal"})
    fake.put(r"Software\Classes\DesktopBackground\shell\WallpaperTool", {"": "Wallpaper"})
    fake.put(r"Software\Classes\Applications\Other.exe", {"": "Other"})
    fake.put(r"Software\Vendor\Product", {"": "keep"})
    return fake


@pytest.fixture
def wreg(monkeypatch, fake_registry):
    monkeypatch.setattr(si, "is_windows", lambda: True)
    monkeypatch.setattr(si, "_winreg", lambda: fake_registry)
    monkeypatch.setattr(si, "_launcher", lambda: (PREFIX, ICON))
    return fake_registry


# ======================================================================
# 1. 右键菜单注册：HKCU 四个键 / 只动自己的 / 完整清理 / 不写 HKLM
# ======================================================================


def test_status_before_registration(wreg):
    status = si.get_status()
    assert status["available"] is True
    assert status["enabled"] is False
    assert status["launcher"] == PREFIX
    assert set(status["entries"]) == set(ENTRY_SPECS)
    for name, (rel, _label, _arg) in ENTRY_SPECS.items():
        entry = status["entries"][name]
        assert entry == {
            "registered": False,
            "key_exists": False,
            "label": "",
            "command": "",
            "key": f"HKCU\\Software\\Classes\\{rel}",
        }
    assert wreg.flatten(wreg.HKEY_LOCAL_MACHINE) == {}


def test_enable_writes_exactly_four_hkcu_menu_keys(wreg):
    before = wreg.flatten()
    result = si.set_enabled(True)

    assert result["ok"] is True
    assert result["available"] is True
    assert result["enabled"] is True
    assert "已开启" in result["message"]
    assert result["entries"] == si.get_status()["entries"]
    assert si.get_status()["enabled"] is True

    after = wreg.flatten()
    # 原有其它软件菜单 / 其它键一个值都不能变
    for item, value in before.items():
        assert after[item] == value, f"开启右键时误改了其它键：{item}"

    expected_new = {}
    for name, (rel, label, arg) in ENTRY_SPECS.items():
        full = rf"Software\Classes\{rel}"
        command = f"{PREFIX} {arg}"
        expected_new[(full, None)] = "KEY"
        expected_new[(full, "")] = (label, wreg.REG_SZ)
        expected_new[(full, "Icon")] = (ICON, wreg.REG_SZ)
        expected_new[(full + r"\command", None)] = "KEY"
        expected_new[(full + r"\command", "")] = (command, wreg.REG_SZ)

        entry = result["entries"][name]
        assert entry == {
            "registered": True,
            "key_exists": True,
            "label": label,
            "command": command,
            "key": f"HKCU\\{full}",
        }
        assert wreg.node(full).values[""] == (label, wreg.REG_SZ)
        assert wreg.node(full).values["Icon"] == (ICON, wreg.REG_SZ)
        assert wreg.node(full + r"\command").values[""] == (command, wreg.REG_SZ)

    new_items = {k: v for k, v in after.items() if k not in before}
    assert new_items == expected_new

    writes = [op for op in wreg.ops if op[0] in {"CreateKeyEx", "SetValueEx", "DeleteKey"}]
    assert writes, "应当实际发生过注册表写入"
    assert all(op[1] == wreg.HKEY_CURRENT_USER for op in wreg.ops)
    assert wreg.flatten(wreg.HKEY_LOCAL_MACHINE) == {}


def test_enable_is_idempotent(wreg):
    first = si.set_enabled(True)
    snapshot = wreg.flatten()
    second = si.set_enabled(True)
    third = si.set_enabled(True)
    assert second["ok"] is True and third["ok"] is True
    assert second["enabled"] is True and third["enabled"] is True
    assert first["entries"] == second["entries"] == third["entries"]
    assert wreg.flatten() == snapshot


def test_disable_removes_own_keys_and_restores_registry_exactly(wreg):
    before = wreg.flatten()
    assert si.set_enabled(True)["enabled"] is True

    result = si.set_enabled(False)
    assert result["ok"] is True
    assert result["available"] is True
    assert result["enabled"] is False
    assert "已关闭" in result["message"]
    assert si.get_status()["enabled"] is False

    for name, (rel, _label, _arg) in ENTRY_SPECS.items():
        full = rf"Software\Classes\{rel}"
        assert not wreg.exists(full), f"{name} 菜单键未清理"
        assert not wreg.exists(full + r"\command")
        entry = result["entries"][name]
        assert entry["registered"] is False
        assert entry["label"] == ""
        assert entry["command"] == ""
    # 整棵树与开启前逐值相同：其它软件菜单完好、无残留
    assert wreg.flatten() == before
    assert wreg.flatten(wreg.HKEY_LOCAL_MACHINE) == {}
    assert all(op[1] == wreg.HKEY_CURRENT_USER for op in wreg.ops)


def test_disable_recursively_cleans_lingering_downloadkit_children(wreg):
    baseline = wreg.flatten()
    own = r"Software\Classes\Directory\Background\shell\DownloadKit"
    wreg.put(own, {"": "旧版菜单", "Icon": "old.ico"})
    wreg.put(own + r"\command", {"": '"old.exe" --download-clipboard'})
    wreg.put(own + r"\legacy\deep", {"": "stale"})
    assert si.get_status()["entries"]["directory_background"]["registered"] is False

    result = si.set_enabled(False)
    assert result["ok"] is True
    assert result["enabled"] is False
    assert not wreg.exists(own)
    assert not wreg.exists(own + r"\command")
    assert not wreg.exists(own + r"\legacy")
    assert wreg.flatten() == baseline


def test_disable_when_never_enabled_is_safe(wreg):
    before = wreg.flatten()
    result = si.set_enabled(False)
    assert result["ok"] is True
    assert result["enabled"] is False
    assert wreg.flatten() == before


def test_disable_is_idempotent(wreg):
    assert si.set_enabled(True)["enabled"] is True
    first = si.set_enabled(False)
    snapshot = wreg.flatten()
    second = si.set_enabled(False)
    assert first["ok"] is True and second["ok"] is True
    assert second["enabled"] is False
    assert wreg.flatten() == snapshot


def test_disable_reports_failure_when_registry_delete_blocked(wreg):
    """回归：注册表删除失败不能恒报「已关闭」——回读发现残留键必须报失败。"""
    assert si.set_enabled(True)["enabled"] is True
    wreg.fail_writes = lambda op, hive, path: (
        OSError("access denied") if op == "DeleteKey" else None
    )
    result = si.set_enabled(False)
    assert result["ok"] is False
    assert "残留" in result["message"]


def test_status_reports_partial_registration_as_not_enabled(wreg):
    rel, label, arg = ENTRY_SPECS["file"]
    full = rf"Software\Classes\{rel}"
    wreg.put(full, {"": "旧标签", "Icon": "old.ico"})
    wreg.put(full + r"\command", {"": f"{PREFIX} {arg}"})

    status = si.get_status()
    assert status["enabled"] is False  # 只注册了 4 个中的一个
    assert status["entries"]["file"]["registered"] is True
    assert status["entries"]["file"]["label"] == "旧标签"
    for name in ("directory", "directory_background", "desktop_background"):
        assert status["entries"][name]["registered"] is False

    result = si.set_enabled(True)
    assert result["ok"] is True
    assert result["enabled"] is True
    assert wreg.node(full).values[""] == (label, wreg.REG_SZ)
    assert wreg.node(full).values["Icon"] == (ICON, wreg.REG_SZ)
    assert wreg.node(full + r"\command").values[""] == (f"{PREFIX} {arg}", wreg.REG_SZ)


def test_enable_without_launcher_raises_and_writes_nothing(monkeypatch, wreg):
    monkeypatch.setattr(si, "_launcher", lambda: (None, None))
    before = wreg.flatten()
    with pytest.raises(si.ShellIntegrationError, match="找不到可用的启动程序"):
        si.set_enabled(True)
    assert wreg.flatten() == before
    writes = [op for op in wreg.ops if op[0] in {"CreateKeyEx", "SetValueEx", "DeleteKey"}]
    assert writes == []


def test_enable_wraps_registry_write_failure(wreg):
    target = r"Software\Classes\DesktopBackground\shell\DownloadKit"

    def fail_writes(op, hive, path):
        if op == "SetValueEx" and path == target:
            return OSError("拒绝访问")
        return None

    wreg.fail_writes = fail_writes
    with pytest.raises(si.ShellIntegrationError) as exc_info:
        si.set_enabled(True)
    message = str(exc_info.value)
    assert "写入系统右键菜单失败" in message
    assert "desktop_background" in message
    assert "拒绝访问" in message
    # 失败后状态如实反映：没有全部注册成功
    assert si.get_status()["enabled"] is False
    assert wreg.exists(target) is False


def test_enable_detects_readback_mismatch(monkeypatch, wreg, fake_registry):
    rel, _label, _arg = ENTRY_SPECS["desktop_background"]
    command_path = rf"Software\Classes\{rel}\command"

    class TamperedWinReg(FakeWinReg):
        def QueryValueEx(self, key, name):
            value, typ = super().QueryValueEx(key, name)
            if key.path == command_path and name == "":
                return "tampered-command", typ
            return value, typ

    tampered = TamperedWinReg()
    monkeypatch.setattr(si, "_winreg", lambda: tampered)
    with pytest.raises(si.ShellIntegrationError, match="写入校验失败"):
        si.set_enabled(True)


def test_non_windows_status_and_toggle_never_touch_registry(monkeypatch):
    def _forbidden():
        raise AssertionError("非 Windows 不应打开注册表")

    monkeypatch.setattr(si, "is_windows", lambda: False)
    monkeypatch.setattr(si, "_winreg", _forbidden)

    assert si.get_status() == {
        "available": False,
        "enabled": False,
        "entries": {},
        "launcher": "",
    }
    for enabled in (True, False):
        result = si.set_enabled(enabled)
        assert result["ok"] is False
        assert result["available"] is False
        assert result["enabled"] is False
        assert result["entries"] == {}
        assert "仅支持 Windows" in result["message"]


# ======================================================================
# 2. 启动器与菜单命令拼装
# ======================================================================


def test_launcher_frozen_uses_current_exe(monkeypatch, tmp_path):
    exe = tmp_path / "DownloadKit" / "downloadkit.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    monkeypatch.setattr(si.sys, "frozen", True, raising=False)
    monkeypatch.setattr(si.sys, "executable", str(exe))
    prefix, icon = si._launcher()
    resolved = str(exe.resolve())
    assert prefix == f'"{resolved}"'
    assert icon == resolved


def test_launcher_source_prefers_pythonw_next_to_run_py(monkeypatch, tmp_path):
    root = (tmp_path / "proj").resolve()
    pkg = root / "downloadkit"
    pkg.mkdir(parents=True)
    module_file = pkg / "shell_integration.py"
    module_file.write_text("# fake module path\n", encoding="utf-8")
    run_py = root / "run.py"
    run_py.write_text("# fake run.py\n", encoding="utf-8")
    scripts = root / ".venv" / "Scripts"
    scripts.mkdir(parents=True)
    pythonw = scripts / "pythonw.exe"
    pythonw.write_bytes(b"MZ")
    (scripts / "python.exe").write_bytes(b"MZ")

    monkeypatch.setattr(si.sys, "frozen", False, raising=False)
    monkeypatch.setattr(si, "__file__", str(module_file))
    prefix, icon = si._launcher()
    assert prefix == f'"{pythonw}" "{run_py}"'
    assert icon == str(pythonw)


def test_launcher_source_falls_back_to_current_interpreter(monkeypatch, tmp_path):
    root = (tmp_path / "proj2").resolve()
    pkg = root / "downloadkit"
    pkg.mkdir(parents=True)
    module_file = pkg / "shell_integration.py"
    module_file.write_text("# fake\n", encoding="utf-8")
    run_py = root / "run.py"
    run_py.write_text("# fake\n", encoding="utf-8")
    exe = (tmp_path / "global-python").resolve() / "python.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")

    monkeypatch.setattr(si.sys, "frozen", False, raising=False)
    monkeypatch.setattr(si, "__file__", str(module_file))
    monkeypatch.setattr(si.sys, "executable", str(exe))
    prefix, icon = si._launcher()
    assert prefix == f'"{exe}" "{run_py}"'
    assert icon == str(exe)


def test_launcher_without_run_py_returns_none(monkeypatch, tmp_path):
    root = (tmp_path / "proj3").resolve()
    pkg = root / "downloadkit"
    pkg.mkdir(parents=True)
    module_file = pkg / "shell_integration.py"
    module_file.write_text("# fake\n", encoding="utf-8")
    monkeypatch.setattr(si.sys, "frozen", False, raising=False)
    monkeypatch.setattr(si, "__file__", str(module_file))
    assert si._launcher() == (None, None)


def test_menu_command_shapes():
    assert si._menu_command(PREFIX, "path_arg") == PREFIX + ' --open-path "%1"'
    assert si._menu_command(PREFIX, "clipboard_arg") == PREFIX + " --download-clipboard"


# ======================================================================
# 3. open_in_explorer：只接受已存在路径，调用全部替身
# ======================================================================


def test_open_in_explorer_rejects_empty_and_missing_paths(tmp_path):
    assert si.open_in_explorer("") == {"ok": False, "message": "路径为空"}
    assert si.open_in_explorer("   ") == {"ok": False, "message": "路径为空"}
    assert si.open_in_explorer(None) == {"ok": False, "message": "路径为空"}
    missing = tmp_path / "不存在 的 文件.txt"
    result = si.open_in_explorer(str(missing))
    assert result["ok"] is False
    assert "路径不存在" in result["message"]


def test_open_in_explorer_opens_existing_directory(tmp_path, monkeypatch):
    target = tmp_path / "My Folder 目录"
    target.mkdir()
    opened = []
    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(si.os, "startfile", lambda p: opened.append(p), raising=False)
    monkeypatch.setattr(
        si.subprocess,
        "Popen",
        lambda *a, **k: pytest.fail("打开目录不应调用 explorer /select"),
    )
    result = si.open_in_explorer(f'"{target}"')  # 带引号路径也能处理
    assert result == {
        "ok": True,
        "path": str(target.resolve()),
        "message": "已在文件管理器中打开：My Folder 目录",
    }
    assert opened == [str(target.resolve())]


def test_open_in_explorer_selects_existing_file_in_explorer(tmp_path, monkeypatch):
    target = tmp_path / "report 1 (final).mp4"
    target.write_bytes(b"fake")
    popen_calls = []
    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(
        si.os,
        "startfile",
        lambda p: pytest.fail("定位文件不应调用 os.startfile"),
        raising=False,
    )

    def fake_popen(args, **kwargs):
        popen_calls.append((list(args), kwargs))
        return object()

    monkeypatch.setattr(si.subprocess, "Popen", fake_popen)
    result = si.open_in_explorer(str(target))
    assert result["ok"] is True
    assert result["path"] == str(target.resolve())
    assert result["message"] == "已在文件管理器中打开：report 1 (final).mp4"
    assert popen_calls == [
        (
            ["explorer", "/select,", str(target.resolve())],
            {"creationflags": getattr(si.subprocess, "CREATE_NO_WINDOW", 0)},
        )
    ]


def test_open_in_explorer_reports_launch_failure(tmp_path, monkeypatch):
    target = tmp_path / "folder"
    target.mkdir()
    monkeypatch.setattr(si.sys, "platform", "win32")

    def broken_startfile(path):
        raise OSError("no shell available")

    monkeypatch.setattr(si.os, "startfile", broken_startfile, raising=False)
    result = si.open_in_explorer(str(target))
    assert result["ok"] is False
    assert "打开位置失败" in result["message"]
    assert "no shell available" in result["message"]


def test_open_in_explorer_linux_uses_xdg_open(tmp_path, monkeypatch):
    target = tmp_path / "folder"
    target.mkdir()
    calls = []
    monkeypatch.setattr(si.sys, "platform", "linux")
    monkeypatch.setattr(
        si.subprocess,
        "Popen",
        lambda args, **kwargs: calls.append((list(args), kwargs)),
    )
    result = si.open_in_explorer(str(target))
    assert result["ok"] is True
    assert calls == [(["xdg-open", str(target.resolve())], {})]


# ======================================================================
# 4. 前端动作队列：push / pending / 一次性消费 / 上限
# ======================================================================


def test_action_queue_fifo_and_consumed_once(monkeypatch):
    monkeypatch.setattr(si, "_now", lambda: 1000.0)
    assert si.pop_pending_action() is None

    assert si.push_action({"action": "open_path", "path": "  C:\\My Folder\\a b.txt  "}) is True
    assert si.push_action({"action": "download_clipboard"}) is True
    assert si.pop_pending_action() == {
        "action": "open_path",
        "path": r"C:\My Folder\a b.txt",
        "ts": 1000.0,
    }
    assert si.pop_pending_action() == {"action": "download_clipboard", "ts": 1000.0}
    assert si.pop_pending_action() is None
    assert si.pop_pending_action() is None


def test_push_action_normalizes_and_rejects_invalid(monkeypatch):
    monkeypatch.setattr(si, "_now", lambda: 42.0)
    for bad in (
        None,
        "open_path",
        123,
        {},
        {"action": ""},
        {"action": "unknown"},
        {"action": "open_path"},
        {"action": "open_path", "path": "   "},
        {"action": "open_path", "path": None},
        {"action": "delete_everything", "path": "C:\\Windows"},
    ):
        assert si.push_action(bad) is False, bad
    assert si.pop_pending_action() is None

    assert si.push_action({"action": "  download_clipboard  ", "path": "C:\\ignored"}) is True
    assert si.pop_pending_action() == {"action": "download_clipboard", "ts": 42.0}

    assert si.push_action(
        {"action": "open_path", "path": "C:\\a b\\c.txt", "ts": 123.5, "extra": "drop-me"}
    ) is True
    assert si.pop_pending_action() == {
        "action": "open_path",
        "path": "C:\\a b\\c.txt",
        "ts": 123.5,
    }
    assert si.pop_pending_action() is None


def test_action_queue_keeps_latest_20(monkeypatch):
    monkeypatch.setattr(si, "_now", lambda: 1.0)
    for index in range(25):
        assert si.push_action({"action": "download_clipboard", "ts": float(index + 1)}) is True
    popped = [si.pop_pending_action() for _ in range(21)]
    assert popped[:20] == [
        {"action": "download_clipboard", "ts": float(index)} for index in range(6, 26)
    ]
    assert popped[20] is None


# ======================================================================
# 5. run.py 启动参数解析 + 转发给已运行实例
# ======================================================================


@pytest.mark.parametrize(
    "argv, expected",
    [
        (["run.py"], None),
        (["run.py", "--headless"], None),
        (["run.py", "--some-other-flag"], None),
        (["run.py", "--download-clipboard"], {"action": "download_clipboard"}),
        (
            ["run.py", "--headless", "--download-clipboard"],
            {"action": "download_clipboard"},
        ),
        (
            ["run.py", "--open-path", r"C:\My Files\报告 1.mp4"],
            {"action": "open_path", "path": r"C:\My Files\报告 1.mp4"},
        ),
        (
            ["run.py", r"--open-path=C:\My Files\a b.txt"],
            {"action": "open_path", "path": r"C:\My Files\a b.txt"},
        ),
        (
            ["run.py", "--open-path", r"C:\Users\O'Brien\rock 'n' roll.mp4"],
            {"action": "open_path", "path": r"C:\Users\O'Brien\rock 'n' roll.mp4"},
        ),
        # 两个都出现时 --open-path 优先（与出现顺序无关）
        (
            ["run.py", "--download-clipboard", "--open-path", r"C:\a b\c.txt"],
            {"action": "open_path", "path": r"C:\a b\c.txt"},
        ),
        (
            ["run.py", "--open-path", r"C:\a b\c.txt", "--download-clipboard"],
            {"action": "open_path", "path": r"C:\a b\c.txt"},
        ),
        (
            ["run.py", "--download-clipboard", "--headless", "--open-path=x y"],
            {"action": "open_path", "path": "x y"},
        ),
        (["run.py", "--open-path"], None),
    ],
)
def test_extract_shell_action(argv, expected):
    assert run._extract_shell_action(argv) == expected


def test_quoted_open_path_roundtrips_through_queue_and_open(monkeypatch, tmp_path):
    target = tmp_path / "带空格 的目录"
    target.mkdir()
    quoted = f'"{target}"'
    action = run._extract_shell_action(["run.py", "--open-path", quoted])
    # 参数解析保持原样；真正打开时由 open_in_explorer 去引号
    assert action == {"action": "open_path", "path": quoted}
    assert si.push_action(action) is True
    queued = si.pop_pending_action()
    assert queued["action"] == "open_path"
    assert queued["path"] == quoted

    opened = []
    monkeypatch.setattr(si.sys, "platform", "win32")
    monkeypatch.setattr(si.os, "startfile", lambda p: opened.append(p), raising=False)
    res = si.open_in_explorer(queued["path"])
    assert res["ok"] is True
    assert opened == [str(target.resolve())]


def test_extract_empty_open_path_is_rejected_by_queue():
    action = run._extract_shell_action(["run.py", "--open-path", ""])
    assert action == {"action": "open_path", "path": ""}
    assert si.push_action(action) is False


@pytest.fixture
def service_home(tmp_path, monkeypatch):
    """把 Path.home() 重定向到临时目录；重定向失败宁可报错也不碰真实 ~/.downloadkit。"""
    for var in ("USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(var, str(tmp_path))
    assert Path.home().resolve() == tmp_path.resolve(), "用户目录重定向失败"
    return tmp_path


@pytest.fixture
def run_logs(monkeypatch):
    logs = []
    monkeypatch.setattr(run, "log", lambda msg: logs.append(str(msg)))
    return logs


def test_forward_shell_action_without_service_json_returns_false(
    service_home, run_logs, monkeypatch
):
    monkeypatch.setattr(
        run.urllib.request,
        "urlopen",
        lambda *a, **k: pytest.fail("没有 service.json 不应发 HTTP"),
    )
    assert run._forward_shell_action({"action": "download_clipboard"}) is False
    assert not (service_home / ".downloadkit").exists() or not (
        service_home / ".downloadkit" / "service.json"
    ).exists()
    assert any("转发右键动作失败" in line for line in run_logs)


def test_forward_shell_action_posts_json_to_running_instance(
    service_home, run_logs, monkeypatch
):
    state_dir = service_home / ".downloadkit"
    state_dir.mkdir()
    # 用当前真实 PID：service.json 会校验 PID 存活，僵尸记录会被忽略。
    (state_dir / "service.json").write_text(
        json.dumps({"pid": os.getpid(), "port": 8799}), encoding="utf-8")
    monkeypatch.setattr(run, "check_port", lambda port: port == 8799)

    captured = {}

    class _Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["method"] = req.get_method()
        captured["headers"] = {k.lower(): v for k, v in req.headers.items()}
        captured["data"] = req.data
        captured["timeout"] = timeout
        return _Resp()

    monkeypatch.setattr(run.urllib.request, "urlopen", fake_urlopen)
    action = {"action": "open_path", "path": r"C:\我的文件\报告 1.txt"}
    assert run._forward_shell_action(action) is True
    assert captured["url"] == "http://127.0.0.1:8799/api/shell/action"
    assert captured["method"] == "POST"
    assert captured["headers"].get("content-type") == "application/json"
    assert captured["timeout"] == 2
    assert json.loads(captured["data"].decode("utf-8")) == action
    # ensure_ascii=False：中文路径按 UTF-8 原样发送
    assert "我的文件".encode("utf-8") in captured["data"]
    assert run_logs == []


def test_forward_shell_action_skips_http_when_port_closed(
    service_home, run_logs, monkeypatch
):
    state_dir = service_home / ".downloadkit"
    state_dir.mkdir()
    (state_dir / "service.json").write_text(json.dumps({"port": 8798}), encoding="utf-8")
    monkeypatch.setattr(run, "check_port", lambda port: False)
    monkeypatch.setattr(
        run.urllib.request,
        "urlopen",
        lambda *a, **k: pytest.fail("端口未监听不应发 HTTP"),
    )
    assert run._forward_shell_action({"action": "download_clipboard"}) is False
    assert any("转发右键动作失败" in line for line in run_logs)


def test_forward_shell_action_returns_false_on_http_error(
    service_home, run_logs, monkeypatch
):
    state_dir = service_home / ".downloadkit"
    state_dir.mkdir()
    (state_dir / "service.json").write_text(json.dumps({"port": 8799}), encoding="utf-8")
    monkeypatch.setattr(run, "check_port", lambda port: True)

    def boom(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr(run.urllib.request, "urlopen", boom)
    assert run._forward_shell_action({"action": "download_clipboard"}) is False
    assert any("转发右键动作失败" in line for line in run_logs)


def test_forward_shell_action_non_2xx_returns_false_without_raising(
    service_home, run_logs, monkeypatch
):
    state_dir = service_home / ".downloadkit"
    state_dir.mkdir()
    (state_dir / "service.json").write_text(json.dumps({"port": 8799}), encoding="utf-8")
    monkeypatch.setattr(run, "check_port", lambda port: True)

    class _Resp:
        status = 500

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    monkeypatch.setattr(run.urllib.request, "urlopen", lambda *a, **k: _Resp())
    assert run._forward_shell_action({"action": "download_clipboard"}) is False
