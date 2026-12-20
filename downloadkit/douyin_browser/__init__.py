"""抖音浏览器适配层（Playwright 驱动）。

原 douyin_browser.py 拆分为包，本文件做兼容 shim：
对外暴露的名字与拆分前完全一致，内部实现分到 _util / _models /
_browser / _urls 四个子模块。

注意：测试会在本包命名空间打桩（如 douyin_browser.resolve_short_url），
因此被 patch 的名字必须能从本包动态解析 —— 调用方一律用
``from .douyin_browser import X``（函数体内）或本包属性访问。
"""

from ._util import (
    logger,
    check_browser_available,
    VIDEO_ID_RE,
    POST_LINK_SELECTOR,
    ANY_VIDEO_LINK_SELECTOR,
    RateLimited,
    CAPTCHA_TITLE_MARKERS,
    CAPTCHA_URL_MARKERS,
    looks_like_captcha,
    DEFAULT_CHUNK_SIZE,
    SMALL_FILE_CHUNK_SIZE,
    SMALL_FILE_THRESHOLD,
    chunk_size_for,
    PAGE_SETTLE_MS,
    STREAM_SETTLE_MS,
    SCROLL_SETTLE_MS,
    STREAM_EXTRA_WAIT_MS,
    LOGIN_COOKIE_NAMES,
    DOUYIN_HOME,
    LOGIN_PROBE_URL,
    _LOGIN_PROBE_JS,
    _SHORT_URL_CACHE,
)
from ._models import (
    CreatorInfo,
    VideoItem,
    DouyinLoginRequired,
    _StreamExpired,
)
from ._browser import DouyinBrowser
from ._urls import (
    extract_sec_uid,
    extract_aweme_id,
    resolve_short_url,
    parse_creator_url,
    parse_video_url,
)

__all__ = [
    "logger", "check_browser_available", "VIDEO_ID_RE",
    "POST_LINK_SELECTOR", "ANY_VIDEO_LINK_SELECTOR", "RateLimited",
    "CAPTCHA_TITLE_MARKERS", "CAPTCHA_URL_MARKERS", "looks_like_captcha",
    "DEFAULT_CHUNK_SIZE", "SMALL_FILE_CHUNK_SIZE", "SMALL_FILE_THRESHOLD",
    "chunk_size_for", "PAGE_SETTLE_MS", "STREAM_SETTLE_MS",
    "SCROLL_SETTLE_MS", "STREAM_EXTRA_WAIT_MS", "LOGIN_COOKIE_NAMES",
    "DOUYIN_HOME", "LOGIN_PROBE_URL", "_LOGIN_PROBE_JS", "_SHORT_URL_CACHE",
    "CreatorInfo", "VideoItem", "DouyinLoginRequired", "_StreamExpired",
    "DouyinBrowser", "extract_sec_uid", "extract_aweme_id",
    "resolve_short_url", "parse_creator_url", "parse_video_url",
]
