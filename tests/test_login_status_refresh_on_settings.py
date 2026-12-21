# -*- coding: utf-8 -*-
"""回归：M1-M4 改版删掉了「切到设置页/账号登录分类时刷新登录态」的监听，
长开程序会在别处登录失效后仍显示过期的「已登录」。两个登录 js 都要有。"""
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "downloadkit" / "static"


def _js(name: str) -> str:
    return (STATIC / "js" / name).read_text(encoding="utf-8")


def test_douyin_login_refreshes_on_settings_tab():
    js = _js("douyin-login.js")
    assert 'data-tab="settings"' in js
    assert 'data-settings-section="account"' in js
    assert "setTimeout(refresh, 200)" in js


def test_bilibili_login_refreshes_on_settings_tab():
    js = _js("bilibili-login.js")
    assert 'data-tab="settings"' in js
    assert 'data-settings-section="account"' in js
    assert "setTimeout(refresh, 200)" in js
