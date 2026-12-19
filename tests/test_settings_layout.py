"""2026-12-19 设置页结构重做的静态钉死。

四个契约，防回潮到「不像成熟软件」的旧布局：
1. 内容区收窄居中（.settings-layout 两列 + justify-content:center + 内容列封顶）
2. 分区标题去重（.settings-view-head 隐藏，顶栏「设置」+ 左导航为唯一层级）
3. 操作条贴底（.settings-content flex column + .settings-actions margin-top:auto）
4. 账号页状态胶囊右对齐（.login-status margin-left:auto）
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS = (ROOT / "downloadkit" / "static" / "css" / "main.css").read_text(encoding="utf-8")


def _block(selector):
    # 取选择器第一条规则块（到第一个 }）
    i = CSS.index(selector)
    j = CSS.index("}", i)
    return CSS[i:j]


def test_settings_content_centered():
    """内容区收窄居中成稳定一栏，不再飘在左上"""
    block = _block(".settings-layout {")
    assert "minmax(0, 820px)" in block, "内容列没封顶 820px"
    assert "justify-content: center" in block, "设置布局没居中"


def test_settings_view_head_hidden():
    """内容区重复大标题隐藏（顶栏+左导航已是分区层级）"""
    block = _block(".settings-view-head {")
    assert "display: none" in block, "分区大标题又显示回来了"


def test_actions_pinned_bottom():
    """操作条用 flex column + margin-top:auto 贴底"""
    content = _block(".settings-content {")
    assert "flex-direction: column" in content, "内容列没设纵向 flex"
    assert "min-height: calc(100vh" in content, "内容列没撑满视口"
    actions = _block(".settings-actions {")
    assert "margin-top: auto" in actions, "操作条没用 margin-top:auto 贴底"


def test_login_status_aligned_right():
    """账号页状态胶囊右对齐成一列"""
    block = _block(".login-status {")
    assert "margin-left: auto" in block, "状态胶囊没右对齐"
