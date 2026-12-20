"""downloadkit.cli —— 命令行入口包。

原 `downloadkit/cli.py`（3337 行）按命令域拆成 13 个实现模块：
    _core        共享依赖/控制台、run_async、click 根命令 main 与全局选项
    _music       音乐搜索/下载：search / playlist / download
    _douyin      抖音链接下载：douyin
    _video       通用视频解析下载：parse / video
    _queue       下载队列：queue 及子命令
    _subscribe   订阅管理、轮询配置：subscribe / poller
    _files       下载文件管理：files
    _sniff       嗅探：sniff
    _bookmarks   浏览器书签导入/探测：bookmarks
    _settings    设置读写与代理测试：settings
    _collections 收藏歌单：collections
    _history     下载历史：history
    _render      终端渲染、选集与状态总览：status 与若干渲染辅助

对外保持 `import downloadkit.cli as cli` 兼容：`cli.main`、`cli.click`、
`cli.run_async`、`cli._SERVER`、`cli._queue_api` 等名字不静态绑定在包上，
而是经模块级 __getattr__/__setattr__/__delattr__ 实时转发到持有它的实现模块。
因此测试里 patch `cli._SERVER` / `cli.parse_playlist = fake` / `cli._queue_api`
会直接改写真正执行代码所用的模块全局名（与旧单文件语义一致）。
"""
import sys
import types

from . import _core
from . import _music
from . import _douyin
from . import _video
from . import _queue
from . import _subscribe
from . import _files
from . import _sniff
from . import _bookmarks
from . import _settings
from . import _collections
from . import _history
from . import _render

_MODULES = {
    "_core": _core,
    "_music": _music,
    "_douyin": _douyin,
    "_video": _video,
    "_queue": _queue,
    "_subscribe": _subscribe,
    "_files": _files,
    "_sniff": _sniff,
    "_bookmarks": _bookmarks,
    "_settings": _settings,
    "_collections": _collections,
    "_history": _history,
    "_render": _render,
}

ROUTE_OWNER = {
    "sys": "_core",
    "os": "_core",
    "Path": "_core",
    "_vendor": "_core",
    "asyncio": "_core",
    "json": "_core",
    "logging": "_core",
    "urllib": "_core",
    "datetime": "_core",
    "click": "_core",
    "Console": "_core",
    "Table": "_core",
    "Panel": "_core",
    "Progress": "_core",
    "SpinnerColumn": "_core",
    "TextColumn": "_core",
    "BarColumn": "_core",
    "escape": "_core",
    "rprint": "_core",
    "urlencode": "_core",
    "search_all": "_core",
    "parse_playlist": "_core",
    "download_song": "_core",
    "download_batch": "_core",
    "flatten_bookmarks": "_core",
    "DEFAULT_CONFIG": "_core",
    "get_download_subdir": "_core",
    "douyin_fetch": "_core",
    "fetch_content": "_core",
    "parse_url": "_core",
    "download_content": "_core",
    "ContentType": "_core",
    "console": "_core",
    "_quiet_logs": "_core",
    "run_async": "_core",
    "main": "_core",
    "search": "_music",
    "playlist": "_music",
    "download": "_music",
    "douyin": "_douyin",
    "parse": "_video",
    "video": "_video",
    "_SERVER": "_queue",
    "_STATUS_LABEL": "_queue",
    "_STATE_GROUP": "_queue",
    "_STATE_LABEL": "_queue",
    "_queue_api": "_queue",
    "_detail_of": "_queue",
    "_queue_fail": "_queue",
    "_task_progress": "_queue",
    "queue": "_queue",
    "queue_list": "_queue",
    "_queue_action": "_queue",
    "_require_task": "_queue",
    "queue_pause": "_queue",
    "queue_resume": "_queue",
    "queue_cancel": "_queue",
    "queue_retry": "_queue",
    "queue_retry_failed": "_queue",
    "queue_rm": "_queue",
    "queue_open": "_queue",
    "_API_TIMEOUT_LONG": "_subscribe",
    "_ago": "_subscribe",
    "_SCOPE_TOKENS": "_subscribe",
    "_map_scope": "_subscribe",
    "_scope_text": "_subscribe",
    "_fetch_creators": "_subscribe",
    "_print_candidates": "_subscribe",
    "_resolve_creator": "_subscribe",
    "_fail_browser": "_subscribe",
    "_confirm_all": "_subscribe",
    "subscribe": "_subscribe",
    "subscribe_list": "_subscribe",
    "subscribe_add": "_subscribe",
    "subscribe_remove": "_subscribe",
    "subscribe_scope": "_subscribe",
    "subscribe_check": "_subscribe",
    "subscribe_check_all": "_subscribe",
    "_poller_options": "_subscribe",
    "_poller_updates": "_subscribe",
    "_poller_show": "_subscribe",
    "_poller_apply": "_subscribe",
    "subscribe_poller": "_subscribe",
    "poller_on": "_subscribe",
    "poller_off": "_subscribe",
    "poller_set": "_subscribe",
    "_FILES_CAT": "_files",
    "_fmt_size": "_files",
    "_file_time": "_files",
    "_confirm_or_skip": "_files",
    "files": "_files",
    "files_ls": "_files",
    "files_rm": "_files",
    "files_open": "_files",
    "_API_TIMEOUT_SNIFF": "_sniff",
    "_METHOD_LABEL": "_sniff",
    "_probe_api": "_sniff",
    "_die_local": "_sniff",
    "sniff": "_sniff",
    "_read_bookmark_file": "_bookmarks",
    "_walk_bookmarks": "_bookmarks",
    "bookmarks": "_bookmarks",
    "bookmarks_import": "_bookmarks",
    "bookmarks_probe": "_bookmarks",
    "_UPDATABLE_SECTIONS": "_settings",
    "_SETTING_BOUNDS": "_settings",
    "_PROXY_MODES": "_settings",
    "_setting_schema": "_settings",
    "_resolve_setting_key": "_settings",
    "_coerce_setting": "_settings",
    "_setting_value": "_settings",
    "_fmt_setting": "_settings",
    "settings": "_settings",
    "settings_get": "_settings",
    "settings_set": "_settings",
    "settings_proxy_test": "_settings",
    "_coll_id": "_collections",
    "_coll_api": "_collections",
    "collections": "_collections",
    "collections_list": "_collections",
    "collections_show": "_collections",
    "collections_add": "_collections",
    "collections_rename": "_collections",
    "collections_rm": "_collections",
    "collections_refresh": "_collections",
    "_hist_api": "_history",
    "history": "_history",
    "history_list": "_history",
    "history_search": "_history",
    "history_rm": "_history",
    "history_clear": "_history",
    "history_count": "_history",
    "_hist_size": "_history",
    "_fmt_duration": "_render",
    "_public_info": "_render",
    "_render_parse": "_render",
    "_render_episodes": "_render",
    "_render_done": "_render",
    "_pick_indexes": "_render",
    "_parse_selection": "_render",
    "_download_selected": "_render",
    "status": "_render",
}


class _CliModule(types.ModuleType):
    def __getattr__(self, name):
        owner = ROUTE_OWNER.get(name)
        if owner is not None:
            return getattr(_MODULES[owner], name)
        raise AttributeError(f"module {self.__name__!r} has no attribute {name!r}")

    def __setattr__(self, name, value):
        owner = ROUTE_OWNER.get(name)
        if owner is not None:
            setattr(_MODULES[owner], name, value)
            return
        super().__setattr__(name, value)

    def __delattr__(self, name):
        owner = ROUTE_OWNER.get(name)
        if owner is not None:
            delattr(_MODULES[owner], name)
            return
        super().__delattr__(name)

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(ROUTE_OWNER))


sys.modules[__name__].__class__ = _CliModule
