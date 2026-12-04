"""统一入口（聚合进音乐页单框）：识别输入类型，分流到音乐/资源链路。

本轮 UI 调整：删掉独立聚合框，能力并入音乐页已有的搜索框（一个页面
只留一个框）。守五条：
  1. 没有独立聚合框，音乐页只有 #music-input 一个主入口，且 placeholder
     表达「歌名/链接都能贴」。
  2. 分流函数 unifyVideoRedirect 由 music.js 的 handleMusicInput 开头调用，
     返回 true=已接管（视频链接跳资源页），false=继续音乐链路。
  3. 音乐链接（单曲/歌单）/歌名不接管，交给 music.js 原逻辑。
  4. 多行 / http(s) 非音乐链接 → 跳资源页（批量 / 视频解析）。
  5. Logo 图标放大到 26px 透明底黑线条；unified.js 仍被引入。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
UNIFIED = (STATIC / "js" / "unified.js").read_text(encoding="utf-8")
MUSIC = (STATIC / "js" / "music.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")


def test_no_separate_unified_box():
    """独立聚合框已删，音乐页只有一个搜索框"""
    assert 'id="unified-entry"' not in HTML, "独立聚合框没删干净"
    assert 'id="unified-input"' not in HTML, "独立输入框没删干净"
    assert "unified-divider" not in HTML, "「或按分类下载」分隔线还在"
    assert 'id="music-input"' in HTML, "音乐页主输入框丢了"
    # placeholder 表达「歌名 + 链接都能贴」
    mi = HTML.split('id="music-input"')[1].split(">")[0]
    assert "歌名" in mi and "链接" in mi


def test_unify_redirect_called_by_music_handler():
    assert "window.unifyVideoRedirect = unifyVideoRedirect" in UNIFIED
    # music.js 的 handleMusicInput 开头必须调用它
    body = MUSIC.split("function handleMusicInput()")[1].split("\n  }")[0]
    assert "window.unifyVideoRedirect" in body, "音乐入口没接入统一分流"
    assert "return;" in body, "已接管时没 return，会重复处理"


def test_classify_routes_correctly():
    assert "function unifyVideoRedirect()" in UNIFIED
    # 音乐链接不接管
    assert "isPlaylistUrl(url)" in UNIFIED and "return false" in UNIFIED
    assert "isSingleSongUrl(url)" in UNIFIED
    # 视频链接 / 多行 → 跳资源页
    assert "lines.length > 1" in UNIFIED
    assert "detectPlatform(url)" in UNIFIED
    assert "redirectToResource" in UNIFIED


def test_redirect_reuses_resource_handler():
    assert "window.__switchTab('resource')" in UNIFIED
    assert "handleResourceInput(RESOURCE_TARGET)" in UNIFIED
    assert "$('#resource-input').value" in UNIFIED


def test_logo_icon_enlarged():
    assert "app-logo-icon" in HTML, "logo 没加可辨识 class"
    assert ".app-logo-icon" in CSS
    block = CSS.split(".app-logo-icon {")[1].split("}")[0]
    assert "width: 26px" in block and "height: 26px" in block, "logo 图标还是太小"
    assert "background: transparent" in block, "logo 不是透明底"
    assert "stroke: var(--text-primary)" in block, "logo 不是黑线条"


def test_unified_script_still_loaded():
    assert "js/unified.js" in HTML, "unified.js 没引入"
