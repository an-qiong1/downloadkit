"""FastAPI web server for downloadkit."""

import sys, os, asyncio, time, logging, uuid
from pathlib import Path

# Fix Windows encoding
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response, StreamingResponse, JSONResponse
from starlette.background import BackgroundTask
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from pydantic import BaseModel
from typing import Optional
import uvicorn
import subprocess
import httpx

# Ensure downloadkit is importable
sys.path.insert(0, str(Path(__file__).parent))

from downloadkit.searcher import search_all
from downloadkit.playlist import parse_playlist
from downloadkit.downloader import download_song
from downloadkit.utils import get_download_dir, get_download_subdir, sanitize_filename, load_config, save_config, validate_download_dir, read_cookie_from_file, CREATE_NO_WINDOW
from downloadkit.file_manager import (
    safe_download_path,
    safe_delete_path,
    list_directory_safe,
    get_media_type,
    PathTraversalError,
    FileOutsideBaseError
)
from downloadkit.douyin import (
    fetch_content, parse_url, download_content,
    DouyinContent, ContentType
)
from downloadkit.bilibili import parse_bilibili, download_bilibili_video, BilibiliVideo
from downloadkit.youtube import parse_youtube, download_youtube_video, YouTubeVideo, is_youtube_url
from downloadkit.xiaohongshu import parse_xiaohongshu, download_xhs_content, XhsContent, is_xiaohongshu_url
from downloadkit.generic_video import (
    GenericVideo, parse_generic, download_generic_video,
    is_http_url, is_direct_media_url, build_file_stem, probe_static,
)
from downloadkit.bookmarks import parse_bookmarks_html
from downloadkit.sniffer import sniff as sniff_l2
from downloadkit.stream_filter import stream_key
from downloadkit.download_queue import download_queue, TaskStatus, DownloadTask
from downloadkit.history import download_history
from downloadkit.exceptions import CancelException, PauseException
# 共享内存状态（server 与各路由模块共用同一实例）
from downloadkit.routes._state import (
    _downloads, _files_lock, _BACKGROUND_TASKS,
    _track_task, _prune_downloads,
    _DOWNLOADS_MAX, _DOWNLOADS_TTL_SEC, _DOWNLOADS_TERMINAL,
)

# ---- 路由模块化（从 server.py 按域拆分，server 仅聚合 + re-export）----
from downloadkit.routes.history import (
    router as history_router,
    api_history_list,
    api_history_search,
    api_history_delete,
    api_history_clear,
    api_history_count,
)
from downloadkit.routes.collections import (
    router as collections_router,
    api_collections_list,
    api_collections_create,
    api_collections_get,
    api_collections_update,
    api_collections_delete,
    api_collections_refresh,
    CreateCollectionRequest,
    UpdateCollectionRequest,
)
from downloadkit.routes.subscriptions import (
    router as subscriptions_router,
    api_subscriptions_list, api_subscriptions_add, api_subscriptions_remove,
    api_subscriptions_toggle, api_subscriptions_scope, api_subscriptions_poller,
    api_subscriptions_poller_config, api_subscriptions_refresh,
    api_subscriptions_detail, api_subscriptions_check, api_subscriptions_check_all,
    api_subscriptions_preview,
    AddSubscriptionRequest, ToggleSubscriptionRequest, ScopeSubscriptionRequest,
    PollerConfigRequest, PreviewCreatorRequest, CheckCreatorRequest, CheckAllRequest,
)
from downloadkit.routes.login import (
    router as login_router,
    api_douyin_login_status, api_douyin_login_start, api_douyin_login_cancel,
    api_douyin_logout, api_netease_login_status, api_netease_login_start,
    api_netease_login_cancel, api_netease_logout, api_netease_login_qr_image,
    DouyinLoginStartRequest, NeteaseLoginStartRequest,
)
from downloadkit.routes.cookies import (
    router as cookies_router,
    api_cookies_open_login, api_cookies_load_from_browser, api_cookies_save,
    CookieLoadFromBrowserRequest, CookieSaveRequest,
)
from downloadkit.routes.settings import (
    router as settings_router,
    api_settings_get, api_proxy_test, api_settings_download_dir_info,
    api_settings_autostart_get, api_settings_autostart_set,
    ProxyTestRequest, AutostartSetRequest,
)
from downloadkit.routes.agent import (
    router as agent_router,
    api_agent_download, api_agent_task_status, api_agent_task_cancel,
    api_agent_task_pause, api_agent_task_resume, AgentDownloadRequest,
)
from downloadkit.routes.account import (
    router as account_router,
    api_music_preview, api_music_preview_stream,
    api_account_missing, api_account_download,
    api_kugou_login_status, api_kugou_login_start, api_kugou_login_cancel,
    api_kugou_logout, api_kugou_login_qr_image,
    api_kugou_playlists, api_kugou_playlist_tracks,
    api_hidden_playlists_get, api_hidden_playlists_set,
    api_netease_playlists, api_netease_playlist_tracks,
    PreviewRequest, AccountSongsRequest, AccountDownloadRequest,
    KugouLoginStartRequest, HiddenPlaylistsRequest,
)
from downloadkit.routes.files import (
    router as files_router,
    api_files, api_download_file, api_delete_file, api_batch_delete,
    api_open_dir, api_open_file, api_list_directories, api_pick_directory,
    OpenDirRequest, OpenFileRequest, BatchDeleteRequest,
    ListDirectoriesRequest, PickDirectoryRequest,
)
from downloadkit.routes.queue import (
    router as queue_router,
    api_queue_status, api_pause_download, api_resume_download,
    api_cancel_download, api_retry_download, api_retry_failed,
    api_dismiss_task, api_cancel_active,
)
from downloadkit.routes.bilibili_login import (
    router as bilibili_login_router,
    api_bilibili_login_status, api_bilibili_login_start,
    api_bilibili_login_cancel, api_bilibili_logout,
    BilibiliLoginStartRequest,
)
from downloadkit.routes.system import (
    router as system_router,
    system_browser_status, system_engines,
)
from downloadkit.routes.music import (
    router as music_router,
    api_search, api_song_info, api_download, api_download_status,
    DownloadRequest, SongInfoRequest,
    # 这两个模型历史上定义在音乐模型段，现寄居 music 模块，re-export 保持兼容
    PlaylistRequest, VideoParseRequest,
)

from downloadkit.routes.playlist import (
    router as playlist_router,
    api_playlist, api_playlist_batch_download, api_playlist_batch_status,
    api_playlist_batch_retry_failed, api_playlist_batch_cancel,
    PlaylistBatchDownloadRequest,
    _finalize_batch, _make_batch_download_func,
)

from downloadkit.routes.video import (
    router as video_router,
    api_video_parse, api_video_download, api_video_status,
    api_batch_parse, api_batch_download, api_batch_status,
    api_bookmarks_import, api_sniff,
    api_bookmarks_probe, api_bookmarks_probe_status, api_bookmarks_probe_stop,
    debug_last_parse, media_proxy,
    VideoDownloadRequest, BatchItem, BookmarkImportRequest, SniffRequest,
    ProbeRequest, BatchParseRequest, BatchDownloadRequest,
    _probes,
)

logger = logging.getLogger(__name__)



app = FastAPI(title="DownloadKit", description="Multi-platform resource downloader")

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8765", "http://localhost:8765"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── 安全中间件（2026-10-20 全项目审查 P0-A/P1-1）──────────────────────
# 两个威胁都是「恶意网页把请求打进本地 8765」：
#   1. DNS rebinding —— 攻击域重绑到 127.0.0.1 后相对路径 fetch 即"同源"，
#      CORS 白名单形同虚设（CORS 只管浏览器主动跨域，不管 Host 伪造）。
#   2. 本地 API 无鉴权 —— 一旦同源就等于把全部 API 交给攻击者。
# Host 校验是唯一可靠防线：本地应用只该被 127.0.0.1/localhost[::1] 访问。
# 注意 run.py 的 find_available_port 会在 8765 被占时顺延到 8800 ——
# Host 只校验主机名，不校验端口，否则换端口时把自己也拦了。
_ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]", "::1"}


class LocalOnlyMiddleware(BaseHTTPMiddleware):
    """Host 头不是本机地址一律 403；响应统一带 nosniff。

    X-Content-Type-Options: nosniff 让浏览器不得嗅探响应类型 ——
    media/proxy 即便漏了白名单，text/html 也不会被当 HTML 执行（纵深防御）。
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # 解析 Host：IPv6 带端口形如 [::1]:8765，简单 split(":")[0] 会截成 "["
        # 导致本机 IPv6 被误拦。用 rpartition 处理括号包裹的 IPv6。
        raw_host = (request.headers.get("host") or "").strip().lower()
        if raw_host.startswith("["):
            host = raw_host[1:raw_host.find("]")] if "]" in raw_host else raw_host
        else:
            host = raw_host.split(":")[0]
        if host and host not in _ALLOWED_HOSTS:
            logger.warning(f"[Security] 拒绝非本机 Host: {host!r} path={request.url.path}")
            return JSONResponse({"detail": "forbidden"}, status_code=403)
        # Origin 校验：浏览器带 cookie/跨站发来的请求会带 Origin，
        # 非本机来源一律拒绝（Host 校验挡不住 DNS rebinding 的同源请求）。
        origin = (request.headers.get("origin") or "").strip().lower()
        if origin:
            from urllib.parse import urlparse
            # 浏览器扩展的 chrome-extension:// / moz-extension:// 来源必须放行，
            # 否则插件 popup 调本地服务的所有请求都会被 403（下载功能全断）。
            # Origin: null 来自 file:// 页面/沙箱 iframe，本机工具场景也放行。
            if (origin.startswith(("chrome-extension://", "moz-extension://"))
                    or origin == "null"):
                pass
            else:
                oh = (urlparse(origin).hostname or "").lower()
                if oh not in _ALLOWED_HOSTS:
                    logger.warning(f"[Security] 拒绝非本机 Origin: {origin!r} path={request.url.path}")
                    return JSONResponse({"detail": "forbidden"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response


app.add_middleware(LocalOnlyMiddleware)

# No-cache middleware to prevent browser caching of static files
class NoCacheMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        path = request.url.path
        if path.startswith(("/js/", "/css/", "/vendor/")) or path in ("/", "/index.html"):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response

app.add_middleware(NoCacheMiddleware)



class SettingsUpdateRequest(BaseModel):
    general: dict | None = None
    proxy: dict | None = None
    cookie: dict | None = None



# --- 音乐下载路由已拆到 downloadkit/routes/music.py ---
app.include_router(music_router)

# --- 文件管理路由已拆到 downloadkit/routes/files.py ---
app.include_router(files_router)


# --- 歌单批量域路由已拆到 downloadkit/routes/playlist.py ---
app.include_router(playlist_router)


# --- 歌单收藏 endpoints —— 路由已拆到 downloadkit/routes/collections.py ---
app.include_router(collections_router)


# --- Douyin endpoints ---
# --- 统一视频解析接口 ---
# detect_platform 原是本文件的本地函数；2026-10-14 抽到
# downloadkit/video_service.py 供 CLI（cli.py 的 parse/video 命令）复用。
# HTTP 路由层的平台分发逻辑仍留在本文件（耦合任务队列与下载历史）。
from downloadkit.video_service import detect_platform


# 慢接口耗时日志：解析/嗅探类请求从收到到响应的总时长。
# 与 sniffer/generic 内部的阶段日志配合，exe 版「一直解析」类问题
# 先看这里定位是网络慢、单站重试还是接口挂起。
_SLOW_API_PATHS = {
    "/api/video/parse", "/api/video/batch-parse",
    "/api/sniff",
}


@app.middleware("http")
async def _log_api_timing(request, call_next):
    path = request.url.path
    watched = path in _SLOW_API_PATHS
    t0 = time.monotonic()
    try:
        resp = await call_next(request)
    except Exception:
        logger.info(f"[API] {path} -> 异常退出 {time.monotonic() - t0:.1f}s")
        raise
    elapsed = time.monotonic() - t0
    if watched or elapsed > 5:
        logger.info(f"[API] {path} -> {resp.status_code} {elapsed:.1f}s")
    return resp


# --- 视频域路由已拆到 downloadkit/routes/video.py ---
app.include_router(video_router)


# --- 下载队列API ---
# --- 队列路由已拆到 downloadkit/routes/queue.py ---
app.include_router(queue_router)


# --- 设置/代理/自启动路由已拆到 downloadkit/routes/settings.py ---
app.include_router(settings_router)

# ------------------------------------------------------------------
# 抖音登录（订阅功能的前置条件）
# ------------------------------------------------------------------
# 与上面 /api/cookies/* 的区别：
#   /api/cookies/*        老方案，把 cookie 字符串存进配置文件，脆弱且要手动维护
#   /api/douyin/login/*   新方案，直接用 Playwright 的持久化 profile，
#                         用户扫一次码就长期有效，之后完全不用管 cookie
#
# 限制：登录窗口和下载共用同一个浏览器 profile，Chromium 独占目录，
#       所以有下载任务在跑时不允许登录（后端返回 409 并说明原因）


# --- 扫码登录路由已拆到 downloadkit/routes/login.py ---
app.include_router(login_router)

# --- 账号试听/歌单路由已拆到 downloadkit/routes/account.py ---
app.include_router(account_router)


# ------------------------------------------------------------------
# B站扫码登录
# ------------------------------------------------------------------
# 与抖音同一套方案：Playwright 开有头窗口 → 用户扫码 → cookie 落在
# 程序自己的 profile 里。**不再走「从系统浏览器读 Cookie」** ——
# Edge/Chrome 的 App-Bound 加密会让读取直接抛
# "This operation requires admin"，用户明明登录了却读不到。

# --- B站登录路由已拆到 downloadkit/routes/bilibili_login.py ---
app.include_router(bilibili_login_router)


# --- 系统自检路由已拆到 downloadkit/routes/system.py ---
app.include_router(system_router)


# ------------------------------------------------------------------
# 创作者订阅
# ------------------------------------------------------------------
# 这是产品的核心能力：订阅抖音创作者，自动发现并下载新作品。
#
# 依赖链：
#   登录（/api/douyin/login/*）→ 订阅本组接口 → 增量下载（A4，已实现：
#   subscription_service.check_creator 用水位线只捡基线之后的新作品）
#   → 自动轮询（A5，downloadkit/poller.py）
# 抓创作者主页必须登录，未登录时返回 401 + 可读的提示文案，
# 而不是 500（这是正常业务状态，不是故障）。
#
# 去重在 subscription.filter_new_works() 里做，
# 本层不重复实现判重逻辑。


# --- 订阅域路由已拆到 downloadkit/routes/subscriptions.py ---
# 静态子路由须在 {sec_uid} 之前注册：include_router 内部保留原顺序。
app.include_router(subscriptions_router)

# --- Cookie 路由已拆到 downloadkit/routes/cookies.py ---
app.include_router(cookies_router)


# ==================================================================
# 下载历史（P5-7b）—— 路由已拆到 downloadkit/routes/history.py
# history.db 在**服务端**的 ~/.downloadkit/ 下，CLI 不能直连——进程隔离时读
# 的是另一份文件，不隔离时两个进程共享同一 SQLite 也可能锁库。统一走 HTTP。
app.include_router(history_router)


@app.post("/api/settings/update")
async def api_settings_update(req: SettingsUpdateRequest):
    """更新配置，只更新传入的字段"""
    config = {}
    if req.general is not None:
        config["general"] = req.general
    if req.proxy is not None:
        config["proxy"] = req.proxy
    if req.cookie is not None:
        config["cookie"] = req.cookie
    if not config:
        return {"status": "ok"}
    save_config(config)
    # 如果更新了 general 部分，同步 history_max_records
    if req.general is not None:
        history_max = req.general.get("history_max_records")
        if history_max is not None:
            # 非数字/0/负数会让设置保存 500 或清空历史，照 max_concurrent 做裁剪
            try:
                n = max(1, min(int(history_max), 100000))
                download_history.update_max_records(n)
            except (TypeError, ValueError):
                logger.warning(f"[Settings] 忽略非法 history_max_records: {history_max!r}")
        # 并发上限热生效（与启动时同一套 1~10 裁剪），否则改了要重启才动
        max_concurrent = req.general.get("max_concurrent")
        if max_concurrent is not None:
            try:
                applied = download_queue.set_max_concurrent(
                    max(1, min(int(max_concurrent), 10))
                )
                logger.info(f"下载并发上限已更新：{applied}")
            except (TypeError, ValueError):
                logger.warning(f"忽略非法 max_concurrent: {max_concurrent!r}")
    return {"status": "ok", "settings": load_config()}


# Mount static files after API routes
# 注意：StaticFiles(html=True) 挂载在 "/" 是 catch-all，必须放在所有
# API 路由之后注册（Starlette 按注册顺序匹配；否则会吞掉后注册的路由，
# GET→404、POST→405，agent 路由就全被挡住）。2026-12-03 修复：
# 此前写在第 3193 行、早于 agent 路由，导致 /api/agent/* 全部 405。
@app.on_event("startup")
async def startup_event():
    """启动时注册队列worker"""
    # 从配置同步历史记录最大条数
    cfg = load_config()
    history_max = cfg.get("general", {}).get("history_max_records", 1000)
    download_history.update_max_records(history_max)

    # 从配置同步全局并发上限。此前这个设置项（设置页 + CLI 均可改，1~10）
    # 从来没被读回过：队列永远用写死的 3，用户改了显示改了、实际无效。
    try:
        configured = int(cfg.get("general", {}).get("max_concurrent", 3))
    except (TypeError, ValueError):
        configured = 3
    applied = download_queue.set_max_concurrent(max(1, min(configured, 10)))
    if applied != 3:
        logger.info(f"下载并发上限按配置生效：{applied}")

    # 下载目录归位：老版本把 music/、videos/ 直接生成在系统下载目录下，
    # 现在默认根目录是 ~/Downloads/DownloadKit，启动时把旧分类目录搬进来。
    # 一次性、幂等、只动默认路径（自定义过的一律不碰）；失败只记日志，不阻塞启动。
    try:
        from downloadkit.utils import migrate_legacy_download_dirs
        mig = migrate_legacy_download_dirs(cfg)
        if mig.get("moved"):
            logger.info(f"下载目录迁移：共搬 {mig['moved']} 项进 DownloadKit 总文件夹")
        if mig.get("errors"):
            logger.warning(f"下载目录迁移有 {len(mig['errors'])} 项留在原地: {mig['errors']}")
    except Exception as e:
        logger.warning(f"下载目录迁移失败（不影响启动）: {e}")

    # 注册清理回调，清理 _downloads 字典
    def cleanup_downloads():
        cleaned_ids = download_queue.cleanup_completed()
        for task_id in cleaned_ids:
            _downloads.pop(task_id, None)
    
    download_queue.add_cleanup_callback(cleanup_downloads)
    _track_task(download_queue.start(), name="download-queue")
    logger.info("Download queue worker started")

    # 预热抖音浏览器：启动 Chromium 约需 1~2 秒，
    # 放到启动阶段做，首次下载就不用等。
    # 失败不影响其他功能（首次下载时会懒启动）。
    async def _warmup_douyin():
        try:
            from downloadkit.douyin import get_browser
            await get_browser()
        except Exception as e:
            logger.warning(f"Douyin 浏览器预热失败（不影响其他功能）: {e}")

    _track_task(_warmup_douyin(), name="douyin-warmup")

    # 订阅自动轮询（A5）。默认配置 enabled=False，任务起着但不跑，
    # 用户在「创作者订阅」页打开开关后自动开始；开关状态周期性重读，
    # 所以无需为开关再单独启停任务。
    try:
        from downloadkit import poller
        poller.start()
    except Exception as e:
        logger.warning(f"订阅轮询调度器启动失败（不影响其他功能）: {e}")


@app.on_event("shutdown")
async def shutdown_event():
    """关闭时释放浏览器资源"""
    # 先 cancel + await 所有登记的后台任务（第三轮审查 P0）：
    # 让下载/探测/预热有机会走各自的 finally 释放浏览器/文件句柄。
    if _BACKGROUND_TASKS:
        pending = list(_BACKGROUND_TASKS)
        for t in pending:
            if not t.done():
                t.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        logger.info(f"已取消并等待 {len(pending)} 个后台任务退出")

    # 先停轮询，避免关服务时它还在抓主页（会和浏览器关闭互相打断）
    try:
        from downloadkit import poller
        await poller.stop()
    except Exception as e:
        logger.warning(f"停止订阅轮询失败: {e}")

    try:
        from downloadkit.douyin import close_browser
        await close_browser()
    except Exception as e:
        logger.warning(f"关闭抖音浏览器失败: {e}")

    try:
        from downloadkit import sniffer
        await asyncio.to_thread(sniffer.shutdown)
    except Exception as e:
        logger.warning(f"关闭嗅探浏览器失败: {e}")


# ----------------------------------------------------------------------
# R4：统一 agent 接口（薄路由，业务全在 downloadkit/agent_service.py）
# ----------------------------------------------------------------------

# --- R4 agent 路由已拆到 downloadkit/routes/agent.py ---
app.include_router(agent_router)


# --- 静态文件兜底：必须放在所有 API 路由之后 ---------------------------
# StaticFiles(html=True) 挂载 "/" 是 catch-all 前缀匹配，注册顺序决定一切：
# 若放在 API 路由之前，会吞掉之后注册的 POST /api/agent/download 等
# （GET→404、POST→405），表现为 agent 接口全部不可用。
static_dir = Path(__file__).parent / "downloadkit" / "static"
app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")


def main():
    uvicorn.run(app, host="127.0.0.1", port=8765)

if __name__ == "__main__":
    main()
