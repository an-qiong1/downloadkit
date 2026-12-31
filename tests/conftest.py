"""全局测试护栏。

autouse fixture：默认关掉「网易云 VIP 官方直链」这一级下载。

原因：downloader 的 Step 0 会真起 MDA 子进程、按登录账号下官方文件。
本机是开发者的真实账号，测试若不加这层护栏，跑一遍 pytest 就等于
用真账号往曲库下载一批歌（联网 + 写盘 + 消耗账号下载次数）。

VIP 路径本身的行为由 tests/test_vip_download.py 用显式 patch 单独覆盖。
"""
import sys
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_run_log(monkeypatch, tmp_path):
    """P3-3：pytest 期间 run.py 的日志必须落到临时目录，不污染仓库根目录。

    有些用例直接调用 run.cleanup_stale_service_state() 等真实函数，日志路径
    会走 run._log_path()；在全局收口后，无论是否显式 patch run.log 都不会
    再生成仓库根目录的 downloadkit.log。
    """
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import run

    log_path = tmp_path / "downloadkit.log"
    monkeypatch.setattr(run, "_log_path", lambda: log_path)
    old_handler = getattr(run, "_LOG_FILE_HANDLER", None)
    if old_handler is not None:
        try:
            old_handler.close()
        except Exception:
            pass
    monkeypatch.setattr(run, "_LOG_FILE_HANDLER", None)
    yield log_path
    handler = getattr(run, "_LOG_FILE_HANDLER", None)
    if handler is not None and handler is not old_handler:
        try:
            handler.close()
        except Exception:
            pass


@pytest.fixture(autouse=True)
def _disable_vip_official_direct(monkeypatch):
    """默认禁用 VIP 直链级；需要它的测试在自己的作用域里再 patch 回来。"""
    from downloadkit import downloader

    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: False)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: False)
