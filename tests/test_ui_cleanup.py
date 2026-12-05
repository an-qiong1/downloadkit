"""UI 清理：失败任务加删除按钮 + 影视解析 tab 移除。

  1. 失败任务原来只有「重试」，现在加「删除记录」（复用 dismiss 端点）。
  2. 影视解析 tab 移除（与资源解析重复、懒得维护）——删导航/panel/
     MOVIE_TARGET/标题映射/CSS；书签与探测代码因与选集共用而保留，
     用隐藏占位防止加载时 null.addEventListener 崩溃。
  3. 后端 bookmarks/sniff/episodes 能力保留（资源页选集与深度嗅探还要用）。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
QUEUE = (STATIC / "js" / "queue.js").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
RES = (STATIC / "js" / "resource.js").read_text(encoding="utf-8")
UTILS = (STATIC / "js" / "utils.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")


def test_failed_task_has_remove_button():
    # 外部执行（插件/agent 链路）的任务没有本队列的 download_func，重试点了
    # 只会报「无法重试」，所以失败行只在非外部任务时给重试，删除始终保留。
    assert "task.external ? ['remove'] : ['retry', 'remove']" in QUEUE, \
        "失败任务没加删除按钮"
    assert "remove: ['trash-2'" in QUEUE, "没定义删除按钮图标"
    assert "action === 'remove'" in QUEUE
    assert "'/dismiss'" in QUEUE or "/dismiss" in QUEUE, "删除没复用 dismiss 端点"
    assert "删除这条失败记录" in QUEUE


def test_movie_tab_removed_everywhere():
    assert 'data-tab="movie"' not in HTML
    assert 'id="panel-movie"' not in HTML
    assert 'id="movie-input"' not in HTML
    assert "MOVIE_TARGET" not in RES
    assert "bindParseInput(MOVIE_TARGET)" not in RES
    assert "'movie': '影视解析'" not in UTILS
    assert ".movie-section-divider" not in CSS


def test_shared_probe_kept_with_guarded_placeholders():
    """探测/书签代码保留（选集共用），但用隐藏占位防 null 崩溃"""
    assert "function startProbe(" in RES, "共用的探测函数被误删"
    assert "bookmark-pick" in RES, "书签代码还在"
    assert "document.getElementById(id)" in RES, "缺缺失元素的占位保护"


def test_backend_bookmark_apis_kept():
    """后端书签/选集 API 是通用能力，不能随 UI 一起删"""
    server = (ROOT / "server.py").read_text(encoding="utf-8")
    assert "/api/bookmarks/import" in server
    assert "/api/bookmarks/probe" in server
