# -*- coding: utf-8 -*-
"""媒体工具（ffmpeg / ffprobe）管理（M4 轻量包按需化）。

轻量版不随包携带 ffmpeg/ffprobe；首次需要时按用户确认下载 Windows essentials
压缩包，校验 SHA256 后只解出 ffmpeg.exe / ffprobe.exe 到
%LOCALAPPDATA%/DownloadKit/tools/ffmpeg。也支持复用系统 PATH 或手动选择本地文件。

解析优先级：随包内置 → 手动指定（config）→ 按需下载缓存 → 系统 PATH。
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import sys
import threading
import time
import zipfile
from pathlib import Path

import httpx

from .proxy import get_proxy_for_platform
from .utils import load_config, save_config

logger = logging.getLogger(__name__)

FFMPEG_ZIP_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_SHA256_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip.sha256"
DOWNLOAD_CONNECT_TIMEOUT = 15.0
DOWNLOAD_READ_TIMEOUT = 120.0
CHUNK_SIZE = 64 * 1024
APPROX_SIZE_MB = 114


class FFmpegToolError(Exception):
    """媒体工具处理失败（文案可直接给用户看）。"""


_STATE_LOCK = threading.RLock()
_CANCEL_EVENT = threading.Event()
_THREAD: threading.Thread | None = None
_STATE: dict = {
    "status": "idle",      # idle / downloading / extracting / done / error / cancelled
    "progress": 0.0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "error": "",
    "message": "",
    "sha256": "",
}


def is_windows() -> bool:
    return sys.platform.startswith("win")


def _tool_exe_name(name: str) -> str:
    if is_windows():
        return name + ".exe"
    return name


def tools_dir() -> Path:
    override = (os.environ.get("DOWNLOADKIT_TOOLS_DIR") or "").strip()
    if override:
        return Path(override).expanduser()
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "DownloadKit" / "tools" / "ffmpeg"
    if is_windows():
        return Path.home() / "AppData" / "Local" / "DownloadKit" / "tools" / "ffmpeg"
    return Path.home() / ".local" / "share" / "DownloadKit" / "tools" / "ffmpeg"


def managed_ffmpeg_path() -> Path:
    return tools_dir() / _tool_exe_name("ffmpeg")


def managed_ffprobe_path() -> Path:
    return tools_dir() / _tool_exe_name("ffprobe")


def bundled_bin_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent / "bin"


def _source_for_path(path: str | None, managed: Path | None = None) -> str:
    if not path:
        return ""
    try:
        resolved = Path(path).resolve()
    except OSError:
        resolved = Path(path)
    if managed is not None:
        try:
            if resolved == managed.resolve():
                return "managed"
        except OSError:
            pass
    try:
        bundled = bundled_bin_dir().resolve()
        if resolved.parent == bundled:
            return "bundled"
    except OSError:
        pass
    return "system"


def resolve_tool(name: str, config: dict | None = None) -> tuple[str | None, str]:
    """返回 (可执行文件路径, 来源 bundled|manual|managed|system|空串)。"""
    exe_name = _tool_exe_name(name)
    # 1) 随包内置（exe 同级 / 源码项目根 bin/）
    try:
        bundled_candidate = bundled_bin_dir() / exe_name
        if bundled_candidate.is_file():
            return str(bundled_candidate), "bundled"
    except OSError:
        pass
    # 2) 手动指定（config general.ffmpeg_path / ffprobe_path）
    try:
        cfg = config if config is not None else load_config()
        gen = (cfg or {}).get("general", {}) or {}
        manual_key = "ffmpeg_path" if name == "ffmpeg" else "ffprobe_path"
        manual_raw = str(gen.get(manual_key) or "").strip()
        if manual_raw:
            manual = Path(manual_raw).expanduser()
            if manual.is_dir():
                manual = manual / exe_name
            if manual.is_file():
                return str(manual), "manual"
        # 只手动指定了 ffmpeg 时，自动复用同目录的 ffprobe
        if name == "ffprobe":
            ff_raw = str(gen.get("ffmpeg_path") or "").strip()
            if ff_raw:
                sibling = Path(ff_raw).expanduser()
                if sibling.is_dir():
                    sibling = sibling / exe_name
                elif sibling.is_file():
                    sibling = sibling.parent / exe_name
                if sibling.is_file():
                    return str(sibling), "manual"
    except Exception:
        pass
    # 3) 按需下载缓存目录
    try:
        managed = managed_ffmpeg_path() if name == "ffmpeg" else managed_ffprobe_path()
        if managed.is_file():
            return str(managed), "managed"
    except OSError:
        pass
    # 4) 系统 PATH
    found = shutil.which(name)
    if found:
        return found, "system"
    return None, ""


def _proxy_for_tools() -> str | None:
    try:
        return get_proxy_for_platform("update", load_config())
    except Exception:
        return None


def _set_state(**updates) -> None:
    with _STATE_LOCK:
        _STATE.update(updates)


def get_status() -> dict:
    ffmpeg_path, ffmpeg_source = resolve_tool("ffmpeg")
    ffprobe_path, ffprobe_source = resolve_tool("ffprobe")
    with _STATE_LOCK:
        download = dict(_STATE)
    cfg = load_config()
    gen = cfg.get("general", {}) or {}
    return {
        "ok": True,
        "ffmpeg_available": bool(ffmpeg_path),
        "ffprobe_available": bool(ffprobe_path),
        "ready": bool(ffmpeg_path and ffprobe_path),
        "ffmpeg_path": ffmpeg_path or "",
        "ffprobe_path": ffprobe_path or "",
        "ffmpeg_source": ffmpeg_source,
        "ffprobe_source": ffprobe_source,
        "managed_dir": str(tools_dir()),
        "managed_exists": managed_ffmpeg_path().is_file(),
        "manual_ffmpeg_path": str(gen.get("ffmpeg_path") or ""),
        "manual_ffprobe_path": str(gen.get("ffprobe_path") or ""),
        "download": download,
        "download_url": os.environ.get("DOWNLOADKIT_FFMPEG_ZIP_URL") or FFMPEG_ZIP_URL,
        "approx_size_mb": APPROX_SIZE_MB,
        "platform_supported": is_windows(),
        "message": _status_message(ffmpeg_path, ffmpeg_source, download),
    }


def _status_message(ffmpeg_path: str | None, source: str, download: dict) -> str:
    if ffmpeg_path:
        labels = {"bundled": "随包内置", "manual": "手动指定", "managed": "按需下载缓存", "system": "系统已安装"}
        return f"ffmpeg 可用（{labels.get(source, source)}）"
    status = download.get("status")
    if status == "downloading":
        return "正在下载 ffmpeg…"
    if status == "extracting":
        return "正在解压 ffmpeg…"
    if status == "error":
        return download.get("error") or "ffmpeg 下载失败"
    return "未检测到 ffmpeg，需要合并/转码时可一键下载"


def reset_state_for_tests() -> None:  # pragma: no cover - M5 单测隔离
    with _STATE_LOCK:
        _STATE.update({"status": "idle", "progress": 0.0, "downloaded_bytes": 0,
                       "total_bytes": 0, "error": "", "message": "", "sha256": ""})
    _CANCEL_EVENT.clear()


def _http_client(timeout: float | httpx.Timeout, proxy: str | None) -> httpx.Client:
    kwargs = {"timeout": timeout, "follow_redirects": True}
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


def start_download() -> dict:
    """后台下载并安装 ffmpeg/ffprobe 到工具缓存目录。"""
    if not is_windows() and not os.environ.get("DOWNLOADKIT_FFMPEG_ALLOW_NONWIN"):
        raise FFmpegToolError("按需下载目前仅提供 Windows 版 ffmpeg；其它系统请安装 ffmpeg 到系统 PATH")
    with _STATE_LOCK:
        if _STATE.get("status") in ("downloading", "extracting"):
            return get_status()
        _CANCEL_EVENT.clear()
        _STATE.update({
            "status": "downloading", "progress": 0.0, "downloaded_bytes": 0,
            "total_bytes": 0, "error": "", "message": "正在连接下载源…",
        })
    thread = threading.Thread(target=_download_worker, daemon=True, name="downloadkit-ffmpeg")
    global _THREAD
    _THREAD = thread
    thread.start()
    return get_status()


def cancel_download() -> dict:
    with _STATE_LOCK:
        if _STATE.get("status") in ("downloading", "extracting"):
            _CANCEL_EVENT.set()
            _STATE["message"] = "正在取消下载…"
    return get_status()


def _cleanup_files(*paths: Path | None) -> None:
    for path in paths:
        if path is None:
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def _download_worker() -> None:
    tools = tools_dir()
    zip_tmp = tools / "ffmpeg_essentials.zip.part"
    ffmpeg_part = tools / "ffmpeg.exe.part"
    ffprobe_part = tools / "ffprobe.exe.part"
    try:
        tools.mkdir(parents=True, exist_ok=True)
        zip_url = (os.environ.get("DOWNLOADKIT_FFMPEG_ZIP_URL") or FFMPEG_ZIP_URL).strip()
        sha_url = (os.environ.get("DOWNLOADKIT_FFMPEG_SHA256_URL") or FFMPEG_SHA256_URL).strip()
        proxy = _proxy_for_tools()
        # 先取校验值
        try:
            with _http_client(20.0, proxy) as client:
                sha_resp = client.get(sha_url, headers={"User-Agent": "DownloadKit-FFmpegSetup/1.0"})
            if sha_resp.status_code != 200:
                raise FFmpegToolError(f"获取 ffmpeg 校验值失败（HTTP {sha_resp.status_code}）")
            match = re.search(r"\b([a-fA-F0-9]{64})\b", sha_resp.text or "")
            if not match:
                raise FFmpegToolError("ffmpeg 校验值格式异常")
            expected_sha = match.group(1).lower()
        except FFmpegToolError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise FFmpegToolError(f"获取 ffmpeg 校验值失败：{exc}") from exc
        _set_state(sha256=expected_sha, message="正在下载 ffmpeg…")

        downloaded = 0
        total = 0
        timeout = httpx.Timeout(DOWNLOAD_READ_TIMEOUT, connect=DOWNLOAD_CONNECT_TIMEOUT)
        with _http_client(timeout, proxy) as client:
            with client.stream("GET", zip_url, headers={"User-Agent": "DownloadKit-FFmpegSetup/1.0"}) as resp:
                if resp.status_code != 200:
                    raise FFmpegToolError(f"下载 ffmpeg 失败（HTTP {resp.status_code}）")
                cl = resp.headers.get("content-length")
                if cl and str(cl).isdigit():
                    total = int(cl)
                _set_state(total_bytes=total)
                with open(zip_tmp, "wb") as handle:
                    for chunk in resp.iter_bytes(chunk_size=CHUNK_SIZE):
                        if _CANCEL_EVENT.is_set():
                            handle.close()
                            _cleanup_files(zip_tmp)
                            _set_state(status="cancelled", progress=0.0, downloaded_bytes=0,
                                       error="", message="已取消下载 ffmpeg")
                            return
                        if not chunk:
                            continue
                        handle.write(chunk)
                        downloaded += len(chunk)
                        progress = min((downloaded / total) if total > 0 else 0.0, 0.98)
                        _set_state(downloaded_bytes=downloaded, progress=progress)
        if _CANCEL_EVENT.is_set():
            _cleanup_files(zip_tmp)
            _set_state(status="cancelled", progress=0.0, downloaded_bytes=0, error="", message="已取消下载 ffmpeg")
            return

        # 校验压缩包 SHA256
        digest = hashlib.sha256()
        with open(zip_tmp, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        actual_sha = digest.hexdigest().lower()
        if actual_sha != expected_sha:
            raise FFmpegToolError("ffmpeg 压缩包校验失败（SHA256 不匹配），已删除下载文件")
        _set_state(status="extracting", progress=0.99, message="正在解压 ffmpeg…")

        # 只解出 ffmpeg.exe / ffprobe.exe
        try:
            zf = zipfile.ZipFile(zip_tmp)
        except zipfile.BadZipFile as exc:
            raise FFmpegToolError("ffmpeg 压缩包格式异常") from exc
        with zf:
            names = zf.namelist()
            def _find(exe_name: str) -> str | None:
                target = exe_name.lower()
                candidates = [n for n in names if n.replace("\\", "/").lower().endswith("/bin/" + target)]
                if not candidates:
                    candidates = [n for n in names if os.path.basename(n.replace("\\", "/")).lower() == target]
                return candidates[0] if candidates else None
            ffmpeg_member = _find("ffmpeg.exe")
            ffprobe_member = _find("ffprobe.exe")
            if not ffmpeg_member or not ffprobe_member:
                raise FFmpegToolError("ffmpeg 压缩包中缺少 ffmpeg.exe / ffprobe.exe")
            for member, part_path in ((ffmpeg_member, ffmpeg_part), (ffprobe_member, ffprobe_part)):
                if _CANCEL_EVENT.is_set():
                    # Windows 上文件仍被 ZipFile 持有句柄时无法删除：先关闭再清理
                    zf.close()
                    _cleanup_files(zip_tmp, ffmpeg_part, ffprobe_part)
                    _set_state(status="cancelled", progress=0.0, error="", message="已取消安装 ffmpeg")
                    return
                with zf.open(member) as src, open(part_path, "wb") as dst:
                    while True:
                        if _CANCEL_EVENT.is_set():
                            dst.close()
                            src.close()
                            zf.close()
                            _cleanup_files(zip_tmp, ffmpeg_part, ffprobe_part)
                            _set_state(status="cancelled", progress=0.0, error="", message="已取消安装 ffmpeg")
                            return
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                if part_path.stat().st_size < 1024:
                    raise FFmpegToolError("ffmpeg 工具文件异常（体积过小）")
                with open(part_path, "rb") as fh:
                    if fh.read(2) != b"MZ":
                        raise FFmpegToolError("ffmpeg 工具文件不是有效的 Windows 程序")
            os.replace(ffmpeg_part, managed_ffmpeg_path())
            os.replace(ffprobe_part, managed_ffprobe_path())
        _cleanup_files(zip_tmp)
        _set_state(status="done", progress=1.0, downloaded_bytes=downloaded,
                   total_bytes=total or downloaded, error="", message="ffmpeg / ffprobe 已就绪")
    except FFmpegToolError as exc:
        _cleanup_files(zip_tmp, ffmpeg_part, ffprobe_part)
        _set_state(status="error", error=str(exc), message=str(exc))
    except Exception as exc:  # noqa: BLE001
        _cleanup_files(zip_tmp, ffmpeg_part, ffprobe_part)
        _set_state(status="error", error=f"下载 ffmpeg 失败：{exc}", message=f"下载 ffmpeg 失败：{exc}")


def wait_download(timeout: float = 5.0) -> dict:  # pragma: no cover - 脚本/测试轮询
    thread = _THREAD
    if thread is not None:
        thread.join(timeout=timeout)
    return get_status()


def set_manual_paths(ffmpeg_path: str = "", ffprobe_path: str = "") -> dict:
    """保存用户手动选择的本地 ffmpeg / ffprobe 路径（清空传空串）。"""
    ff = (ffmpeg_path or "").strip().strip('"')
    fp = (ffprobe_path or "").strip().strip('"')
    if not ff and not fp:
        save_config({"general": {"ffmpeg_path": "", "ffprobe_path": ""}})
        result = get_status()
        result.update({"ok": True, "message": "已清除手动指定的 ffmpeg 路径"})
        return result
    if not ff:
        raise FFmpegToolError("请选择 ffmpeg.exe 文件")
    ff_path = Path(ff).expanduser()
    if ff_path.is_dir():
        ff_path = ff_path / _tool_exe_name("ffmpeg")
    if not ff_path.is_file():
        raise FFmpegToolError(f"找不到 ffmpeg 文件：{ff_path}")
    fp_path: Path | None = None
    if fp:
        cand = Path(fp).expanduser()
        if cand.is_dir():
            cand = cand / _tool_exe_name("ffprobe")
        if not cand.is_file():
            raise FFmpegToolError(f"找不到 ffprobe 文件：{cand}")
        fp_path = cand
    else:
        sibling = ff_path.parent / _tool_exe_name("ffprobe")
        if sibling.is_file():
            fp_path = sibling
    save_config({"general": {
        "ffmpeg_path": str(ff_path.resolve()),
        "ffprobe_path": str(fp_path.resolve()) if fp_path else "",
    }})
    result = get_status()
    note = "" if fp_path else "（未找到同目录 ffprobe，部分功能可能不可用）"
    result.update({"ok": True, "message": f"已使用手动指定的 ffmpeg：{ff_path}{note}"})
    return result
