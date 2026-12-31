# -*- coding: utf-8 -*-
"""explorer.open_in_explorer：只接受已存在路径，调用全部替身。

原为 tests/test_shell_integration.py 第 3 节；2026-12-31 移除资源管理器右键菜单时迁出，
仍服务订阅页「打开作者文件夹」（subscription_service.open_creator_folder）。
"""
from __future__ import annotations

import pytest

from downloadkit import explorer as ex


def test_open_in_explorer_rejects_empty_and_missing_paths(tmp_path):
    assert ex.open_in_explorer("") == {"ok": False, "message": "路径为空"}
    assert ex.open_in_explorer("   ") == {"ok": False, "message": "路径为空"}
    assert ex.open_in_explorer(None) == {"ok": False, "message": "路径为空"}
    missing = tmp_path / "不存在 的 文件.txt"
    result = ex.open_in_explorer(str(missing))
    assert result["ok"] is False
    assert "路径不存在" in result["message"]


def test_open_in_explorer_opens_existing_directory(tmp_path, monkeypatch):
    target = tmp_path / "My Folder 目录"
    target.mkdir()
    opened = []
    monkeypatch.setattr(ex.sys, "platform", "win32")
    monkeypatch.setattr(ex.os, "startfile", lambda p: opened.append(p), raising=False)
    monkeypatch.setattr(
        ex.subprocess,
        "Popen",
        lambda *a, **k: pytest.fail("打开目录不应调用 explorer /select"),
    )
    result = ex.open_in_explorer(f'"{target}"')  # 带引号路径也能处理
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
    monkeypatch.setattr(ex.sys, "platform", "win32")
    monkeypatch.setattr(
        ex.os,
        "startfile",
        lambda p: pytest.fail("定位文件不应调用 os.startfile"),
        raising=False,
    )

    def fake_popen(args, **kwargs):
        popen_calls.append((list(args), kwargs))
        return object()

    monkeypatch.setattr(ex.subprocess, "Popen", fake_popen)
    result = ex.open_in_explorer(str(target))
    assert result["ok"] is True
    assert result["path"] == str(target.resolve())
    assert result["message"] == "已在文件管理器中打开：report 1 (final).mp4"
    assert popen_calls == [
        (
            ["explorer", "/select,", str(target.resolve())],
            {"creationflags": getattr(ex.subprocess, "CREATE_NO_WINDOW", 0)},
        )
    ]


def test_open_in_explorer_reports_launch_failure(tmp_path, monkeypatch):
    target = tmp_path / "folder"
    target.mkdir()
    monkeypatch.setattr(ex.sys, "platform", "win32")

    def broken_startfile(path):
        raise OSError("no shell available")

    monkeypatch.setattr(ex.os, "startfile", broken_startfile, raising=False)
    result = ex.open_in_explorer(str(target))
    assert result["ok"] is False
    assert "打开位置失败" in result["message"]
    assert "no shell available" in result["message"]


def test_open_in_explorer_linux_uses_xdg_open(tmp_path, monkeypatch):
    target = tmp_path / "folder"
    target.mkdir()
    calls = []
    monkeypatch.setattr(ex.sys, "platform", "linux")
    monkeypatch.setattr(
        ex.subprocess,
        "Popen",
        lambda args, **kwargs: calls.append((list(args), kwargs)),
    )
    result = ex.open_in_explorer(str(target))
    assert result["ok"] is True
    assert calls == [(["xdg-open", str(target.resolve())], {})]
