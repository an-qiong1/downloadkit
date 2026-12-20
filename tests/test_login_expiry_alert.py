"""订阅登录态失效全局预警前端测试。

覆盖范围：
  1. index.html：#sub-login-alert 复用 .status-msg.error / .btn，默认 hidden，
     位于 .content 顶部（跨页可见），修改的 JS 均带合法 ?v= 缓存戳。
  2. app.js：轮询 /api/subscriptions/poller，仅在 needs_login 由 false→true
     时 toast 一次，恢复后隐藏并复位；点击按钮跳「设置 → 账号登录」。
  3. douyin-login.js：仅在 d.status === 'success' 分支刷新全局预警。
  4. subscriptions.js：自动轮询关闭时仍保留 needs_login 警示与扫码入口，
     文案说明扫码成功后会自动重试。
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
APP_JS = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
LOGIN_JS = (STATIC / "js" / "douyin-login.js").read_text(encoding="utf-8")
SUB_JS = (STATIC / "js" / "subscriptions.js").read_text(encoding="utf-8")


def test_global_alert_markup_in_index_html():
    assert 'id="sub-login-alert"' in HTML
    assert 'id="sub-login-alert-text"' in HTML
    assert 'id="sub-login-alert-btn"' in HTML

    m = re.search(r'<div[^>]*id="sub-login-alert"[^>]*>', HTML)
    assert m, "找不到 #sub-login-alert 标签"
    tag = m.group(0)
    assert 'class="status-msg error"' in tag, "应复用 .status-msg.error，不改 main.css"
    assert 'role="alert"' in tag
    assert re.search(r"\bhidden\b", tag), "默认应隐藏，避免启动闪红条"

    content_pos = HTML.find('<div class="content">')
    alert_pos = HTML.find('id="sub-login-alert"')
    music_pos = HTML.find('id="panel-music"')
    assert content_pos < alert_pos < music_pos, "预警条应位于 .content 顶部、各面板之外"


def test_modified_js_cache_stamps():
    for asset in ("app.js", "douyin-login.js", "subscriptions.js"):
        m = re.search(rf"{re.escape(asset)}\?v=([0-9a-z]+)", HTML)
        assert m, f"{asset} 缺少 ?v= 缓存戳"
        stamp = m.group(1)
        assert re.fullmatch(r"\d{8}[a-z]", stamp), (
            f"{asset} 缓存戳格式非法：{stamp!r}"
        )


def test_app_js_wires_poller_alert_and_navigation():
    assert "window.__goToDouyinLogin = goToDouyinLogin" in APP_JS
    assert "window.dkApplySubLoginAlert = applySubLoginAlert" in APP_JS
    assert "window.dkRefreshSubLoginAlert = refreshSubLoginAlert" in APP_JS
    assert "/api/subscriptions/poller" in APP_JS
    assert "visibilitychange" in APP_JS


def test_douyin_login_refreshes_alert_only_on_success():
    poll_body = LOGIN_JS.split("function poll()")[1].split("function renderIdle")[0]
    success_seg = poll_body.split("if (d.status === 'success')")[1].split("} else if")[0]
    assert "window.dkRefreshSubLoginAlert" in success_seg, (
        "扫码成功分支未触发刷新全局预警"
    )
    start_body = LOGIN_JS.split("function startLogin()")[1].split("function cancelLogin")[0]
    already_seg = start_body.split("if (d && d.already_logged)")[1].split("if (!d.ok)")[0]
    assert "window.dkRefreshSubLoginAlert" in already_seg, (
        "already_logged 分支也应立即刷新全局预警"
    )
    for branch in ("timeout", "cancelled", "failed"):
        m = re.search(
            rf"d\.status === '{branch}'\)\s*\{{([^}}]*)\}}",
            poll_body,
        )
        assert m, f"找不到 {branch} 分支"
        assert "dkRefreshSubLoginAlert" not in m.group(1), (
            f"{branch} 分支不应按登录成功刷新重试提示"
        )


def test_subscriptions_js_keeps_warning_when_poller_disabled():
    render_body = SUB_JS.split("function renderPoller(p)")[1].split("function loadPoller()")[0]
    assert "window.dkApplySubLoginAlert(p)" in render_body
    assert "!p.enabled && !p.needs_login" in render_body, (
        "自动轮询关闭且 needs_login=true 时不能隐藏状态条"
    )
    assert "!p.enabled && p.needs_login" in render_body
    assert "自动重试上一轮检查" in render_body
    assert 'data-act="go-login"' in render_body
    assert "window.__goToDouyinLogin" in SUB_JS


def test_app_js_alert_behavior_via_node():
    node = shutil.which("node")
    if not node:
        pytest.skip("node 不可用，跳过前端行为执行测试")

    # 抽取出 initSubLoginAlert IIFE，避免执行 app.js 的其余 DOM 初始化。
    m = re.search(
        r"\(function initSubLoginAlert\(\) \{.*?\n  \}\)\(\);",
        APP_JS,
        re.S,
    )
    assert m, "在 app.js 中找不到 initSubLoginAlert IIFE"
    iife = m.group(0)

    script = f"""
const assert = require('assert');
const alertEl = {{ hidden: true }};
const alertText = {{ textContent: '' }};
const listeners = {{}};
const alertBtn = {{ addEventListener: (ev, fn) => {{ listeners[ev] = fn; }} }};
const toasts = [];
let wentToLogin = 0;
let pollPayload = {{ needs_login: false }};

const window = {{}};
const document = {{
  visibilityState: 'visible',
  getElementById: (id) => {{
    if (id === 'sub-login-alert') return alertEl;
    if (id === 'sub-login-alert-text') return alertText;
    if (id === 'sub-login-alert-btn') return alertBtn;
    return null;
  }},
  addEventListener: () => {{}}
}};
const goToDouyinLogin = () => {{ wentToLogin += 1; }};
const toast = (msg, kind) => {{ toasts.push({{ msg, kind }}); }};
const api = () => Promise.resolve(pollPayload);
const setInterval = () => 1;

{iife}

(async () => {{
  // 初始 false：隐藏、不 toast
  await window.dkRefreshSubLoginAlert();
  assert.strictEqual(alertEl.hidden, true);
  assert.strictEqual(toasts.length, 0);

  // false -> true：显示、toast 一次
  pollPayload = {{ needs_login: true }};
  await window.dkRefreshSubLoginAlert();
  assert.strictEqual(alertEl.hidden, false);
  assert.ok(alertText.textContent.includes('自动重试'));
  assert.strictEqual(toasts.length, 1);

  // 持续 true：不重复 toast
  await window.dkRefreshSubLoginAlert();
  assert.strictEqual(alertEl.hidden, false);
  assert.strictEqual(toasts.length, 1);

  // true -> false：隐藏并复位
  pollPayload = {{ needs_login: false }};
  await window.dkRefreshSubLoginAlert();
  assert.strictEqual(alertEl.hidden, true);

  // 再次失效：重新 toast 一次
  pollPayload = {{ needs_login: true }};
  await window.dkRefreshSubLoginAlert();
  assert.strictEqual(alertEl.hidden, false);
  assert.strictEqual(toasts.length, 2);

  // 点击按钮跳转账号登录
  assert.strictEqual(typeof listeners.click, 'function');
  listeners.click();
  assert.strictEqual(wentToLogin, 1);
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
    res = subprocess.run(
        [node, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert res.returncode == 0, f"Node 测试失败:\nSTDOUT:{res.stdout}\nSTDERR:{res.stderr}"
