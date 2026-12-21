# -*- coding: utf-8 -*-
"""作者改名不新建目录 + 订阅只显示网名（2026-12-19）

1. resolve_author_root_smart 按 sec_uid 认领历史目录：作者改名后仍落旧目录，
   不新建「阿延/」造成同一作者两个目录分裂。
2. 认领失败（新作者/索引异常）时优雅回退到按昵称算，不阻断下载。
3. 抓取昵称的 JS 不取 document.title —— 「王真乐的抖音 - 抖音」那种
   title 名（备注/认证名）不能污染订阅昵称，只认 DOM 里的真实网名。
"""
from __future__ import annotations

from pathlib import Path

import downloadkit.batch_adapter as ba
from downloadkit.work_index import ST_DONE, WorkIndex

SEC = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
ROOT = Path(__file__).resolve().parent.parent


def _seed_index(tmp_path: Path, sec_uid: str, author_dir: str) -> WorkIndex:
    """造一个临时作品索引：该作者有一条 done 记录，落在 <root>/<author_dir>/videos/x.mp4"""
    wi = WorkIndex(db_path=tmp_path / "work_index.db")
    wi.reserve("aweme_1", kind="video", title="t", author_sec_uid=sec_uid)
    wi.mark_done("aweme_1", [str(tmp_path / author_dir / "videos" / "x.mp4")], "task_1")
    return wi


def test_smart_reclaims_old_dir_on_rename(monkeypatch, tmp_path):
    """已有作品落「王真乐」，即使 now 昵称改成「阿延」，仍落「王真乐」"""
    monkeypatch.setattr(ba, "get_download_dir", lambda: tmp_path)
    wi = _seed_index(tmp_path, SEC, "王真乐")
    monkeypatch.setattr("downloadkit.work_index.get_work_index", lambda: wi)

    got = ba.resolve_author_root_smart(SEC, "阿延")
    assert got == tmp_path / "王真乐", f"改名后应认领旧目录，实际 {got}"
    assert not (tmp_path / "阿延").exists()


def test_smart_new_author_uses_nickname(monkeypatch, tmp_path):
    """索引里没有的新作者，按昵称算目录（认领失败优雅回退）"""
    monkeypatch.setattr(ba, "get_download_dir", lambda: tmp_path)
    wi = WorkIndex(db_path=tmp_path / "empty.db")
    monkeypatch.setattr("downloadkit.work_index.get_work_index", lambda: wi)

    got = ba.resolve_author_root_smart("brand_new_sec", "新作者")
    assert got == tmp_path / "新作者"


def test_find_claimed_skips_category_dirs(monkeypatch, tmp_path):
    """扁平旧布局（videos/x.mp4）不算作者目录，认领返回空"""
    monkeypatch.setattr(ba, "get_download_dir", lambda: tmp_path)
    wi = WorkIndex(db_path=tmp_path / "flat.db")
    wi.reserve("aweme_2", kind="video", title="t", author_sec_uid="sec_flat")
    wi.mark_done("aweme_2", [str(tmp_path / "videos" / "x.mp4")], "task_2")
    monkeypatch.setattr("downloadkit.work_index.get_work_index", lambda: wi)
    assert ba.find_claimed_author_dir("sec_flat") == ""


def test_creator_meta_js_never_uses_document_title():
    """抓取昵称的 JS 不取 document.title，避免把「王真乐的抖音」当网名"""
    src = (ROOT / "downloadkit" / "douyin_browser" / "_browser.py").read_text(encoding="utf-8")
    # 定位函数定义（async def _extract_creator_meta），不是调用处
    start = src.index("async def _extract_creator_meta")
    block = src[start:start + 3500]
    assert "document.title" not in block, "抓取昵称时用了 document.title（会抓到备注名）"
    # 确认它锚定的是真实昵称 DOM 节点
    assert 'data-e2e="user-detail-nickname"' in block


def test_fetch_creator_prefers_work_author_alt():
    """fetch_creator 以作品封面 alt 的作者名覆盖头部 DOM 昵称（防备注名）。"""
    src = (ROOT / "downloadkit" / "douyin_browser" / "_browser.py").read_text(encoding="utf-8")
    start = src.index("async def fetch_creator")
    block = src[start:start + 9000]
    assert "img[alt]" in block, "作品作者名兜底逻辑不见了"
    assert "work_author or nickname" in block, "作品作者名没有优先于 DOM 昵称"
