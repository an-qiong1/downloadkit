"""2026-12-19「去拼装感」：一屏只有一个页面标题。

问题：音乐/资源/订阅/收藏页曾同时有顶栏 .page-title（15px）和内容区
.page-head h1（24px），同一个页面名一屏出现两次，是拼装感的主要来源。
下载页没有内容区大标题，看着最顺，故以它为模板：删掉四页内容区大 h1，
顶栏标题从 title-sm 提到 title（18px）成为唯一页面标识。

注意：设置页的 .settings-view-head 是「分区标题」（设置→通用），
收藏页 JS 的 .coll-head-title 是「分区标题」（收藏歌单/账号歌单），
二者都不是页面标题重复，保留。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

HTML = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")


def test_no_duplicate_page_headings_in_static_panels():
    """四个主面板静态 HTML 里不再有 page-head / sub-page-head 的大标题"""
    for panel in ("panel-music", "panel-resource", "panel-collections"):
        start = HTML.index(f'id="{panel}"')
        end = HTML.index('<!-- ', start) if '<!-- ' in HTML[start:] else len(HTML)
        block = HTML[start:start + 600]
        assert "page-head" not in block, f"{panel} 内容区还有 page-head 大标题"
        assert "<h1" not in block, f"{panel} 内容区还有 h1"

    # 订阅页：sub-page-head 删了，sub-stats 作为独立条保留
    assert "sub-page-head" not in HTML, "订阅页 sub-page-head 还在"
    assert 'id="sub-stats" class="sub-stats-bar"' in HTML, "订阅统计条没挂上"


def test_subscription_stats_still_has_check_button_target():
    """删大标题不能丢 #sub-stats 的渲染容器（检查全部更新按钮在里面）"""
    assert 'id="sub-stats"' in HTML
    js = (STATIC / "js" / "subscriptions.js").read_text(encoding="utf-8")
    assert "el('sub-stats')" in js, "subscriptions.js 仍往 #sub-stats 渲染"


def test_toolbar_title_promoted():
    """顶栏标题提到 title 档，作为唯一页面标识"""
    block = CSS.split(".page-title {")[1].split("}")[0]
    assert "var(--md-font-title)" in block, "顶栏标题没提到 title 档"
    # 顶栏标题映射仍在（JS 按 tab 更新）
    utils = (STATIC / "js" / "utils.js").read_text(encoding="utf-8")
    for tab in ("music", "resource", "subscriptions", "downloads", "collections", "settings"):
        assert f"'{tab}':" in utils, f"tabTitles 缺 {tab}"


def test_subscription_stats_bar_spreads():
    """#sub-stats 独立成条后，统计在左、检查按钮在右"""
    block = CSS.split("#sub-stats { display:flex;")[1].split("}")[0]
    assert "justify-content:space-between" in block, "统计条没铺开"
