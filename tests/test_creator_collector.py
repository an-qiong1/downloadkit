# -*- coding: utf-8 -*-
"""creator_collector 纯逻辑测试 —— 不需要浏览器、不联网。

覆盖：
  · classify_kind 的类型判定（依据 2026-12-03 对 24 个真实作品的实测规则）
  · build_work_url 的 kind -> URL 映射（图文必须是 /note/）
  · parse_aweme 的字段映射与容错
  · CreatorCollection 契约字段
  · _extract_cursor

真实数据样本取自 scripts/probe/R0-2-kinds.json（已脱敏）。
"""
from __future__ import annotations

import pytest

from downloadkit.creator_collector import (
    CreatorCollection,
    WorkRef,
    _extract_cursor,
    build_work_url,
    classify_kind,
    parse_aweme,
)


# ----------------------------------------------------------------------
# classify_kind：规则来自 24 个真实作品的实测分桶
#   (aweme_type=68, media_type=2/42, images>=1, duration=0) -> note  14 个
#   (aweme_type=0,  media_type=4,    images=0,    duration>0) -> video 10 个
# 注意 image_post_info 对所有 24 个作品都是 False，不能用作判据。
# ----------------------------------------------------------------------

def test_classify_video_real_shape():
    """真实视频样本：aweme_type=0, media_type=4, 无 images, duration>0"""
    aweme = {
        "aweme_id": "7676862672588218875",
        "aweme_type": 0,
        "media_type": 4,
        "duration": 6267,
        "video": {"duration": 6267, "play_addr": {"url_list": ["https://x"]}},
    }
    assert classify_kind(aweme) == "video"


def test_classify_note_real_shape():
    """真实图文样本：aweme_type=68, media_type=2, images 非空, duration=0"""
    aweme = {
        "aweme_id": "7709011854656078513",
        "aweme_type": 68,
        "media_type": 2,
        "duration": 0,
        "images": [{"url_list": ["https://img1"]}],
        "video": {"duration": 0, "play_addr": {"url_list": ["https://x"]}},
    }
    assert classify_kind(aweme) == "note"


def test_classify_multi_image_note():
    """10 图图文：media_type=42，仍判 note"""
    aweme = {
        "aweme_id": "7617089751309717413",
        "aweme_type": 68,
        "media_type": 42,
        "images": [{"url_list": [f"https://img{i}"]} for i in range(10)],
        "video": {"duration": 0},
    }
    assert classify_kind(aweme) == "note"


def test_image_post_info_is_unreliable():
    """image_post_info 实测全为 False，不能用它判类型。

    这里给一个明确是图文的作品，但 image_post_info 缺失/False，
    必须仍能判成 note（靠 images 数组）。
    """
    aweme = {
        "aweme_id": "7709345102305678666",
        "aweme_type": 68,
        "media_type": 42,
        "images": [{"url_list": ["https://a"]} for _ in range(4)],
        # 刻意不给 image_post_info，或给空的
        "image_post_info": {},
        "video": {"duration": 0},
    }
    assert classify_kind(aweme) == "note"


def test_classify_live_photo_when_image_has_video():
    """实况照片：images 里某个元素带 video 子对象"""
    aweme = {
        "aweme_id": "1234567890",
        "aweme_type": 68,
        "media_type": 2,
        "images": [
            {"url_list": ["https://a"], "video": {"play_addr": {"url_list": ["https://v"]}}},
        ],
        "video": {"duration": 0},
    }
    assert classify_kind(aweme) == "live_photo"


def test_classify_unknown_when_no_signal():
    """既无图也无时长/直链 -> unknown，不瞎猜"""
    aweme = {"aweme_id": "999", "aweme_type": 0, "media_type": 0}
    assert classify_kind(aweme) == "unknown"


# ----------------------------------------------------------------------
# build_work_url：PLAN 2.1 的规则
# ----------------------------------------------------------------------

def test_url_note_uses_note_path():
    """图文必须是 /note/，写成 /video/ 会多跑一次重定向修正"""
    assert build_work_url("7709", "note") == "https://www.douyin.com/note/7709"
    assert build_work_url("7709", "live_photo") == "https://www.douyin.com/note/7709"


def test_url_video_uses_video_path():
    assert build_work_url("7676", "video") == "https://www.douyin.com/video/7676"


def test_url_unknown_is_empty():
    """unknown 不猜，留给后端判定"""
    assert build_work_url("999", "unknown") == ""


def test_url_empty_id():
    assert build_work_url("", "video") == ""


# ----------------------------------------------------------------------
# parse_aweme
# ----------------------------------------------------------------------

def test_parse_aweme_full_video():
    aweme = {
        "aweme_id": "7676862672588218875",
        "desc": "一条视频",
        "create_time": 1794971783,
        "aweme_type": 0,
        "media_type": 4,
        "video": {
            "duration": 6267,
            "cover": {"url_list": ["https://cover1", "https://cover2"]},
            "play_addr": {"url_list": ["https://stream"]},
        },
        "author": {"sec_uid": "SEC123", "nickname": "阿延"},
    }
    w = parse_aweme(aweme)
    assert w is not None
    assert w.aweme_id == "7676862672588218875"
    assert w.kind == "video"
    assert w.url == "https://www.douyin.com/video/7676862672588218875"
    assert w.title == "一条视频"
    assert w.cover == "https://cover1"      # 取第一个
    assert w.author_sec_uid == "SEC123"
    assert w.author_name == "阿延"
    assert w.duration_ms == 6267
    assert w.create_time.startswith("2026-")   # 1794971783 是 2026 年


def test_parse_aweme_note_cover_from_images():
    """图文没有 video.cover 时，封面从 images 取"""
    aweme = {
        "aweme_id": "7709345102305678666",
        "desc": "#图文",
        "aweme_type": 68,
        "media_type": 42,
        "images": [
            {"display_image": {"url_list": ["https://imgcover"]},
             "url_list": ["https://imgraw"]},
        ],
        "video": {"duration": 0},
        "author": {"sec_uid": "SEC", "nickname": "n"},
    }
    w = parse_aweme(aweme)
    assert w.kind == "note"
    assert w.url.startswith("https://www.douyin.com/note/")
    assert w.cover == "https://imgcover"
    assert w.image_count == 1


def test_parse_aweme_missing_id_returns_none():
    assert parse_aweme({"desc": "no id"}) is None
    assert parse_aweme({"aweme_id": ""}) is None


def test_parse_aweme_fallback_author():
    """接口没给 author 时用兜底值，不留空"""
    aweme = {
        "aweme_id": "555",
        "aweme_type": 0, "media_type": 4, "duration": 100,
        "video": {"duration": 100, "play_addr": {"url_list": ["https://s"]}},
    }
    w = parse_aweme(aweme, fallback_sec_uid="FALLBACK", fallback_name="兜底名")
    assert w.author_sec_uid == "FALLBACK"
    assert w.author_name == "兜底名"


def test_parse_aweme_bad_create_time():
    """异常 create_time 不能炸，落空串"""
    aweme = {
        "aweme_id": "556", "create_time": "not-a-number",
        "aweme_type": 0, "duration": 1,
        "video": {"duration": 1, "play_addr": {"url_list": ["https://s"]}},
    }
    w = parse_aweme(aweme)
    assert w.create_time == ""


def test_parse_aweme_huge_create_time():
    """超大时间戳（溢出）也不能炸"""
    aweme = {
        "aweme_id": "557", "create_time": 99999999999999,
        "aweme_type": 0, "duration": 1,
        "video": {"duration": 1, "play_addr": {"url_list": ["https://s"]}},
    }
    w = parse_aweme(aweme)
    assert w.create_time == ""


# ----------------------------------------------------------------------
# WorkRef / CreatorCollection 契约
# ----------------------------------------------------------------------

def test_workref_to_dict_matches_contract():
    """to_dict 只输出 PLAN 2.1 契约里的字段，不带内部辅助字段"""
    w = WorkRef(
        aweme_id="1", url="u", kind="video", title="t", cover="c",
        author_sec_uid="s", author_name="n", create_time="ct",
        duration_ms=9999, image_count=3, is_top=1,
    )
    d = w.to_dict()
    assert set(d) == {
        "aweme_id", "url", "kind", "title", "cover",
        "author_sec_uid", "author_name", "create_time",
    }
    assert "duration_ms" not in d


def test_collection_default_status():
    c = CreatorCollection()
    assert c.status == "collecting"
    assert c.complete is False
    assert c.works == []
    assert c.pages == []


def test_collection_to_dict_without_works():
    c = CreatorCollection(sec_uid="s", collected_count=2)
    d = c.to_dict(with_works=False)
    assert "works" not in d
    assert d["sec_uid"] == "s"
    assert d["collected_count"] == 2
    # 诊断字段 pages 不进契约
    assert "pages" not in d


def test_collection_to_dict_with_works():
    c = CreatorCollection(sec_uid="s")
    c.works = [WorkRef(aweme_id="1"), WorkRef(aweme_id="2")]
    c.collected_count = 2
    d = c.to_dict()
    assert len(d["works"]) == 2
    assert d["works"][0]["aweme_id"] == "1"


# ----------------------------------------------------------------------
# _extract_cursor
# ----------------------------------------------------------------------

def test_extract_cursor_present():
    url = "https://www.douyin.com/aweme/v1/web/aweme/post/?aid=6383&max_cursor=1763017004000&count=18"
    assert _extract_cursor(url) == "1763017004000"


def test_extract_cursor_zero():
    url = "https://x/aweme/post/?max_cursor=0&count=18"
    assert _extract_cursor(url) == "0"


def test_extract_cursor_absent():
    assert _extract_cursor("https://x/aweme/post/?count=18") == ""
    assert _extract_cursor("") == ""


# ----------------------------------------------------------------------
# 实况判定（2026-12-03 实测补充）
# 真实数据：14 个有图作品里「带 video 子对象」的正好 6 个，
# 且 6/6 都有真实播放地址 + 时长；另 8 个 play_url 空、duration None。
# 首张图字段含官方标记 live_photo_type。
# ----------------------------------------------------------------------

def test_classify_live_by_official_field():
    """官方 live_photo_type 字段优先"""
    aweme = {
        "aweme_id": "1", "aweme_type": 68, "media_type": 2,
        "images": [{"url_list": ["https://a"], "live_photo_type": 1}],
    }
    assert classify_kind(aweme) == "live_photo"


def test_classify_live_by_real_play_url():
    """没有 live_photo_type，但 image.video.play_addr 有真地址 -> 实况"""
    aweme = {
        "aweme_id": "2", "aweme_type": 68, "media_type": 2,
        "images": [{
            "url_list": ["https://a"],
            "video": {"play_addr": {"url_list": ["https://v1", "https://v2"]},
                      "duration": 1800},
        }],
    }
    assert classify_kind(aweme) == "live_photo"


def test_empty_video_object_is_not_live():
    """空 video 子对象不能判实况（实测另 8 个图文作品就是这种形态）"""
    aweme = {
        "aweme_id": "3", "aweme_type": 68, "media_type": 2,
        "images": [{"url_list": ["https://a"], "video": {}}],
    }
    assert classify_kind(aweme) == "note"


def test_video_without_play_url_is_not_live():
    """有 video 对象但 play_addr 为空列表 -> 仍是 note"""
    aweme = {
        "aweme_id": "4", "aweme_type": 68, "media_type": 2,
        "images": [{"url_list": ["https://a"],
                    "video": {"play_addr": {"url_list": []}}}],
    }
    assert classify_kind(aweme) == "note"


def test_multi_image_only_one_live_is_live():
    """多图里只要有一张是实况，整个作品按实况处理"""
    aweme = {
        "aweme_id": "5", "aweme_type": 68, "media_type": 42,
        "images": [
            {"url_list": ["https://a"]},
            {"url_list": ["https://b"],
             "video": {"play_addr": {"url_list": ["https://v"]}}},
        ],
    }
    assert classify_kind(aweme) == "live_photo"
