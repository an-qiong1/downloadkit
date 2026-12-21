# -*- coding: utf-8 -*-
"""回归：浏览器预检必须同时检查 playwright 包，否则前端显示「引擎正常」
但订阅检查报「缺少 playwright 依赖」（假阴性）。"""
import pytest

from downloadkit.douyin_browser import _util


def test_precheck_fails_when_playwright_missing(monkeypatch, tmp_path):
    """模拟系统有 Edge 但 playwright 包缺失：available 必须为 False。"""
    monkeypatch.setattr(_util, "playwright_importable", lambda: False)
    # 造一个假 Edge 路径，确保探测逻辑走到「有浏览器内核」分支
    fake = tmp_path / "Microsoft" / "Edge" / "Application"
    fake.mkdir(parents=True)
    (fake / "msedge.exe").write_bytes(b"MZ")
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    available, detail = _util.check_browser_available()
    assert available is False
    assert "playwright" in detail


def test_precheck_ok_when_playwright_and_edge_present(monkeypatch, tmp_path):
    monkeypatch.setattr(_util, "playwright_importable", lambda: True)
    fake = tmp_path / "Microsoft" / "Edge" / "Application"
    fake.mkdir(parents=True)
    (fake / "msedge.exe").write_bytes(b"MZ")
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    available, detail = _util.check_browser_available()
    assert available is True
    assert detail == "edge"
