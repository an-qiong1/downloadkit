# -*- coding: utf-8 -*-
"""回归：订阅库存裸频道 ID 时，fetch_channel 必须规范化成完整 URL。

真 bug：_add_youtube 把 channel_id（UCxxx）当 sec_uid 入库，check_creator /
refresh_creator_avatar 又把裸 ID 传给 fetch_channel，_fetch_sync 拼成
"UCxxx/videos" 被 yt-dlp 当 generic 链接报 "not a valid URL"。
"""
import pytest

from downloadkit import youtube_channel as ytc

UC = "UCXuqSBlHAE6Xw-yeJA0Tunw"


@pytest.mark.asyncio
async def test_fetch_channel_normalizes_bare_id(monkeypatch):
    captured = {}

    def fake_sync(url, pages):
        captured["url"] = url
        return ytc.YouTubeCreator(channel_ref=url)

    monkeypatch.setattr(ytc, "_fetch_sync", fake_sync)
    await ytc.fetch_channel(UC, pages=1)
    assert captured["url"] == f"https://www.youtube.com/channel/{UC}"
    assert "/videos" not in captured["url"]


@pytest.mark.asyncio
async def test_fetch_channel_keeps_full_url(monkeypatch):
    captured = {}

    def fake_sync(url, pages):
        captured["url"] = url
        return ytc.YouTubeCreator(channel_ref=url)

    monkeypatch.setattr(ytc, "_fetch_sync", fake_sync)
    full = f"https://www.youtube.com/channel/{UC}"
    await ytc.fetch_channel(full, pages=1)
    assert captured["url"] == full
