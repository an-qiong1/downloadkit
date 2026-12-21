# -*- coding: utf-8 -*-
"""剪贴板感知（M3）。

后台低频轮询 Windows 剪贴板：只有识别到受支持的媒体链接（抖音/B站/YouTube/
小红书/网易云/QQ音乐/酷狗/汽水歌单等，或直链媒体文件）才生成一条待确认建议；
普通文本、路径、无关链接一律忽略，不落盘任何剪贴板内容。

安全/边界：
- 只在进程内保留最近一条待确认建议，用户点「立即下载」/「忽略」后即清除；
- 同一链接短时间内不重复提示；DownloadKit 自己复制出去的路径类文本不会被识别；
- 默认不自动下载，只提示；可在设置中关闭 clipboard_watch。
"""
from __future__ import annotations

import logging
import os
import re
import hashlib
import sys
import threading
import time
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

SUGGESTION_TTL_SEC = 120
DEDUPE_SEC = 45
MAX_TEXT_LEN = 8000
POLL_INTERVAL_SEC = 0.5

PLATFORM_LABELS = {
    "douyin": "抖音",
    "bilibili": "B站",
    "youtube": "YouTube",
    "xiaohongshu": "小红书",
    "netease": "网易云音乐",
    "qqmusic": "QQ音乐",
    "kugou": "酷狗音乐",
    "qishui": "汽水音乐",
    "media": "媒体链接",
}

_URL_RE = re.compile(r"https?://[^\s<>\"'，。！？、；：（）【】《》]+", re.IGNORECASE)
_SCHEMELESS_RE = re.compile(
    r"(?:(?:v|www)\.douyin\.com|b23\.tv|xhslink\.com|youtu\.be|music\.163\.com|y\.qq\.com|t1\.kugou\.com)/[^\s<>\"'，。！？、；：（）【】《》]+",
    re.IGNORECASE,
)
_TRAILING_PUNCT = ".,;:!?)]}>\"'`，。！？、；：）】》」』"
_MEDIA_EXTS = (
    ".mp4", ".m3u8", ".mpd", ".flv", ".webm", ".mov", ".mkv",
    ".mp3", ".flac", ".m4a", ".aac", ".wav", ".ogg", ".opus",
)


def extract_url_from_text(text: str) -> str | None:
    """从纯链接或分享口令文本里提取第一个 URL；无链接返回 None。"""
    raw = (text or "").strip()
    if not raw:
        return None
    match = _URL_RE.search(raw)
    if not match:
        match = _SCHEMELESS_RE.search(raw)
        if not match:
            return None
        url = "https://" + match.group(0)
    else:
        url = match.group(0)
    url = url.rstrip(_TRAILING_PUNCT).strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    return url or None


def _host_path(url: str) -> tuple[str, str]:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        path = (parsed.path or "").lower()
        return host, path
    except Exception:
        return "", ""


def _host_is(host: str, *domains: str) -> bool:
    """域名边界匹配：example.com 只匹配自身及其子域，不匹配 notexample.com。"""
    return any(host == d or host.endswith("." + d) for d in domains)


def _text_digest(text: str) -> bytes:
    """只保留摘要用于「剪贴板文本是否变化」比较，不在内存里留存无关原文。"""
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()


def detect_supported_link(text: str) -> dict | None:
    """识别受支持的媒体链接，返回建议字典；不支持/普通文本返回 None。"""
    raw = (text or "").strip()
    if not raw or len(raw) > MAX_TEXT_LEN:
        return None
    url = extract_url_from_text(raw)
    if not url:
        return None
    host, path = _host_path(url)
    try:
        fragment = (urlparse(url).fragment or "").lower()
    except Exception:
        fragment = ""
    # 只把域名+路径(+fragment)当匹配目标：query 里恰好带了平台域名不算，
    # 同时所有平台判定都要求域名边界，避免把仿冒/无关域名当受支持链接。
    target = host + path + (("#" + fragment) if fragment else "")

    # 1) 音乐（歌单/单曲）：优先于抖音域名判断（汽水歌单在 douyin.com 域下）
    netease_host = _host_is(host, "music.163.com")
    qq_host = _host_is(host, "qq.com")
    kugou_host = _host_is(host, "kugou.com")
    qishui_playlist = (
        (_host_is(host, "qishui.douyin.com") and "/s/" in path)
        or (_host_is(host, "douyin.com") and "/qishui/" in path)
    )
    netease_playlist = netease_host and "/playlist" in target
    netease_single = netease_host and bool(
        re.search(r"/#?/?song(?:/|\?|$)", target)
    )
    qq_playlist = qq_host and (
        "y.qq.com/n/ryqq/playlist" in target
        or "c6.y.qq.com/base/fcgi-bin" in target
    )
    qq_single = qq_host and "y.qq.com/n/ryqq/songdetail" in target
    kugou_playlist = kugou_host and (
        "t1.kugou.com/" in target or "activity.kugou.com/share/" in target
    )
    is_playlist = netease_playlist or qq_playlist or kugou_playlist or qishui_playlist
    is_single = netease_single or qq_single
    if is_playlist or is_single:
        if qishui_playlist:
            platform = "qishui"
        elif netease_playlist or netease_single:
            platform = "netease"
        elif qq_playlist or qq_single:
            platform = "qqmusic"
        elif kugou_playlist:
            platform = "kugou"
        else:
            platform = "netease"
        label = PLATFORM_LABELS.get(platform, "音乐") + ("歌单" if is_playlist else "单曲")
        return {
            "url": url,
            "text": raw[:500],
            "platform": platform,
            "platform_label": PLATFORM_LABELS.get(platform, "音乐"),
            "kind": "music",
            "mode": "playlist" if is_playlist else "single",
            "title": label,
        }

    # 2) 视频/图文平台
    platform = None
    if _host_is(host, "douyin.com", "iesdouyin.com", "tiktok.com"):
        platform = "douyin"
    elif _host_is(host, "bilibili.com", "b23.tv"):
        platform = "bilibili"
    elif _host_is(host, "youtube.com", "youtu.be"):
        platform = "youtube"
    elif _host_is(host, "xiaohongshu.com", "xhslink.com"):
        platform = "xiaohongshu"
    elif any(path.endswith(ext) for ext in _MEDIA_EXTS):
        platform = "media"

    if platform:
        label = PLATFORM_LABELS.get(platform, "媒体")
        return {
            "url": url,
            "text": raw[:500],
            "platform": platform,
            "platform_label": label,
            "kind": "video",
            "title": label + "链接",
        }
    return None


def read_clipboard_text() -> str | None:
    """读取 Windows 剪贴板文本；非 Windows / 失败返回 None。"""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        CF_UNICODETEXT = 13
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.CloseClipboard.restype = wintypes.BOOL
        user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
        user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = wintypes.HANDLE
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.restype = wintypes.BOOL

        if not user32.OpenClipboard(None):
            return None
        try:
            if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
                return None
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()
    except Exception:
        return None


class ClipboardMonitor:
    """后台剪贴板监听与待确认建议队列（最多保留最近一条）。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._enabled = False
        self._pending: dict | None = None
        self._counter = 0
        self._last_digest: bytes | None = None
        self._recent: dict[str, float] = {}
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    @property
    def available(self) -> bool:
        return sys.platform.startswith("win")

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        with self._lock:
            self._enabled = enabled
            if not enabled:
                self._pending = None
        if enabled:
            self.start()

    @property
    def enabled(self) -> bool:
        with self._lock:
            return self._enabled

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._loop, daemon=True, name="downloadkit-clipboard"
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            if self.enabled:
                try:
                    self.check_once()
                except Exception as exc:  # noqa: BLE001
                    logger.debug(f"[Clipboard] 轮询异常（忽略）: {exc}")
            self._stop_event.wait(POLL_INTERVAL_SEC)

    def _remember(self, url: str, now: float) -> None:
        self._recent[url] = now
        # 清理过期记录，防长期运行无限增长
        if len(self._recent) > 200:
            cutoff = now - DEDUPE_SEC
            self._recent = {k: v for k, v in self._recent.items() if v >= cutoff}

    def check_once(self, text: str | None = None) -> dict | None:
        """检查一次剪贴板（text 参数仅供测试/内部复用）；新建议返回字典。"""
        if text is None:
            text = read_clipboard_text()
        if not isinstance(text, str) or not text.strip():
            return None
        clipped = text[:MAX_TEXT_LEN]
        digest = _text_digest(clipped)
        with self._lock:
            if digest == self._last_digest:
                return None
            self._last_digest = digest
        suggestion = detect_supported_link(clipped)
        if not suggestion:
            return None
        now = time.time()
        with self._lock:
            if not self._enabled:
                return None
            last_at = self._recent.get(suggestion["url"], 0.0)
            if now - last_at < DEDUPE_SEC:
                return None
            self._counter += 1
            suggestion = dict(suggestion)
            suggestion["id"] = f"cb_{int(now * 1000)}_{self._counter}"
            suggestion["detected_at"] = now
            self._pending = suggestion
            self._recent[suggestion["url"]] = now
        logger.info(f"[Clipboard] 识别到{ suggestion['title'] }，等待用户确认")
        return dict(suggestion)

    def _live_pending_locked(self) -> dict | None:
        """返回未过期的待确认建议（调用方需持有锁）；过期顺手清掉。"""
        if not self._pending:
            return None
        if time.time() - float(self._pending.get("detected_at") or 0) > SUGGESTION_TTL_SEC:
            self._pending = None
            return None
        return self._pending

    def get_pending(self) -> dict | None:
        with self._lock:
            if not self._enabled:
                return None
            pending = self._live_pending_locked()
            return dict(pending) if pending else None

    def accept(self, suggestion_id: str) -> dict | None:
        """接受建议（一次性）；超过 TTL 的建议按已失效处理，即使没先查 pending。"""
        with self._lock:
            pending = self._live_pending_locked()
            if not pending or pending.get("id") != suggestion_id:
                return None
            suggestion = dict(pending)
            self._pending = None
            return suggestion

    def dismiss(self, suggestion_id: str) -> bool:
        """忽略建议（一次性）；已过期的建议返回 False。"""
        with self._lock:
            pending = self._live_pending_locked()
            if pending and pending.get("id") == suggestion_id:
                url = pending.get("url")
                self._pending = None
                if url:
                    self._recent[url] = time.time()
                return True
            return False

    def read_current_suggestion(self) -> dict | None:
        """供系统右键「下载剪贴板链接」即时读取当前剪贴板（不走轮询去重）。"""
        text = read_clipboard_text()
        if not isinstance(text, str) or not text.strip():
            return None
        clipped = text[:MAX_TEXT_LEN]
        digest = _text_digest(clipped)
        suggestion = detect_supported_link(clipped)
        with self._lock:
            self._last_digest = digest
            if not suggestion:
                return None
            now = time.time()
            self._pending = None
            self._remember(suggestion["url"], now)
            suggestion = dict(suggestion)
            suggestion["detected_at"] = now
        return suggestion


# 全局实例
clipboard_monitor = ClipboardMonitor()
