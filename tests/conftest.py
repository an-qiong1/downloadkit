"""全局测试护栏。

autouse fixture：默认关掉「网易云 VIP 官方直链」这一级下载。

原因：downloader 的 Step 0 会真起 MDA 子进程、按登录账号下官方文件。
本机是开发者的真实账号，测试若不加这层护栏，跑一遍 pytest 就等于
用真账号往曲库下载一批歌（联网 + 写盘 + 消耗账号下载次数）。

VIP 路径本身的行为由 tests/test_vip_download.py 用显式 patch 单独覆盖。
"""
import pytest


@pytest.fixture(autouse=True)
def _disable_vip_official_direct(monkeypatch):
    """默认禁用 VIP 直链级；需要它的测试在自己的作用域里再 patch 回来。"""
    from downloadkit import downloader

    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: False)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: False)
