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
import tempfile
from pathlib import Path

from downloadkit.utils import CREATE_NO_WINDOW

EXT_ID = "mnggeflphfhnlfjaolkjegmnokcbgeij"
HOST_NAME = "com.downloadkit.bridge"
ALLOWED_ORIGIN = f"chrome-extension://{EXT_ID}/"
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ── 商店上架配置（对齐 MDM 的「打开浏览器就能确认添加」）────────────────────
# 只有扩展真正上架到 Chrome Web Store / Edge Add-ons 后，这里填商店分配的 32 位
# 扩展 ID（a-p），浏览器才会认 registry 里的外部安装条目并在启动时弹出添加确认。
# 也可以用环境变量 DOWNLOADKIT_STORE_ID / DOWNLOADKIT_EDGE_STORE_ID 临时覆盖。
STORE_ID = ""
EDGE_STORE_ID = ""
STORE_UPDATE_URL_CHROME = "https://clients2.google.com/service/update2/crx"
STORE_UPDATE_URL_EDGE = "https://edge.microsoft.com/extensionwebstorebase/v1/crx"
EXTERNAL_EXTENSION_SPECS = (
    ("chrome", r"Google\Chrome\Extensions", STORE_UPDATE_URL_CHROME),
    ("edge", r"Microsoft\Edge\Extensions", STORE_UPDATE_URL_EDGE),
)

REGISTRY_SUBPATHS = (
    r"Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge",
    r"Microsoft\Edge\NativeMessagingHosts\com.downloadkit.bridge",
)
REGISTRY_BASE_DEFAULT = r"Software"
# 验收脚本/测试在真实注册表上演练 prepare 时必须隔离 HKCU：
# 设置 DOWNLOADKIT_REGISTRY_BASE（如 Software\DownloadKitAcceptance\Sandbox），
# 或显式传 registry_base，写入/读取都落到该子键下，不碰真实的 NativeMessagingHosts。
REGISTRY_BASE_ENV = "DOWNLOADKIT_REGISTRY_BASE"
REGISTRY_PATHS = tuple(rf"{REGISTRY_BASE_DEFAULT}\{p}" for p in REGISTRY_SUBPATHS)


def _registry_base(registry_base: str | None = None) -> str:
    raw = registry_base if registry_base is not None else os.environ.get(REGISTRY_BASE_ENV)
    base = str(raw or "").strip().strip("\\/")
    return base or REGISTRY_BASE_DEFAULT


def registry_paths(registry_base: str | None = None) -> tuple[str, str]:
    """返回 NativeMessagingHosts 注册表相对路径（默认 Software\\...）。"""
    base = _registry_base(registry_base)
    return tuple(rf"{base}\{p}" for p in REGISTRY_SUBPATHS)
BROWSER_URLS = {"edge": "edge://extensions/", "chrome": "chrome://extensions/"}
BROWSER_LABELS = {"edge": "Microsoft Edge", "chrome": "Google Chrome"}
BROWSER_PROCESS = {"edge": "msedge", "chrome": "chrome"}
REQUIRED_MANIFEST_FIELDS = (
    "manifest_version", "name", "version", "background", "action", "host_permissions",
)


class PluginSetupError(Exception):
    """插件准备失败（文案直接展示给用户）。"""


# Chromium 的安全加固会把外部进程命令行里的 edge:// / chrome:// 内部页地址
# 直接丢掉（实测冷启动、--single-argument、microsoft-edge: 协议、PostMessage
# 直发顶层窗口四种全被拦，只开出一个新标签页）。实测唯一可靠的后台办法
# 是走 UIA：给地址栏（Value 模式）直接写入地址 → 等下拉建议出现 →
# Invoke 与地址匹配的建议条目，浏览器即跳到该内部页。
# 用 PowerShell 的 System.Windows.Automation 完成，不留常驻进程。
_NAVIGATE_PS = r"""
param([string]$ProcessName, [string]$Url)
$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
} catch {
    Write-Output 'NO_UIA'; exit
}

# 1) 找浏览器主窗口（最多等 15 秒，浏览器可能还在启动）
$hwnd = [IntPtr]::Zero
$deadline = (Get-Date).AddSeconds(15)
while ((Get-Date) -lt $deadline) {
    $proc = Get-Process -Name $ProcessName -ErrorAction SilentlyContinue |
        Where-Object { $_.MainWindowHandle -ne 0 } |
        Select-Object -First 1
    if ($proc) { $hwnd = $proc.MainWindowHandle; break }
    Start-Sleep -Milliseconds 400
}
if ($hwnd -eq [IntPtr]::Zero) { Write-Output 'NO_WINDOW'; exit }

$win = [System.Windows.Automation.AutomationElement]::FromHandle($hwnd)
if (-not $win) { Write-Output 'NO_WINDOW'; exit }

# 2) 找地址栏：主窗口下带 Value 模式的 Edit，中英文文案都匹配
$cond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Edit)
$omni = $null
foreach ($ed in $win.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants, $cond)) {
    $name = $ed.Current.Name
    if ($name -match '地址|Address') { $omni = $ed; break }
}
if (-not $omni) { Write-Output 'NO_OMNIBOX'; exit }

$value = $omni.GetCurrentPattern(
    [System.Windows.Automation.ValuePattern]::Pattern)
$value.SetValue('')
Start-Sleep -Milliseconds 300
$value.SetValue($Url)

# 3) 下拉建议里找与地址匹配、可 Invoke 的条目（「已打开」切换条也算命中）。
#    建议列表偶发延迟出现，轮询最多约 4 秒。
$liCond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::ListItem)
$core = $Url -replace '^(\w+)://', ''
$pick = $null
for ($round = 0; $round -lt 8 -and -not $pick; $round++) {
    Start-Sleep -Milliseconds 500
    $items = $win.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants, $liCond)
    # 两轮挑选：先找「切换到已打开标签页」或 URL 开头的条目，
    # 再退而求其次；含「搜索/Search」的是 Bing 兜底建议，绝不选。
    $best = $null
    $fallback = $null
    foreach ($it in $items) {
        $name = $it.Current.Name
        if (-not $name) { continue }
        # 条目名不稳定：有时是「edge://extensions」，有时是
        # 「edge://extensions 当前已打开…」。统一按小写、去尾斜杠后比对。
        $low = $name.ToLower()
        if (-not ($low.StartsWith($Url.ToLower()) -or
                  $low.StartsWith($core.ToLower()))) { continue }
        if ($low -match '搜索|search') { continue }  # Bing 兜底建议，绝不选
        $norm = $low.TrimEnd('/')
        if ($norm -match '已打开|switch to tab' -or
            $norm -eq ($Url.ToLower().TrimEnd('/')) -or
            $norm -eq ($core.ToLower().TrimEnd('/'))) {
            if (-not $best) { $best = $it }
        } elseif (-not $fallback) {
            $fallback = $it
        }
    }
    if ($best) { $pick = $best } elseif ($fallback) { $pick = $fallback }
}
if ($pick) {
    try {
        $pick.GetCurrentPattern(
            [System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        Write-Output 'OK'
        exit
    } catch { }
}
Write-Output 'NO_SUGGESTION'
"""


def _navigate_browser_to(process: str, url: str) -> bool:
    """激活浏览器窗口并用地址栏导航到内部页。失败只降级，不抛错。"""
    if not _is_windows():
        return False
    # 参数必须走 -File：powershell -Command 会把 -ProcessName 一起吞进命令文本
    script_path = ""
    try:
        fd, script_path = tempfile.mkstemp(suffix=".ps1", prefix="dknav_")
        # PS 5.1 无 BOM 按 ANSI 读，中文文案必须带 BOM（utf-8-sig）
        with os.fdopen(fd, "w", encoding="utf-8-sig") as f:
            f.write(_NAVIGATE_PS)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", script_path, "-ProcessName", process, "-Url", url],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=45,
            creationflags=CREATE_NO_WINDOW,
        )
        return "OK" in (proc.stdout or "")
    except Exception:
        return False
    finally:
        try:
            if script_path:
                os.unlink(script_path)
        except OSError:
            pass


def _is_windows() -> bool:
    return sys.platform.startswith("win")


def _valid_extension_id(value: str) -> bool:
    return bool(value) and len(value) == 32 and all("a" <= ch <= "p" for ch in value)


def _configured_store_ids() -> dict[str, str]:
    """返回已配置的商店扩展 ID（chrome=CWS，edge=Edge Add-ons）；无效/未填写为空串。"""
    chrome_id = (os.environ.get("DOWNLOADKIT_STORE_ID") or STORE_ID or "").strip()
    edge_id = (os.environ.get("DOWNLOADKIT_EDGE_STORE_ID") or EDGE_STORE_ID or "").strip()
    return {
        "chrome": chrome_id if _valid_extension_id(chrome_id) else "",
        "edge": edge_id if _valid_extension_id(edge_id) else "",
    }


def _allowed_origins() -> list[str]:
    """Native Host 允许的来源：本地解压版固定 ID + 各商店上架后的 ID。"""
    ids = [EXT_ID]
    for value in _configured_store_ids().values():
        if value and value not in ids:
            ids.append(value)
    return [f"chrome-extension://{item}/" for item in ids]


def _store_page_url(browser: str) -> str | None:
    """返回商店详情页；未上架或未配置 ID 时返回 None（退回扩展管理页）。"""
    stores = _configured_store_ids()
    if browser == "chrome":
        if stores["chrome"]:
            return f"https://chromewebstore.google.com/detail/downloadkit/{stores['chrome']}"
        return None
    if browser == "edge":
        if stores["edge"]:
            return f"https://microsoftedge.microsoft.com/addons/detail/{stores['edge']}"
        if stores["chrome"]:
            # Edge 允许其他商店扩展后，可直接从 Chrome Web Store 安装
            return f"https://chromewebstore.google.com/detail/downloadkit/{stores['chrome']}"
        return None
    return None


def _connected_marker_path() -> Path:
    """Native Host 在扩展启动握手时写入的连接标记文件。"""
    return Path.home() / ".downloadkit" / "plugin_connected.json"


def _connected_state() -> dict:
    """读取插件连接标记：只有扩展真的在浏览器里运行并发过 hello 才算 connected。"""
    out = {
        "connected": False,
        "connections": {},
        "connected_browsers": [],
        "connected_version": None,
        "latest_browser": None,
    }
    try:
        data = json.loads(_connected_marker_path().read_text(encoding="utf-8"))
    except Exception:
        return out
    if not isinstance(data, dict):
        return out
    connections = data.get("connections")
    if not isinstance(connections, dict):
        return out
    cleaned: dict[str, dict] = {}
    for name, info in connections.items():
        if not isinstance(info, dict):
            continue
        cleaned[str(name)] = {
            "version": str(info.get("version") or "").strip(),
            "connected_at": str(info.get("connected_at") or "").strip(),
        }
    out["connections"] = cleaned
    out["connected_browsers"] = sorted(cleaned.keys())
    out["connected"] = bool(cleaned)
    if cleaned:
        latest_name, latest = max(cleaned.items(), key=lambda kv: kv[1].get("connected_at") or "")
        out["latest_browser"] = latest_name
        out["connected_version"] = latest.get("version") or None
    return out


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
        "allowed_origins": _allowed_origins(),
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
    if origins != _allowed_origins():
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

def _write_registry_entries(manifest_path: Path, registry_base: str | None = None) -> None:
    if not _is_windows():
        raise PluginSetupError("仅 Windows 支持写入 Native Messaging Host 注册表")
    import winreg

    paths = registry_paths(registry_base)
    value = str(manifest_path.resolve())
    for rel in paths:
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, rel, 0,
                                    winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)
        except OSError as exc:
            raise PluginSetupError(f"写入注册表失败 HKCU\\{rel}: {exc}")
    for rel in paths:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rel) as key:
                stored, _ = winreg.QueryValueEx(key, "")
        except OSError as exc:
            raise PluginSetupError(f"读取注册表校验失败 HKCU\\{rel}: {exc}")
        if stored != value:
            raise PluginSetupError(f"注册表写入校验失败 HKCU\\{rel}: {stored}")


def _registry_status(manifest_path: Path, manifest_ok: bool,
                     registry_base: str | None = None) -> dict:
    out = {"available": _is_windows(), "chrome": False, "edge": False,
           "paths": {}, "base": _registry_base(registry_base)}
    if not _is_windows():
        return out
    import winreg

    target = os.path.normcase(os.path.abspath(str(manifest_path)))
    for name, rel in zip(("chrome", "edge"), registry_paths(registry_base)):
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


def _write_external_extension_entries(registry_base: str | None = None) -> list[str]:
    """若配置了商店 ID，写 HKCU 外部扩展条目让浏览器启动时自动提示安装。

    对齐 MDM（crates/nmhost/src/main.rs）：Chrome 读取
    HKCU\\Software\\Google\\Chrome\\Extensions\\<商店ID> 的 update_url，
    只对已在 Chrome Web Store 上架的扩展生效；未上架 / 未配置 ID 时不写。
    """
    if not _is_windows():
        return []
    import winreg

    base = _registry_base(registry_base)
    stores = _configured_store_ids()
    written: list[str] = []
    for name, rel_base, update_url in EXTERNAL_EXTENSION_SPECS:
        store_id = stores.get(name, "")
        if not store_id:
            continue
        rel = f"{base}\\{rel_base}\\{store_id}"
        try:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, rel, 0,
                                    winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, "update_url", 0, winreg.REG_SZ, update_url)
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rel) as key:
                stored, _ = winreg.QueryValueEx(key, "update_url")
        except OSError as exc:
            raise PluginSetupError(f"写入浏览器外部扩展注册失败 HKCU\\{rel}: {exc}")
        if stored != update_url:
            raise PluginSetupError(f"浏览器外部扩展注册校验失败 HKCU\\{rel}: {stored}")
        written.append(rel)
    return written


def _external_extension_status(store_ids: dict[str, str] | None = None,
                               registry_base: str | None = None) -> dict:
    out = {"available": _is_windows(), "chrome": False, "edge": False, "paths": {}}
    if not _is_windows():
        return out
    import winreg

    base = _registry_base(registry_base)
    stores = store_ids or _configured_store_ids()
    for name, rel_base, expected_url in EXTERNAL_EXTENSION_SPECS:
        store_id = stores.get(name, "")
        if not store_id:
            continue
        rel = f"{base}\\{rel_base}\\{store_id}"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rel) as key:
                stored, _ = winreg.QueryValueEx(key, "update_url")
        except OSError:
            continue
        if isinstance(stored, str) and stored.strip().lower() == expected_url.lower():
            out[name] = True
            out["paths"][name] = rel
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
    """打开浏览器的商店详情页（已上架）或扩展管理页（未上架时的手动加载兜底）。"""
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
    store_url = _store_page_url(name)
    url = store_url or BROWSER_URLS[name]
    mode = "store" if store_url else "extensions"
    label = BROWSER_LABELS[name]
    exe = _find_browser_exe(name)
    if exe is None:
        return {"ok": False, "browser": name, "url": url,
                "message": f"未找到 {label}，请手动打开 {url}"}
    try:
        subprocess.Popen([str(exe), "--new-window", url], creationflags=CREATE_NO_WINDOW)
    except Exception as exc:
        return {"ok": False, "browser": name, "url": url,
                "message": f"启动 {label} 失败：{exc}"}
    # 命令行传内部页地址会被 Chromium 安全加固丢弃（实测），补一步地址栏导航。
    navigated = False
    if mode == "extensions":
        navigated = _navigate_browser_to(BROWSER_PROCESS[name], url)
    if store_url:
        message = f"已打开 {label} 商店页，点「添加扩展 / 获取」并确认即可"
    elif navigated:
        message = f"已打开 {label} 扩展页（{url}）"
    else:
        message = (f"{label} 已打开，但没能自动跳转，请在地址栏输入 {url} 后回车")
    return {"ok": True, "browser": name, "url": url, "path": str(exe),
            "mode": mode, "navigated": navigated, "message": message}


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

def get_status(install_root: str | Path | None = None,
               registry_base: str | None = None) -> dict:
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
    registry = _registry_status(host_manifest, host_manifest_ok, registry_base)
    launcher_path = host_dest.parent / "launcher.json"
    launcher = _launcher_state(launcher_path)
    browsers = {
        "edge": _find_browser_exe("edge") is not None,
        "chrome": _find_browser_exe("chrome") is not None,
    }
    connected = _connected_state()
    store_ids = _configured_store_ids()
    external_registry = _external_extension_status(store_ids, registry_base)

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
        "connected": connected["connected"],
        "connected_browsers": connected["connected_browsers"],
        "connected_version": connected["connected_version"],
        "latest_browser": connected["latest_browser"],
        "connections": connected["connections"],
        "store_listed": bool(store_ids["chrome"] or store_ids["edge"]),
        "store": {
            "listed": bool(store_ids["chrome"] or store_ids["edge"]),
            "chrome_id": store_ids["chrome"],
            "edge_id": store_ids["edge"],
            "chrome_page": _store_page_url("chrome") or "",
            "edge_page": _store_page_url("edge") or "",
            "external_registry": external_registry,
        },
        "issues": issues,
        "message": "插件与 Native Host 已就绪" if ready else "；".join(issues),
    }


def prepare_plugin(install_root: str | Path | None = None,
                   write_registry: bool = True,
                   registry_base: str | None = None) -> dict:
    """释放插件、安装 host、写 launcher / host 清单并注册 HKCU 原生消息宿主。

    registry_base：注册表根子键（默认 Software），验收/测试演练时传入或设置
    环境变量 DOWNLOADKIT_REGISTRY_BASE 可隔离到临时子键，不污染真实 HKCU 项。
    """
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

    external_registered: list[str] = []
    if write_registry:
        _write_registry_entries(host_manifest, registry_base)
        external_registered = _write_external_extension_entries(registry_base)

    status = get_status(root, registry_base)
    status["ok"] = True
    status["prepared"] = True
    status["copied_files"] = copied
    status["external_registered"] = external_registered
    if write_registry:
        status["message"] = (
            f"插件 v{version} 已准备完成（{copied} 个文件），Native Host 与浏览器注册已更新")
        if external_registered:
            status["message"] += "；已注册商店外部安装，重启浏览器会自动提示确认添加"
    else:
        status["message"] = (
            f"插件 v{version} 已准备完成（{copied} 个文件），Native Host 已安装（未写注册表）")
    if not launcher.get("valid"):
        status["message"] += "；未写入自动拉起配置"
    return status
