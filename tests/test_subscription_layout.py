from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "js" / "subscriptions.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "subscriptions.css").read_text(encoding="utf-8")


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
