# -*- coding: utf-8 -*-
"""浏览器插件一键准备（桌面端内置 extension + native host）。

供设置页「关于 → 浏览器插件」调用：
  1. 把随桌面版打包的 extension/ 释放到 %LOCALAPPDATA%\\DownloadKit\\extension
     （逐文件覆盖；跳过隐藏项与 extension/key.pem、key_pub.*，并清理目标目录残留私钥）
  2. 把 native-host/dist/bridge_host.exe 安装到
     %LOCALAPPDATA%\\DownloadKit\\native-host\\dist\\bridge_host.exe
  3. 写 launcher.json（打包态指向当前运行的桌面 exe；源码态保留已有有效配置，
     没有时写源码根供 bridge_host 用 .venv + run.py 拉起）
  4. 写 com.downloadkit.bridge.json（合法 JSON，allowed_origins 精确为扩展 ID）
  5. 写 HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts 与
     HKCU\\Software\\Microsoft\\Edge\\NativeMessagingHosts（无需管理员）

边界：Edge/Chrome 不允许程序静默加载本地 MV3 扩展，本模块只做到
「文件就绪 + 注册完成 + 打开扩展页/复制路径」，最后一步必须由用户在
edge://extensions 或 chrome://extensions 手动「加载解压缩的扩展 / 重新加载」。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from downloadkit.utils import CREATE_NO_WINDOW

EXT_ID = "mnggeflphfhnlfjaolkjegmnokcbgeij"
HOST_NAME = "com.downloadkit.bridge"
ALLOWED_ORIGIN = f"chrome-extension://{EXT_ID}/"
PROJECT_ROOT = Path(__file__).resolve().parent.parent

REGISTRY_PATHS = (
    r"Software\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge",
    r"Software\Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge",
)
BROWSER_URLS = {"edge": "edge://extensions/", "chrome": "chrome://extensions/"}
BROWSER_LABELS = {"edge": "Microsoft Edge", "chrome": "Google Chrome"}
REQUIRED_MANIFEST_FIELDS = (
    "manifest_version", "name", "version", "background", "action", "host_permissions",
)


class PluginSetupError(Exception):
    """插件准备失败（文案直接展示给用户）。"""


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def default_install_root() -> Path:
    """插件安装根目录：%LOCALAPPDATA%\\DownloadKit。"""
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "DownloadKit"
    if _is_windows():
        return Path.home() / "AppData" / "Local" / "DownloadKit"
    return Path.home() / ".local" / "share" / "DownloadKit"


# ------------------------------------------------------------------
# 内置资源定位（源码 / PyInstaller frozen）
# ------------------------------------------------------------------

def _resource_roots() -> list[Path]:
    """按优先级返回可能包含 extension/ 与 native-host/ 的资源根目录。"""
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        exe = getattr(sys, "executable", None)
        if exe:
            roots.append(Path(exe).resolve().parent)
    else:
        roots.append(PROJECT_ROOT)
    out: list[Path] = []
    for root in roots:
        if root not in out:
            out.append(root)
    return out


def find_extension_source() -> Path | None:
    for root in _resource_roots():
        ext = root / "extension"
        if (ext / "manifest.json").is_file():
            return ext
    return None


def find_host_exe_source() -> Path | None:
    for root in _resource_roots():
        for rel in (Path("native-host") / "dist" / "bridge_host.exe",
                    Path("native-host") / "bridge_host.exe"):
            host_exe = root / rel
            if host_exe.is_file():
                return host_exe
    return None


# ------------------------------------------------------------------
# manifest 校验与扩展复制
# ------------------------------------------------------------------

def _derive_extension_id(key_b64: str) -> str:
    """由 manifest.key 派生 Chrome 扩展 ID（前 16 字节 SHA256 映射 a-p）。"""
    try:
        raw = base64.b64decode(key_b64)
    except Exception:
        return ""
    digest = hashlib.sha256(raw).digest()[:16]
    return "".join(
        chr(ord("a") + (b >> 4)) + chr(ord("a") + (b & 0x0F))
        for b in digest
    )


def _read_json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise PluginSetupError(f"缺少插件清单: {path}")
    except (OSError, ValueError) as exc:
        raise PluginSetupError(f"插件清单解析失败 ({path}): {exc}")


def validate_manifest(ext_dir: Path) -> dict:
    """校验扩展 manifest 并返回解析结果。"""
    manifest_path = ext_dir / "manifest.json"
    if not manifest_path.is_file():
        raise PluginSetupError(f"缺少插件清单: {manifest_path}")
    data = _read_json(manifest_path)
    if not isinstance(data, dict):
        raise PluginSetupError("extension/manifest.json 必须是 JSON 对象")
    missing = [key for key in REQUIRED_MANIFEST_FIELDS if key not in data]
    if missing:
        raise PluginSetupError(
            "extension/manifest.json 缺少字段: " + ", ".join(missing))
    if data.get("manifest_version") != 3:
        raise PluginSetupError(
            f"extension/manifest.json manifest_version 必须是 3，当前 {data.get('manifest_version')}")
    version = str(data.get("version") or "").strip()
    if not version:
        raise PluginSetupError("extension/manifest.json 缺少 version")
    key = data.get("key")
    if not isinstance(key, str) or not key.strip():
        raise PluginSetupError("extension/manifest.json 缺少固定 key（扩展 ID 会漂移）")
    derived = _derive_extension_id(key.strip())
    if derived != EXT_ID:
        raise PluginSetupError(
            f"扩展 ID 不一致：manifest.key 派生 {derived or '(无效)'}，期望 {EXT_ID}")
    return data


def _manifest_version(ext_dir: Path) -> str | None:
    try:
        return str(validate_manifest(ext_dir).get("version") or "").strip() or None
    except PluginSetupError:
        return None


def _is_forbidden_file(name: str) -> bool:
    return name == "key.pem" or name.startswith("key_pub.")


def _iter_extension_files(src: Path):
    """列出应复制的扩展文件：跳过隐藏项与私钥/公钥导出文件。"""
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(src)
        if any(part.startswith(".") for part in rel.parts):
            continue
        if _is_forbidden_file(path.name):
            continue
        yield rel, path


def _remove_forbidden_files(dest: Path) -> int:
    removed = 0
    if not dest.is_dir():
        return removed
    for path in list(dest.rglob("*")):
        if path.is_file() and _is_forbidden_file(path.name):
            try:
                path.unlink()
                removed += 1
            except OSError:
                pass
    return removed


def copy_extension(src: Path, dest: Path) -> int:
    """逐文件复制扩展（覆盖旧版），校验 manifest 且目标绝无私钥。"""
    validate_manifest(src)
    dest.mkdir(parents=True, exist_ok=True)
    _remove_forbidden_files(dest)
    copied = 0
    for rel, path in _iter_extension_files(src):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied += 1
    validate_manifest(dest)
    leaks = [str(p) for p in dest.rglob("*")
             if p.is_file() and _is_forbidden_file(p.name)]
    if leaks:
        raise PluginSetupError("插件安装目录中仍存在私钥文件: " + ", ".join(leaks))
    return copied


# ------------------------------------------------------------------
# JSON / launcher / native host 清单
# ------------------------------------------------------------------

def _write_json_file(path: Path, obj: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")


def _read_launcher_data(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _launcher_state(path: Path) -> dict:
    data = _read_launcher_data(path)
    exe = data.get("desktop_exe")
    root = data.get("root")
    if isinstance(exe, str) and exe.strip() and Path(exe).is_file():
        return {
            "exists": path.is_file(), "valid": True, "kind": "desktop_exe",
            "target": str(Path(exe)), "desktop_exe": str(Path(exe)), "root": None,
        }
    if isinstance(root, str) and root.strip() and (Path(root) / "run.py").is_file():
        return {
            "exists": path.is_file(), "valid": True, "kind": "root",
            "target": str(Path(root)), "desktop_exe": None, "root": str(Path(root)),
        }
    return {
        "exists": path.is_file(), "valid": False, "kind": None, "target": None,
        "desktop_exe": exe if isinstance(exe, str) else None,
        "root": root if isinstance(root, str) else None,
    }


def _write_launcher_file(path: Path, *, desktop_exe: str | None = None,
                         source_root: Path | None = None) -> dict:
    """写 launcher.json：打包态永远指向当前桌面 exe；源码态保留有效旧配置或写源码根。"""
    current = _launcher_state(path)
    if getattr(sys, "frozen", False):
        exe = desktop_exe or str(Path(sys.executable).resolve())
        _write_json_file(path, {"desktop_exe": exe})
    elif desktop_exe:
        _write_json_file(path, {"desktop_exe": str(Path(desktop_exe).resolve())})
    elif current["valid"]:
        return current
    else:
        root = source_root or PROJECT_ROOT
        if not (root / "run.py").is_file():
            return current
        _write_json_file(path, {"root": str(root.resolve())})
    return _launcher_state(path)


def _host_manifest_obj(host_exe: Path) -> dict:
    return {
        "name": HOST_NAME,
        "description": "DownloadKit background service launcher",
        "path": str(host_exe),
        "type": "stdio",
        "allowed_origins": [ALLOWED_ORIGIN],
    }


def _host_manifest_ok(manifest_path: Path, host_exe: Path) -> bool:
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    if data.get("name") != HOST_NAME or data.get("type") != "stdio":
        return False
    origins = data.get("allowed_origins")
    if origins != [ALLOWED_ORIGIN]:
        return False
    raw_path = data.get("path")
    if not isinstance(raw_path, str) or not raw_path:
        return False
    try:
        if os.path.normcase(os.path.abspath(raw_path)) != os.path.normcase(os.path.abspath(str(host_exe))):
            return False
    except (OSError, ValueError):
        return False
    return host_exe.is_file()


# ------------------------------------------------------------------
# HKCU 注册表（Chrome + Edge）
# ------------------------------------------------------------------

def _write_registry_entries(manifest_path: Path) -> None:
    if not _is_windows():
        raise PluginSetupError("仅 Windows 支持写入 Native Messaging Host 注册表")
    import winreg

    value = str(manifest_path.resolve())
    for rel in REGISTRY_PATHS:
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, rel, 0,
                                    winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)
        except OSError as exc:
            raise PluginSetupError(f"写入注册表失败 HKCU\\{rel}: {exc}")
    for rel in REGISTRY_PATHS:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rel) as key:
                stored, _ = winreg.QueryValueEx(key, "")
        except OSError as exc:
            raise PluginSetupError(f"读取注册表校验失败 HKCU\\{rel}: {exc}")
        if stored != value:
            raise PluginSetupError(f"注册表写入校验失败 HKCU\\{rel}: {stored}")


def _registry_status(manifest_path: Path, manifest_ok: bool) -> dict:
    out = {"available": _is_windows(), "chrome": False, "edge": False, "paths": {}}
    if not _is_windows():
        return out
    import winreg

    target = os.path.normcase(os.path.abspath(str(manifest_path)))
    for name, rel in zip(("chrome", "edge"), REGISTRY_PATHS):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rel) as key:
                stored, _ = winreg.QueryValueEx(key, "")
        except OSError:
            continue
        if not isinstance(stored, str) or not stored:
            continue
        out["paths"][name] = stored
        if manifest_ok and os.path.normcase(os.path.abspath(stored)) == target:
            out[name] = True
    return out


# ------------------------------------------------------------------
# 浏览器定位 / 打开
# ------------------------------------------------------------------

def _env_dir(name: str) -> Path | None:
    value = os.environ.get(name)
    if value:
        return Path(value)
    return None


def _browser_exe_paths(name: str) -> list[Path]:
    if name == "edge":
        rel = Path(r"Microsoft\Edge\Application\msedge.exe")
        bases = [_env_dir("ProgramFiles(x86)"), _env_dir("ProgramFiles"),
                 _env_dir("LOCALAPPDATA")]
    elif name == "chrome":
        rel = Path(r"Google\Chrome\Application\chrome.exe")
        bases = [_env_dir("ProgramFiles"), _env_dir("ProgramFiles(x86)"),
                 _env_dir("LOCALAPPDATA")]
    else:
        return []
    out = []
    for base in bases:
        if base:
            out.append(base / rel)
    return out


def _find_browser_exe(name: str) -> Path | None:
    for path in _browser_exe_paths(name):
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _default_browser_is_chrome() -> bool:
    if not _is_windows():
        return False
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice",
        ) as key:
            prog_id, _ = winreg.QueryValueEx(key, "ProgId")
        return "chrome" in str(prog_id).lower()
    except Exception:
        return False


def _preferred_browser() -> str | None:
    has_edge = _find_browser_exe("edge") is not None
    has_chrome = _find_browser_exe("chrome") is not None
    if has_edge and has_chrome:
        return "chrome" if _default_browser_is_chrome() else "edge"
    if has_chrome:
        return "chrome"
    if has_edge:
        return "edge"
    return None


def open_extensions_page(browser: str = "") -> dict:
    """尝试打开 Edge / Chrome 的扩展管理页；不会静默加载扩展。"""
    name = (browser or "").strip().lower()
    if name in ("", "auto", "default"):
        preferred = _preferred_browser()
        if preferred is None:
            return {
                "ok": False, "browser": "", "url": "",
                "message": "未找到 Edge 或 Chrome，请手动打开 edge://extensions 或 chrome://extensions",
            }
        name = preferred
    if name not in BROWSER_URLS:
        return {"ok": False, "browser": name, "url": "",
                "message": f"不支持的浏览器: {browser}"}
    url = BROWSER_URLS[name]
    label = BROWSER_LABELS[name]
    exe = _find_browser_exe(name)
    if exe is None:
        return {"ok": False, "browser": name, "url": url,
                "message": f"未找到 {label}，请手动打开 {url}"}
    try:
        subprocess.Popen([str(exe), url], creationflags=CREATE_NO_WINDOW)
    except Exception as exc:
        return {"ok": False, "browser": name, "url": url,
                "message": f"启动 {label} 失败：{exc}"}
    return {"ok": True, "browser": name, "url": url, "path": str(exe),
            "message": f"已打开 {label} 扩展页（{url}）"}


def open_plugin_dir(install_root: str | Path | None = None) -> dict:
    """在文件管理器中打开已释放的插件目录。"""
    root = Path(install_root) if install_root is not None else default_install_root()
    ext_dest = root / "extension"
    if not (ext_dest / "manifest.json").is_file():
        return {"ok": False, "path": str(ext_dest),
                "message": "插件尚未准备，请先点击「一键准备插件」"}
    try:
        if _is_windows():
            os.startfile(str(ext_dest))  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(ext_dest)], creationflags=CREATE_NO_WINDOW)
        else:
            subprocess.Popen(["xdg-open", str(ext_dest)], creationflags=CREATE_NO_WINDOW)
    except Exception as exc:
        return {"ok": False, "path": str(ext_dest),
                "message": f"打开插件目录失败：{exc}"}
    return {"ok": True, "path": str(ext_dest), "message": "已打开插件目录"}


# ------------------------------------------------------------------
# 状态与一键准备
# ------------------------------------------------------------------

def get_status(install_root: str | Path | None = None) -> dict:
    root = Path(install_root) if install_root is not None else default_install_root()
    ext_src = find_extension_source()
    host_src = find_host_exe_source()

    source_version = None
    if ext_src is not None:
        try:
            source_version = str(validate_manifest(ext_src).get("version") or "").strip() or None
        except PluginSetupError:
            source_version = None

    ext_dest = root / "extension"
    installed_version = _manifest_version(ext_dest)
    host_dest = root / "native-host" / "dist" / "bridge_host.exe"
    try:
        host_installed = host_dest.is_file() and host_dest.stat().st_size > 0
    except OSError:
        host_installed = False
    host_manifest = root / "native-host" / "com.downloadkit.bridge.json"
    host_manifest_ok = _host_manifest_ok(host_manifest, host_dest) if host_installed else False
    registry = _registry_status(host_manifest, host_manifest_ok)
    launcher_path = host_dest.parent / "launcher.json"
    launcher = _launcher_state(launcher_path)
    browsers = {
        "edge": _find_browser_exe("edge") is not None,
        "chrome": _find_browser_exe("chrome") is not None,
    }

    issues: list[str] = []
    if source_version is None:
        issues.append("找不到内置插件 source 或 extension/manifest.json 无效")
    elif installed_version is None:
        issues.append("插件尚未释放到本机")
    elif installed_version != source_version:
        issues.append(f"已安装插件 v{installed_version}，内置版本 v{source_version} 可更新")
    if host_src is None:
        issues.append("缺少内置 native-host/dist/bridge_host.exe")
    if not host_installed:
        issues.append("Native Host 尚未安装")
    if host_installed and not host_manifest_ok:
        issues.append("Native Host 清单缺失或无效")
    if not registry.get("chrome"):
        issues.append("Chrome Native Messaging Host 未注册")
    if not registry.get("edge"):
        issues.append("Edge Native Messaging Host 未注册")
    if not launcher.get("valid"):
        issues.append("launcher.json 未配置有效的自动拉起目标")

    ready = not issues
    return {
        "ok": True,
        "ready": ready,
        "platform_supported": _is_windows(),
        "install_root": str(root),
        "extension_dir": str(ext_dest),
        "extension_exists": (ext_dest / "manifest.json").is_file(),
        "source_version": source_version,
        "installed_version": installed_version,
        "source_available": ext_src is not None and host_src is not None,
        "host_exe_path": str(host_dest),
        "host_source_available": host_src is not None,
        "host_installed": host_installed,
        "host_manifest_path": str(host_manifest),
        "host_manifest_ok": host_manifest_ok,
        "launcher_path": str(launcher_path),
        "launcher": launcher,
        "registry": registry,
        "browsers": browsers,
        "preferred_browser": _preferred_browser(),
        "issues": issues,
        "message": "插件与 Native Host 已就绪" if ready else "；".join(issues),
    }


def prepare_plugin(install_root: str | Path | None = None,
                   write_registry: bool = True) -> dict:
    """释放插件、安装 host、写 launcher / host 清单并注册 HKCU 原生消息宿主。"""
    root = Path(install_root) if install_root is not None else default_install_root()
    if write_registry and not _is_windows():
        raise PluginSetupError("仅 Windows 桌面版支持一键准备浏览器插件")

    ext_src = find_extension_source()
    if ext_src is None:
        raise PluginSetupError(
            "安装包内置缺少 extension/manifest.json；请使用最新桌面版或重新构建")
    host_src = find_host_exe_source()
    if host_src is None:
        raise PluginSetupError(
            "安装包内置缺少 native-host/dist/bridge_host.exe；请重新构建桌面版")

    src_manifest = validate_manifest(ext_src)
    version = str(src_manifest.get("version") or "").strip()

    ext_dest = root / "extension"
    copied = copy_extension(ext_src, ext_dest)

    host_dest = root / "native-host" / "dist" / "bridge_host.exe"
    host_dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(host_src, host_dest)
    except OSError as exc:
        raise PluginSetupError(f"安装 bridge_host.exe 失败：{exc}")
    try:
        if not host_dest.is_file() or host_dest.stat().st_size == 0:
            raise PluginSetupError("bridge_host.exe 安装后校验失败")
    except OSError as exc:
        raise PluginSetupError(f"校验 bridge_host.exe 失败：{exc}")

    launcher_path = host_dest.parent / "launcher.json"
    launcher = _write_launcher_file(launcher_path, source_root=PROJECT_ROOT)

    host_manifest = root / "native-host" / "com.downloadkit.bridge.json"
    _write_json_file(host_manifest, _host_manifest_obj(host_dest))
    if not _host_manifest_ok(host_manifest, host_dest):
        raise PluginSetupError("native host 清单写入后校验失败")

    if write_registry:
        _write_registry_entries(host_manifest)

    status = get_status(root)
    status["ok"] = True
    status["prepared"] = True
    status["copied_files"] = copied
    if write_registry:
        status["message"] = (
            f"插件 v{version} 已准备完成（{copied} 个文件），Native Host 与浏览器注册已更新")
    else:
        status["message"] = (
            f"插件 v{version} 已准备完成（{copied} 个文件），Native Host 已安装（未写注册表）")
    if not launcher.get("valid"):
        status["message"] += "；未写入自动拉起配置"
    return status
