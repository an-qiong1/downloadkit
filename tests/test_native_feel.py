"""方案 A「去 Web 味」微调测试（docs/PLAN_NATIVE_FEEL_A.md）。

T1 端口残留清理 / T2 托盘彻底退出 / T3 无边框标题栏 / T4 启动加速。
全部走 monkeypatch，不启动真实服务、不弹真实窗口。
"""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_run():
    spec = importlib.util.spec_from_file_location("dk_run_native", ROOT / "run.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def run_mod():
    return _load_run()


# ======================================================================
# T1 端口残留清理
# ======================================================================


def test_is_own_process_matches_self_only():
    """只认自己人：DownloadKit*.exe 或 python 跑 run.py；别的程序不能误杀。"""
    assert _load_run()._is_own_process("DownloadKit_v0.9.1.exe", r"D:\app\DownloadKit_v0.9.1.exe")
    assert _load_run()._is_own_process("python.exe", r"C:\...\python.exe C:\...\run.py --headless")
    assert not _load_run()._is_own_process("python.exe", r"C:\...\python.exe scripts\dev_preview_server.py")
    assert not _load_run()._is_own_process("nginx.exe", "nginx -g daemon off")
    assert not _load_run()._is_own_process("", "")


class _FakeAddr:
    def __init__(self, port):
        self.port = port


class _FakeConn:
    def __init__(self, pid, port, status="LISTEN"):
        self.pid = pid
        self.status = status
        self.laddr = _FakeAddr(port)


class _FakeProc:
    def __init__(self, pid, name, cmdline="", children=None):
        self.pid = pid
        self._name = name
        self._cmdline = cmdline
        self._children = children or []
        self.killed = False

    def name(self):
        return self._name

    def cmdline(self):
        return [self._cmdline] if self._cmdline else []

    def children(self, recursive=False):
        return list(self._children)

    def kill(self):
        self.killed = True


class _FakePsutil:
    CONN_LISTEN = "LISTEN"

    def __init__(self, conns, procs):
        self._conns = conns
        self._procs = procs

    def net_connections(self, kind="inet"):
        return self._conns

    def Process(self, pid):
        return self._procs[pid]

    def wait_procs(self, procs, timeout=None):
        return procs, []


def test_force_kill_port_kills_own_and_skips_others(run_mod, monkeypatch):
    """占端口的自己人被杀；其他程序的 pid 只记日志不动。"""
    import sys

    child = _FakeProc(901, "DownloadKit.exe")
    me_proc = _FakeProc(900, "DownloadKit_v0.9.1.exe", children=[child])
    other = _FakeProc(777, "nginx.exe", "nginx -g daemon off")
    fake = _FakePsutil(
        [_FakeConn(900, 8765), _FakeConn(777, 8765), _FakeConn(900, 8800)],
        {900: me_proc, 777: other},
    )
    logs = []
    monkeypatch.setitem(sys.modules, "psutil", fake)
    monkeypatch.setattr(run_mod, "log", logs.append)

    killed = run_mod._force_kill_port(8765)

    assert killed == [900]
    assert me_proc.killed and child.killed
    assert not other.killed
    assert any("不处理" in line and "nginx" in line for line in logs), logs


def test_force_kill_port_skips_self_pid(run_mod, monkeypatch):
    """自己进程绝不能被自己杀掉（虽然正常不该出现在监听列表里）。"""
    import os
    import sys

    own = _FakeProc(os.getpid(), "DownloadKit.exe")
    fake = _FakePsutil([_FakeConn(os.getpid(), 8765)], {os.getpid(): own})
    monkeypatch.setitem(sys.modules, "psutil", fake)
    monkeypatch.setattr(run_mod, "log", lambda m: None)

    assert run_mod._force_kill_port(8765) == []
    assert not own.killed


def test_force_kill_port_degrades_without_psutil(run_mod, monkeypatch):
    """没有 psutil 时不抛异常，返回空列表（调用方继续顺延端口）。"""
    import builtins
    import sys

    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "psutil":
            raise ImportError("no psutil")
        return real_import(name, *a, **k)

    monkeypatch.delitem(sys.modules, "psutil", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    monkeypatch.setattr(run_mod, "log", lambda m: None)

    assert run_mod._force_kill_port(8765) == []


def test_psutil_declared_in_desktop_extra():
    """pyproject 的 desktop extra 必须带 psutil，否则打包后兜底直接失效。"""
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    desktop = text.split("desktop = [", 1)[1].split("]", 1)[0]
    assert "psutil" in desktop


# ======================================================================
# T2 托盘「彻底退出」
# ======================================================================


def test_tray_menu_has_quit_item_after_separator():
    """托盘菜单末项必须是「彻底退出」，且在分隔线之后（防误触）。"""
    src = (ROOT / "run.py").read_text(encoding="utf-8")
    body = src.split("def _start_tray", 1)[1].split("def main", 1)[0]
    assert 'pystray.MenuItem("彻底退出", _quit)' in body
    seg = body.split("pystray.Menu.SEPARATOR", 1)[1]
    assert "彻底退出" in seg
    assert 'MenuItem("退出"' not in body, "旧的「退出」文案会让人分不清是隐藏还是退出"


def test_tray_quit_sets_really_quit_and_destroys_window():
    """「彻底退出」必须绕过隐藏拦截：先 really_quit=True 再 destroy，并停托盘图标。"""
    src = (ROOT / "run.py").read_text(encoding="utf-8")
    body = src.split("def _quit", 1)[1].split("pystray.Icon(", 1)[0]
    assert '_tray_state["really_quit"] = True' in body
    assert "window.destroy()" in body
    assert "icon.stop()" in body


# ======================================================================
# T3 前端去 Web 味：系统字体栈 / 禁默认右键菜单 / 无边框自定义标题栏
# ======================================================================


def test_font_stack_is_system_native():
    """--font 走 Segoe UI + 微软雅黑 UI，不再以未随包分发的 Inter 打头。"""
    css = (ROOT / "downloadkit/static/css/main.css").read_text(encoding="utf-8")
    font_line = [ln for ln in css.splitlines() if ln.strip().startswith("--font:")]
    assert font_line, "main.css 缺 --font 变量"
    line = font_line[-1]
    assert '"Segoe UI"' in line and '"Microsoft YaHei UI"' in line
    assert "Inter" not in line


def test_titlebar_markup_and_cache_stamps():
    html = (ROOT / "downloadkit/static/index.html").read_text(encoding="utf-8")
    assert 'id="dk-titlebar"' in html
    for bid in ("dk-win-min", "dk-win-max", "dk-win-close"):
        assert f'id="{bid}"' in html, f"标题栏缺按钮 {bid}"
    assert "pywebview-drag-region" in html, "标题栏拖拽区必须带 pywebview-drag-region"
    # 桌面标题栏只在 .dk-desktop 下显示，浏览器里保持隐藏
    css = (ROOT / "downloadkit/static/css/main.css").read_text(encoding="utf-8")
    assert ".dk-titlebar { display: none; }" in css
    assert "html.dk-desktop .dk-titlebar" in css
    # 改了 CSS/JS 必须 bump 缓存戳
    assert "css/main.css?v=20261231b" in html
    assert "js/app.js?v=20261231b" in html


def test_desktop_chrome_js_wires_buttons_and_blocks_context_menu():
    js = (ROOT / "downloadkit/static/js/app.js").read_text(encoding="utf-8")
    block = js.split("桌面端外壳", 1)[1]
    assert "dk-desktop" in block
    assert "platform === 'edgechromium'" in block
    for fn in ("minimize", "toggle_maximize", "close"):
        assert f"callApi('{fn}')" in block, f"标题栏没接 {fn}"
    assert "contextmenu" in block and "preventDefault" in block
    assert 'input, textarea, [contenteditable="true"], [data-native-menu]' in block, \
        "输入框等可原生右键的区域必须放行"


def test_window_kwargs_frameless_and_drag_region_only(run_mod):
    api = run_mod._WindowApi()
    kwargs = run_mod._build_window_kwargs("http://x", 1, 2, js_api=api)
    assert kwargs["frameless"] is True
    assert kwargs["easy_drag"] is False, "整窗可拖会干扰正文选择/拖拽，只能拖标题栏"
    assert kwargs["js_api"] is api
    # 不传 js_api 时也不写空键
    assert "js_api" not in run_mod._build_window_kwargs("http://x", 1, 2)


def test_window_api_minimize_maximize_close(run_mod):
    class FakeWindow:
        def __init__(self):
            self.calls = []

        def minimize(self):
            self.calls.append("minimize")

        def maximize(self):
            self.calls.append("maximize")

        def restore(self):
            self.calls.append("restore")

        def destroy(self):
            self.calls.append("destroy")

    api = run_mod._WindowApi()
    win = FakeWindow()
    api._attach(win)
    api.minimize()
    api.close()
    assert win.calls == ["minimize", "destroy"]

    # 最大化状态：非最大化 → maximize 返回 True；已最大化 → restore 返回 False
    win.calls.clear()
    states = [False, True]
    orig = run_mod._window_is_maximized
    try:
        run_mod._window_is_maximized = lambda w: states.pop(0)
        assert api.toggle_maximize() is True
        assert api.toggle_maximize() is False
    finally:
        run_mod._window_is_maximized = orig
    assert win.calls == ["maximize", "restore"]


def test_frameless_resize_hook_rejects_invalid_hwnd(run_mod):
    """无效句柄不抛异常、不装钩子（窗口照常可用，只是没边缘缩放）。"""
    assert run_mod._apply_frameless_resize(0) is False


# ======================================================================
# T4 启动加速
# ======================================================================


def test_httptools_in_desktop_extra():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    desktop = text.split("desktop = [", 1)[1].split("]", 1)[0]
    assert "httptools" in desktop


def test_uvicorn_http_impl_prefers_httptools_with_fallback(run_mod, monkeypatch):
    """装了 httptools 就用它，缺了回落 auto（不能让启动直接失败）。"""
    import builtins
    import sys

    monkeypatch.delitem(sys.modules, "httptools", raising=False)
    fake = type(sys)("httptools")  # 假模块：find/import 都能过
    monkeypatch.setitem(sys.modules, "httptools", fake)
    assert run_mod._uvicorn_http_impl() == "httptools"

    real_import = builtins.__import__

    def fake_import(name, *a, **k):
        if name == "httptools":
            raise ImportError("no httptools")
        return real_import(name, *a, **k)

    monkeypatch.delitem(sys.modules, "httptools", raising=False)
    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert run_mod._uvicorn_http_impl() == "auto"


def test_uvicorn_config_uses_fast_options():
    src = (ROOT / "run.py").read_text(encoding="utf-8")
    cfg = src.split("config = uvicorn.Config(", 1)[1][:600]
    assert "http=_uvicorn_http_impl()" in cfg
    assert 'loop="asyncio"' in cfg
    assert 'lifespan="on"' in cfg


def test_preload_webview_optional(run_mod, monkeypatch):
    """pywebview 有 preload 才调（6.2.1 没有就跳过并返回 False）。"""
    import sys
    import types

    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace())
    assert run_mod._preload_webview() is False

    calls = []
    monkeypatch.setitem(sys.modules, "webview",
                        types.SimpleNamespace(preload=lambda: calls.append(1)))
    assert run_mod._preload_webview() is True
    assert calls == [1]
