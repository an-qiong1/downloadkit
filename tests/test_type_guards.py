"""作品类型识别与跨目录判重的回归（2026-12-31）

背景：实况作品曾被当普通视频另存 videos、实况静态图又另存 images，
同一作品在三个目录各一份。这里钉死三件防线：
  1. 订阅链接按作品类型给 /note/，不再一律 /video/
  2. resolve_stream 落地页是图文/实况时抛错，交回 resolve_note 判定
  3. 下载前跨分类判重：同作品已在别的分类落过盘就不再下一份
"""
import asyncio
import types
from pathlib import Path

import pytest

import downloadkit.douyin as douyin
from downloadkit.douyin import ContentType
from downloadkit.douyin.api import _find_existing_other_type
from downloadkit.douyin.models import DouyinContent


def _content(ct: ContentType, item_id="123", title="标题") -> DouyinContent:
    return DouyinContent(item_id=item_id, content_type=ct, title=title,
                         author="作者", file_ext="mp4" if ct == ContentType.VIDEO else "jpg")


def test_work_link_note_kind_uses_note_url():
    from downloadkit.subscription_service import _work_link
    assert _work_link("douyin", "123") == "https://www.douyin.com/video/123"
    assert _work_link("douyin", "123", "note") == "https://www.douyin.com/note/123"
    assert _work_link("douyin", "123", "live_photo") == "https://www.douyin.com/note/123"
    assert _work_link("bilibili", "BV1xx", "note") == "https://www.bilibili.com/video/BV1xx"


def test_subscription_payload_carries_kind():
    """队列恢复重建订阅下载函数时要把 kind 带回去（否则 /note/ 退化回 /video/）。"""
    import downloadkit.queue_persistence as qp
    import downloadkit.subscription_service as ss
    seen = {}
    orig = ss._make_subscription_download_func

    def fake(aweme_id, sec_uid, nickname, platform="douyin", kind=""):
        seen.update(aweme_id=aweme_id, sec_uid=sec_uid, kind=kind, platform=platform)
        return lambda task: None

    ss._make_subscription_download_func = fake
    try:
        fn = qp.build_download_func(
            "subscription_video",
            {"aweme_id": "9", "sec_uid": "s", "nickname": "n", "kind": "note"},
            "tid",
        )
    finally:
        ss._make_subscription_download_func = orig
    assert fn is not None
    assert seen["kind"] == "note"


def test_cross_type_guard_skips_video_when_animated_exists(tmp_path):
    """已经按实况下过（animated motion 在），再被误判成视频也不许再下一份 mp4。"""
    anim = tmp_path / "animated"
    anim.mkdir()
    hit = anim / f"{'标题'}_motion_1.jpg"
    hit.write_bytes(b"x")
    got = _find_existing_other_type(_content(ContentType.VIDEO), "标题", tmp_path)
    assert got == [hit]


def test_cross_type_guard_skips_video_when_images_exist(tmp_path):
    img = tmp_path / "images"
    img.mkdir()
    hit = img / "标题_1.webp"
    hit.write_bytes(b"x")
    assert _find_existing_other_type(_content(ContentType.VIDEO), "标题", tmp_path) == [hit]


def test_cross_type_guard_skips_image_when_animated_exists(tmp_path):
    anim = tmp_path / "animated"
    anim.mkdir()
    hit = anim / "标题_motion_1.jpg"
    hit.write_bytes(b"x")
    assert _find_existing_other_type(_content(ContentType.IMAGE), "标题", tmp_path) == [hit]


def test_cross_type_guard_no_false_positive(tmp_path):
    """没有任何其它分类产物时不拦（正常下载）。"""
    assert _find_existing_other_type(_content(ContentType.VIDEO), "标题", tmp_path) == []
    assert _find_existing_other_type(_content(ContentType.IMAGE), "标题", tmp_path) == []


def test_stream_guard_routes_note_when_landed_note(monkeypatch):
    """resolve_stream 落地 /note/ 要报错，让 _fetch_content_browser 回落 resolve_note。"""
    class FakeBrowser:
        def __init__(self):
            self.calls = []

        async def resolve_stream(self, aweme_id):
            self.calls.append("stream")
            raise RuntimeError("落地页是图文/实况（https://www.douyin.com/note/123），改用图文解析: 123")

        async def resolve_note(self, aweme_id):
            self.calls.append("note")
            return {
                "aweme_id": aweme_id, "title": "t", "author": "a",
                "author_sec_uid": "s",
                "images": ["https://p1.jpg", "https://p2.jpg"],
                "motion_pairs": [{"img": "https://p1.jpg", "video": "https://v1.mp4"}],
                "publish_date": "",
            }

    fake = FakeBrowser()

    async def fake_get_browser():
        return fake

    async def fake_parse_video_url(text, browser=None):
        return "123"

    async def fake_resolve_short_url(url, retries=3, browser=None):
        return url

    import downloadkit.douyin_browser as db
    monkeypatch.setattr(douyin, "get_browser", fake_get_browser)
    monkeypatch.setattr(db, "parse_video_url", fake_parse_video_url)
    monkeypatch.setattr(db, "resolve_short_url", fake_resolve_short_url)

    content = asyncio.run(douyin._fetch_content_browser("https://www.douyin.com/video/123"))
    assert fake.calls == ["stream", "note"]
    assert content is not None
    assert content.content_type == ContentType.ANIMATED


def test_fetch_creator_collects_note_ids():
    """作品链接里的 /note/ /slides/ 要进 CreatorInfo.note_ids。"""
    root = Path(__file__).resolve().parent.parent
    src = (root / "downloadkit" / "douyin_browser" / "_browser.py").read_text(encoding="utf-8")
    assert "note_ids" in src and "note_ids=note_ids" in src
    from downloadkit.douyin_browser._models import CreatorInfo
    assert "note_ids" in CreatorInfo.__dataclass_fields__
