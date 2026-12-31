# -*- coding: utf-8 -*-
"""回归：进入「设置 → 账号登录」时要刷新四个平台登录态，且不能在 document
上挂全局 click 监听 —— 那样点击页内任何元素都会重复打登录状态接口
（抖音还会实时调浏览器验证，表现为点抖音就重新检查）。

由 app.js 在真正切到设置页/账号登录分类时派发 dk:account-login-shown，
四个登录 js 监听同一事件。"""
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "downloadkit" / "static"


def _js(name: str) -> str:
    return (STATIC / "js" / name).read_text(encoding="utf-8")


def test_app_dispatches_account_login_shown():
    app = _js("app.js")
    assert "dk:account-login-shown" in app
    assert "function notifyAccountLoginShown()" in app
    assert "if (section === 'account') notifyAccountLoginShown();" in app
    assert "activeSection.dataset.settingsSection === 'account'" in app


def test_all_login_js_refresh_on_account_event():
    for name in ("douyin-login.js", "bilibili-login.js",
                 "netease-login.js", "kugou-login.js"):
        js = _js(name)
        assert "document.addEventListener('dk:account-login-shown'" in js, name
        assert "setTimeout(refresh, 200)" in js, name
        # 不能在 document 上挂 click 监听触发刷新
        assert "closest('[data-settings-section=\"account\"]')" not in js, name
        assert "closest('[data-tab=\"settings\"]')" not in js, name
