"""第五轮待办3：搜索结果分组 O(n²) → 分桶回归/性能测试。

旧 group_songs 对每条结果跟所有已有组比 same_recording，limit=100 时
约 45 万次正则/次搜索。新实现按归一化标题分桶，只在桶内比。

本文件用「比较次数」直接证明复杂度下降（不依赖机器性能），并守住
分桶不破坏语义：保序、跨标题不合并、链式不合并仍成立。
"""
import time

from downloadkit.platforms.base import SongInfo
from downloadkit import search_group as sg


def _song(title, artist="甲", duration=200, platform="p", song_id="1"):
    return SongInfo(title=title, artist=artist, duration=duration,
                    platform=platform, song_id=song_id)


def test_bucket_cuts_cross_title_comparisons(monkeypatch):
    """50 个不同标题各 2 首：旧实现 ~4950 次比较，分桶后应 < 200。"""
    songs = []
    for i in range(50):
        t = f"歌曲{i}"
        songs.append(_song(t, "甲", 200, "p1", f"{i}a"))
        songs.append(_song(t, "乙", 205, "p2", f"{i}b"))  # 歌手不同 → 同桶两组

    calls = {"n": 0}
    real_same = sg.same_recording

    def counted(a, b):
        calls["n"] += 1
        return real_same(a, b)

    monkeypatch.setattr(sg, "same_recording", counted)
    groups = sg.group_songs(songs)

    assert calls["n"] < 200, f"分桶后比较次数应大幅下降，实际 {calls['n']}"
    assert len(groups) == 100, f"50 首歌 × 歌手不同 = 100 组，实际 {len(groups)}"


def test_bucket_preserves_input_order():
    """多标题交错输入，组的顺序必须按代表首次出现位置。"""
    songs = [
        _song("A", "甲", 200, "p", "1"),
        _song("B", "甲", 200, "p", "2"),
        _song("A", "甲/Jay", 202, "p", "3"),  # 归入 A 组
        _song("C", "甲", 200, "p", "4"),
        _song("B", "甲/Jay", 201, "p", "5"),  # 归入 B 组
    ]
    groups = sg.group_songs(songs)
    assert [g.primary.title for g in groups] == ["A", "B", "C"]
    assert len(groups[0].songs) == 2 and len(groups[1].songs) == 2


def test_bucket_keeps_no_chain_merge():
    """同标题但时长链 A≈B、B≈C 而 A≉C 时，不能并成一组。"""
    a = _song("歌", "甲", 200, "p1")
    b = _song("歌", "甲", 205, "p2")
    c = _song("歌", "甲", 212, "p3")  # 与 a 差 12s > 容差
    groups = sg.group_songs([a, b, c])
    assert all(len(g.songs) <= 2 for g in groups), [len(g.songs) for g in groups]


def test_bucket_cross_title_never_merges():
    """标题归一化不同 → 绝不合并（分桶的理论前提）。"""
    a = _song("晴天", "周杰伦", 269, "p1")
    b = _song("稻香", "周杰伦", 268, "p2")
    groups = sg.group_songs([a, b])
    assert len(groups) == 2


def test_1000_songs_multiple_titles_fast():
    """1000 首、100 个标题：分组应在合理时间内完成（防退化为 O(n²)）。"""
    songs = []
    for i in range(1000):
        t = f"歌曲{i % 100}"
        songs.append(_song(t, "甲", 200, "p", str(i)))
    t0 = time.monotonic()
    groups = sg.group_songs(songs)
    elapsed = time.monotonic() - t0
    assert len(groups) >= 100
    assert elapsed < 2.0, f"1000 首分组耗时 {elapsed:.2f}s，疑似退化"
