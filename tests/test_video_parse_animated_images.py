"""回归：/api/video/parse 实况轮播必须展示全部图片，不止实况对那一张。

真机 bug（2026-12-16）：resolve_note 返回 3 图 + 1 对实况，旧代码组装
images 时只遍历 motion_photo_pairs（1 对），把另外 2 张普通图丢了，
用户只看到 1 张。本测试钉死「3 图全在、仅 1 张带 video_url」。
"""
import pytest

from downloadkit.routes import video as video_mod
from downloadkit.douyin import (
    ContentType, DouyinContent, MediaItem, MotionPhotoPair,
)
import server


def _animated_content():
    """模拟 resolve_note：3 张图，其中第 1 张带实况视频。"""
    imgs = [
        MediaItem(url="https://img/1.jpg", type="image"),
        MediaItem(url="https://img/2.jpg", type="image"),
        MediaItem(url="https://img/3.jpg", type="image"),
    ]
    pairs = [MotionPhotoPair(image=imgs[0],
                             video=MediaItem(url="https://vid/1.mp4", type="video"))]
    return DouyinContent(
        item_id="7719533745909158758",
        content_type=ContentType.ANIMATED,
        title="测试实况", author="测试作者",
        cover="", video_url="",
        images=imgs, motion_photo_pairs=pairs, backend="browser",
    )


@pytest.mark.asyncio
async def test_animated_parse_returns_all_images(monkeypatch):
    monkeypatch.setattr(video_mod, "detect_platform", lambda url: "douyin")

    async def fake_fetch(url):
        return _animated_content()

    monkeypatch.setattr(video_mod, "fetch_content", fake_fetch)

    ret = await video_mod.api_video_parse(
        server.VideoParseRequest(url="https://v.douyin.com/xxx/")
    )

    assert ret["content_type"] == "animated"
    imgs = ret["images"]
    assert len(imgs) == 3, f"应展示全部 3 张图，实际 {len(imgs)}"
    with_video = [i for i in imgs if i.get("video_url")]
    assert len(with_video) == 1, "恰好 1 张实况图带 video_url"
    assert with_video[0]["url"] == "https://img/1.jpg"
    assert with_video[0]["video_url"] == "https://vid/1.mp4"
    # 普通图也必须在，且不带 video_url 键
    assert {"url": "https://img/2.jpg"} in imgs
    assert {"url": "https://img/3.jpg"} in imgs
    assert ret["video_urls"] == ["https://vid/1.mp4"]
    assert ret["video_url"] == "https://vid/1.mp4"


@pytest.mark.asyncio
async def test_animated_parse_falls_back_to_pairs_when_images_empty(monkeypatch):
    """images 为空但 motion_pairs 有时，用实况对的图兜底，不返回空列表。"""
    monkeypatch.setattr(video_mod, "detect_platform", lambda url: "douyin")
    c = _animated_content()
    c.images = []  # 只有实况对
    async def fake_fetch(url):
        return c
    monkeypatch.setattr(video_mod, "fetch_content", fake_fetch)

    ret = await video_mod.api_video_parse(
        server.VideoParseRequest(url="https://v.douyin.com/yyy/")
    )
    assert len(ret["images"]) == 1
    assert ret["images"][0]["url"] == "https://img/1.jpg"
    assert ret["images"][0]["video_url"] == "https://vid/1.mp4"
