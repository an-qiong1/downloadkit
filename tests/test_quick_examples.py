"""2026-12-19 B1/B2/B3 打磨批次的静态钉死。

防三种回潮：
1. **首屏示例引导**（B1）—— 音乐/资源页首屏只有输入框，新用户不知道能干嘛。
   两页各有 #*-examples 容器 + 可点 .quick-chip，点填入例子，各 JS 有绑定。
2. **失败胶囊整段换行**（B2）—— 账号页登录失败文案（如「检查失败: 无法连接后端」）
   在窄屏常很长，旧样式单行省略看不全；.login-status.is-error 改整段换行不截断。
3. **资源页规则不重复**（B3）—— 旧 .resource-hint 灰字与 placeholder 都在讲
   「多行每行一个链接」，删掉灰字，多行规则并入引导区 .quick-examples-tip。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

HTML = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
MUSIC = (STATIC / "js" / "music.js").read_text(encoding="utf-8")
RESOURCE = (STATIC / "js" / "resource.js").read_text(encoding="utf-8")


def test_music_page_has_no_examples():
    """音乐页不再放「试试」示例 chip"""
    assert 'id="music-examples"' not in HTML, "音乐页示例容器应已移除"


def test_resource_page_has_no_examples_keeps_tip():
    """资源页不再放「试试」示例 chip，但保留「每行一个链接」提示"""
    assert 'class="quick-chip"' not in HTML, "示例 chip 应已全部移除"
    block = HTML.split('id="resource-examples"')[1].split("</div>")[0]
    assert "quick-examples-tip" in block, "引导区缺多行规则提示"


def test_example_chips_not_bound():
    """示例 chip 移除后，两个 JS 不再绑定 chip 点击"""
    assert "#music-examples .quick-chip" not in MUSIC, "music.js 仍绑示例 chip"
    assert "#resource-examples .quick-chip" not in RESOURCE, "resource.js 仍绑示例 chip"


def test_resource_hint_removed_rule_merged():
    """B3：旧的重复灰字删掉，多行规则并入引导区"""
    assert 'class="resource-hint"' not in HTML, "resource-hint 重复灰字还在"
    block = HTML.split('id="resource-examples"')[1].split("</div>")[0]
    assert "quick-examples-tip" in block, "引导区缺多行规则提示"
    assert "批量" in block, "引导区没讲批量"


def test_login_status_error_wraps():
    """B2：失败胶囊整段换行，不单行省略"""
    block = CSS.split(".login-status.is-error {")[1].split("}")[0]
    assert "white-space: normal" in block, "失败胶囊还是不换行"
    assert "overflow-wrap: anywhere" in block, "失败胶囊长词不折行"
    assert "text-overflow: clip" in block, "失败胶囊还带省略号"


def test_quick_chip_styles_present():
    """示例 chip 样式存在，触控区达标，颜色走 token"""
    for cls in (".quick-examples", ".quick-chip", ".quick-examples-label", ".quick-examples-tip"):
        assert cls in CSS, f"main.css 缺 {cls}"
    block = CSS.split(".quick-chip {")[1].split("}")[0]
    assert "min-height: 32px" in block, "示例 chip 触控区小于 32px"
    assert "var(--md-" in block, "示例 chip 颜色没走 token"
