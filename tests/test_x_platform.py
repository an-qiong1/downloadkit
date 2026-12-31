# -*- coding: utf-8 -*-
"""X（Twitter）平台解析/下载与 YouTube 鉴权硬化测试（2026-12-31 新增）。

覆盖：
  · detect_platform 按 hostname 判定 x.com/twitter.com（不误伤 netflix.com）
  · x_video：链接校验、tweet id 提取、yt-dlp 选项/解析/下载分发
  · 路由 /api/video/parse 与统一分发层 video_service 的 x 分支
  · yt-dlp 公共鉴权：Cookie（Netscape 直用 / key=value 转临时文件）与中文报错
"""
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from downloadkit import video_service as vs
from downloadkit import x_video, ytdlp_auth
from downloadkit.x_video import XVideo, extract_tweet_id, is_x_url
from downloadkit.x_video import _format_str, _pick_entry


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------ 平台识别

class TestDetectPlatformX:
    @pytest.mark.parametrize("url,expect", [
        ("https://x.com/Apple/status/1965478073152995503", "x"),
        ("https://twitter.com/Apple/status/1965478073152995503", "x"),
        ("https://mobile.twitter.com/Apple/status/123", "x"),
        ("https://www.x.com/Apple/status/123", "x"),
        # 关键：x.com 是 netflix.com 的子串，必须按 hostname 判定
        ("https://www.netflix.com/title/80057281", "generic"),
        ("https://notx.com/a", "generic"),
        ("https://x.com.evil.com/a", "generic"),
        # 原有平台不受影响
        ("https://www.youtube.com/watch?v=abc", "youtube"),
        ("https://www.bilibili.com/video/BV1xx", "bilibili"),
    ])
    def test_detect(self, url, expect):
        assert vs.detect_platform(url) == expect


class TestXHelpers:
    @pytest.mark.parametrize("url,ok", [
        ("https://x.com/a/status/1", True),
        ("https://twitter.com/a/status/1", True),
        ("https://mobile.twitter.com/a/status/1", True),
        ("https://x.com.evil.com/a/status/1", False),
        ("https://netflix.com/a/status/1", False),
        ("https://x.com/a", True),  # host 合法；无 status 由 extract_tweet_id 拦
    ])
    def test_is_x_url(self, url, ok):
        assert is_x_url(url) is ok

    def test_extract_tweet_id(self):
        assert extract_tweet_id("https://x.com/Apple/status/1965478073152995503") == "1965478073152995503"
        assert extract_tweet_id("https://x.com/i/web/status/99") == "99"
        assert extract_tweet_id("https://twitter.com/a/statuses/42") == "42"
        assert extract_tweet_id("https://x.com/Apple") is None
        assert extract_tweet_id("not a url") is None

    def test_format_str_prefers_progressive_mp4(self):
        assert _format_str("best").startswith("best[ext=mp4]")
        assert "height<=720" in _format_str("720")
        assert "[ext=mp4]" in _format_str("1080")

    def test_pick_entry_unwraps_playlist(self):
        info = {"entries": [{"id": "1", "title": "first"}]}
        assert _pick_entry(info)["id"] == "1"
        direct = {"id": "2", "formats": [{}]}
        assert _pick_entry(direct)["id"] == "2"


# ------------------------------------------------------------ parse / download

class TestParseX:
    def test_rejects_non_tweet_url(self):
        with pytest.raises(ValueError, match="单条帖文"):
            run(x_video.parse_x("https://x.com/Apple"))

    def test_rejects_non_x_url(self):
        with pytest.raises(ValueError, match="有效的 X"):
            run(x_video.parse_x("https://example.com/a/status/1"))

    def test_parse_uses_ytdlp_and_maps_fields(self, monkeypatch):
        import yt_dlp

        captured = {}

        class FakeYDL:
            def __init__(self, opts):
                captured["opts"] = opts

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                return {
                    "id": "1965478073152995503",
                    "title": "Apple - 新机发布",
                    "uploader": "Apple",
                    "duration": 15.0,
                    "thumbnail": "https://pbs.twimg.com/t.jpg",
                }

        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
        monkeypatch.setattr(x_video, "load_config",
                            lambda: {"proxy": {"mode": "off"}, "cookie": {}})

        v = run(x_video.parse_x("https://x.com/Apple/status/1965478073152995503"))
        assert isinstance(v, XVideo)
        assert v.video_id == "1965478073152995503"
        assert v.title == "Apple - 新机发布"
        assert v.author == "Apple"
        assert v.duration == 15
        assert v.cover.startswith("https://")
        assert captured["opts"].get("noplaylist") is True

    def test_parse_translates_no_video_error(self, monkeypatch):
        import yt_dlp

        class FakeYDL:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def extract_info(self, url, download=False):
                raise Exception("ERROR: [twitter] No video could be found in this tweet")

        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
        monkeypatch.setattr(x_video, "load_config",
                            lambda: {"proxy": {"mode": "off"}, "cookie": {}})
        with pytest.raises(RuntimeError, match="不包含可下载的视频"):
            run(x_video.parse_x("https://x.com/Apple/status/1"))


# ------------------------------------------------------------ 统一分发 / 路由

class TestXWiring:
    def _video(self):
        return XVideo(video_id="123", title="T", description="", author="A",
                      cover="c", duration=9, url="https://x.com/a/status/123")

    def test_video_service_parse_and_download(self, monkeypatch, tmp_path):
        v = self._video()
        async def fake_parse(url):
            return v
        async def fake_download(video, out, quality="best", **kw):
            p = Path(out) / "x.mp4"
            p.write_bytes(b"x")
            return p

        monkeypatch.setattr(vs, "parse_x", fake_parse)
        monkeypatch.setattr(vs, "download_x_video", fake_download)

        info = run(vs.parse_url("https://x.com/a/status/123"))
        assert info["platform"] == "x" and info["raw"] is v
        files = run(vs.download_parsed(info, out_dir=tmp_path))
        assert files == [tmp_path / "x.mp4"]

    @pytest.mark.asyncio
    async def test_route_parse_x(self, monkeypatch):
        from downloadkit.routes import video as video_mod
        import server

        v = self._video()
        async def fake_parse(url):
            return v
        monkeypatch.setattr(video_mod, "parse_x", fake_parse)

        ret = await video_mod.api_video_parse(
            server.VideoParseRequest(url="https://x.com/a/status/123"))
        assert ret["platform"] == "x"
        assert ret["title"] == "T" and ret["author"] == "A"
        assert ret["duration"] == 9 and ret["content_type"] == "video"


# ------------------------------------------------------------ yt-dlp 鉴权

class TestYtdlpAuth:
    def test_netscape_conversion(self):
        text = ytdlp_auth._netscape_text("SAPISID=abc; __Secure-3PSID=def=ghi", ".youtube.com")
        lines = text.splitlines()
        assert lines[0] == "# Netscape HTTP Cookie File"
        assert ".youtube.com\tTRUE\t/\tTRUE\t0\tSAPISID\tabc" in lines
        assert ".youtube.com\tTRUE\t/\tTRUE\t0\t__Secure-3PSID\tdef=ghi" in lines

    def test_plain_cookie_file_becomes_temp_netscape_and_cleans_up(self, tmp_path):
        cookie_file = tmp_path / "yt.txt"
        cookie_file.write_text("SID=1; HSID=2", encoding="utf-8")
        cfg = {"proxy": {"mode": "off"}, "cookie": {"youtube_path": str(cookie_file)}}
        with ytdlp_auth.ytdlp_auth_options("youtube", cfg, cookie_key="youtube_path") as opts:
            assert "cookiefile" in opts
            tmp = Path(opts["cookiefile"])
            assert tmp.is_file()
            content = tmp.read_text(encoding="utf-8")
            assert "SID\t1" in content and ".youtube.com" in content
        assert not tmp.exists(), "临时 cookiefile 退出后应清理"

    def test_netscape_cookie_file_used_directly(self, tmp_path):
        cookie_file = tmp_path / "cookies.txt"
        cookie_file.write_text(
            "# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\t1\n",
            encoding="utf-8")
        cfg = {"proxy": {"mode": "off"}, "cookie": {"youtube_path": str(cookie_file)}}
        with ytdlp_auth.ytdlp_auth_options("youtube", cfg, cookie_key="youtube_path") as opts:
            assert opts["cookiefile"] == str(cookie_file)

    def test_missing_cookie_file_is_ignored(self, tmp_path):
        cfg = {"proxy": {"mode": "off"},
               "cookie": {"x_path": str(tmp_path / "nope.txt")}}
        with ytdlp_auth.ytdlp_auth_options("x", cfg, cookie_key="x_path") as opts:
            assert "cookiefile" not in opts

    def test_manual_proxy_used(self):
        cfg = {"proxy": {"mode": "manual", "global": "", "x": "http://127.0.0.1:7897"},
               "cookie": {}}
        with ytdlp_auth.ytdlp_auth_options("x", cfg, cookie_key="x_path") as opts:
            assert opts["proxy"] == "http://127.0.0.1:7897"

    def test_proxy_off_ignores_manual(self):
        cfg = {"proxy": {"mode": "off", "x": "http://127.0.0.1:7897"}, "cookie": {}}
        with ytdlp_auth.ytdlp_auth_options("x", cfg, cookie_key="x_path") as opts:
            assert "proxy" not in opts


class TestFriendlyErrors:
    def test_youtube_bot_check(self):
        msg = ytdlp_auth.friendly_ytdlp_error(
            Exception("ERROR: [youtube] xxx: Sign in to confirm you’re not a bot."), "youtube")
        assert "登录验证" in msg and "youtube_path" in msg

    def test_x_login_required(self):
        msg = ytdlp_auth.friendly_ytdlp_error(
            Exception("ERROR: [twitter] This video is only available to logged-in users"), "x")
        assert "登录" in msg and "x_path" in msg

    def test_x_no_video(self):
        msg = ytdlp_auth.friendly_ytdlp_error(
            Exception("ERROR: [twitter] No video could be found in this tweet."), "x")
        assert "不包含可下载的视频" in msg

    def test_generic_fallback_keeps_last_line(self):
        msg = ytdlp_auth.friendly_ytdlp_error(
            Exception("ERROR: something odd\nERROR: final failure"), "x")
        assert msg == "final failure"
