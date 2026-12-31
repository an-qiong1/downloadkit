"""网易云 VIP 官方直链下载（2026-12-08 新增）的行为测试。

覆盖 downloader 的 Step 0：
  · 登录 + 网易云曲子 → 走 VIP，成功即返回，不再跑第三方源
  · 未登录 / 配置关 → 整段跳过，链路与从前一致
  · 非网易云平台 / 无 song_id → 不试
  · VIP 产物是试听片段 → 弃用并回退原有链路
  · VIP 抛错 → 静默回退，不影响后续源
以及登录态缓存（TTL）与配置开关。

全程不联网：MDA 子进程与第三方源都用替身。注意 vip_download 是**同步**
方法（downloader 用 asyncio.to_thread 调它），替身也写成同步。
"""
import asyncio
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from downloadkit import downloader
from downloadkit.download_queue import DownloadQueue, DownloadTask, TaskStatus
from downloadkit.exceptions import CancelException
from downloadkit.platforms.base import SongInfo

# conftest 的 autouse 护栏把这两个函数 patch 成了「恒 False」（防止测试真起
# MDA 子进程下载）。本文件要测真实判定逻辑，模块导入时先抓住原始实现，
# 需要真实行为的用例再 setattr 回去。
_real_ensure_vip_probe = downloader._ensure_vip_probe
_real_vip_enabled = downloader.vip_enabled


@pytest.fixture
def song():
    return SongInfo(title="若把你", artist="Kirsty刘瑾睿", album="辞九门回忆",
                    platform="netease", song_id="865632948", duration=189)


def _neutralize_third_party(**overrides):
    """把 Step 1~6 的源全换成 no-op 替身（除非 overrides 指定）。"""
    defaults = dict(
        _get_download_url=AsyncMock(return_value=None),
        gequbao_search=AsyncMock(return_value=None),
        kuwo_search=AsyncMock(return_value=None),
        kugou_search=AsyncMock(return_value=None),
        migu_search=AsyncMock(return_value=None),
        soda_search_info=AsyncMock(return_value=None),
        soda_get_info_by_id=AsyncMock(return_value=None),
        _download_via_ytdlp=AsyncMock(return_value=None),
    )
    defaults.update(overrides)
    return defaults


# ── 闸门口径 ──────────────────────────────────────────────
def test_vip_enabled_config_shortcircuits_probe(monkeypatch):
    """配置关掉时，绝不调用昂贵的登录态探测（探测是子进程，很慢）。"""
    monkeypatch.setattr(downloader, "vip_enabled", _real_vip_enabled)
    probed = {"n": 0}

    def spy_probe():
        probed["n"] += 1
        return True

    monkeypatch.setattr(downloader, "_ensure_vip_probe", spy_probe)

    with patch("downloadkit.utils.load_config", return_value={"music": {"vip_enabled": False}}):
        assert downloader.vip_enabled() is False
    assert probed["n"] == 0, "配置已关，不该去探测登录态"

    with patch("downloadkit.utils.load_config", return_value={"music": {"vip_enabled": True}}):
        assert downloader.vip_enabled() is True
    assert probed["n"] == 1, "配置开时才探测一次"

    # 缺 section → 默认开
    with patch("downloadkit.utils.load_config", return_value={}):
        assert downloader.vip_enabled() is True


def test_vip_probe_cache_ttl(monkeypatch):
    monkeypatch.setattr(downloader, "_ensure_vip_probe", _real_ensure_vip_probe)
    downloader.reset_vip_probe_cache()
    calls = {"n": 0}

    def fake_logged_in():
        calls["n"] += 1
        return True

    import downloadkit.netease_login as nl
    monkeypatch.setattr(nl, "is_logged_in", fake_logged_in)

    assert downloader._ensure_vip_probe() is True
    assert downloader._ensure_vip_probe() is True
    assert calls["n"] == 1, "TTL 窗口内不该重复探测（探测是子进程，很慢）"

    downloader._vip_probe["ts"] = time.monotonic() - downloader._VIP_PROBE_TTL_SEC - 1
    assert downloader._ensure_vip_probe() is True
    assert calls["n"] == 2
    downloader.reset_vip_probe_cache()


def test_vip_probe_failure_means_not_logged_in(monkeypatch):
    monkeypatch.setattr(downloader, "_ensure_vip_probe", _real_ensure_vip_probe)
    monkeypatch.setattr(downloader, "vip_enabled", _real_vip_enabled)
    downloader.reset_vip_probe_cache()
    import downloadkit.netease_login as nl

    def boom():
        raise RuntimeError("MDA 未安装")

    monkeypatch.setattr(nl, "is_logged_in", boom)
    assert downloader._ensure_vip_probe() is False
    assert downloader.vip_enabled() is False
    downloader.reset_vip_probe_cache()


# ── Step 0 行为 ───────────────────────────────────────────
async def test_logged_in_netease_uses_vip(song, tmp_path, monkeypatch):
    wrote = tmp_path / "若把你 - Kirsty刘瑾睿.mp3"

    def fake_vip(self, s, workdir, quality="mp3_320"):
        # 只写临时目录，归位由 downloader 负责
        cand = Path(workdir) / "MDA 自起的名字.mp3"
        cand.write_bytes(b"ID3" + b"\x00" * 600_000)
        return cand

    third = AsyncMock(return_value=None)
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: True)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: True)
    with patch("downloadkit.platforms.mda.MDAPlatform.vip_download", fake_vip), \
         patch.object(downloader, "_looks_like_preview_async", AsyncMock(return_value=False)), \
         patch.multiple(downloader,
                        **_neutralize_third_party(_get_download_url=third,
                                                  gequbao_search=AsyncMock(
                                                      side_effect=AssertionError("VIP 成功不该再跑第三方源"))),
                        enrich_metadata=AsyncMock(return_value=song),
                        write_tags=lambda *a, **k: True):
        result = await downloader.download_song(song, output_dir=str(tmp_path))
    assert result == wrote
    assert wrote.exists()


async def test_not_logged_in_chain_unchanged(song, tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: False)
    hit = {"gequbao": False}

    async def g(*a, **k):
        hit["gequbao"] = True
        return None

    with patch.multiple(downloader,
                        **_neutralize_third_party(gequbao_search=g),
                        enrich_metadata=AsyncMock(return_value=song),
                        write_tags=lambda *a, **k: True):
        assert await downloader.download_song(song, output_dir=str(tmp_path)) is None
    assert hit["gequbao"] is True, "未登录时应照旧走第三方链路"


async def test_non_netease_platform_never_tries_vip(tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: True)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: True)
    s = SongInfo(title="X", artist="Y", platform="qqmusic", song_id="q1", duration=200)
    called = {"n": 0}

    def fake_vip(self, *a, **k):
        called["n"] += 1
        return None

    with patch("downloadkit.platforms.mda.MDAPlatform.vip_download", fake_vip), \
         patch.multiple(downloader,
                        **_neutralize_third_party(),
                        enrich_metadata=AsyncMock(return_value=s),
                        write_tags=lambda *a, **k: True):
        await downloader.download_song(s, output_dir=str(tmp_path))
    assert called["n"] == 0, "非网易云平台不该试 VIP"


async def test_missing_song_id_never_tries_vip(tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: True)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: True)
    s = SongInfo(title="X", artist="Y", platform="netease", song_id="", duration=200)
    called = {"n": 0}

    def fake_vip(self, *a, **k):
        called["n"] += 1
        return None

    with patch("downloadkit.platforms.mda.MDAPlatform.vip_download", fake_vip), \
         patch.multiple(downloader,
                        **_neutralize_third_party(),
                        enrich_metadata=AsyncMock(return_value=s),
                        write_tags=lambda *a, **k: True):
        await downloader.download_song(s, output_dir=str(tmp_path))
    assert called["n"] == 0, "无 song_id 无法签名，不该试 VIP"


async def test_vip_failure_falls_back_silently(song, tmp_path, monkeypatch):
    """VIP 抛异常 → 链路继续，且第三方源照常跑。"""
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: True)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: True)
    hit = {"gequbao": False}

    async def g(*a, **k):
        hit["gequbao"] = True
        return None

    def boom(self, *a, **k):
        raise RuntimeError("MDA 未返回 JSON")

    with patch("downloadkit.platforms.mda.MDAPlatform.vip_download", boom), \
         patch.multiple(downloader,
                        **_neutralize_third_party(gequbao_search=g),
                        enrich_metadata=AsyncMock(return_value=song),
                        write_tags=lambda *a, **k: True):
        assert await downloader.download_song(song, output_dir=str(tmp_path)) is None
    assert hit["gequbao"] is True, "VIP 失败必须不影响后续源"


async def test_vip_preview_artifact_discarded_and_falls_back(song, tmp_path, monkeypatch):
    """VIP 下到试听片段 → 不搬进曲库、回退，不能当完整歌落盘。"""
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: True)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: True)
    final = tmp_path / "若把你 - Kirsty刘瑾睿.mp3"

    def fake_vip(self, s, workdir, quality="mp3_320"):
        cand = Path(workdir) / "x.mp3"
        cand.write_bytes(b"ID3" + b"\x00" * 1000)
        return cand

    with patch("downloadkit.platforms.mda.MDAPlatform.vip_download", fake_vip), \
         patch.object(downloader, "_looks_like_preview_async", AsyncMock(return_value=True)), \
         patch.multiple(downloader,
                        **_neutralize_third_party(),
                        enrich_metadata=AsyncMock(return_value=song),
                        write_tags=lambda *a, **k: True):
        await downloader.download_song(song, output_dir=str(tmp_path))
    assert not final.exists(), "试听片段绝不能进曲库"


async def test_vip_timeout_does_not_clobber_fallback(song, tmp_path, monkeypatch):
    """回归：VIP 线程超时后晚到完成，也不得覆盖回退源已写好的最终文件。

    做法：vip_download 睡超过源级预算才在 workdir 里落一个「VIP 产物」；
    downloader 超时回退后，Step 1 的替身把最终文件写成「回退产物」。
    断言最终文件内容仍是回退产物、且临时目录被清掉。
    """
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: True)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: True)
    monkeypatch.setattr(downloader, "_SOURCE_TIMEOUT_VIP", 0.2)

    def slow_vip(self, s, workdir, quality="mp3_320"):
        import time as _t
        _t.sleep(0.6)  # 远超 0.2s 预算：downloader 已放弃这次结果
        cand = Path(workdir) / "late.mp3"
        cand.write_bytes(b"VIP-LATE")
        return cand

    final = tmp_path / "若把你 - Kirsty刘瑾睿.mp3"

    async def fallback_url(*a, **k):
        # 模拟回退源流式写入最终文件
        final.write_bytes(b"FALLBACK-OK")
        return None  # 返回 None：不触发 _stream_download 覆盖

    import glob as _glob
    import tempfile as _tf
    before = set(_glob.glob(str(Path(_tf.gettempdir()) / "dlk_vip_*")))
    with patch("downloadkit.platforms.mda.MDAPlatform.vip_download", slow_vip), \
         patch.multiple(downloader,
                        **_neutralize_third_party(_get_download_url=fallback_url),
                        enrich_metadata=AsyncMock(return_value=song),
                        write_tags=lambda *a, **k: True):
        await downloader.download_song(song, output_dir=str(tmp_path))
        # 等晚到的线程收尾（sleep 0.6 < 1.0，此时必已完成）
        await asyncio.sleep(1.0)

    assert final.read_bytes() == b"FALLBACK-OK", "晚到的 VIP 线程不得覆盖回退产物"
    after = set(_glob.glob(str(Path(_tf.gettempdir()) / "dlk_vip_*")))
    assert not (after - before), f"VIP 临时目录未清理: {sorted(after - before)}"


async def test_vip_progress_watcher_reports_growing_partial_file(tmp_path, monkeypatch):
    """真机回归：登录用户走 VIP 直链下载 15 秒，/api/download/{id} 全程 0% 直到完成。

    MDA 写的是隐藏 .part；watcher 必须把增长映射成进度并写到队列任务。
    """
    from downloadkit.download_queue import DownloadQueue, DownloadTask, TaskStatus
    q = DownloadQueue(max_concurrent=1)
    q.active_tasks["t"] = DownloadTask(
        task_id="t", url="s", platform="netease", title="x",
        status=TaskStatus.DOWNLOADING)
    monkeypatch.setattr(downloader, "download_queue", q)
    vip_dir = tmp_path / "vip"
    vip_dir.mkdir()
    part = vip_dir / ".song.mp3.abc.part"
    part.write_bytes(b"\x00" * 100000)
    # song fixture 时长 189s → 预期总量 189 * 40000 = 7,560,000 B
    task = asyncio.create_task(downloader._watch_vip_progress(vip_dir, "t", 189))
    try:
        await asyncio.sleep(0.3)
        first = q.active_tasks["t"].downloaded_size
        assert first >= 100000
        assert 0 < q.active_tasks["t"].progress < 1
        assert q.active_tasks["t"].file_size == 7_560_000
        # 继续写入变大 → 进度必须前进，且封顶 99.9% 不提前报完成
        part.write_bytes(b"\x00" * 7_600_000)
        await asyncio.sleep(0.3)
        assert q.active_tasks["t"].downloaded_size >= 7_600_000
        assert q.active_tasks["t"].progress > first / 7_560_000
        assert q.active_tasks["t"].progress <= 0.999
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


async def test_cancel_while_vip_running_does_not_write_or_fall_back(song, tmp_path, monkeypatch):
    """真机：批量点停止后接口已返回 cancelled，但正在下的曲目仍跑完整条第三方链，
    后台继续耗时并在目录留下半截文件。取消后 VIP 线程结果只能丢弃，不得落盘或回退。"""
    q = DownloadQueue(max_concurrent=1)
    q.active_tasks["t"] = DownloadTask(task_id="t", url="s", platform="netease",
                                       title="x", status=TaskStatus.DOWNLOADING)
    monkeypatch.setattr(downloader, "download_queue", q)
    # check_download_status 内部从 downloadkit.download_queue 模块取单例；
    # 测试替身两处都要指到隔离队列，否则取消标记写不到它实际查询的对象。
    import downloadkit.download_queue as dq_mod
    monkeypatch.setattr(dq_mod, "download_queue", q)
    monkeypatch.setattr(downloader, "_ensure_vip_probe", lambda: True)
    monkeypatch.setattr(downloader, "vip_enabled", lambda: True)

    def slow_vip(self, s, workdir, quality="mp3_320"):
        time.sleep(0.15)
        cand = Path(workdir) / "late.mp3"
        cand.write_bytes(b"VIP-STILL-RUNNING")
        return cand

    async def cancel_soon():
        await asyncio.sleep(0.04)
        q.cancel_task("t")

    fallback = AsyncMock(side_effect=AssertionError("取消后不得继续回退第三方源"))
    final = tmp_path / "取消也不该落盘.mp3"
    canceller = asyncio.create_task(cancel_soon())
    try:
        with patch("downloadkit.platforms.mda.MDAPlatform.vip_download", slow_vip), \
             patch.multiple(downloader, _get_download_url=fallback):
            with pytest.raises(CancelException):
                await downloader._run_download_chain(song, final, "t")
    finally:
        await canceller

    assert not final.exists(), "已取消的任务不得把 VIP 临时产物落进曲库"
    fallback.assert_not_awaited()
    assert q.is_cancelled("t") and q.active_tasks["t"].status == TaskStatus.CANCELLED
