# -*- coding: utf-8 -*-
"""自动更新（M2）。

流程：
  1. check_for_update() 请求 GitHub Releases latest（可用环境变量覆盖地址）
     读取版本号、更新说明与资产，比较语义化版本。
  2. 打包版（PyInstaller frozen）可 start_download() 后台下载 exe 到
     %LOCALAPPDATA%/DownloadKit/updates/，校验大小 / SHA256 / PE 头。
  3. install_update() 写一个 PowerShell 替换脚本并拉起：等当前进程退出后
     备份旧 exe 为 .old，用新版替换当前 exe 路径（保留快捷方式/自启路径），
     再启动新版。
  4. 源码运行仅提示有新版本并可打开发布页，绝不改写仓库文件。

GitHub 仓库尚无 Release（接口 404）时按「暂无已发布版本」处理，不报错打扰。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx

from .proxy import get_proxy_for_platform
from .utils import load_config

logger = logging.getLogger(__name__)

DEFAULT_UPDATE_API = "https://api.github.com/repos/an-qiong1/downloadkit/releases/latest"
DEFAULT_RELEASE_PAGE = "https://github.com/an-qiong1/downloadkit/releases/latest"
DOWNLOAD_CHUNK_SIZE = 64 * 1024
DOWNLOAD_CONNECT_TIMEOUT = 15.0
DOWNLOAD_READ_TIMEOUT = 60.0
# 成功结果短期复用，避免前端心跳/用户连续点击反复消耗匿名 GitHub API 配额。
UPDATE_CHECK_CACHE_TTL = 300.0
UPDATE_RATE_LIMIT_BACKOFF = 60.0
SHA256_FETCH_ATTEMPTS = 3
SHA256_RETRY_DELAY = 0.25


class UpdateError(Exception):
    """自动更新失败（文案可直接给用户看）。"""


class UpdateNotFound(UpdateError):
    """发布源暂未提供可用版本（例如仓库还没有 Release）。"""


# ------------------------------------------------------------------
# 状态（内存态，随进程）
# ------------------------------------------------------------------

_STATE_LOCK = threading.RLock()
_DOWNLOAD_CANCEL = threading.Event()
_DOWNLOAD_THREAD: threading.Thread | None = None
_RATE_LIMIT_UNTIL = 0.0

_STATE: dict = {
    "status": "idle",          # idle / checking / up_to_date / available / downloading / downloaded / installing / error
    "current_version": "",
    "latest_version": "",
    "release_name": "",
    "release_notes": "",
    "release_url": DEFAULT_RELEASE_PAGE,
    "published_at": "",
    "asset_name": "",
    "asset_url": "",
    "asset_size": 0,
    "asset_sha256": "",
    "verification_mode": "",
    "downloaded_path": "",
    "downloaded_version": "",
    "downloaded_bytes": 0,
    "progress": 0.0,
    "update_available": False,
    "can_self_update": False,
    "frozen": False,
    "edition": "full",
    "error": "",
    "message": "",
    "last_checked": 0.0,
    # 以下下划线字段仅进程内使用，不通过 /api/update/* 返回。
    "_cache_key": "",
    "_cache_at": 0.0,
    "_cached_fields": {},
    "_from_cache": False,
}


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


def _build_info_path() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent / "BUILD_INFO.json"
    return _project_root() / "BUILD_INFO.json"


def read_build_info() -> dict:
    try:
        data = json.loads(_build_info_path().read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def current_edition() -> str:
    """构建版本：full（完整版）/ lite（轻量版）。源码态按 full 处理。"""
    env = (os.environ.get("DOWNLOADKIT_EDITION") or "").strip().lower()
    if env in ("full", "lite"):
        return env
    if is_frozen():
        info = read_build_info()
        edition = str(info.get("edition") or "").strip().lower()
        if edition in ("full", "lite"):
            return edition
    return "full"


def get_current_version() -> str:
    """当前版本号：打包态读 exe 旁 BUILD_INFO；源码态读 pyproject.toml。"""
    if is_frozen():
        info = read_build_info()
        if info.get("version"):
            return str(info["version"]).strip()
    else:
        pyproject = _project_root() / "pyproject.toml"
        try:
            import tomllib

            with open(pyproject, "rb") as f:
                version = str(tomllib.load(f).get("project", {}).get("version") or "").strip()
            if version:
                return version
        except Exception:
            pass
    info = read_build_info()
    if info.get("version"):
        return str(info["version"]).strip()
    try:
        from . import __version__  # type: ignore

        return str(__version__)
    except Exception:
        return "0.0.0"


def get_version_info() -> dict:
    info = read_build_info()
    return {
        "version": get_current_version(),
        "commit": str(info.get("commit") or "unknown"),
        "build_time": str(info.get("build_time") or "unknown"),
        "edition": current_edition(),
        "frozen": is_frozen(),
    }


# ------------------------------------------------------------------
# 版本比较
# ------------------------------------------------------------------

# 预发布阶段先后：正式版 > rc > beta > alpha > pre > dev
_STAGE_RANK = {"dev": -4, "pre": -3, "alpha": -2, "beta": -1, "rc": 0}


def parse_version(text: str) -> tuple[tuple[int, ...], tuple[int, int]] | None:
    """解析版本号为 (数字段, (阶段序, 阶段序号))；无法解析返回 None。

    第二项是 (stage_rank, stage_seq)：
      · 正式版 / 纯数字构建后缀 → (2, 0)，排在所有预发布之后；
      · rc/beta/alpha 等预发布 → (_STAGE_RANK[stage], 尾随数字)，
         stage 之间按 rc > beta > alpha 排，同 stage 按序号（rc1 < rc2）排。
    这样 tuple 比较天然给出 semver 预发布先后顺序，不会把 rc1/rc2 或
     alpha/beta 压成同一个值（旧实现只留 0/1 标志，预发布间无法比较）。
    """
    raw = str(text or "").strip().lstrip("vV")
    match = re.match(r"^(\d+(?:\.\d+)*)(.*)$", raw)
    if not match:
        return None
    core, rest = match.group(1), match.group(2)
    suffix = ""
    if rest:
        # 允许紧跟已知预发布标识（1.2.3rc1），或用 - + _ 分隔的后缀（1.2.3-rc1 / +5 / _beta）；
        # 其余尾巴（1..2、1.x.0、1,2,3、1.2.3. 等）一律视为无法解析。
        attached = re.match(r"^(alpha|beta|rc|pre|dev)[A-Za-z0-9]*(?:[._-][A-Za-z0-9]+)*$",
                            rest, re.IGNORECASE)
        separated = re.match(r"^[-+_]([A-Za-z0-9]+(?:[._-][A-Za-z0-9]+)*)$", rest)
        if attached is None and separated is None:
            return None
        suffix = rest.lstrip("-+_")
    nums = tuple(int(part) for part in core.split("."))
    while len(nums) < 3:
        nums += (0,)

    stage_match = re.match(r"^(alpha|beta|rc|pre|dev)", suffix, re.IGNORECASE) if suffix else None
    if stage_match:
        stage = stage_match.group(1).lower()
        tail = suffix[stage_match.end():]
        seq_match = re.search(r"(\d+)", tail)
        seq = int(seq_match.group(1)) if seq_match else 0
        stage_key = (_STAGE_RANK[stage], seq)
    else:
        stage_key = (2, 0)  # 正式版 / 纯数字构建后缀
    return nums, stage_key


def is_newer_version(latest: str, current: str) -> bool:
    parsed_latest = parse_version(latest)
    parsed_current = parse_version(current)
    if parsed_latest is None or parsed_current is None:
        return False
    return parsed_latest > parsed_current


# ------------------------------------------------------------------
# 状态快照
# ------------------------------------------------------------------

def _updates_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "DownloadKit" / "updates"
    if sys.platform.startswith("win"):
        return Path.home() / "AppData" / "Local" / "DownloadKit" / "updates"
    return Path.home() / ".local" / "share" / "DownloadKit" / "updates"


def _update_api_url() -> str:
    return (os.environ.get("DOWNLOADKIT_UPDATE_API") or "").strip() or DEFAULT_UPDATE_API


def _release_page_url() -> str:
    return (os.environ.get("DOWNLOADKIT_RELEASE_PAGE") or "").strip() or DEFAULT_RELEASE_PAGE


def _proxy_for_update(config: dict | None = None) -> str | None:
    try:
        return get_proxy_for_platform("update", config if config is not None else load_config())
    except Exception:
        return None


def _rate_limit_remaining(now: float | None = None) -> float:
    """距离 GitHub 限流退避结束还剩多少秒。"""
    current = time.time() if now is None else now
    with _STATE_LOCK:
        return max(0.0, float(_RATE_LIMIT_UNTIL) - current)


def _set_rate_limit(seconds: float) -> None:
    """记录退避截止时间；多次 429 取较晚者，不缩短已有退避。"""
    global _RATE_LIMIT_UNTIL
    try:
        wait = float(seconds)
    except (TypeError, ValueError):
        wait = UPDATE_RATE_LIMIT_BACKOFF
    wait = max(1.0, min(wait, 3600.0))
    with _STATE_LOCK:
        _RATE_LIMIT_UNTIL = max(float(_RATE_LIMIT_UNTIL), time.time() + wait)


def _retry_after_seconds(resp: httpx.Response) -> float:
    """优先遵循 GitHub 的 Retry-After / X-RateLimit-Reset，缺省退避 60 秒。"""
    raw = (resp.headers.get("retry-after") or "").strip()
    if raw.isdigit():
        return float(raw)
    reset = (resp.headers.get("x-ratelimit-reset") or "").strip()
    if reset.isdigit():
        delta = float(int(reset) - int(time.time()))
        if delta > 0:
            return delta
    return UPDATE_RATE_LIMIT_BACKOFF


def _update_cache_key(current: str | None = None) -> str:
    return "|".join([
        _update_api_url(),
        str(current if current is not None else get_current_version()),
        current_edition(),
    ])


def _remember_check_cache(cache_key: str) -> None:
    """成功检查后记住公开结果字段，供 TTL 内直接复用或限流时兜底。"""
    with _STATE_LOCK:
        _STATE["_cache_key"] = cache_key
        _STATE["_cache_at"] = time.time()
        _STATE["_from_cache"] = False
        _STATE["_cached_fields"] = {
            key: value for key, value in _STATE.items() if not key.startswith("_")
        }


def _restore_cached_check(cache_key: str) -> dict | None:
    """限流期间恢复上次成功检查结果；不覆盖更新的下载态。"""
    with _STATE_LOCK:
        cached = _STATE.get("_cached_fields")
        if not isinstance(cached, dict) or not cached:
            return None
        if _STATE.get("_cache_key") != cache_key:
            return None
        current = dict(_STATE)
        restored = dict(cached)
        downloaded_path = str(current.get("downloaded_path") or "")
        if (
            current.get("status") == "downloaded"
            and downloaded_path
            and Path(downloaded_path).is_file()
            and current.get("downloaded_version") == restored.get("latest_version")
        ):
            for key in (
                "status", "downloaded_path", "downloaded_version",
                "downloaded_bytes", "progress", "message",
            ):
                if key in current:
                    restored[key] = current[key]
        restored["error"] = ""
        restored["_from_cache"] = True
        _STATE.update(restored)
        _STATE["_cache_key"] = cache_key
    return get_status_snapshot()


def get_status_snapshot() -> dict:
    with _STATE_LOCK:
        # 下划线字段（缓存/内部数据）不通过 API 暴露。
        state = {key: value for key, value in _STATE.items() if not key.startswith("_")}
        from_cache = bool(_STATE.get("_from_cache"))
    state["current_version"] = get_current_version()
    if not state.get("verification_mode"):
        state["verification_mode"] = (
            "sha256" if state.get("asset_sha256")
            else ("size_pe" if state.get("asset_url") else "")
        )
    state["from_cache"] = from_cache
    state["retry_after"] = _rate_limit_remaining()
    state["frozen"] = is_frozen()
    state["edition"] = current_edition()
    state["can_self_update"] = bool(state.get("update_available") and state.get("asset_url") and state.get("frozen"))
    # 下载缓存文件被手动删除后同步清掉下载态，避免安装时才发现文件没了
    downloaded = state.get("downloaded_path") or ""
    if state.get("status") == "downloaded" and downloaded and not Path(downloaded).is_file():
        updates = {"status": "available" if _STATE.get("update_available") else "idle",
                   "downloaded_path": "", "downloaded_version": "",
                   "progress": 0.0, "downloaded_bytes": 0,
                   "message": "更新缓存文件不存在，请重新下载"}
        with _STATE_LOCK:
            _STATE.update(updates)
        # 只同步变动字段，不能整体 state = dict(_STATE)：那会把上面 232/233 行
        # 写入的 frozen/edition（运行时真值）覆盖回 _STATE 的初值 False，
        # 导致打包版短暂显示「源码模式」并隐藏下载按钮。
        state.update(updates)
    state["can_self_update"] = bool(state.get("update_available") and state.get("asset_url") and state.get("frozen"))
    return state


def _set_state(**updates) -> None:
    with _STATE_LOCK:
        _STATE.update(updates)


def reset_state_for_tests() -> None:  # pragma: no cover - 供后续 M5 单测隔离用
    global _RATE_LIMIT_UNTIL
    with _STATE_LOCK:
        _STATE.update({
            "status": "idle", "latest_version": "", "release_name": "", "release_notes": "",
            "release_url": _release_page_url(), "published_at": "", "asset_name": "",
            "asset_url": "", "asset_size": 0, "asset_sha256": "", "verification_mode": "", "downloaded_path": "",
            "downloaded_version": "", "downloaded_bytes": 0, "progress": 0.0,
            "update_available": False, "can_self_update": False, "error": "",
            "message": "", "last_checked": 0.0,
            "_cache_key": "", "_cache_at": 0.0, "_cached_fields": {}, "_from_cache": False,
        })
    _RATE_LIMIT_UNTIL = 0.0
    _DOWNLOAD_CANCEL.clear()


# ------------------------------------------------------------------
# 检查更新
# ------------------------------------------------------------------

def _http_client(timeout: float | httpx.Timeout, proxy: str | None) -> httpx.Client:
    kwargs = {"timeout": timeout, "follow_redirects": True}
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


def fetch_latest_release(api_url: str | None = None, timeout: float = 10.0,
                         proxy: str | None = None) -> dict:
    """请求 GitHub Releases latest，返回 release JSON；异常转成 UpdateError。"""
    url = api_url or _update_api_url()
    headers = {
        "User-Agent": f"DownloadKit-Updater/{get_current_version()}",
        "Accept": "application/vnd.github+json",
    }
    try:
        with _http_client(timeout, proxy) as client:
            resp = client.get(url, headers=headers)
    except httpx.TimeoutException as exc:
        raise UpdateError("检查更新超时，请检查网络或代理设置") from exc
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"检查更新失败：{exc}") from exc
    if resp.status_code == 404:
        raise UpdateNotFound("暂未找到已发布的版本")
    if resp.status_code in (403, 429):
        _set_rate_limit(_retry_after_seconds(resp))
        raise UpdateError("更新源访问受限（可能是请求过频），请稍后再试")
    if resp.status_code != 200:
        raise UpdateError(f"检查更新失败（HTTP {resp.status_code}）")
    try:
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise UpdateError("更新接口返回格式异常") from exc
    if not isinstance(data, dict):
        raise UpdateError("更新接口返回格式异常")
    return data


def _asset_version_numbers(name: str) -> list[tuple[int, ...]]:
    """从文件名里提取版本号数字段（如 downloadkit_v0.10.0.exe -> [(0, 10, 0)]）。"""
    numbers: list[tuple[int, ...]] = []
    for match in re.finditer(r"(?<![A-Za-z0-9])v?(\d+(?:\.\d+)+)(?![0-9])", name, re.IGNORECASE):
        parsed = parse_version(match.group(1))
        if parsed is not None:
            numbers.append(parsed[0])
    return numbers


def _pick_exe_asset(assets: list, version: str, edition: str) -> dict | None:
    wanted = parse_version(str(version or ""))
    candidates = []
    for asset in assets or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        if not name.lower().endswith(".exe"):
            continue
        # 文件名里明确带了别的版本号时直接排除，避免把旧版 exe 当新版安装；
        # 不带版本号的通用名（如 downloadkit-setup.exe）仍保留为候选。
        if wanted is not None:
            found_versions = _asset_version_numbers(name)
            if found_versions and wanted[0] not in found_versions:
                continue
        candidates.append(asset)
    if not candidates:
        return None

    def score(asset: dict) -> int:
        name = str(asset.get("name") or "").lower()
        points = 0
        if str(version or "").strip().lstrip("vV").lower() in name:
            points += 4
        is_lite = "lite" in name or "轻量" in name
        if edition == "lite":
            points += 3 if is_lite else 0
        else:
            points += 2 if not is_lite else 0
        return points

    candidates.sort(key=score, reverse=True)
    return candidates[0]


def _sleep_before_retry(seconds: float) -> None:
    time.sleep(seconds)


def _find_sha256_from_release_assets(assets: list, target_name: str,
                                      proxy: str | None = None) -> str:
    """从 release 附件里找 <asset>.sha256 或 SHA256SUMS.txt 中的哈希。

    校验和文件偶发受 GitHub 限流影响，遇到 429/5xx/网络错误时做少量重试；
    404 或不含目标文件名的清单不重试，继续尝试下一份校验附件。
    """
    if not target_name:
        return ""
    checksum_assets: list[dict] = []
    for asset in assets or []:
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name") or "")
        low = name.lower()
        if low == f"{target_name}.sha256".lower() or low in ("sha256sums.txt", "checksums.txt", "sha256sums"):
            checksum_assets.append(asset)
    for asset in checksum_assets:
        # GitHub Release 资产的 api url（api.github.com/.../assets/<id>）默认返回
        # JSON 元数据，必须带 Accept: application/octet-stream 才拿文件正文；
        # browser_download_url 则直接是正文。优先后者，url 兜底并强制 header。
        url = str(asset.get("browser_download_url") or asset.get("url") or "")
        if not url:
            continue
        headers = {"Accept": "application/octet-stream"}
        text = None
        for attempt in range(SHA256_FETCH_ATTEMPTS):
            retryable = True
            try:
                with _http_client(10.0, proxy) as client:
                    resp = client.get(url, headers=headers)
                if resp.status_code == 200:
                    text = resp.text
                    break
                retryable = resp.status_code in (403, 429) or resp.status_code >= 500
                if not retryable:
                    break
            except Exception:
                pass
            if attempt + 1 < SHA256_FETCH_ATTEMPTS:
                _sleep_before_retry(SHA256_RETRY_DELAY * (attempt + 1))
        if text is None:
            continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        target_low = target_name.lower()
        # 目标专属的 <asset>.sha256 整份都属于目标：优先取写明文件名的行，兼容只有一行裸哈希。
        if str(asset.get("name") or "").lower() == f"{target_low}.sha256":
            ordered = sorted(lines, key=lambda ln: target_low not in ln.lower())
            for line in ordered:
                match = re.search(r"\b([a-fA-F0-9]{64})\b", line)
                if match:
                    return match.group(1).lower()
            continue
        # 清单文件（SHA256SUMS.txt 等）：只认明确列出目标文件名的行，不能借用其它文件的哈希。
        for line in lines:
            if target_low not in line.lower():
                continue
            match = re.search(r"\b([a-fA-F0-9]{64})\b", line)
            if match:
                return match.group(1).lower()
        # 兼容清单只有单独一行裸哈希（没有文件名）的情况
        if len(lines) == 1:
            match = re.search(r"\b([a-fA-F0-9]{64})\b", lines[0])
            if match and not re.sub(r"[\s*]", "", lines[0]).strip("abcdefABCDEF0123456789"):
                return match.group(1).lower()
    return ""


def check_for_update(config: dict | None = None, timeout: float = 10.0, *,
                     force: bool = False) -> dict:
    """检查最新版本并更新状态；不会抛出网络错误（写进 state.error）。

    非 force 调用成功结果在 UPDATE_CHECK_CACHE_TTL 内直接复用；手动检查
    （force=True）跳过新鲜缓存，但 GitHub 429/403 限流退避仍然生效，
    按 Retry-After / X-RateLimit-Reset 退避，期间优先返回上次成功缓存。
    """
    current = get_current_version()
    cache_key = _update_cache_key(current)
    now = time.time()
    should_restore = False
    with _STATE_LOCK:
        if _STATE.get("status") in ("checking", "downloading", "installing"):
            return get_status_snapshot()
        was_downloaded = _STATE.get("status") == "downloaded"
        cached_key = str(_STATE.get("_cache_key") or "")
        cache_at = float(_STATE.get("_cache_at") or 0.0)
        cache_fresh = (
            not force
            and cached_key == cache_key
            and cache_at > 0
            and (now - cache_at) < UPDATE_CHECK_CACHE_TTL
            and _STATE.get("status") != "error"
        )
        if cache_fresh:
            _STATE["_from_cache"] = True
            _STATE["error"] = ""
            return get_status_snapshot()
        if _rate_limit_remaining(now) > 0:
            if cached_key == cache_key and _STATE.get("_cached_fields"):
                should_restore = True
            else:
                message = "更新源访问受限（可能是请求过频），请稍后再试"
                _STATE.update({
                    "status": "error", "error": message, "message": message,
                    "last_checked": now, "_from_cache": False,
                })
                return get_status_snapshot()
        else:
            _STATE.update({
                "status": "checking", "error": "", "message": "正在检查更新…",
                "_from_cache": False,
            })
    if should_restore:
        restored = _restore_cached_check(cache_key)
        if restored is not None:
            return restored
        with _STATE_LOCK:
            _STATE.update({
                "status": "checking", "error": "", "message": "正在检查更新…",
                "_from_cache": False,
            })
    proxy = _proxy_for_update(config)
    try:
        release = fetch_latest_release(timeout=timeout, proxy=proxy)
    except UpdateNotFound:
        _set_state(status="up_to_date", update_available=False, latest_version="",
                   release_name="", release_notes="", published_at="",
                   asset_name="", asset_url="", asset_size=0, asset_sha256="", verification_mode="",
                   downloaded_path="", downloaded_version="", downloaded_bytes=0,
                   progress=0.0, can_self_update=False, error="", last_checked=time.time(),
                   message="暂未找到已发布的版本（发布页暂为空）")
        _remember_check_cache(cache_key)
        return get_status_snapshot()
    except UpdateError as exc:
        if _rate_limit_remaining() > 0:
            restored = _restore_cached_check(cache_key)
            if restored is not None:
                return restored
        _set_state(status="error", error=str(exc), message=str(exc),
                   last_checked=time.time(), _from_cache=False)
        return get_status_snapshot()
    except Exception as exc:  # noqa: BLE001
        _set_state(status="error", error=f"检查更新失败：{exc}",
                   message=f"检查更新失败：{exc}", last_checked=time.time(),
                   _from_cache=False)
        return get_status_snapshot()

    latest_version = str(release.get("tag_name") or release.get("name") or "").strip()
    if latest_version.lower().startswith("v"):
        latest_version = latest_version[1:]
    if not latest_version:
        _set_state(status="error", error="发布信息缺少版本号", message="发布信息缺少版本号",
                   last_checked=time.time(), _from_cache=False)
        return get_status_snapshot()

    newer = is_newer_version(latest_version, current)
    assets = release.get("assets") if isinstance(release.get("assets"), list) else []
    edition = current_edition()
    exe_asset = _pick_exe_asset(assets, latest_version, edition)
    asset_name = str(exe_asset.get("name") or "") if exe_asset else ""
    asset_url = str(exe_asset.get("browser_download_url") or exe_asset.get("url") or "") if exe_asset else ""
    try:
        asset_size = int(exe_asset.get("size") or 0) if exe_asset else 0
    except (TypeError, ValueError):
        asset_size = 0
    asset_sha256 = _find_sha256_from_release_assets(assets, asset_name, proxy=proxy) if asset_name else ""
    release_url = str(release.get("html_url") or "") or _release_page_url()

    with _STATE_LOCK:
        old_downloaded = (
            was_downloaded
            and _STATE.get("downloaded_version") == latest_version
            and _STATE.get("downloaded_path")
            and Path(str(_STATE.get("downloaded_path"))).is_file()
        )
        updates = {
            "latest_version": latest_version,
            "release_name": str(release.get("name") or f"v{latest_version}"),
            "release_notes": str(release.get("body") or ""),
            "release_url": release_url,
            "published_at": str(release.get("published_at") or ""),
            "asset_name": asset_name,
            "asset_url": asset_url,
            "asset_size": asset_size,
            "asset_sha256": asset_sha256,
            "verification_mode": "sha256" if asset_sha256 else ("size_pe" if asset_url else ""),
            "update_available": newer,
            "can_self_update": bool(newer and asset_url and is_frozen()),
            "error": "",
            "last_checked": time.time(),
            "_from_cache": False,
        }
        if newer:
            updates["status"] = "downloaded" if old_downloaded else "available"
            updates["message"] = (
                f"新版本 v{latest_version} 已下载，可重启更新" if old_downloaded
                else f"发现新版本 v{latest_version}（当前 v{current}）"
            )
        else:
            updates["status"] = "up_to_date"
            updates["message"] = f"当前已是最新版本 v{current}"
            updates["downloaded_path"] = ""
            updates["downloaded_version"] = ""
            updates["progress"] = 0.0
            updates["downloaded_bytes"] = 0
        if not old_downloaded:
            updates["downloaded_path"] = ""
            updates["downloaded_version"] = ""
            updates["progress"] = 0.0
            updates["downloaded_bytes"] = 0
        _STATE.update(updates)
    _remember_check_cache(cache_key)
    return get_status_snapshot()


# ------------------------------------------------------------------
# 下载更新
# ------------------------------------------------------------------

def start_download(api_url: str | None = None, timeout: float = 10.0) -> dict:
    """开始后台下载新版 exe；仅打包态允许。返回最新状态快照。"""
    global _DOWNLOAD_THREAD
    if not is_frozen():
        raise UpdateError("源码运行模式不支持自动下载替换，请打开发布页手动下载")
    with _STATE_LOCK:
        current_status = _STATE.get("status")
        if current_status == "downloading":
            return get_status_snapshot()
        if current_status == "installing":
            raise UpdateError("正在安装更新，请稍候")
        has_update = bool(_STATE.get("update_available") and _STATE.get("asset_url"))
    if not has_update:
        snapshot = check_for_update(timeout=timeout)
        if not snapshot.get("update_available"):
            if snapshot.get("status") == "error":
                raise UpdateError(snapshot.get("error") or "检查更新失败")
            raise UpdateError("当前没有可下载的新版本")
    with _STATE_LOCK:
        asset_url = str(_STATE.get("asset_url") or "")
        asset_name = str(_STATE.get("asset_name") or "")
        asset_size = int(_STATE.get("asset_size") or 0)
        asset_sha256 = str(_STATE.get("asset_sha256") or "")
        latest_version = str(_STATE.get("latest_version") or "")
        if not asset_url:
            raise UpdateError("发布页没有提供可下载的 exe 安装包")
        safe_name = os.path.basename(asset_name) or f"downloadkit_v{latest_version}.exe"
        if not safe_name.lower().endswith(".exe"):
            safe_name += ".exe"
        updates_dir = _updates_dir()
        target = updates_dir / safe_name
        tmp = updates_dir / (safe_name + ".part")
        _DOWNLOAD_CANCEL.clear()
        _STATE.update({
            "status": "downloading",
            "progress": 0.0,
            "downloaded_bytes": 0,
            "downloaded_path": "",
            "downloaded_version": "",
            "verification_mode": "sha256" if asset_sha256 else "size_pe",
            "error": "",
            "message": f"正在下载新版本 v{latest_version}…",
        })
    proxy = _proxy_for_update()
    _DOWNLOAD_THREAD = threading.Thread(
        target=_download_worker,
        args=(asset_url, target, tmp, asset_size, asset_sha256, proxy),
        daemon=True,
        name="downloadkit-update",
    )
    _DOWNLOAD_THREAD.start()
    return get_status_snapshot()


def _download_worker(asset_url: str, target: Path, tmp: Path, expected_size: int,
                     expected_sha256: str, proxy: str | None) -> None:
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if tmp.exists():
            tmp.unlink()
        downloaded = 0
        timeout = httpx.Timeout(DOWNLOAD_READ_TIMEOUT, connect=DOWNLOAD_CONNECT_TIMEOUT)
        headers = {"User-Agent": f"DownloadKit-Updater/{get_current_version()}"}
        with _http_client(timeout, proxy) as client:
            with client.stream("GET", asset_url, headers=headers) as resp:
                if resp.status_code != 200:
                    raise UpdateError(f"下载更新失败（HTTP {resp.status_code}）")
                content_length = resp.headers.get("content-length")
                total = expected_size
                if not total and content_length and content_length.isdigit():
                    total = int(content_length)
                with open(tmp, "wb") as handle:
                    for chunk in resp.iter_bytes(chunk_size=DOWNLOAD_CHUNK_SIZE):
                        if _DOWNLOAD_CANCEL.is_set():
                            handle.close()
                            try:
                                tmp.unlink(missing_ok=True)
                            except OSError:
                                pass
                            _set_state(status="available", progress=0.0, downloaded_bytes=0,
                                       message="已取消下载", error="")
                            return
                        if not chunk:
                            continue
                        handle.write(chunk)
                        downloaded += len(chunk)
                        progress = (downloaded / total) if total > 0 else 0.0
                        _set_state(downloaded_bytes=downloaded, progress=min(progress, 0.99))
        if _DOWNLOAD_CANCEL.is_set():
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            _set_state(status="available", progress=0.0, downloaded_bytes=0,
                       message="已取消下载", error="")
            return
        if expected_size > 0 and downloaded != expected_size:
            raise UpdateError(f"更新包大小不一致（期望 {expected_size}，实际 {downloaded}），已取消安装")
        if expected_sha256:
            digest = hashlib.sha256()
            with open(tmp, "rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            actual = digest.hexdigest().lower()
            if actual != expected_sha256.lower():
                raise UpdateError("更新包校验失败（SHA256 不匹配），已删除下载文件")
        else:
            actual = ""
        with open(tmp, "rb") as handle:
            if handle.read(2) != b"MZ":
                raise UpdateError("下载的更新包不是有效的 Windows 程序，已删除")
        os.replace(tmp, target)
        with _STATE_LOCK:
            _STATE.update({
                "status": "downloaded",
                "progress": 1.0,
                "downloaded_bytes": downloaded,
                "downloaded_path": str(target),
                "downloaded_version": str(_STATE.get("latest_version") or ""),
                "asset_sha256": expected_sha256 or actual,
                "verification_mode": "sha256" if expected_sha256 else "size_pe",
                "error": "",
                "message": "新版本已下载，点击「重启并更新」完成升级",
            })
    except UpdateError as exc:
        _cleanup_tmp(tmp)
        _set_state(status="error", error=str(exc), message=str(exc))
    except Exception as exc:  # noqa: BLE001
        _cleanup_tmp(tmp)
        _set_state(status="error", error=f"下载更新失败：{exc}", message=f"下载更新失败：{exc}")


def _cleanup_tmp(tmp: Path) -> None:
    try:
        tmp.unlink(missing_ok=True)
    except OSError:
        pass


def cancel_download() -> dict:
    if _STATE.get("status") == "downloading":
        _DOWNLOAD_CANCEL.set()
        _set_state(message="正在取消下载…")
    return get_status_snapshot()


def wait_download(timeout: float = 5.0) -> dict:  # pragma: no cover - 供后续测试/脚本轮询
    thread = _DOWNLOAD_THREAD
    if thread is not None:
        thread.join(timeout=timeout)
    return get_status_snapshot()


# ------------------------------------------------------------------
# 安装更新
# ------------------------------------------------------------------

def _ps_quote(text: str) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def build_apply_script(exe_path: str, new_path: str, old_pid: int,
                       version: str = "") -> str:
    """生成等待旧进程退出→备份→替换→重启的 PowerShell 脚本。

    version 非空时，替换成功后同步把 exe 同目录 BUILD_INFO.json 的 version
    改成新版本号 —— 打包态版本读的就是这个文件，不更新会导致升级后仍报
    旧版本、每轮检查都判「有新版本」反复提示下载。
    """
    success_lines = [
        "if ($ok) {",
        "  Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue",
    ]
    if version:
        success_lines += [
            "  $bi = Join-Path (Split-Path -Parent $exe) 'BUILD_INFO.json'",
            "  if (Test-Path -LiteralPath $bi) {",
            "    try {",
            "      $info = Get-Content -LiteralPath $bi -Raw -Encoding UTF8 | ConvertFrom-Json",
            f"      $info.version = {_ps_quote(version)}",
            "      $info | ConvertTo-Json -Compress | Set-Content -LiteralPath $bi -Encoding UTF8 -NoNewline",
            "    } catch {}",
            "  }",
        ]
    success_lines += [
        "  Start-Process -FilePath $exe",
        "  exit 0",
        "}",
    ]
    return "\n".join([
        "$ErrorActionPreference = 'SilentlyContinue'",
        f"$oldPid = {int(old_pid)}",
        "try { Wait-Process -Id $oldPid -Timeout 30 -ErrorAction SilentlyContinue } catch {}",
        "Start-Sleep -Milliseconds 800",
        f"$exe = {_ps_quote(exe_path)}",
        f"$new = {_ps_quote(new_path)}",
        "$backup = \"$exe.old\"",
        "if (Test-Path -LiteralPath $exe) { Copy-Item -LiteralPath $exe -Destination $backup -Force -ErrorAction SilentlyContinue }",
        "$ok = $false",
        "for ($i = 0; $i -lt 20; $i++) {",
        "  try {",
        "    Copy-Item -LiteralPath $new -Destination $exe -Force -ErrorAction Stop",
        "    $ok = $true",
        "    break",
        "  } catch { Start-Sleep -Milliseconds 700 }",
        "}",
    ] + success_lines + [
        "if (-not (Test-Path -LiteralPath $exe) -and (Test-Path -LiteralPath $backup)) {",
        "  Copy-Item -LiteralPath $backup -Destination $exe -Force -ErrorAction SilentlyContinue",
        "  Start-Process -FilePath $exe",
        "}",
        "exit 1",
        "",
    ])


def install_update(downloaded_path: str | None = None) -> dict:
    """启动替换脚本；当前进程的退出由路由层背景任务触发。"""
    if not is_frozen():
        raise UpdateError("源码运行模式不支持自动替换，请打开发布页手动下载")
    with _STATE_LOCK:
        if _STATE.get("status") == "installing":
            return get_status_snapshot()
        src = str(downloaded_path or _STATE.get("downloaded_path") or "")
        expected_sha = str(_STATE.get("asset_sha256") or "")
        expected_size = int(_STATE.get("asset_size") or 0)
        new_version = str(_STATE.get("downloaded_version") or _STATE.get("latest_version") or "")
    if not src or not Path(src).is_file():
        raise UpdateError("更新包尚未下载或文件已丢失，请重新下载")
    new_exe = Path(src).resolve()
    current_exe = Path(sys.executable).resolve()
    if new_exe == current_exe:
        raise UpdateError("更新包路径与当前程序相同，无法替换")
    if expected_size > 0 and new_exe.stat().st_size != expected_size:
        raise UpdateError("更新包大小不一致，请重新下载")
    if expected_sha:
        digest = hashlib.sha256()
        with open(new_exe, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest().lower() != expected_sha.lower():
            raise UpdateError("更新包校验失败，请重新下载")
    with open(new_exe, "rb") as handle:
        if handle.read(2) != b"MZ":
            raise UpdateError("更新包不是有效的 Windows 程序")

    script_dir = _updates_dir()
    script_dir.mkdir(parents=True, exist_ok=True)
    script_path = script_dir / f"apply_update_{os.getpid()}.ps1"
    script_text = build_apply_script(str(current_exe), str(new_exe), os.getpid(),
                                     version=new_version)
    script_path.write_text(script_text, encoding="utf-8-sig", newline="\r\n")
    try:
        subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-WindowStyle", "Hidden", "-File", str(script_path)],
            cwd=str(script_dir),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            close_fds=True,
        )
    except Exception as exc:  # noqa: BLE001
        raise UpdateError(f"启动更新程序失败：{exc}") from exc
    with _STATE_LOCK:
        _STATE.update({
            "status": "installing",
            "message": "正在替换程序并重启…",
            "error": "",
        })
    result = get_status_snapshot()
    result["ok"] = True
    result["script_path"] = str(script_path)
    return result


def open_release_page(url: str | None = None) -> dict:
    target = str(url or _STATE.get("release_url") or _release_page_url())
    try:
        opened = bool(webbrowser.open(target))
    except Exception:
        opened = False
    if not opened:
        return {"ok": False, "url": target, "message": f"无法自动打开浏览器，请手动访问：{target}"}
    return {"ok": True, "url": target, "message": "已打开新版本发布页"}
