"""阶段三：多源检索单源超时与故障源冷却（2026-12-27）"""
import asyncio
import time

import pytest

from downloadkit import searcher
from downloadkit.platforms.base import SongInfo
from downloadkit.searcher import (
    search_all, reset_search_health, get_search_health,
    SEARCH_SOURCE_TIMEOUT_SEC, SEARCH_FAILURE_THRESHOLD,
    SEARCH_SOURCE_COOLDOWN_SEC,
)


class _FakePlatform:
    def __init__(self, name, behavior="ok", songs=None):
        self.name = name
        self.behavior = behavior
        self.songs = songs or []
        self.calls = 0

    async def search(self, keyword, limit=20):
        self.calls += 1
        if self.behavior == "slow":
            await asyncio.sleep(10)
        elif self.behavior == "timeout":
            await asyncio.sleep(10)
        elif self.behavior == "error":
            raise ConnectionError("connection failed")
        elif self.behavior == "empty":
            return []
        return list(self.songs)


def _song(platform, sid, title="晴天", artist="周杰伦"):
    return SongInfo(title=title, artist=artist, album="", platform=platform,
                    song_id=sid)


@pytest.fixture(autouse=True)
def _clean_health():
    reset_search_health()
    yield
    reset_search_health()


def test_single_source_timeout_constant_in_expected_range():
    assert 3.5 <= SEARCH_SOURCE_TIMEOUT_SEC <= 4.0


@pytest.mark.asyncio
async def test_slow_source_does_not_block_other_sources(monkeypatch):
    fast = [
        _FakePlatform("qqmusic", songs=[_song("qqmusic", "q1")]),
        _FakePlatform("netease", songs=[_song("netease", "n1")]),
        _FakePlatform("kuwo", songs=[_song("kuwo", "k1")]),
    ]
    slow = _FakePlatform("soda", behavior="slow",
                         songs=[_song("soda", "s1")])
    monkeypatch.setattr(searcher, "PLATFORMS", fast + [slow])
    monkeypatch.setattr(searcher, "SEARCH_SOURCE_TIMEOUT_SEC", 0.05)

    started = time.monotonic()
    res = await search_all("晴天", 20)
    elapsed = time.monotonic() - started
    assert elapsed < 0.5, "慢源拖住了整个搜索"
    assert {s.song_id for s in res} == {"q1", "n1", "k1"}
    assert all(s.platform != "soda" for s in res)


@pytest.mark.asyncio
async def test_source_cooldown_and_probe_recovery(monkeypatch):
    bad = _FakePlatform("kuwo", behavior="error",
                        songs=[_song("kuwo", "k1")])
    good = _FakePlatform("qqmusic", songs=[_song("qqmusic", "q1")])
    monkeypatch.setattr(searcher, "PLATFORMS", [good, bad])

    # 连续失败达到阈值 → 冷却
    for _ in range(SEARCH_FAILURE_THRESHOLD):
        res = await search_all("晴天")
        assert [s.song_id for s in res] == ["q1"]
    health = get_search_health()["kuwo"]
    assert health["failures"] == SEARCH_FAILURE_THRESHOLD
    assert health["cooldown_until"] > time.time()
    calls_at_cooldown = bad.calls

    # 冷却期间后续搜索不再等它、也不再调用它
    res = await search_all("晴天")
    assert [s.song_id for s in res] == ["q1"]
    assert bad.calls == calls_at_cooldown, "冷却中的源仍被请求了"
    assert good.calls == SEARCH_FAILURE_THRESHOLD + 1

    # 冷却结束 → 放一次探测，成功即恢复
    bad.behavior = "ok"
    future = time.time() + SEARCH_SOURCE_COOLDOWN_SEC + 1
    monkeypatch.setattr(searcher.time, "time", lambda: future)
    res = await search_all("晴天")
    assert {s.song_id for s in res} == {"q1", "k1"}
    assert bad.calls == calls_at_cooldown + 1
    health = get_search_health()["kuwo"]
    assert health["failures"] == 0 and health["cooldown_until"] == 0.0


@pytest.mark.asyncio
async def test_probe_failure_reenters_cooldown(monkeypatch):
    bad = _FakePlatform("kuwo", behavior="timeout")
    monkeypatch.setattr(searcher, "PLATFORMS", [bad])
    monkeypatch.setattr(
        searcher, "SEARCH_SOURCE_TIMEOUT_SEC", 0.01
    )
    # 直接调用 _search_one 传短超时
    for _ in range(SEARCH_FAILURE_THRESHOLD):
        await searcher._search_one(bad, "晴天", 20, timeout=0.01)
    assert get_search_health()["kuwo"]["cooldown_until"] > time.time()

    state = searcher._health_for("kuwo")
    state["cooldown_until"] = time.time() - 1  # 模拟冷却到期
    await searcher._search_one(bad, "晴天", 20, timeout=0.01)
    state = get_search_health()["kuwo"]
    assert state["cooldown_until"] > time.time(), "探测失败应继续冷却"
    assert state["probing"] is False


@pytest.mark.asyncio
async def test_empty_result_is_not_a_failure(monkeypatch):
    p = _FakePlatform("netease", behavior="empty")
    monkeypatch.setattr(searcher, "PLATFORMS", [p])
    for _ in range(SEARCH_FAILURE_THRESHOLD + 1):
        assert await search_all("不存在的歌") == []
    health = get_search_health()["netease"]
    assert health["failures"] == 0 and health["cooldown_until"] == 0.0
    assert p.calls == SEARCH_FAILURE_THRESHOLD + 1


@pytest.mark.asyncio
async def test_all_sources_fail_returns_empty_list(monkeypatch):
    ps = [_FakePlatform("qqmusic", behavior="error"),
          _FakePlatform("netease", behavior="error"),
          _FakePlatform("kuwo", behavior="error"),
          _FakePlatform("soda", behavior="error")]
    monkeypatch.setattr(searcher, "PLATFORMS", ps)
    assert await search_all("晴天") == []


@pytest.mark.asyncio
async def test_order_and_sources_field_unchanged(monkeypatch):
    qq_low = SongInfo(title="别的歌", artist="某人", album="",
                      platform="qqmusic", song_id="q0")
    qq_exact = SongInfo(title="晴天", artist="周杰伦", album="",
                        platform="qqmusic", song_id="q1")
    netease_exact = SongInfo(title="晴天", artist="周杰伦", album="",
                             platform="netease", song_id="n1")
    ps = [
        _FakePlatform("qqmusic", songs=[qq_low, qq_exact]),
        _FakePlatform("netease", songs=[netease_exact]),
        _FakePlatform("kuwo", songs=[]),
    ]
    monkeypatch.setattr(searcher, "PLATFORMS", ps)
    res = await search_all("晴天")
    assert [s.song_id for s in res] == ["q1", "n1", "q0"]