# -*- coding: utf-8 -*-
"""YouTube 订阅链路测试（网络接口全用替身，不真联网）。"""

import pytest

import downloadkit.subscription as store
import downloadkit.subscription_service as svc
from downloadkit.youtube_channel import YouTubeCreator, YouTubeWork

UC = "UCXuqSBlHAE6Xw-yeJA0Tunw"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".downloadkit").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(store.Path, "home", staticmethod(lambda: home))
    store._DB_DIR = home / ".downloadkit"
    store._DB_PATH = store._DB_DIR / "subscriptions.db"
    if getattr(store._local, "conn", None) is not None:
        store._local.conn.close()
    store._local.conn = None

    holder = {"enqueued": [], "works": []}

    def make_creator(works):
        c = YouTubeCreator(channel_ref=f"https://www.youtube.com/channel/{UC}",
                           channel_id=UC, nickname="Linus Tech Tips")
        c.works = works
        c.video_ids = [w.video_id for w in works]
        return c

    async def fake_fetch(url, pages=3):
        return make_creator(holder["works"])

    async def fake_enqueue(aweme_id, sec_uid, nickname, **kwargs):
        holder["enqueued"].append((aweme_id, sec_uid, kwargs.get("platform")))
        return True, f"sub_{sec_uid[:12]}_{aweme_id}", ""

    monkeypatch.setattr(svc, "_enqueue_video", fake_enqueue)
    monkeypatch.setattr(
        "downloadkit.youtube_channel.fetch_channel", fake_fetch)
    holder["make_creator"] = make_creator
    yield holder
    if getattr(store._local, "conn", None) is not None:
        store._local.conn.close()
    store._local.conn = None


def w(vid, ts):
    return YouTubeWork(video_id=vid, title=f"标题{vid}", timestamp=ts)


def test_detect_platform_youtube():
    assert svc.detect_platform("https://www.youtube.com/@LinusTech") == "youtube"
    assert svc.detect_platform("https://www.youtube.com/channel/" + UC) == "youtube"


def test_extract_channel():
    from downloadkit.youtube_channel import extract_channel
    assert extract_channel("https://www.youtube.com/@abc/videos") is not None
    assert extract_channel("https://youtube.com/watch?v=abc") is None
    assert extract_channel(UC) == f"https://www.youtube.com/channel/{UC}"


@pytest.mark.asyncio
async def test_add_subscription_youtube(env):
    env["works"] = [w("vid1", 1700000000)]
    rec = await svc.add_subscription("https://www.youtube.com/@linustech")
    assert rec["sec_uid"] == UC
    assert rec["platform"] == "youtube"
    assert rec["nickname"] == "Linus Tech Tips"


@pytest.mark.asyncio
async def test_check_youtube_baselines_by_timestamp(env):
    env["works"] = [w("old2", 1700000100), w("old1", 1700000000)]
    await svc.add_subscription("https://www.youtube.com/@linustech")
    r = await svc.check_creator(UC)
    assert r["baselined"] is True
    assert r["baseline"] == "1700000100"

    env["works"] = [w("new1", 1700000500),
                    w("old2", 1700000100), w("old1", 1700000000)]
    r2 = await svc.check_creator(UC)
    assert r2["new_count"] == 1
    assert env["enqueued"][0][0] == "new1"
    assert env["enqueued"][0][2] == "youtube"
    detail = await svc.get_creator_detail(UC)
    titles = {x["aweme_id"]: x["title"] for x in detail["works"]}
    assert titles.get("new1") == "标题new1"


@pytest.mark.asyncio
async def test_download_func_uses_youtube_branch(env):
    fn = svc._make_subscription_download_func(
        "vid9", UC, "Linus Tech Tips", platform="youtube")
    import downloadkit.youtube as yt

    called = {}

    async def fake_fetch_and_download(url, out_dir, quality="best"):
        called["url"] = url
        called["out"] = str(out_dir)
        import pathlib
        return pathlib.Path(out_dir) / "v.mp4"

    src = yt.fetch_and_download
    yt.fetch_and_download = fake_fetch_and_download
    try:
        task = type("T", (), {})()
        await fn(task)
    finally:
        yt.fetch_and_download = src
    assert called["url"] == "https://www.youtube.com/watch?v=vid9"
    assert "Linus Tech Tips" in called["out"]
