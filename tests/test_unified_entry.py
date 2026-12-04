"""M3 统一入口：一个输入框智能分流到音乐/资源链路。

守四条：
  1. DOM 骨架存在（统一输入框 + 分流提示 + 分类下载分隔线），且位于
     默认首页 panel-music 顶部（不占侧边栏，避免破坏 6 项导航测试）。
  2. 分流逻辑 classify 覆盖五类：歌曲搜索/单曲/歌单/视频批量，且复用
     music.js 与 resource.js 的既有函数（不重写解析链路）。
  3. 分流后切 tab + 填入目标输入框 + 触发既有 handler，全链路复用。
  4. unified.js 被 index.html 引入，且 JS 语法/引用 id 完整。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
UNIFIED = (STATIC / "js" / "unified.js").read_text(encoding="utf-8")
MUSIC = (STATIC / "js" / "music.js").read_text(encoding="utf-8")
RESOURCE = (STATIC / "js" / "resource.js").read_text(encoding="utf-8")


def test_unified_dom_in_default_panel_top():
    """统一入口在默认首页顶部，不新增侧边栏项"""
    for id_ in ("unified-entry", "unified-input", "unified-clear",
                "unified-btn", "unified-status", "unified-hint"):
        assert f'id="{id_}"' in HTML, f"缺统一入口元素 #{id_}"
    # 必须位于 panel-music 内、且在其搜索框之前（顶部主入口）
    pm = HTML.index('id="panel-music"')
    ue = HTML.index('id="unified-entry"')
    search = HTML.index('class="search-section"', pm)
    assert pm < ue < search, "统一入口不在音乐面板顶部"
    # 不新增第 7 个侧边栏 tab
    assert 'data-tab="unified"' not in HTML


def test_unified_reuses_existing_handlers():
    """分流触发的是既有 handler，不自己重写解析"""
    assert "handleMusicInput()" in UNIFIED, "歌曲/歌单没复用音乐链路"
    assert "handleResourceInput(RESOURCE_TARGET)" in UNIFIED, "视频没复用资源链路"
    # 调用的是 music.js/resource.js 里真实存在的函数
    assert "function handleMusicInput()" in MUSIC
    assert "function handleResourceInput(tgt)" in RESOURCE
    assert "function isPlaylistUrl(text)" in MUSIC
    assert "function isSingleSongUrl(text)" in MUSIC
    assert "function detectPlatform(url)" in RESOURCE
    assert "function extractUrl(text)" in MUSIC


def test_classify_covers_all_five_kinds():
    assert "function classify(text)" in UNIFIED
    for kind in ("song-search", "song", "playlist", "video", "batch"):
        assert f"'{kind}'" in UNIFIED or f'"{kind}"' in UNIFIED, f"分流缺 {kind} 类"


def test_switch_tab_and_fill_target_input():
    """分流后：切 tab + 填目标输入框 + 触发 handler"""
    assert "window.__switchTab(info.target)" in UNIFIED, "没有切到目标面板"
    assert "$('#music-input').value" in UNIFIED, "没把内容填进音乐输入框"
    assert "$('#resource-input').value" in UNIFIED, "没把内容填进资源输入框"
    # app.js 确实透出了 __switchTab
    APP = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    assert "window.__switchTab = switchTab" in APP


def test_unified_script_loaded():
    assert "js/unified.js" in HTML, "index.html 没引入 unified.js"
    assert "id=\"unified-entry\"" in HTML


def test_unified_css_styled():
    CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
    assert ".unified-entry" in CSS, "统一入口没样式"
    assert ".unified-divider" in CSS, "分类下载分隔线没样式"
