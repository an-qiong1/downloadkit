# -*- coding: utf-8 -*-
"""M3 剪贴板感知：链接识别 + 待确认建议状态机 + 读取兜底。

隔离约定：
- 所有测试都用内存里的 ClipboardMonitor，并把 start() 换成不建线程的记录器；
- 默认把 read_clipboard_text 换成「一调用就失败」的闸门，任何用例想模拟读取必须显式
  monkeypatch，绝不碰用户真实剪贴板；
- 时间统一走假时钟，不 sleep、不依赖真实时间。
"""
from __future__ import annotations

import ctypes
import logging
import sys
from types import SimpleNamespace

import pytest

from downloadkit import clipboard_monitor as cm

# autouse 闸门会替换模块里的 read_clipboard_text；读取函数自身的测试用这份原始引用
# （配合假 ctypes.windll，仍然不会碰真实剪贴板）。
_real_read_clipboard_text = cm.read_clipboard_text


@pytest.fixture(autouse=True)
def _forbid_real_clipboard(monkeypatch):
    def _boom():
        raise AssertionError("测试禁止读取真实剪贴板，请显式 monkeypatch read_clipboard_text")

    monkeypatch.setattr(cm, "read_clipboard_text", _boom)


@pytest.fixture
def fake_clock(monkeypatch):
    clock = SimpleNamespace(now=1_000_000.0)
    monkeypatch.setattr(cm, "time", SimpleNamespace(time=lambda: clock.now))
    return clock


@pytest.fixture
def no_thread_start(monkeypatch):
    """set_enabled(True) 只记录调用，不真的起后台线程。"""

    def _fake_start(self):
        self._start_calls = getattr(self, "_start_calls", 0) + 1

    monkeypatch.setattr(cm.ClipboardMonitor, "start", _fake_start)


@pytest.fixture
def monitor(no_thread_start, fake_clock):
    return cm.ClipboardMonitor()


# ======================================================================
# 1. URL 提取
# ======================================================================


@pytest.mark.parametrize(
    "text, expected",
    [
        (None, None),
        ("", None),
        ("   \t\n ", None),
        ("今天天气不错，没有链接", None),
        (
            "7.83 复制打开抖音，看看【作者的作品】 https://v.douyin.com/iRNBho6/ "
            "复制此链接，打开Dou音搜索，直接观看视频！",
            "https://v.douyin.com/iRNBho6/",
        ),
        ("复制 v.douyin.com/abc123/ 打开抖音", "https://v.douyin.com/abc123/"),
        ("www.douyin.com/video/123 看看", "https://www.douyin.com/video/123"),
        ("https://v.douyin.com/abc/，复制此链接", "https://v.douyin.com/abc/"),
        ("（https://b23.tv/AbCdEf）", "https://b23.tv/AbCdEf"),
        ("b23.tv/abc 看看", "https://b23.tv/abc"),
        ("xhslink.com/a/abc", "https://xhslink.com/a/abc"),
        ("youtu.be/abc?si=xyz", "https://youtu.be/abc?si=xyz"),
        ("music.163.com/song?id=123", "https://music.163.com/song?id=123"),
        (
            "y.qq.com/n/ryqq/songDetail/abc",
            "https://y.qq.com/n/ryqq/songDetail/abc",
        ),
        ("t1.kugou.com/abc", "https://t1.kugou.com/abc"),
        ("https://example.com/a.mp4).", "https://example.com/a.mp4"),
    ],
)
def test_extract_url_from_text(text, expected):
    assert cm.extract_url_from_text(text) == expected


def test_extract_url_keeps_query_and_fragment():
    url = "https://www.bilibili.com/video/BV1xx411c7mD?p=1&share_source=copy_web"
    assert cm.extract_url_from_text(f"分享 {url} 给你") == url
    assert (
        cm.extract_url_from_text("https://music.163.com/#/playlist?id=123")
        == "https://music.163.com/#/playlist?id=123"
    )


# ======================================================================
# 2. 受支持链接识别（正例）
# ======================================================================

DOUYIN_SHARE = (
    "7.83 复制打开抖音，看看【作者的作品】超好看的视频 "
    "https://v.douyin.com/iRNBho6/ 复制此链接，打开Dou音搜索，直接观看视频！"
)

VIDEO_CASES = [
    (DOUYIN_SHARE, "https://v.douyin.com/iRNBho6/", "douyin", "抖音"),
    ("https://www.douyin.com/video/7300000000000000000", None, "douyin", "抖音"),
    ("https://www.iesdouyin.com/share/video/123/", None, "douyin", "抖音"),
    ("https://www.tiktok.com/@creator/video/123", None, "douyin", "抖音"),
    (
        "https://www.bilibili.com/video/BV1xx411c7mD?p=1&share_source=copy_web",
        None,
        "bilibili",
        "B站",
    ),
    ("https://b23.tv/AbCdEf", None, "bilibili", "B站"),
    ("https://m.bilibili.com/video/BV1xx411c7mD", None, "bilibili", "B站"),
    (
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
        None,
        "youtube",
        "YouTube",
    ),
    ("https://youtu.be/dQw4w9WgXcQ?si=abc", None, "youtube", "YouTube"),
    ("https://www.youtube.com/shorts/abc123", None, "youtube", "YouTube"),
    (
        "https://www.xiaohongshu.com/explore/65a1b2c3d4e5f6",
        None,
        "xiaohongshu",
        "小红书",
    ),
    ("https://xhslink.com/a/AbCdEf", None, "xiaohongshu", "小红书"),
    (
        "【标题】快看 http://xhslink.com/a/AbCdEf，复制本条信息打开小红书",
        "http://xhslink.com/a/AbCdEf",
        "xiaohongshu",
        "小红书",
    ),
]


@pytest.mark.parametrize("text, expected_url, platform, label", VIDEO_CASES)
def test_detect_video_platform_links(text, expected_url, platform, label):
    raw = text.strip()
    result = cm.detect_supported_link(text)
    assert result == {
        "url": expected_url or raw,
        "text": raw[: cm.MAX_TEXT_LEN][:500],
        "platform": platform,
        "platform_label": label,
        "kind": "video",
        "title": label + "链接",
    }


MUSIC_CASES = [
    (
        "https://music.163.com/song?id=1901371647&userid=123",
        "netease",
        "网易云音乐",
        "single",
    ),
    (
        "https://music.163.com/#/song?id=1901371647",
        "netease",
        "网易云音乐",
        "single",
    ),
    (
        "https://y.music.163.com/m/song?id=1901371647&uct2=abc",
        "netease",
        "网易云音乐",
        "single",
    ),
    (
        "https://music.163.com/song/media/outer/url?id=1901371647.mp3",
        "netease",
        "网易云音乐",
        "single",
    ),
    (
        "https://music.163.com/playlist?id=123456&userid=1",
        "netease",
        "网易云音乐",
        "playlist",
    ),
    (
        "https://music.163.com/#/playlist?id=123456",
        "netease",
        "网易云音乐",
        "playlist",
    ),
    (
        "分享周杰伦的单曲《晴天》: https://y.qq.com/n/ryqq/songDetail/0039MnYb0qxYhV 来自QQ音乐",
        "qqmusic",
        "QQ音乐",
        "single",
    ),
    (
        "https://y.qq.com/n/ryqq/playlist/123456",
        "qqmusic",
        "QQ音乐",
        "playlist",
    ),
    (
        "https://c6.y.qq.com/base/fcgi-bin/u?__=abc123",
        "qqmusic",
        "QQ音乐",
        "playlist",
    ),
    ("https://t1.kugou.com/abc123xyz/", "kugou", "酷狗音乐", "playlist"),
    (
        "https://activity.kugou.com/share/abc123.html",
        "kugou",
        "酷狗音乐",
        "playlist",
    ),
    (
        "https://qishui.douyin.com/s/AbCdEf/",
        "qishui",
        "汽水音乐",
        "playlist",
    ),
    (
        "https://www.douyin.com/qishui/share/abc123",
        "qishui",
        "汽水音乐",
        "playlist",
    ),
]


@pytest.mark.parametrize("text, platform, label, mode", MUSIC_CASES)
def test_detect_music_links(text, platform, label, mode):
    raw = text.strip()
    url = cm.extract_url_from_text(raw)
    result = cm.detect_supported_link(raw)
    assert result is not None
    assert result == {
        "url": url,
        "text": raw[:500],
        "platform": platform,
        "platform_label": label,
        "kind": "music",
        "mode": mode,
        "title": label + ("歌单" if mode == "playlist" else "单曲"),
    }


def test_qishui_playlist_wins_over_douyin_video_domain():
    """汽水歌单挂在 douyin.com 域下，必须先按音乐识别，不能被当成抖音视频。"""
    result = cm.detect_supported_link("https://qishui.douyin.com/s/AbCdEf/")
    assert result["platform"] == "qishui"
    assert result["kind"] == "music"
    assert result["mode"] == "playlist"
    assert result["title"] == "汽水音乐歌单"


MEDIA_EXTS = [
    ".mp4",
    ".m3u8",
    ".mpd",
    ".flv",
    ".webm",
    ".mov",
    ".mkv",
    ".mp3",
    ".flac",
    ".m4a",
    ".aac",
    ".wav",
    ".ogg",
    ".opus",
]


@pytest.mark.parametrize("ext", MEDIA_EXTS)
def test_direct_media_links_by_extension(ext):
    url = f"https://cdn.example.com/files/clip{ext}?sign=abc&expires=1"
    result = cm.detect_supported_link(url)
    assert result is not None
    assert result["url"] == url
    assert result["platform"] == "media"
    assert result["platform_label"] == "媒体链接"
    assert result["kind"] == "video"
    assert result["text"] == url
    assert result["title"].endswith("链接")


def test_direct_media_link_uppercase_scheme_host_and_extension():
    url = "HTTPS://CDN.Example.COM/A/B.MP4?X=1"
    result = cm.detect_supported_link(url)
    assert result is not None
    assert result["url"] == url
    assert result["platform"] == "media"
    assert result["kind"] == "video"


def test_media_extension_is_looked_up_on_path_not_query():
    assert cm.detect_supported_link("https://example.com/watch?next=video.mp4") is None


# ======================================================================
# 3. 反例：普通文本 / 本地路径 / 无关链接 / 仿冒域名
# ======================================================================

NEGATIVE_TEXTS = [
    "",
    "   ",
    None,
    "今天天气不错，随便复制一段普通文本。",
    "复制这段口令打开抖音，但这里根本没有链接",
    r"C:\Users\alice\Videos\movie.mp4",
    r"D:\Downloads\music.flac",
    r"\\nas\share\video.mkv",
    "./relative/path/video.mp4",
    "file:///C:/Users/alice/video.mp4",
    "ftp://example.com/video.mp4",
    "mailto:someone@example.com",
    "www.example.com/video.mp4",
    "https://example.com/",
    "https://example.com/article/123.html",
    "https://example.com/download?file=movie.mp4",
    "https://example.com/video.mp4.txt",
    "https://example.com/video.mp4/play",
    "https://example.com/archive.zip",
    "https://example.com/poster.jpg",
    "https://example.com/document.pdf",
    "https://www.baidu.com/s?wd=downloadkit",
    "https://github.com/an-qiong1/downloadkit",
]


@pytest.mark.parametrize("text", NEGATIVE_TEXTS)
def test_ordinary_text_paths_and_unrelated_links_rejected(text):
    assert cm.detect_supported_link(text) is None


LOOKALIKE_OR_SPOOF_TEXTS = [
    # 仿冒后缀：域名只是以平台域名结尾，并不是平台子域
    "https://notyoutube.com/watch?v=1",
    "https://youtube.com.evil.example/watch?v=1",
    "https://fakebilibili.com/video/BV1xx",
    "https://notdouyin.com/video/123",
    "https://faketiktok.com/@a/video/1",
    "https://not163.com/song?id=123",
    "https://music.163.com.evil.example/song?id=123",
    "https://notqq.com/song?id=123",
    "https://notkugou.com/t1.kugou.com/abc",
    # 通用 /song?id= 不是网易云专属
    "https://example.com/song?id=123",
    # 平台标记只出现在 query 或路径里，不能当平台链接
    "https://example.com/?redirect=music.163.com/playlist",
    "https://example.com/?next=https://v.douyin.com/abc/",
    "https://evil.example/music.163.com/playlist?id=1",
    "https://evil.example/y.qq.com/n/ryqq/songDetail/abc",
    "https://evil.example/t1.kugou.com/abc",
]


@pytest.mark.parametrize("text", LOOKALIKE_OR_SPOOF_TEXTS)
def test_lookalike_domains_and_embedded_markers_rejected(text):
    assert cm.detect_supported_link(text) is None


def test_text_length_limit_boundary():
    base = "https://v.douyin.com/abc/ "
    exactly_max = base + "x" * (cm.MAX_TEXT_LEN - len(base))
    assert len(exactly_max) == cm.MAX_TEXT_LEN
    result = cm.detect_supported_link(exactly_max)
    assert result is not None
    assert result["url"] == "https://v.douyin.com/abc/"
    assert result["text"] == exactly_max[:500]

    too_long = exactly_max + "x"
    assert len(too_long) == cm.MAX_TEXT_LEN + 1
    assert cm.detect_supported_link(too_long) is None


def test_suggestion_stores_only_preview_of_share_text():
    raw = "https://v.douyin.com/abc/ " + "长" * 600
    result = cm.detect_supported_link(raw)
    assert result is not None
    assert len(result["text"]) == 500
    assert result["text"] == raw[:500]


# ======================================================================
# 4. 待确认建议状态机
# ======================================================================

DOUYIN_URL = "https://v.douyin.com/iRNBho6/"
BILI_URL = "https://www.bilibili.com/video/BV1xx411c7mD"
YOUTUBE_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_disabled_monitor_produces_no_suggestion(monitor):
    assert monitor.enabled is False
    assert monitor.check_once(DOUYIN_URL) is None
    assert monitor.get_pending() is None
    assert monitor.accept("cb_any") is None
    assert monitor.dismiss("cb_any") is False
    assert getattr(monitor, "_start_calls", 0) == 0


def test_set_enabled_starts_worker_and_disable_clears_pending(monitor, fake_clock):
    monitor.set_enabled(True)
    assert monitor.enabled is True
    assert monitor._start_calls == 1
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None
    assert monitor.get_pending()["id"] == suggestion["id"]

    monitor.set_enabled(False)
    assert monitor.enabled is False
    assert monitor._start_calls == 1  # 关闭不再启动
    assert monitor.get_pending() is None
    assert monitor.accept(suggestion["id"]) is None
    assert monitor.dismiss(suggestion["id"]) is False
    # 关闭期间即使出现新链接也不产生建议
    assert monitor.check_once(BILI_URL) is None
    assert monitor.get_pending() is None

    monitor.set_enabled(True)
    assert monitor.enabled is True
    assert monitor._start_calls == 2
    new = monitor.check_once(YOUTUBE_URL)
    assert new is not None
    assert new["platform"] == "youtube"
    assert monitor.get_pending()["url"] == YOUTUBE_URL


def test_check_once_builds_suggestion_and_returns_copies(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 1234.5
    raw = "7.83 复制打开抖音，看看【作者】 " + DOUYIN_URL + " 复制此链接"
    suggestion = monitor.check_once(raw)
    assert suggestion == {
        "url": DOUYIN_URL,
        "text": raw[:500],
        "platform": "douyin",
        "platform_label": "抖音",
        "kind": "video",
        "title": "抖音链接",
        "id": f"cb_{int(1234.5 * 1000)}_1",
        "detected_at": 1234.5,
    }
    pending = monitor.get_pending()
    assert pending == suggestion
    # 返回值是副本：外部修改不会污染内部待确认建议
    pending["url"] = "https://evil.example/"
    suggestion["url"] = "https://evil.example/"
    assert monitor.get_pending()["url"] == DOUYIN_URL


def test_same_clipboard_text_is_not_reprocessed(monitor, fake_clock):
    monitor.set_enabled(True)
    first = monitor.check_once(DOUYIN_URL)
    assert first is not None
    fake_clock.now += 1
    assert monitor.check_once(DOUYIN_URL) is None
    assert monitor.get_pending()["id"] == first["id"]


def test_same_link_deduped_for_45s_then_allowed(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 1000.0
    first = monitor.check_once(DOUYIN_URL)
    assert first is not None

    fake_clock.now = 1010.0
    assert monitor.check_once("中间复制了一段普通文本") is None
    fake_clock.now = 1044.999
    assert monitor.check_once(DOUYIN_URL) is None  # 44.999s < 45s，去重
    assert monitor.get_pending()["id"] == first["id"]

    fake_clock.now = 1050.0
    assert monitor.check_once("又一段普通文本") is None
    again = monitor.check_once(DOUYIN_URL)
    assert again is not None  # 正好 45s，允许重新提示
    assert again["id"] != first["id"]
    assert again["detected_at"] == 1050.0
    assert monitor.get_pending()["id"] == again["id"]


def test_dedupe_is_per_link_not_global(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 1500.0
    first = monitor.check_once(DOUYIN_URL)
    assert first is not None
    fake_clock.now = 1501.0
    second = monitor.check_once(BILI_URL)
    assert second is not None
    assert second["platform"] == "bilibili"
    assert monitor.get_pending()["id"] == second["id"]


def test_pending_ttl_boundary(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 2000.0
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None

    fake_clock.now = 2000.0 + cm.SUGGESTION_TTL_SEC
    assert monitor.get_pending()["id"] == suggestion["id"]  # 恰好 120s 仍有效
    fake_clock.now += 0.001
    assert monitor.get_pending() is None
    assert monitor.get_pending() is None


def test_expired_suggestion_cannot_be_accepted_without_polling(monitor, fake_clock):
    """TTL 必须在 accept 本身体现：不能因为没先查 pending 就让过期建议被接受。"""
    monitor.set_enabled(True)
    fake_clock.now = 3000.0
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None

    fake_clock.now = 3000.0 + cm.SUGGESTION_TTL_SEC + 0.001
    assert monitor.accept(suggestion["id"]) is None
    assert monitor.get_pending() is None
    # 已被清理，再查 pending 也不会复活
    assert monitor.accept(suggestion["id"]) is None


def test_expired_suggestion_cannot_be_dismissed(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 3500.0
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None
    fake_clock.now = 3500.0 + cm.SUGGESTION_TTL_SEC + 0.001
    assert monitor.dismiss(suggestion["id"]) is False
    assert monitor.get_pending() is None


def test_only_latest_suggestion_is_kept(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 4000.0
    first = monitor.check_once(DOUYIN_URL)
    fake_clock.now = 4001.0
    second = monitor.check_once(BILI_URL)
    assert first is not None and second is not None
    assert monitor.get_pending()["id"] == second["id"]
    assert monitor.get_pending()["url"] == BILI_URL

    # 旧建议的 id 既不能接受也不能忽略，更不能把最新建议误清掉
    assert monitor.accept(first["id"]) is None
    assert monitor.get_pending()["id"] == second["id"]
    assert monitor.dismiss(first["id"]) is False
    assert monitor.get_pending()["id"] == second["id"]


def test_accept_is_one_shot(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 5000.0
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None
    accepted = monitor.accept(suggestion["id"])
    assert accepted == suggestion
    assert monitor.get_pending() is None
    assert monitor.accept(suggestion["id"]) is None


def test_dismiss_is_one_shot_and_restarts_dedupe_window(monitor, fake_clock):
    monitor.set_enabled(True)
    fake_clock.now = 6000.0
    suggestion = monitor.check_once(DOUYIN_URL)
    assert suggestion is not None

    fake_clock.now = 6035.0
    assert monitor.dismiss("cb_not_this_one") is False
    assert monitor.get_pending()["id"] == suggestion["id"]
    assert monitor.dismiss(suggestion["id"]) is True
    assert monitor.get_pending() is None
    assert monitor.dismiss(suggestion["id"]) is False

    # 忽略动作会以忽略时刻重置 45s 去重窗口
    fake_clock.now = 6040.0
    assert monitor.check_once("换一段文本") is None
    fake_clock.now = 6079.999
    assert monitor.check_once(DOUYIN_URL) is None
    fake_clock.now = 6080.0
    assert monitor.check_once("再换一段文本") is None
    again = monitor.check_once(DOUYIN_URL)
    assert again is not None
    assert again["id"] != suggestion["id"]


# ======================================================================
# 5. 右键即时读取 / 隐私 / 读取兜底
# ======================================================================


def test_read_current_suggestion_bypasses_dedupe_and_does_not_set_pending(
    monitor, fake_clock, monkeypatch
):
    monkeypatch.setattr(cm, "read_clipboard_text", lambda: DOUYIN_URL)
    assert monitor.enabled is False  # 右键即时读取不依赖后台监听开关

    fake_clock.now = 7000.0
    first = monitor.read_current_suggestion()
    assert first is not None
    assert first["url"] == DOUYIN_URL
    assert first["platform"] == "douyin"
    assert first["kind"] == "video"
    assert first["title"] == "抖音链接"
    assert first["detected_at"] == 7000.0
    assert monitor.get_pending() is None
    assert monitor.enabled is False

    # 连续右键读取同一链接不受 45s 去重影响
    fake_clock.now = 7001.0
    second = monitor.read_current_suggestion()
    assert second is not None
    assert second["url"] == DOUYIN_URL
    assert second["detected_at"] == 7001.0

    # 但后台轮询在去重窗口内不会再为同一链接弹建议
    monitor.set_enabled(True)
    fake_clock.now = 7002.0
    assert monitor.check_once("中间换了别的文本") is None
    assert monitor.check_once(DOUYIN_URL) is None
    assert monitor.get_pending() is None
    fake_clock.now = 7048.0
    assert monitor.check_once("又换了别的文本") is None
    polled = monitor.check_once(DOUYIN_URL)
    assert polled is not None
    assert monitor.get_pending()["id"] == polled["id"]


def test_read_current_suggestion_rejects_unrelated_text_and_keeps_pending(
    monitor, fake_clock, monkeypatch
):
    monitor.set_enabled(True)
    fake_clock.now = 7100.0
    pending = monitor.check_once(DOUYIN_URL)
    assert pending is not None

    monkeypatch.setattr(cm, "read_clipboard_text", lambda: "普通文本 " + r"C:\a\b.mp4")
    assert monitor.read_current_suggestion() is None
    assert monitor.get_pending()["id"] == pending["id"]  # 无关文本不误清已有建议

    monkeypatch.setattr(cm, "read_clipboard_text", lambda: None)
    assert monitor.read_current_suggestion() is None
    assert monitor.get_pending()["id"] == pending["id"]


def test_unrelated_clipboard_text_is_not_retained_logged_or_recorded(
    monitor, fake_clock, monkeypatch, caplog
):
    secret = "我的银行卡密码是 654321，卡号 6222 0000"
    monkeypatch.setattr(cm, "read_clipboard_text", lambda: secret)
    monitor.set_enabled(True)
    with caplog.at_level(logging.DEBUG, logger=cm.logger.name):
        assert monitor.check_once() is None
        assert monitor.read_current_suggestion() is None
        fake_clock.now += 1
        assert monitor.check_once() is None
    assert monitor.get_pending() is None
    assert monitor._recent == {}
    assert secret not in repr(vars(monitor))
    assert "654321" not in caplog.text


def test_polling_log_does_not_contain_raw_clipboard_text(
    monitor, fake_clock, caplog
):
    raw = "7.83 复制打开抖音 " + DOUYIN_URL + " 我的口令是 secret-xyz-987"
    monitor.set_enabled(True)
    with caplog.at_level(logging.DEBUG, logger=cm.logger.name):
        result = monitor.check_once(raw)
    assert result is not None
    assert "识别到抖音链接" in caplog.text
    assert "secret-xyz-987" not in caplog.text
    assert DOUYIN_URL not in caplog.text


def test_read_current_suggestion_routes_clipboard_failure_to_none(monitor, monkeypatch):
    monkeypatch.setattr(cm, "read_clipboard_text", lambda: None)
    assert monitor.read_current_suggestion() is None
    assert monitor.get_pending() is None


def test_non_windows_skips_clipboard_read(monitor, monkeypatch):
    class _ExplodingWindll:
        def __getattr__(self, name):
            raise AssertionError(f"非 Windows 不应访问 ctypes.windll.{name}")

    monkeypatch.setattr(cm.sys, "platform", "darwin")
    monkeypatch.setattr(ctypes, "windll", _ExplodingWindll(), raising=False)
    assert monitor.available is False
    assert _real_read_clipboard_text() is None

    # 监听即使被打开也自动跳过读取，不产生建议
    monkeypatch.setattr(cm, "read_clipboard_text", _real_read_clipboard_text)
    monitor.set_enabled(True)
    assert monitor.check_once() is None
    assert monitor.get_pending() is None


_WINDOWS_ONLY = pytest.mark.skipif(
    not sys.platform.startswith("win"), reason="假 ctypes.windll 用例仅在 Windows 运行"
)


def _fake_windll(
    monkeypatch,
    *,
    open_ok=True,
    format_available=True,
    handle=1,
    lock_ptr=0x1234,
):
    calls = {
        "open": 0,
        "close": 0,
        "format": 0,
        "get": 0,
        "lock": 0,
        "unlock": 0,
    }

    def OpenClipboard(hwnd):
        calls["open"] += 1
        calls["open_hwnd"] = hwnd
        return 1 if open_ok else 0

    def CloseClipboard():
        calls["close"] += 1
        return 1

    def IsClipboardFormatAvailable(fmt):
        calls["format"] += 1
        calls["format_arg"] = fmt
        return 1 if format_available else 0

    def GetClipboardData(fmt):
        calls["get"] += 1
        calls["get_arg"] = fmt
        return handle if handle else 0

    def GlobalLock(h):
        calls["lock"] += 1
        calls["lock_arg"] = h
        return lock_ptr

    def GlobalUnlock(h):
        calls["unlock"] += 1
        calls["unlock_arg"] = h
        return 1

    user32 = SimpleNamespace(
        OpenClipboard=OpenClipboard,
        CloseClipboard=CloseClipboard,
        IsClipboardFormatAvailable=IsClipboardFormatAvailable,
        GetClipboardData=GetClipboardData,
    )
    kernel32 = SimpleNamespace(GlobalLock=GlobalLock, GlobalUnlock=GlobalUnlock)
    monkeypatch.setattr(
        ctypes,
        "windll",
        SimpleNamespace(user32=user32, kernel32=kernel32),
        raising=False,
    )
    return calls


@_WINDOWS_ONLY
def test_read_clipboard_text_uses_fake_windll_and_releases_handles(monkeypatch):
    monkeypatch.setattr(cm.sys, "platform", "win32")
    calls = _fake_windll(monkeypatch)
    monkeypatch.setattr(ctypes, "wstring_at", lambda ptr: DOUYIN_URL)
    assert _real_read_clipboard_text() == DOUYIN_URL
    assert calls["open"] == calls["close"] == 1
    assert calls["open_hwnd"] is None
    assert calls["format_arg"] == 13
    assert calls["get_arg"] == 13
    assert calls["lock_arg"] == 1 and calls["unlock_arg"] == 1
    assert calls["unlock"] == 1


@_WINDOWS_ONLY
@pytest.mark.parametrize(
    "kwargs",
    [
        {"open_ok": False},
        {"format_available": False},
        {"handle": 0},
        {"lock_ptr": 0},
    ],
)
def test_read_clipboard_text_failure_modes_return_none(monkeypatch, kwargs):
    monkeypatch.setattr(cm.sys, "platform", "win32")
    calls = _fake_windll(monkeypatch, **kwargs)
    assert _real_read_clipboard_text() is None
    assert calls["open"] == 1
    if kwargs.get("open_ok") is False:
        assert calls["close"] == 0
        assert calls["format"] == 0
    else:
        assert calls["close"] == 1
    if kwargs.get("handle") == 0:
        assert calls["lock"] == 0
        assert calls["unlock"] == 0
    if kwargs.get("lock_ptr") == 0:
        assert calls["unlock"] == 0


@_WINDOWS_ONLY
def test_read_clipboard_text_swallows_ctypes_errors(monkeypatch):
    class _BrokenWindll:
        def __getattr__(self, name):
            raise RuntimeError("windll unavailable")

    monkeypatch.setattr(cm.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "windll", _BrokenWindll(), raising=False)
    assert _real_read_clipboard_text() is None
