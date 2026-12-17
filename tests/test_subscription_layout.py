from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "js" / "subscriptions.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")


def test_advanced_subscription_settings_start_collapsed():
    assert '<details class="sub-poller-settings">' in HTML
    assert '<details class="strategy-card" id="sub-check-strategy">' in HTML
    assert 'id="sub-poller-options"' in HTML
    assert 'id="strat-download"' in HTML
    assert 'id="sub-poller-toggle"' in HTML


def test_creator_search_and_status_filters_are_live():
    assert 'id="sub-search"' in HTML
    assert 'data-sub-filter="enabled"' in HTML
    assert 'data-sub-filter="paused"' in HTML
    assert "function applyCreatorFilters()" in JS
    assert "search.addEventListener('input', applyCreatorFilters)" in JS
    assert "filterGroup.addEventListener('click'" in JS
    assert "data-enabled=\"' + (c.enabled ? '1' : '0')" in JS


def test_creator_actions_remain_available_from_compact_menu():
    for action in ("check", "toggle", "detail", "remove", "refresh"):
        assert f'data-act="{action}"' in JS
    assert 'class="sub-more-menu"' in JS


def test_subscription_layout_uses_md3_tokens_and_mobile_breakpoints():
    for token in ("--md-surface-container-lowest", "--md-outline-variant", "--md-primary", "--md-shape-md", "--md-elevation-1"):
        assert f"var({token})" in CSS
    assert "@media(max-width:720px)" in CSS
    assert "@media(max-width:420px)" in CSS


def test_narrow_settings_nav_is_fully_visible_grid():
    """2026-12-17 真机：390 宽横向滚动把最右「关于」截一半。改等分网格，
    900 以下四项一排、520 以下两列两行，不横滚、每项达到触控高度。"""
    m = __import__("re").search(r"@media \(max-width: 900px\) \{(.*?)\n\}", CSS, __import__("re").S)
    assert m, "缺 900px 设置布局媒体查询"
    block = m.group(1)
    assert "grid-template-columns: repeat(4, minmax(0, 1fr))" in block
    assert "overflow-x: auto" not in block.replace(" ", "")
    assert "min-height: var(--md-touch-target)" in block
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in CSS


def test_subscription_failure_status_wraps_instead_of_truncating():
    """失败原因是用户要读的内容：整段可换行且有 title，普通加载态仍单行省略。"""
    failed = CSS.split(".sub-meta-status.is-error {", 1)[1].split("}", 1)[0]
    assert "white-space: normal" in failed
    assert "overflow: visible" in failed
    assert "overflow-wrap: anywhere" in failed
    base = CSS.split("\n.sub-meta-status {", 1)[1].split("}", 1)[0]
    assert "text-overflow: ellipsis" in base
    assert "title=\"' + escAttr(t) + '\"" in JS
