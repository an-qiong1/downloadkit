# -*- coding: utf-8 -*-
"""service.json 服务状态落盘测试（run.py R4-2）。

用例隔离临时 HOME，绝不触碰真实的 ~/.downloadkit。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import run  # noqa: E402


@pytest.fixture()
def isolated_home(monkeypatch):
    tmp = Path(tempfile.mkdtemp(prefix="svc_state_test_"))
    monkeypatch.setenv("HOME", str(tmp))
    # Windows 的 Path.home() 优先读 USERPROFILE，只设 HOME 会让用例写到真实
    # %USERPROFILE%\.downloadkit\service.json（2026-12-23 实测发现并修复）
    monkeypatch.setenv("USERPROFILE", str(tmp))
    return tmp


def test_write_service_state(isolated_home):
    import downloadkit

    run._write_service_state(8799)
    p = run._service_state_path()
    assert p.exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["port"] == 8799
    assert data["pid"] == os.getpid()
    assert data["url"] == "http://127.0.0.1:8799"
    assert data["host"] == "127.0.0.1"
    assert data["health_check"] == "http://127.0.0.1:8799/health"
    assert data["started_at"]
    # P3-1（2026-12-23 验收）：version 必须来自 downloadkit 包，不再是空串
    assert data["version"] == downloadkit.__version__
    # 与 pyproject.toml 口径一致（不再写死具体版本号，发版时免得改测试）
    import tomllib

    _pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    _want_ver = tomllib.loads(_pyproject.read_text(encoding="utf-8"))["project"]["version"]
    assert data["version"] == _want_ver
    # 原子写：不留 tmp 残片
    assert not p.with_suffix(".json.tmp").exists()


def test_package_version_reads_downloadkit_version():
    import downloadkit

    assert run._package_version() == downloadkit.__version__
    assert run._package_version() != ""


def test_write_is_atomic_replace(isolated_home):
    run._write_service_state(8800)
    p = run._service_state_path()
    # 第二次写应无残留 tmp 且内容正确（原子替换验证）
    run._write_service_state(8801)
    assert not p.with_suffix(".json.tmp").exists()
    data = json.loads(p.read_text(encoding="utf-8"))
    assert data["port"] == 8801


def test_remove_service_state(isolated_home):
    run._write_service_state(8765)
    p = run._service_state_path()
    assert p.exists()
    run._remove_service_state()
    assert not p.exists()
    # 幂等：再删不报错
    run._remove_service_state()


def test_service_state_under_downloadkit_dir(isolated_home):
    run._write_service_state(8766)
    p = run._service_state_path()
    assert p.parent.name == ".downloadkit"
    assert p.parent.exists()