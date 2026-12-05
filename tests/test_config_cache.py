"""第五轮待办4：配置进程内缓存 + mtime 失效回归测试。

守住五条：
  1. 连续 load 只真正解析一次（缓存命中）；
  2. 返回副本，调用方改返回值不污染缓存；
  3. 文件 mtime/size 变化后重新解析，拿到新值（外部改配置也能感知）；
  4. save_config 后缓存失效，再读立即拿到新值；
  5. 损坏/缺失文件降级行为不变。

测试把 _config_path 指到 tmp 文件，每个用例前后清模块级缓存，隔离干净。
"""
import time
from pathlib import Path

import pytest

from downloadkit import utils


@pytest.fixture
def cfg_path(tmp_path, monkeypatch):
    p = tmp_path / "config.toml"
    monkeypatch.setattr(utils, "_config_path", lambda: p)
    utils.clear_config_cache()
    yield p
    utils.clear_config_cache()


def _write(p, text):
    p.write_text(text, encoding="utf-8")
    # 确保 mtime 变化（Windows 文件系统时间精度粗略，显式 +2s）
    st = p.stat()
    os_utime = p.stat().st_mtime + 2
    import os
    os.utime(p, (os_utime, os_utime))


def test_load_reads_file_only_once_when_unchanged(cfg_path, monkeypatch):
    """缓存命中时不再 open 配置文件（统计针对该文件的 open 次数）。"""
    # 值必须避开 _migrate_config 的迁移链（./downloads / ~/Downloads / downloads），
    # 否则会触发自动迁移→save→清缓存，掩盖缓存命中
    _write(cfg_path, '[general]\ndownload_dir = "./custom_dir"\n')
    calls = {"n": 0}
    real_open = open

    def counted(file, *a, **k):
        if str(file) == str(cfg_path):
            calls["n"] += 1
        return real_open(file, *a, **k)

    monkeypatch.setattr("builtins.open", counted)
    utils.clear_config_cache()

    a = utils.load_config()
    b = utils.load_config()
    assert calls["n"] == 1, f"未改动的两次 load 应只读盘一次，实际 {calls['n']}"
    assert a == b


def test_load_returns_copy_not_cache_object(cfg_path):
    _write(cfg_path, '[general]\ndownload_dir = "./a"\n')
    a = utils.load_config()
    a["general"]["download_dir"] = "./mutated"
    a["injected"] = "x"
    b = utils.load_config()
    assert b["general"]["download_dir"] == "./a"
    assert "injected" not in b


def test_mtime_change_reloads_new_value(cfg_path):
    _write(cfg_path, '[general]\ndownload_dir = "./a"\n')
    assert utils.load_config()["general"]["download_dir"] == "./a"
    # 外部改配置（mtime 变化）
    _write(cfg_path, '[general]\ndownload_dir = "./b"\n')
    assert utils.load_config()["general"]["download_dir"] == "./b"


def test_size_change_reloads(cfg_path):
    _write(cfg_path, '[general]\ndownload_dir = "./a"\n')
    assert utils.load_config()["general"]["download_dir"] == "./a"
    # 内容长度变化 → size 变化 → 缓存失效（即使 mtime 粒度粗）
    p = cfg_path
    p.write_text('[general]\ndownload_dir = "./longer_value_here"\n', encoding="utf-8")
    assert utils.load_config()["general"]["download_dir"] == "./longer_value_here"


def test_save_config_invalidates_cache(cfg_path):
    _write(cfg_path, '[general]\ndownload_dir = "./a"\n')
    assert utils.load_config()["general"]["download_dir"] == "./a"
    # save_config 只覆盖传入字段，应保留其他字段并清缓存
    utils.save_config({"general": {"download_dir": "./saved"}})
    assert utils.load_config()["general"]["download_dir"] == "./saved"


def test_save_config_preserves_other_sections(cfg_path):
    _write(cfg_path, '[general]\ndownload_dir = "./a"\n[proxy]\nenabled = true\n')
    utils.save_config({"general": {"download_dir": "./saved"}})
    cfg = utils.load_config()
    assert cfg["general"]["download_dir"] == "./saved"
    assert cfg["proxy"]["enabled"] is True


def test_missing_file_returns_defaults(cfg_path):
    cfg = utils.load_config()
    assert cfg.get("general") is not None  # _normalize_config 保证结构
    assert cfg["general"].get("download_dir", "")


def test_corrupt_file_degrades(cfg_path, monkeypatch):
    cfg_path.write_text("this is not = valid toml [[[", encoding="utf-8")
    utils.clear_config_cache()
    cfg = utils.load_config()
    assert cfg.get("general") is not None
    # 损坏文件被备份为 .corrupt
    assert cfg_path.with_suffix(".corrupt").exists()
