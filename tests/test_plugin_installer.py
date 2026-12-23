# -*- coding: utf-8 -*-
"""浏览器插件「一键准备 + 浏览器引导」后端与前端契约测试。

- 释放插件逐文件覆盖、排除私钥/隐藏文件并清理目标残留私钥
- 安装 native host、写合法 JSON 清单（allowed_origins 精确）与 launcher.json
- HKCU 注册表用假 winreg 验证，不碰真实注册表与本机 %LOCALAPPDATA%
- 源码 / PyInstaller frozen 资源定位
- 打开扩展页带 CREATE_NO_WINDOW 且不尝试静默加载扩展
- 桌面打包 spec 带入插件资源且过滤私钥；设置页「关于」入口与脚本绑定
"""

import json
import os
import re
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
from downloadkit import plugin_installer as pi  # noqa: E402
from downloadkit.utils import CREATE_NO_WINDOW  # noqa: E402

EXT_ID = "mnggeflphfhnlfjaolkjegmnokcbgeij"
STATIC = ROOT / "downloadkit" / "static"


class _FakeKey:
    def __init__(self, store, rel):
        self._store = store
        self._rel = rel

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinreg:
    """内存版 winreg：只实现 NativeMessagingHosts 注册用到的接口。"""

    HKEY_CURRENT_USER = "HKCU"
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def CreateKeyEx(self, hive, rel, reserved=0, access=0):
        return _FakeKey(self.values, rel)

    def SetValueEx(self, key, name, reserved, typ, value):
        key._store[(key._rel, name)] = (value, typ)

    def OpenKey(self, hive, rel, reserved=0):
        if not any(k[0] == rel for k in self.values):
            raise FileNotFoundError(rel)
        return _FakeKey(self.values, rel)

    def QueryValueEx(self, key, name):
        item = key._store.get((key._rel, name))
        if item is None:
            raise FileNotFoundError(name)
        return item


def _real_manifest_key() -> str:
    data = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    return data["key"]


def _make_manifest(version: str = "0.5.1", **overrides) -> dict:
    manifest = {
        "manifest_version": 3,
        "name": "DownloadKit Bridge",
        "version": version,
        "background": {"service_worker": "background.js"},
        "action": {"default_popup": "popup.html"},
        "host_permissions": ["<all_urls>"],
        "key": _real_manifest_key(),
    }
    manifest.update(overrides)
    return manifest


def _make_package(tmp_path: Path, version: str = "0.5.1"):
    """造一个隔离的「内置资源包」：extension/ + native-host/dist/bridge_host.exe。"""
    pkg = tmp_path / "pkg"
    ext_src = pkg / "extension"
    (ext_src / "icons").mkdir(parents=True)
    (ext_src / "manifest.json").write_text(
        json.dumps(_make_manifest(version), ensure_ascii=False), encoding="utf-8")
    (ext_src / "background.js").write_text("console.log('bg');\n", encoding="utf-8")
    (ext_src / "popup.html").write_text("<html></html>\n", encoding="utf-8")
    (ext_src / "icons" / "icon.png").write_bytes(b"\x89PNG-fake")
    # 不应被复制：私钥 / 公钥导出 / 隐藏文件
    (ext_src / "key.pem").write_text("PRIVATE KEY", encoding="utf-8")
    (ext_src / "key_pub.b64").write_text("PUBKEY", encoding="utf-8")
    (ext_src / ".hidden").write_text("hidden", encoding="utf-8")
    (ext_src / ".git").mkdir()
    (ext_src / ".git" / "config").write_text("secret", encoding="utf-8")
    host_src = pkg / "native-host" / "dist" / "bridge_host.exe"
    host_src.parent.mkdir(parents=True)
    host_src.write_bytes(b"MZ-fake-bridge-host")
    return ext_src, host_src


def _setup_fake_package(monkeypatch, tmp_path, version="0.5.1"):
    ext_src, host_src = _make_package(tmp_path, version)
    fake_winreg = FakeWinreg()
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    monkeypatch.setattr(pi, "_is_windows", lambda: True)
    monkeypatch.setattr(pi, "find_extension_source", lambda: ext_src)
    monkeypatch.setattr(pi, "find_host_exe_source", lambda: host_src)
    return ext_src, host_src, fake_winreg


def _forbidden(path: Path) -> bool:
    return path.name == "key.pem" or path.name.startswith("key_pub.")


def test_prepare_installs_extension_host_manifest_registry_and_launcher(tmp_path, monkeypatch):
    ext_src, host_src, fake_winreg = _setup_fake_package(monkeypatch, tmp_path)
    install_root = tmp_path / "local" / "DownloadKit"

    # 预置旧目标里的残留私钥：prepare 必须清掉，安装后目录绝无私钥
    stale_key = install_root / "extension" / "key.pem"
    stale_pub = install_root / "extension" / "key_pub.b64"
    stale_key.parent.mkdir(parents=True)
    stale_key.write_text("OLD PRIVATE", encoding="utf-8")
    stale_pub.write_text("OLD PUB", encoding="utf-8")

    result = pi.prepare_plugin(install_root, write_registry=True)

    assert result["ok"] is True and result["prepared"] is True
    assert result["source_version"] == "0.5.1"
    assert result["installed_version"] == "0.5.1"
    assert result["ready"] is True
    assert result["copied_files"] == 4
    assert result["issues"] == []

    ext_dest = install_root / "extension"
    for rel in ("manifest.json", "background.js", "popup.html", "icons/icon.png"):
        assert (ext_dest / rel).read_bytes() == (ext_src / rel).read_bytes(), rel
    # 隐藏文件与私钥一个不能进目标；旧目标里的残留私钥被清掉
    installed = [p.relative_to(ext_dest).as_posix() for p in ext_dest.rglob("*") if p.is_file()]
    assert sorted(installed) == ["background.js", "icons/icon.png", "manifest.json", "popup.html"]
    assert not any(_forbidden(p) for p in ext_dest.rglob("*"))
    assert not (ext_dest / ".hidden").exists()
    assert not (ext_dest / ".git").exists()

    host_dest = install_root / "native-host" / "dist" / "bridge_host.exe"
    assert host_dest.read_bytes() == host_src.read_bytes()

    # host manifest 必须是合法 JSON、allowed_origins 精确、path 指向安装后的 host
    host_manifest = install_root / "native-host" / "com.downloadkit.bridge.json"
    host_data = json.loads(host_manifest.read_text(encoding="utf-8"))
    assert host_data["name"] == "com.downloadkit.bridge"
    assert host_data["type"] == "stdio"
    assert host_data["allowed_origins"] == [f"chrome-extension://{EXT_ID}/"]
    assert os.path.normcase(os.path.abspath(host_data["path"])) == \
        os.path.normcase(os.path.abspath(str(host_dest)))
    assert result["host_manifest_ok"] is True

    # launcher.json：源码态写项目根（供 bridge_host 用 .venv + run.py 拉起）
    launcher = json.loads((host_dest.parent / "launcher.json").read_text(encoding="utf-8"))
    assert launcher == {"root": str(ROOT.resolve())}
    assert result["launcher"]["valid"] is True and result["launcher"]["kind"] == "root"

    # HKCU 两个键都写到安装后的 host manifest 路径
    manifest_abs = str(host_manifest.resolve())
    expected_paths = {
        r"Software\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge",
        r"Software\Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge",
    }
    assert set(fake_winreg.values) == {(p, "") for p in expected_paths}
    for p in expected_paths:
        stored, typ = fake_winreg.values[(p, "")]
        assert stored == manifest_abs and typ == FakeWinreg.REG_SZ

    # 幂等：再准备一次（新版本）也能就地更新且仍无私钥
    (ext_src / "manifest.json").write_text(
        json.dumps(_make_manifest("0.5.2"), ensure_ascii=False), encoding="utf-8")
    again = pi.prepare_plugin(install_root, write_registry=True)
    assert again["installed_version"] == "0.5.2"
    assert again["ready"] is True
    assert not any(_forbidden(p) for p in ext_dest.rglob("*"))


def test_prepare_without_registry_does_not_touch_hkcu(tmp_path, monkeypatch):
    ext_src, host_src, fake_winreg = _setup_fake_package(monkeypatch, tmp_path)
    install_root = tmp_path / "local2" / "DownloadKit"

    result = pi.prepare_plugin(install_root, write_registry=False)

    assert result["prepared"] is True
    assert "未写注册表" in result["message"]
    assert fake_winreg.values == {}
    assert result["host_manifest_ok"] is True
    assert result["registry"]["chrome"] is False and result["registry"]["edge"] is False


def test_registry_base_isolates_hkcu_writes(tmp_path, monkeypatch):
    """验收脚本/测试写注册表必须可隔离：环境变量或显式参数把条目录到沙箱子键。"""
    ext_src, host_src, fake_winreg = _setup_fake_package(monkeypatch, tmp_path)
    sandbox = r"Software\DownloadKitAcceptance\Sandbox"
    monkeypatch.setenv(pi.REGISTRY_BASE_ENV, sandbox)
    install_root = tmp_path / "local_iso" / "DownloadKit"

    result = pi.prepare_plugin(install_root, write_registry=True)

    expected = {
        sandbox + r"\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge",
        sandbox + r"\Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge",
    }
    assert set(fake_winreg.values) == {(p, "") for p in expected}
    # 真实默认 NativeMessagingHosts 路径一个都没被写
    for real_path in pi.REGISTRY_PATHS:
        assert (real_path, "") not in fake_winreg.values
    assert result["ready"] is True
    assert result["registry"]["base"] == sandbox

    # 显式参数优先于环境变量
    explicit = r"Software\DownloadKitAcceptance\Explicit"
    fake_winreg.values.clear()
    again = pi.prepare_plugin(install_root, write_registry=True, registry_base=explicit)
    assert again["registry"]["base"] == explicit
    assert set(fake_winreg.values) == {
        (explicit + r"\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge", ""),
        (explicit + r"\Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge", ""),
    }


def test_prepare_requires_windows_for_registry(tmp_path, monkeypatch):
    _setup_fake_package(monkeypatch, tmp_path)
    monkeypatch.setattr(pi, "_is_windows", lambda: False)
    with pytest.raises(pi.PluginSetupError, match="Windows"):
        pi.prepare_plugin(tmp_path / "root", write_registry=True)


def test_prepare_errors_when_builtin_resources_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(pi, "find_extension_source", lambda: None)
    monkeypatch.setattr(pi, "find_host_exe_source", lambda: None)
    with pytest.raises(pi.PluginSetupError, match="extension/manifest.json"):
        pi.prepare_plugin(tmp_path / "root", write_registry=False)

    monkeypatch.setattr(pi, "find_extension_source",
                        lambda: (ROOT / "extension"))
    monkeypatch.setattr(pi, "find_host_exe_source", lambda: None)
    with pytest.raises(pi.PluginSetupError, match="bridge_host.exe"):
        pi.prepare_plugin(tmp_path / "root", write_registry=False)


def test_validate_manifest_rejects_bad_manifest(tmp_path):
    ext = tmp_path / "ext"
    ext.mkdir()
    with pytest.raises(pi.PluginSetupError, match="缺少插件清单"):
        pi.validate_manifest(ext)

    (ext / "manifest.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(pi.PluginSetupError, match="解析失败"):
        pi.validate_manifest(ext)

    (ext / "manifest.json").write_text(
        json.dumps(_make_manifest(manifest_version=2)), encoding="utf-8")
    with pytest.raises(pi.PluginSetupError, match="manifest_version"):
        pi.validate_manifest(ext)

    bad_key = dict(_make_manifest(), key="eA==")
    (ext / "manifest.json").write_text(json.dumps(bad_key), encoding="utf-8")
    with pytest.raises(pi.PluginSetupError, match="扩展 ID 不一致"):
        pi.validate_manifest(ext)

    missing = _make_manifest()
    missing.pop("action")
    (ext / "manifest.json").write_text(json.dumps(missing), encoding="utf-8")
    with pytest.raises(pi.PluginSetupError, match="缺少字段"):
        pi.validate_manifest(ext)


def test_copy_extension_rejects_invalid_source_before_touching_dest(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "manifest.json").write_text(json.dumps(_make_manifest(
        key="eA==")), encoding="utf-8")
    dest = tmp_path / "dest"
    dest.mkdir()
    keep = dest / "keep.txt"
    keep.write_text("stay", encoding="utf-8")
    with pytest.raises(pi.PluginSetupError):
        pi.copy_extension(src, dest)
    assert keep.read_text(encoding="utf-8") == "stay"


def test_frozen_resource_location_and_launcher_target(tmp_path, monkeypatch):
    pkg = tmp_path / "meipass"
    ext = pkg / "extension"
    ext.mkdir(parents=True)
    (ext / "manifest.json").write_text(json.dumps(_make_manifest()), encoding="utf-8")
    host = pkg / "native-host" / "dist" / "bridge_host.exe"
    host.parent.mkdir(parents=True)
    host.write_bytes(b"MZ")
    exe = tmp_path / "dist" / "downloadkit_v0.9.0.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(pkg), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe), raising=False)

    assert pi.find_extension_source() == ext
    assert pi.find_host_exe_source() == host

    launcher_path = tmp_path / "native-host" / "dist" / "launcher.json"
    state = pi._write_launcher_file(launcher_path)
    assert state["valid"] is True and state["kind"] == "desktop_exe"
    assert json.loads(launcher_path.read_text(encoding="utf-8")) == {
        "desktop_exe": str(exe.resolve())
    }


def test_open_extensions_page_opens_browser_with_no_window_flag(tmp_path, monkeypatch):
    exe = tmp_path / "msedge.exe"
    exe.write_bytes(b"MZ")
    calls = []
    monkeypatch.setattr(pi, "_find_browser_exe", lambda name: exe)
    # UIA 地址栏导航是真实浏览器交互，单测里打成桩，只验证启动参数
    monkeypatch.setattr(pi, "_navigate_browser_to", lambda p, u: False)
    monkeypatch.setattr(pi.subprocess, "Popen",
                        lambda args, **kw: calls.append((args, kw)))

    edge = pi.open_extensions_page("edge")
    assert edge["ok"] is True and edge["url"] == "edge://extensions/"
    assert edge["browser"] == "edge"
    args, kw = calls[-1]
    assert args == [str(exe), "--new-window", "edge://extensions/"]
    assert kw.get("creationflags") == CREATE_NO_WINDOW
    assert not any("--load-extension" in str(a) for a in args)

    chrome = pi.open_extensions_page("chrome")
    assert chrome["ok"] is True and chrome["url"] == "chrome://extensions/"
    args, kw = calls[-1]
    assert args == [str(exe), "--new-window", "chrome://extensions/"]
    assert kw.get("creationflags") == CREATE_NO_WINDOW

    # auto 按首选浏览器分流；没有可用浏览器时明确提示，不静默失败
    monkeypatch.setattr(pi, "_preferred_browser", lambda: "chrome")
    pi.open_extensions_page("auto")
    assert calls[-1][0][2] == "chrome://extensions/"
    monkeypatch.setattr(pi, "_preferred_browser", lambda: None)
    none = pi.open_extensions_page("auto")
    assert none["ok"] is False and "edge://extensions" in none["message"]

    bad = pi.open_extensions_page("safari")
    assert bad["ok"] is False and "不支持" in bad["message"]


def test_plugin_routes_contract(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from downloadkit.routes import plugin as plugin_routes

    app = FastAPI()
    app.include_router(plugin_routes.router)
    client = TestClient(app)

    monkeypatch.setattr(plugin_routes.plugin_installer, "get_status", lambda: {"ok": True})
    monkeypatch.setattr(plugin_routes.plugin_installer, "prepare_plugin", lambda: {"ok": True})
    monkeypatch.setattr(plugin_routes.plugin_installer, "open_plugin_dir", lambda: {"ok": True})
    seen = {}

    def fake_open(browser=""):
        seen["browser"] = browser
        return {"ok": True, "browser": browser}

    monkeypatch.setattr(plugin_routes.plugin_installer, "open_extensions_page", fake_open)

    assert client.get("/api/plugin/status").json() == {"ok": True}
    assert client.post("/api/plugin/prepare").json() == {"ok": True}
    assert client.post("/api/plugin/open-dir").json() == {"ok": True}
    assert client.post("/api/plugin/open-extensions",
                       json={"browser": "edge"}).json() == {"ok": True, "browser": "edge"}
    assert seen["browser"] == "edge"
    assert client.post("/api/plugin/open-extensions").json() == {"ok": True, "browser": ""}
    assert seen["browser"] == ""

    def boom():
        raise plugin_routes.plugin_installer.PluginSetupError("缺少内置资源")

    monkeypatch.setattr(plugin_routes.plugin_installer, "prepare_plugin", boom)
    resp = client.post("/api/plugin/prepare")
    assert resp.status_code == 500 and "缺少内置资源" in resp.json()["detail"]


def test_desktop_spec_bundles_plugin_resources_without_private_keys():
    spec = (ROOT / "build" / "pyinstaller" / "downloadkit.spec").read_text(encoding="utf-8")
    assert "plugin_datas" in spec
    assert "key.pem" in spec and "key_pub." in spec
    assert "extension" in spec and "native-host" in spec and "bridge_host.exe" in spec
    assert "pw_data + dp_data + yt_data + plugin_datas" in spec


def test_settings_about_plugin_card_and_script_contract():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "js" / "settings.js").read_text(encoding="utf-8")
    plugin_css = (STATIC / "css" / "plugin.css").read_text(encoding="utf-8")

    assert 'href="css/plugin.css?v=' in html, "设置页没引用独立 plugin.css"
    # 2026-12-20 起插件卡片是独立「浏览器插件」分类，不再塞在「关于」里
    plugin_view = html.split('data-settings-view="plugin"')[1].split("</section>")[0]
    about = html.split('data-settings-view="about"')[1].split("</section>")[0]
    assert 'id="plugin-card"' in plugin_view, "插件分类页缺浏览器插件卡片"
    assert 'id="plugin-card"' not in about, "插件卡片应从「关于」迁出"
    assert 'data-settings-section="plugin"' in html, "设置导航缺「浏览器插件」分类"
    # 2026-12-21 精简：4 个诊断格子 / HKCU 注册 / 4 步引导列表已删除；
    # 次级操作收进 .plugin-advanced 折叠。id 与功能全部保留，只是换了位置。
    for _id in ("plugin-install-path", "plugin-status-message",
                "plugin-prepare-btn", "plugin-copy-path-btn", "plugin-open-dir-btn",
                "plugin-refresh-btn", "plugin-open-edge-btn", "plugin-open-chrome-btn"):
        assert f'id="{_id}"' in plugin_view, f"插件分类页缺 #{_id}"
    assert "plugin-advanced" in plugin_view, "次级操作折叠区没找到"
    for endpoint in ("/api/plugin/status", "/api/plugin/prepare",
                     "/api/plugin/open-dir", "/api/plugin/open-extensions"):
        assert endpoint in js, f"settings.js 没接 {endpoint}"
    assert "plugin-prepare-btn" in js and "plugin-copy-path-btn" in js
    assert "plugin-open-edge-btn" in js and "plugin-open-chrome-btn" in js
    assert "loadPluginStatus" in js and "preparePlugin" in js

    # 独立 CSS 引用的 token 必须都在 main.css 定义过（暗色/亮色主题才不会退化）
    main_css = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", main_css))
    used = set(re.findall(r"var\((--[A-Za-z0-9_-]+)", plugin_css))
    assert not (used - defined), f"plugin.css 引用了 main.css 未定义的变量: {sorted(used - defined)}"
