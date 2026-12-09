"""UI 清理：失败任务加删除按钮 + 影视解析 tab 移除。

  1. 失败任务原来只有「重试」，现在加「删除记录」（复用 dismiss 端点）。
  2. 影视解析 tab 移除（与资源解析重复、懒得维护）——删导航/panel/
     MOVIE_TARGET/标题映射/CSS。书签与探测代码当初因「与选集弹窗共用
     startProbe」而保留 + 隐藏占位防崩；选集弹窗 2026-12-07 也删了，
     共用方消失、前端无任何入口，于是整块移除（含 GHOST 占位 hack）。
  3. 后端 bookmarks/sniff/episodes 能力保留（独立 CLI/接口能力）。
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


def test_shared_probe_removed_from_frontend():
    """书签/批量探测前端死代码已清理（2026-12-07）

    当初保留的理由是「与资源页选集弹窗共用 startProbe」；选集弹窗已删，
    共用方消失，且影视解析 tab 早已没有入口 —— 整块移除（含 GHOST
    占位 hack）。后端 bookmarks API 保留，见 test_backend_bookmark_apis_kept。
    """
    assert "function startProbe(" not in RES, "探测死代码又回来了"
    assert "GHOST_IDS" not in RES, "GHOST 占位 hack 又回来了"
    assert "bookmark-pick" not in RES, "书签前端代码又回来了"


def test_backend_bookmark_apis_kept():
    """后端书签/选集 API 是通用能力，不能随 UI 一起删"""
    # 视频/书签域已拆到 downloadkit/routes/video.py（server.py 拆分轮）
    server = (ROOT / "server.py").read_text(encoding="utf-8")
    video = (ROOT / "downloadkit" / "routes" / "video.py").read_text(encoding="utf-8")
    assert "/api/bookmarks/import" in video
    assert "/api/bookmarks/probe" in video
    assert "video_router" in server, "server 未挂载 video 路由"
