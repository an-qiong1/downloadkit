# -*- coding: utf-8 -*-
"""浏览器插件分发包契约：
- build-plugin.ps1 只重建插件产物、排除签名私钥、校验扩展 ID 与 zip 条目
- 安装模板写 HKCU native host 并支持 launcher.json / 跳过注册表
- bridge_host.py 的启动器选择支持显式桌面 exe / 源码根 / dist 便携 exe / 安装版默认路径
"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT_ID = "mnggeflphfhnlfjaolkjegmnokcbgeij"


def _load_bridge_host():
    spec = importlib.util.spec_from_file_location(
        "bridge_host_under_test", ROOT / "native-host" / "bridge_host.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_plugin_build_script_contract():
    src = (ROOT / "build" / "build-plugin.ps1").read_text(encoding="utf-8")
    assert "extension\\manifest.json" in src
    assert 'DownloadKit_Plugin_v$Version' in src
    assert "${DirName}_portable.zip" in src
    assert 'key.pem' in src and 'key_pub.*' in src
    assert "Remove-Item -LiteralPath $PortableDir" in src  # 只清插件目录，不删 dist 桌面版
    assert "Remove-Item -Recurse -Force \"dist\"" not in src
    assert "ZipFile" in src
    assert EXT_ID in src
    # 安装模板必须随包提供
    for name in ("install.bat", "install.ps1", "安装说明.txt"):
        assert (ROOT / "build" / "plugin" / name).is_file(), name


def test_install_template_contract():
    ps1 = (ROOT / "build" / "plugin" / "install.ps1").read_text(encoding="utf-8-sig")
    assert EXT_ID in ps1
    assert "chrome-extension://$ExtId/" in ps1
    assert "com.downloadkit.bridge.json" in ps1
    assert "NativeMessagingHosts" in ps1 and "CurrentUser.CreateSubKey" in ps1
    assert "launcher.json" in ps1 and "desktop_exe" in ps1
    assert "SkipRegistry" in ps1
    assert 'key.pem' in ps1 and 'key_pub.*' in ps1
    # 逐文件复制：避免目标目录已存在时 Copy-Item -Recurse 嵌套 icons\\icons
    assert "Copy-Item -LiteralPath $f.FullName -Destination $destFile -Force" in ps1
    bat = (ROOT / "build" / "plugin" / "install.bat").read_text(encoding="utf-8-sig")
    assert "install.ps1" in bat and "-ExecutionPolicy Bypass" in bat


def _make_exe(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def test_bridge_host_launcher_priority(tmp_path, monkeypatch):
    bh = _load_bridge_host()
    for key in ("DOWNLOADKIT_HOME", "DOWNLOADKIT_EXE", "DOWNLOADKIT_LAUNCHER"):
        monkeypatch.delenv(key, raising=False)

    # 1) 显式桌面 exe（安装器 launcher.json）优先
    explicit = _make_exe(tmp_path / "installed" / "downloadkit.exe")
    listed = list(bh._iter_launchers({"desktop_exe": str(explicit)}))
    assert listed[0][0] == [str(explicit), "--headless"]
    assert listed[0][1] == explicit.parent
    assert listed[0][2] == "config"

    # 2) 源码根：.venv\Scripts\pythonw.exe + run.py
    root = tmp_path / "srcroot"
    root.mkdir(parents=True, exist_ok=True)
    (root / "run.py").write_text("", encoding="utf-8")
    py = _make_exe(root / ".venv" / "Scripts" / "pythonw.exe")
    listed = list(bh._iter_launchers({"root": str(root)}))
    assert listed[0][0] == [str(py), str(root / "run.py"), "--headless"]
    assert listed[0][2] == "source"

    # 3) 便携包 dist/downloadkit_v*.exe（无 .venv 时）
    root2 = tmp_path / "portable"
    root2.mkdir(parents=True, exist_ok=True)
    exe = _make_exe(root2 / "dist" / "downloadkit_v0.9.0.exe")
    listed = list(bh._iter_launchers({"root": str(root2)}))
    assert listed[0][0] == [str(exe), "--headless"]
    assert listed[0][1] == exe.parent
    assert listed[0][2] == "desktop-exe"

    # 4) 桌面安装版默认路径 %LOCALAPPDATA%\Programs\downloadkit\downloadkit.exe
    local = tmp_path / "localappdata"
    installed = _make_exe(local / "Programs" / "downloadkit" / "downloadkit.exe")
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(bh, "_ROOT", tmp_path / "empty_root")
    monkeypatch.setattr(bh, "_EXE_DIR", tmp_path / "empty_exe")
    listed = list(bh._iter_launchers({}))
    assert any(cmd == [str(installed), "--headless"] and source == "installed"
               for cmd, _cwd, source in listed)


def test_bridge_host_ping_source_keeps_service_fields():
    """既有探针回归：bridge_host 保留 service.json 真实端口 + /openapi.json 健康探测。"""
    src = (ROOT / "native-host" / "bridge_host.py").read_text(encoding="utf-8")
    assert "_service_port()" in src
    assert "urlopen" in src
    assert 'return {"status": "started", "port": now_port}' in src
    manifest = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["version"] == "0.5.1"
