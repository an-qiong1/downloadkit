# -*- coding: utf-8 -*-
"""batch_adapter 测试 —— 不联网、不真下载。

重点：
  · 作者目录名的安全性（路径穿越、非法字符、超长、空值）
  · download_one 是否按 aweme_id 重新解析（不能用过期临时地址）
  · 参数是否正确透传
"""
from __future__ import annotations

from pathlib import Path

import pytest

from downloadkit.batch_adapter import (
    MAX_AUTHOR_DIR_LEN,
    make_download_one,
    resolve_author_dir,
    safe_author_dir,
)
from downloadkit.creator_collector import WorkRef


def mk(aid="A1", url="", kind="video"):
    return WorkRef(aweme_id=aid, url=url, kind=kind, title="t")


# ----------------------------------------------------------------------
# safe_author_dir 安全性（这是防路径穿越的关键）
# ----------------------------------------------------------------------

def test_normal_nickname():
    assert safe_author_dir("阿延") == "阿延"


def test_empty_nickname_falls_back_to_sec_uid():
    r = safe_author_dir("", "MS4wLjABAAAAxyz")
    assert r.startswith("author_")
    assert "MS4wLjABAAAA" in r


def test_whitespace_nickname_falls_back():
    assert safe_author_dir("   ", "SEC123").startswith("author_")


def test_no_sec_uid_no_nickname():
    assert safe_author_dir("", "") == "unknown_author"


def test_literal_unknown_treated_as_empty():
    """字面 "unknown" 是 sanitize_filename 的空值哨兵，要当空处理"""
    assert safe_author_dir("unknown", "SEC9").startswith("author_")


def test_dotdot_blocked():
    """路径穿越必须挡住"""
    r = safe_author_dir("..", "SEC")
    assert r != ".."
    assert ".." not in r or r == "unknown_author"


def test_relative_traversal_blocked():
    r = safe_author_dir("../../etc", "SEC")
    assert "/" not in r
    assert "\\" not in r


def test_absolute_path_blocked():
    r = safe_author_dir("C:\\Windows", "SEC")
    assert ":" not in r
    assert "\\" not in r


def test_slash_blocked():
    r = safe_author_dir("a/b/c", "SEC")
    assert "/" not in r


def test_illegal_chars_replaced():
    r = safe_author_dir('作者:test<>|?*', "SEC")
    for ch in ':*?"<>|':
        assert ch not in r


def test_trailing_dot_stripped():
    """Windows 目录名不能以点结尾"""
    r = safe_author_dir(".hidden.", "SEC")
    assert not r.endswith(".")


def test_trailing_space_stripped():
    r = safe_author_dir("name   ", "SEC")
    assert r == r.strip()


def test_long_nickname_truncated():
    r = safe_author_dir("x" * 200, "SEC")
    assert len(r) <= MAX_AUTHOR_DIR_LEN


def test_result_never_empty():
    for nick in ("", " ", "..", ".", "///", "unknown"):
        assert safe_author_dir(nick, "SEC")


# ----------------------------------------------------------------------
# resolve_author_dir
# ----------------------------------------------------------------------

def test_resolve_joins_base(tmp_path):
    p = resolve_author_dir(tmp_path, "阿延")
    assert p.parent == tmp_path
    assert p.name == "阿延"


def test_resolve_same_author_same_dir(tmp_path):
    """同一作者两次算出的目录必须一致，否则会重复下载"""
    a = resolve_author_dir(tmp_path, "阿延", "SEC1")
    b = resolve_author_dir(tmp_path, "阿延", "SEC1")
    assert a == b


# ----------------------------------------------------------------------
# make_download_one
# ----------------------------------------------------------------------

async def test_download_one_uses_work_url():
    """必须用 work.url 解析；url 为空时按 aweme_id 拼"""
    calls = []

    async def fake_fetch(url):
        calls.append(url)
        return {"content": "x"}

    async def fake_dl(content, out, **kw):
        return [Path("/x/a.mp4")]

    fn = make_download_one("/tmp/out",
                           fetch_content_fn=fake_fetch,
                           download_content_fn=fake_dl)
    await fn(mk("A1", url="https://www.douyin.com/video/A1"), "t1")
    assert calls == ["https://www.douyin.com/video/A1"]


async def test_download_one_builds_url_when_missing():
    calls = []

    async def fake_fetch(url):
        calls.append(url)
        return {}

    async def fake_dl(content, out, **kw):
        return []

    fn = make_download_one(fetch_content_fn=fake_fetch,
                           download_content_fn=fake_dl)
    await fn(mk("A9", url=""), "t1")
    assert calls == ["https://www.douyin.com/video/A9"]


async def test_download_one_reparses_every_call():
    """每次都要重新解析（临时地址会过期，不能复用）"""
    n = []

    async def fake_fetch(url):
        n.append(url)
        return {}

    async def fake_dl(content, out, **kw):
        return []

    fn = make_download_one(fetch_content_fn=fake_fetch,
                           download_content_fn=fake_dl)
    await fn(mk("A1"), "t1")
    await fn(mk("A1"), "t2")
    assert len(n) == 2


async def test_download_one_passes_options():
    seen = {}

    async def fake_fetch(url):
        return {}

    async def fake_dl(content, out, **kw):
        seen.update(kw)
        seen["out"] = out
        return []

    fn = make_download_one(
        "/base/author",
        merge_motion_photo=False,
        apple_live_photo=True,
        rename_strategy="skip",
        fetch_content_fn=fake_fetch,
        download_content_fn=fake_dl,
    )
    await fn(mk("A1"), "TASK1")
    assert seen["out"] == "/base/author"
    assert seen["merge_motion_photo"] is False
    assert seen["apple_live_photo"] is True
    assert seen["rename_strategy"] == "skip"
    assert seen["task_id"] == "TASK1"


async def test_download_one_returns_paths():
    async def fake_fetch(url):
        return {}

    async def fake_dl(content, out, **kw):
        return [Path("/a.mp4"), Path("/b.jpg")]

    fn = make_download_one(fetch_content_fn=fake_fetch,
                           download_content_fn=fake_dl)
    out = await fn(mk("A1"), "t")
    assert len(out) == 2
    assert all(isinstance(p, Path) for p in out)


async def test_download_one_handles_none_result():
    async def fake_fetch(url):
        return {}

    async def fake_dl(content, out, **kw):
        return None

    fn = make_download_one(fetch_content_fn=fake_fetch,
                           download_content_fn=fake_dl)
    assert await fn(mk("A1"), "t") == []


async def test_download_one_propagates_errors():
    """下载异常要透出，批量层才能记 failed"""
    async def fake_fetch(url):
        raise RuntimeError("风控")

    async def fake_dl(content, out, **kw):
        return []

    fn = make_download_one(fetch_content_fn=fake_fetch,
                           download_content_fn=fake_dl)
    with pytest.raises(RuntimeError):
        await fn(mk("A1"), "t")
