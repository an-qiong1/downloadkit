# -*- coding: utf-8 -*-
"""浏览器插件开机引导 / Native Host 握手 / 商店外部安装注册契约测试。"""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
from downloadkit import plugin_installer as pi  # noqa: E402

VALID_STORE_ID = "ejoleppdfgjdndddcjoehopknmlglojp"
VALID_EDGE_ID = "hboeebimpjfagammfmiepdadlgmoddag"


def _load_bridge_host():
    spec = importlib.util.spec_from_file_location(
        "bridge_host_onboarding_test", ROOT / "native-host" / "bridge_host.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeKey:
    def __init__(self, store, rel):
        self._store = store
        self._rel = rel

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinreg:
    """内存版 winreg：只实现插件注册用到的接口。"""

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


def test_bridge_host_hello_records_and_merges_browsers(tmp_path, monkeypatch):
    bh = _load_bridge_host()
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))

    assert bh._record_connected("0.5.2", "Mozilla/5.0 Edg/120.0.0.0 Chrome/120.0.0.0") == "edge"
    marker = tmp_path / ".downloadkit" / "plugin_connected.json"
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert data["connections"]["edge"]["version"] == "0.5.2"
    assert data["connections"]["edge"]["connected_at"]

    assert bh._record_connected("0.5.2", "Mozilla/5.0 Chrome/120.0.0.0 Safari/537.36") == "chrome"
    data = json.loads(marker.read_text(encoding="utf-8"))
    assert set(data["connections"]) == {"edge", "chrome"}
    assert data["connections"]["chrome"]["version"] == "0.5.2"


def test_bridge_host_main_handles_hello_message(tmp_path, monkeypatch):
    bh = _load_bridge_host()
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    sent = []
    monkeypatch.setattr(bh, "_read_message", lambda: {
        "type": "hello", "v": "0.5.2",
        "ua": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Edg/120.0.0.0",
    })
    monkeypatch.setattr(bh, "_write_message", lambda obj: sent.append(obj))

    bh.main()

    assert sent == [{
        "ok": True, "kind": "hello", "browser": "edge", "recorded": True,
    }]
    marker = tmp_path / ".downloadkit" / "plugin_connected.json"
    assert marker.is_file()
    assert json.loads(marker.read_text(encoding="utf-8"))["connections"]["edge"]["version"] == "0.5.2"


def test_plugin_installer_reads_connected_marker(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    marker = tmp_path / ".downloadkit" / "plugin_connected.json"
    marker.parent.mkdir(parents=True)
    marker.write_text(json.dumps({
        "connections": {
            "edge": {"version": "0.5.2", "connected_at": "2026-12-20T20:00:00+08:00"},
            "chrome": {"version": "0.5.1", "connected_at": "2026-12-20T19:00:00+08:00"},
        },
    }), encoding="utf-8")

    state = pi._connected_state()
    assert state["connected"] is True
    assert state["connected_browsers"] == ["chrome", "edge"]
    assert state["latest_browser"] == "edge"
    assert state["connected_version"] == "0.5.2"

    # 无标记文件时保持未连接
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "other"))
    monkeypatch.setenv("HOME", str(tmp_path / "other"))
    assert pi._connected_state()["connected"] is False


def test_store_ids_validation_and_manifest_origins(tmp_path, monkeypatch):
    monkeypatch.delenv("DOWNLOADKIT_STORE_ID", raising=False)
    monkeypatch.delenv("DOWNLOADKIT_EDGE_STORE_ID", raising=False)
    assert pi._configured_store_ids() == {"chrome": "", "edge": ""}
    assert pi._allowed_origins() == [pi.ALLOWED_ORIGIN]

    monkeypatch.setenv("DOWNLOADKIT_STORE_ID", "not-a-valid-id")
    assert pi._configured_store_ids()["chrome"] == ""
    assert pi._store_page_url("chrome") is None

    monkeypatch.setenv("DOWNLOADKIT_STORE_ID", VALID_STORE_ID)
    monkeypatch.setenv("DOWNLOADKIT_EDGE_STORE_ID", VALID_EDGE_ID)
    host = tmp_path / "bridge_host.exe"
    host.write_bytes(b"MZ")
    obj = pi._host_manifest_obj(host)
    assert obj["allowed_origins"] == [
        pi.ALLOWED_ORIGIN,
        f"chrome-extension://{VALID_STORE_ID}/",
        f"chrome-extension://{VALID_EDGE_ID}/",
    ]
    manifest = tmp_path / "com.downloadkit.bridge.json"
    manifest.write_text(json.dumps(obj), encoding="utf-8")
    assert pi._host_manifest_ok(manifest, host) is True
    assert pi._store_page_url("chrome").endswith(VALID_STORE_ID)
    assert pi._store_page_url("edge").endswith(VALID_EDGE_ID)


def test_external_extension_registry_and_store_open(tmp_path, monkeypatch):
    fake = FakeWinreg()
    monkeypatch.setitem(sys.modules, "winreg", fake)
    monkeypatch.setattr(pi, "_is_windows", lambda: True)
    monkeypatch.setenv("DOWNLOADKIT_STORE_ID", VALID_STORE_ID)
    monkeypatch.delenv("DOWNLOADKIT_EDGE_STORE_ID", raising=False)

    written = pi._write_external_extension_entries()
    chrome_key = rf"Software\Google\Chrome\Extensions\{VALID_STORE_ID}"
    assert written == [chrome_key]
    assert fake.values[(chrome_key, "update_url")] == (pi.STORE_UPDATE_URL_CHROME, fake.REG_SZ)
    status = pi._external_extension_status()
    assert status["chrome"] is True and status["edge"] is False

    # 上架后 open_extensions_page 直接打开商店详情页，而不是扩展管理页
    exe = tmp_path / "chrome.exe"
    exe.write_bytes(b"MZ")
    calls = []
    monkeypatch.setattr(pi, "_find_browser_exe", lambda name: exe)
    monkeypatch.setattr(pi.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    res = pi.open_extensions_page("chrome")
    assert res["ok"] is True and res["mode"] == "store"
    assert VALID_STORE_ID in res["url"] and "chromewebstore.google.com" in res["url"]
    assert calls[-1][0] == [str(exe), "--new-window", res["url"]]

    # 只有 Chrome 商店 ID 时，Edge 也可打开同一个商店页（需允许其他商店）
    edge_res = pi.open_extensions_page("edge")
    assert edge_res["ok"] is True and edge_res["mode"] == "store"
    assert VALID_STORE_ID in edge_res["url"]


def test_plugin_onboarding_ui_contract():
    html = (ROOT / "downloadkit" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "downloadkit" / "static" / "js" / "plugin-onboarding.js").read_text(encoding="utf-8")
    settings_js = (ROOT / "downloadkit" / "static" / "js" / "settings.js").read_text(encoding="utf-8")
    plugin_css = (ROOT / "downloadkit" / "static" / "css" / "plugin.css").read_text(encoding="utf-8")

    assert 'id="plugin-onboarding"' in html
    for _id in (
        "plugin-onboarding-status", "plugin-onboarding-primary-btn",
        "plugin-onboarding-primary-label", "plugin-onboarding-recheck-btn",
        "plugin-onboarding-browsers", "plugin-onboarding-edge-btn",
        "plugin-onboarding-chrome-btn", "plugin-onboarding-path",
        # 2026-12-21 精简：4 步引导列表已删除，只留两句话说明；guide-title/list 不再存在
        "plugin-onboarding-later-btn", "plugin-onboarding-never-btn",
        "plugin-onboarding-close-btn", "plugin-onboard-btn",
    ):
        assert f'id="{_id}"' in html, f"缺少 #{_id}"
    assert "js/plugin-onboarding.js" in html
    for endpoint in ("/api/plugin/status", "/api/plugin/prepare", "/api/plugin/open-extensions"):
        assert endpoint in js
    assert "dk_plugin_onboarding_dismissed_v1" in js
    assert "window.dkRefreshPluginCard" in settings_js
    assert ".plugin-onboarding-mask" in plugin_css
    assert ".plugin-onboarding-mask[hidden]" in plugin_css
