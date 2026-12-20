"""downloadkit.douyin —— 抖音/TikTok 解析下载包。

原 `downloadkit/douyin.py`（2878 行）按职责拆成：
    _state           共享可变状态（浏览器实例/熔断、最近解析结果、登录状态）
    models           DouyinContent / MediaItem / MotionPhotoPair / ContentType
    download_base    日期格式化、命名主干、已存在探测、扩展名对齐、目录解析
    official_parser  官方页面解析器 OptimizedOfficialParser 与 _parser / parse_url
    browser_backend  浏览器实例/熔断、页面内解析、浏览器下载
    login            扫码登录流程与登录态查询
    api              fetch_content / download_content / fetch / fetch_video_info / download_video

对外导出面与旧单文件模块保持一致；`_state` 中的名字不在此静态绑定，
而是通过模块 __getattr__/__setattr__ 实时代理到 `_state`，所以测试里
`douyin._browser_instance = ...`、`douyin._last_parse_result` 的读写照旧生效。
"""
import sys
import types

from ..logger import get_logger

logger = get_logger("douyin")

from ..utils import download_file, sanitize_filename, get_download_subdir
from .models import ContentType, DouyinContent, MediaItem, MotionPhotoPair
from .download_base import (
    _fmt_publish_date,
    build_download_base,
    _existing_target,
    _align_ext,
    _resolve_out_dir,
)
from .official_parser import (
    OptimizedOfficialParser,
    _parser,
    clear_cookie_cache,
    parse_url,
)
from .browser_backend import (
    _get_browser_lock,
    get_browser,
    close_browser,
    _fetch_content_browser,
    _is_browser_backend,
    _browser_download_pending,
    _browser_download_image,
)
from .login import (
    _login_snapshot,
    is_login_running,
    _login_message,
    _active_download_count,
    douyin_login_status,
    douyin_start_login,
    _run_login,
    douyin_cancel_login,
    douyin_logout,
)
from .api import (
    fetch_content,
    download_content,
    fetch,
    fetch_video_info,
    download_video,
)

__all__ = [
    "ContentType", "DouyinContent", "MediaItem", "MotionPhotoPair",
    "OptimizedOfficialParser", "parse_url", "clear_cookie_cache",
    "build_download_base",
    "fetch_content", "download_content", "fetch", "fetch_video_info",
    "download_video",
    "get_browser", "close_browser",
    "is_login_running", "douyin_login_status", "douyin_start_login",
    "douyin_cancel_login", "douyin_logout",
    "download_file", "sanitize_filename", "get_download_subdir",
    "LOGIN_IDLE", "LOGIN_WAITING", "LOGIN_SUCCESS", "LOGIN_FAILED",
    "LOGIN_TIMEOUT", "LOGIN_CANCELLED", "logger",
]

# 由 _state 持有、经包代理读写/访问的名字（禁止在 __init__ 静态绑定）
_STATE_NAMES = frozenset({
    "_browser_instance", "_browser_lock", "_browser_disabled",
    "_browser_fail_count", "_BROWSER_FAIL_THRESHOLD",
    "_BROWSER_HALF_OPEN_INTERVAL", "_browser_disabled_at",
    "_browser_probe_inflight",
    "_last_parse_result",
    "LOGIN_IDLE", "LOGIN_WAITING", "LOGIN_SUCCESS", "LOGIN_FAILED",
    "LOGIN_TIMEOUT", "LOGIN_CANCELLED",
    "_login_state", "_login_task",
})


class _DouyinModule(types.ModuleType):
    def __getattr__(self, name):
        if name in _STATE_NAMES:
            from . import _state
            return getattr(_state, name)
        raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name in _STATE_NAMES:
            from . import _state
            setattr(_state, name, value)
            return
        super().__setattr__(name, value)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(_STATE_NAMES))


sys.modules[__name__].__class__ = _DouyinModule
