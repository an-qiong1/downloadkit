"""2026-12-19 文件页改平铺按时间排序的静态钉死。

需求：软件「下载→已完成」列表不要按创作者分组，改成全部文件平铺、
按下载时间(mtime)全局倒序。磁盘上的作者目录保留（资源管理器里照常分类）。
之前是 12-19 加的按作者分组折叠，这次回退为平铺。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

JS = (STATIC / "js" / "files.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")


def test_files_sorted_globally_newest_first():
    """前端自己按 time 全局倒序（后端是分段拼的，不能依赖其顺序）"""
    assert "state.files.slice().sort(" in JS, "没有对文件做副本排序"
    block = JS.split("state.files.slice().sort(")[1].split("});")[0]
    assert "(b.time || 0) - (a.time || 0)" in block, "不是按 time 倒序"


def test_no_author_grouping():
    """分组逻辑彻底删除"""
    for token in ("fileAuthor", "_fileGroupCollapsed", "file-group", "groupNames",
                  "按作者目录分组"):
        assert token not in JS, f"files.js 还留着分组痕迹：{token}"
    import re
    css_no_comment = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert "fileAuthor" not in css_no_comment
    assert ".file-group" not in css_no_comment, "main.css 还留着 .file-group 死样式"


def test_all_rows_navigable():
    """方向键/回车取行用全局 .file-row（无隐藏组要排除）"""
    assert "$$('.file-row')" in JS, "方向键导航没用全局 .file-row"
    assert "$$('.file-row', listEl)" in JS, "行选中绑定没用列表容器内的 .file-row"


def test_author_shown_as_meta_not_group():
    """作者目录名仍显示在行的 meta 里（知道属于谁，但不分组）"""
    block = JS.split("作者目录显示在文件名下方")[1].split("html +=")[0]
    assert "parts[0]" in block, "没显示作者目录名"


def test_files_stamp_bumped():
    i = HTML.index("js/files.js?v=")
    tail = HTML[i + len("js/files.js?v="):]
    ver = tail.split('"')[0]
    assert ver >= "20261219b", f"files.js 缓存戳没升：{ver}"
