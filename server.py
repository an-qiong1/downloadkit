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

logger = logging.getLogger(__name__)

# ── 后台任务登记表（第三轮审查 P0）─────────────────────────────────
# 所有 fire-and-forget 的 create_task 都经 _track_task 登记，shutdown 时
# 统一 cancel + await，避免关服务时协程被强杀、留下半截 .part / 孤儿子进程。
_BACKGROUND_TASKS: set = set()


def _track_task(coro, name: str = ""):
    task = asyncio.create_task(coro, name=name)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


# _downloads 只保留最近 500 条、终态超过 1 小时的条目（防长时间运行无限膨胀）
_DOWNLOADS_MAX = 500
_DOWNLOADS_TTL_SEC = 3600
_DOWNLOADS_TERMINAL = {"done", "failed", "cancelled", "error", "completed"}


def _prune_downloads():
    """只清理终态任务；进行中/排队中的任务绝不淘汰（防 KeyError 打断收尾）。"""
    now = time.time()
    # 终态且超过 TTL → 删
    dead = [
        k for k, v in _downloads.items()
        if (v.get("status") in _DOWNLOADS_TERMINAL
            and now - v.get("_updated_at", v.get("created_at", now)) > _DOWNLOADS_TTL_SEC)
    ]
    for k in dead:
        _downloads.pop(k, None)
    # 超过上限时，只在终态里按时间淘汰最旧的（绝不碰活跃任务）
    if len(_downloads) > _DOWNLOADS_MAX:
        terminal = [k for k, v in _downloads.items() if v.get("status") in _DOWNLOADS_TERMINAL]
        terminal.sort(key=lambda k: _downloads[k].get("_updated_at", _downloads[k].get("created_at", 0)))
        excess = len(_downloads) - _DOWNLOADS_MAX
        for k in terminal[:excess]:
            _downloads.pop(k, None)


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

# Track download status
_downloads: dict[str, dict] = {}
_files_lock = asyncio.Lock()

class DownloadRequest(BaseModel):
    title: str
    artist: str
    platform: str
    song_id: str

class PlaylistRequest(BaseModel):
    url: str


class PreviewRequest(BaseModel):
    """试听/下载单曲的最小曲目信息（账号歌单接口返回的那几个字段）。"""
    title: str
    artist: str = ""
    album: str = ""
    platform: str = ""
    song_id: str = ""
    duration: int = 0   # 秒，给试听判据当基准用

class OpenDirRequest(BaseModel):
    path: str = ""  # 文件相对路径，为空则打开下载根目录

class OpenFileRequest(BaseModel):
    path: str = ""  # 文件名或相对路径（队列任务只记文件名，可传裸文件名）

class BatchDeleteRequest(BaseModel):
    files: list[str]  # 文件相对路径列表

class VideoParseRequest(BaseModel):
    url: str
    title_hint: str = ""  # 命名提示（书签标题等），用于返回 suggested_name

class VideoDownloadRequest(BaseModel):
    url: str
    platform: str
    quality: str = "best"  # best, 1080, 720, 480
    merge_motion_photo: bool = True  # 是否合并实况照片为Motion Photo格式（抖音）
    apple_live_photo: bool = False  # 是否同时生成Apple Live Photo格式（适用于iPhone）
    rename_strategy: str | None = None  # 文件重名策略 (skip/overwrite/rename)，None则从配置读取
    filename_hint: str = ""  # 命名提示（书签标题/选集条目标题），决定产物文件名
    referer: str = ""  # 嗅探阶段(L2)拿到的真实来源页，防盗链解析+下载全程透传
    folder: str = ""  # 目标子目录（选集=剧名/书签=树路径），产物落 videos/<folder>/

class BatchItem(BaseModel):
    """批量任务的单条：书签导入场景携带书签标题作命名提示"""
    url: str
    title: str = ""   # 书签标题/命名提示
    folder: str = ""  # 目标子目录（书签树路径 '追剧/国漫' 或选集剧名），产物落 videos/<folder>/
    referer: str = ""  # 嗅探阶段拿到的来源页（L2 结果随条目下发）


def _folder_subpath(folder: str) -> str:
    """items 的 folder → 清洗后的相对子路径（书签树可多级 'a/b'）。

    非法字符（\\/:*?"<>|）→ '_'；'.'/'..' 段跳过（防路径穿越）；
    空结果 = 不建子目录，产物落 videos 根。
    """
    raw = (folder or "").strip().replace("\\", "/")
    parts: list[str] = []
    for seg in raw.split("/"):
        seg = seg.strip()
        if not seg or seg in (".", ".."):
            continue
        name = sanitize_filename(seg)      # 空/全控制字符 → "unknown"
        if name and name != "unknown":
            parts.append(name)
    return "/".join(parts)

class BookmarkImportRequest(BaseModel):
    html: str  # 浏览器导出的书签 HTML 文件全文

class SniffRequest(BaseModel):
    url: str  # 播放页/普通网页地址
    timeout: float = 30.0  # L2 总预算（秒），WAF+主页面+播放器提升

class ProbeRequest(BaseModel):
    """批量探测（P3）：三层降级流水线 L0 直链 → L1 静态 → L2 浏览器嗅探"""
    items: list[BatchItem] | None = None  # 书签条目（含命名提示），优先
    urls: list[str] = []
    l2: bool = True  # 是否启用 L2 浏览器嗅探（false 则只跑 L0/L1 快速通道）

class BatchParseRequest(BaseModel):
    urls: list[str] = []  # 视频链接列表（与 items 二选一，items 优先）
    items: list[BatchItem] | None = None  # 带命名提示的条目列表

class BatchDownloadRequest(BaseModel):
    urls: list[str] = []  # 视频链接列表（与 items 二选一，items 优先）
    items: list[BatchItem] | None = None  # items 存在时为权威工作列表
    quality: str = "best"  # best, 1080, 720, 480
    rename_strategy: str | None = None  # 文件重名策略 (skip/overwrite/rename)，None则从配置读取
    merge_motion_photo: bool | None = None  # 是否合并实况照片（None时从配置读取）

class SettingsUpdateRequest(BaseModel):
    general: dict | None = None
    proxy: dict | None = None
    cookie: dict | None = None

class SongInfoRequest(BaseModel):
    url: str  # 单曲链接

class ListDirectoriesRequest(BaseModel):
    path: str = ""


class PickDirectoryRequest(BaseModel):
    initial: str = ""  # 初始选中路径（用户当前输入框里的值）

@app.get("/api/search")
async def api_search(keyword: str = Query(...), count: int = 30):
    """搜索歌曲（跨平台结果按「同一个录音」合并）。

    返回每一组：首条的 title/artist/album/song_id/platform 保持原样
    （老前端照样能用），额外带 `sources`（全部平台来源）与
    `platforms`（去重后的平台名列表），供前端展示多源标签。

    `count` 的语义保持改造前不变：**最终返回的条数上限**。
    合并改在 limit 之后做会导致它悄悄变成「每平台条数」——
    3 个平台各搜 count 条，分组后总数最多 3×count，老调用方
    （CLI 的 count、前端分页）全都会拿到超量结果。
    所以这里按 count 截断分组结果，sources 里仍保留全部来源信息。
    """
    from downloadkit.searcher import search_grouped

    limit = max(1, min(count, 100))
    groups = await search_grouped(keyword, limit=limit)
    return {
        "songs": [g.as_dict() for g in groups[:limit]],
        # 合并前后的数量，便于排查「怎么少了几条」
        "merged_from": sum(len(g.songs) for g in groups),
        "group_count": len(groups),
    }

@app.post("/api/song-info")
async def api_song_info(req: SongInfoRequest):
    """解析单曲链接，返回歌曲信息"""
    import re
    from downloadkit.platforms import PLATFORM_MAP
    
    url = req.url
    
    # 从URL中提取歌曲ID和平台
    song_id = None
    platform = None
    
    # 网易云单曲链接
    if 'music.163.com' in url:
        platform = 'netease'
        # 匹配 /song?id=xxx 或 /#/song?id=xxx 或 /song/xxx
        m = re.search(r'[?&]id=(\d+)', url)
        if m:
            song_id = m.group(1)
        else:
            m = re.search(r'/song/(\d+)', url)
            if m:
                song_id = m.group(1)
    
    # QQ音乐单曲链接
    elif 'y.qq.com' in url or 'c6.y.qq.com' in url:
        platform = 'qqmusic'
        # 匹配 songDetail/xxx 格式
        m = re.search(r'songDetail/(\w+)', url)
        if m:
            song_id = m.group(1)
        else:
            m = re.search(r'[?&]songmid=(\w+)', url)
            if m:
                song_id = m.group(1)
    
    if not song_id or not platform:
        raise HTTPException(400, "无法识别的单曲链接格式")
    
    # 获取平台实例
    plat = PLATFORM_MAP.get(platform)
    if not plat:
        raise HTTPException(400, f"不支持的平台: {platform}")
    
    try:
        # 构建SongInfo对象
        from downloadkit.platforms.base import SongInfo
        
        # 尝试通过搜索获取完整歌曲信息
        # 首先尝试用歌曲ID构造基础信息
        song = SongInfo(
            title=f"歌曲_{song_id}",  # 默认标题，后续可优化
            artist="未知",
            platform=platform,
            song_id=song_id,
        )
        
        # 尝试通过搜索获取更准确的歌曲信息
        # 如果是网易云，可以用歌曲详情API
        if platform == 'netease':
            try:
                # 尝试获取歌曲详情
                async with httpx.AsyncClient(timeout=15) as client:
                    resp = await client.get(
                        "https://music.163.com/api/song/detail",
                        params={"id": song_id, "ids": f"[{song_id}]"},
                        headers={
                            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                            "Referer": "https://music.163.com/",
                        }
                    )
                    data = resp.json()
                    if data.get("code") == 200:
                        songs_data = data.get("songs", [])
                        if songs_data:
                            s = songs_data[0]
                            ar = s.get("ar", [{}])
                            al = s.get("al", {})
                            song = SongInfo(
                                title=s.get("name", f"歌曲_{song_id}"),
                                artist="/".join(a.get("name", "") for a in ar if a.get("name")),
                                album=al.get("name", "") if isinstance(al, dict) else "",
                                platform=platform,
                                song_id=song_id,
                                cover=al.get("picUrl", "") if isinstance(al, dict) else "",
                            )
            except Exception:
                pass  # 使用默认信息
        
        # QQ 音乐没有可靠详情接口：仍返回 200 + song_id（兼容既有解析契约），
        # 但用明确的「暂不支持」标记替代「歌曲_xxx - 未知」的假歌名，
        # 前端据此提示用户改用搜索框，而不是当成解析成功。
        qq_unsupported = (platform == 'qqmusic')
        if qq_unsupported:
            song.title = "QQ 音乐单曲链接暂不支持解析，请用搜索框输入歌名"
            song.artist = "暂不支持"

        return {
            "song": {
                "title": song.title,
                "artist": song.artist,
                "album": song.album,
                "platform": song.platform,
                "song_id": song.song_id,
                "unsupported": qq_unsupported,
            }
        }
    except Exception as e:
        raise HTTPException(500, f"解析失败: {str(e)}")

@app.post("/api/download")
async def api_download(req: DownloadRequest):
    from downloadkit.platforms.base import SongInfo
    song = SongInfo(
        title=req.title,
        artist=req.artist,
        platform=req.platform,
        song_id=req.song_id,
    )
    task_id = f"{int(time.time())}_{req.song_id}"
    _downloads[task_id] = {
        "status": "downloading",
        "_updated_at": time.time(),
        "filename": sanitize_filename(f"{song.title} - {song.artist}.mp3"),
        "title": f"{song.title} - {song.artist}",
        "url": req.song_id,
        "platform": req.platform,
        "progress": 0.0,
        "downloaded_size": 0,
        "file_size": 0,
    }

    # 定义下载函数，接收 DownloadTask 参数
    async def _download_func(task: DownloadTask):
        try:
            result = await download_song(song, task_id=task_id)
            
            if result:
                # 更新任务状态
                task.status = TaskStatus.COMPLETED
                task.progress = 1.0
                task.filename = result.name
                
                # 同步到 _downloads：用 update 保留初始 url/platform/title，
                # 否则失败任务重试分支读不到 url（server.py retry 分支）
                _downloads[task_id].update({
                    "status": "done", "filename": result.name,
                    "progress": 1.0,
                    "downloaded_size": task.downloaded_size or task.file_size,
                    "file_size": task.file_size,
                })
            else:
                task.status = TaskStatus.FAILED
                task.error = "Download failed"
                _downloads[task_id].update({
                    "status": "failed", "error": "Download failed",
                    "progress": task.progress,
                })
        except CancelException:
            _downloads[task_id].update({
                "status": "cancelled", "progress": task.progress,
            })
            raise
        except PauseException:
            _downloads[task_id].update({
                "status": "paused", "progress": task.progress,
            })
            raise
        except Exception as e:
            task.status = TaskStatus.FAILED
            task.error = str(e)
            _downloads[task_id].update({
                "status": "failed", "error": str(e),
                "progress": task.progress,
            })
            raise

    # 通过队列管理任务
    task_title = f"{song.title} - {song.artist}"
    await download_queue.add_task(
        task_id=task_id,
        url=req.song_id,
        platform=req.platform,
        title=task_title,
        download_func=_download_func
    )
    
    return {"task_id": task_id}

@app.get("/api/download/{task_id}")
async def api_download_status(task_id: str):
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    return info

def _scan_files_sync(download_dir):
    """同步扫描目录：每个文件只 stat 一次（原来 4 次），结果交给 to_thread。"""
    files = []
    categories = {
        'music': '音乐', 'videos': '视频', 'images': '图片', 'animated': '动图'
    }
    media_exts = {'.mp3', '.m4a', '.flac', '.wav', '.ogg', '.webm', '.mp4',
                  '.jpg', '.jpeg', '.png', '.gif', '.webp'}

    if not download_dir.exists():
        return files
    # 分类子目录：一次 scandir + 一次 stat，按 mtime 倒序
    for subdir, label in categories.items():
        subdir_path = download_dir / subdir
        if not subdir_path.exists():
            continue
        entries = []
        with os.scandir(subdir_path) as it:
            for de in it:
                try:
                    if not de.is_file():
                        continue
                    st = de.stat()  # 只 stat 一次
                    entries.append((st.st_mtime, de.name, st.st_size))
                except OSError:
                    continue
        entries.sort(reverse=True)
        for mtime, name, size in entries:
            files.append({
                "name": name, "path": f"{subdir}/{name}",
                "size": size, "time": mtime,
                "category": subdir, "category_label": label,
            })
    # 根目录未分类文件
    entries = []
    with os.scandir(download_dir) as it:
        for de in it:
            try:
                if not de.is_file() or Path(de.name).suffix.lower() not in media_exts:
                    continue
                st = de.stat()
                entries.append((st.st_mtime, de.name, st.st_size))
            except OSError:
                continue
    entries.sort(reverse=True)
    for mtime, name, size in entries:
        files.append({
            "name": name, "path": name,
            "size": size, "time": mtime,
            "category": "others", "category_label": "其他",
        })
    return files


@app.get("/api/files")
async def api_files():
    download_dir = get_download_dir()
    # 上千文件的 stat 是同步磁盘 IO，丢到线程跑，别堵住事件循环（第四轮 P2）
    files = await asyncio.to_thread(_scan_files_sync, download_dir)
    return {"files": files}

@app.get("/api/download-file/{file_path:path}")
async def api_download_file(file_path: str):
    download_dir = get_download_dir()
    try:
        filepath = safe_download_path(file_path, download_dir, check_exists=True)
    except (PathTraversalError, FileOutsideBaseError) as e:
        raise e
    
    media = get_media_type(filepath)
    return FileResponse(filepath, media_type=media, filename=filepath.name)

@app.delete("/api/files/{file_path:path}")
async def api_delete_file(file_path: str):
    download_dir = get_download_dir()
    try:
        filepath = safe_delete_path(file_path, download_dir)
    except (PathTraversalError, FileOutsideBaseError) as e:
        raise e
    
    filepath.unlink()
    return {"status": "deleted"}

@app.post("/api/files/batch-delete")
async def api_batch_delete(req: BatchDeleteRequest):
    """批量删除文件"""
    download_dir = get_download_dir()
    deleted = []
    errors = []
    
    for file_path in req.files:
        try:
            filepath = safe_delete_path(file_path, download_dir)
            filepath.unlink()
            deleted.append(file_path)
        except PathTraversalError as e:
            errors.append({"path": file_path, "error": "路径遍历攻击被拒绝"})
        except FileOutsideBaseError as e:
            errors.append({"path": file_path, "error": "路径超出允许范围"})
        except HTTPException as e:
            errors.append({"path": file_path, "error": "文件不存在"})
        except Exception as e:
            errors.append({"path": file_path, "error": str(e)})
    
    return {"deleted": deleted, "errors": errors}

def _is_container():
    """检测是否运行在 Docker/LXC 容器中（无 GUI 环境）"""
    if os.path.exists('/.dockerenv'):
        return True
    try:
        with open('/proc/1/cgroup', 'rt') as f:
            return 'docker' in f.read()
    except Exception:
        pass
    # 环境变量显式标记
    if os.environ.get('RUNNING_IN_CONTAINER', '').lower() in ('1', 'true', 'yes'):
        return True
    return False


def _build_headless_info(target: Path, title: str = "目录位置",
                         hint: str = "该目录在 NAS 上的位置：") -> dict:
    """容器 / headless 模式：拼出文件或目录在 NAS 上的位置信息，由前端弹窗展示"""
    download_dir = get_download_dir()

    rel_path = str(target.relative_to(download_dir)) if target != download_dir else ''
    info = {
        "status": "headless",
        "path": str(target),
        "container_path": str(target),
        "nas_path": os.environ.get('NAS_FILES_PATH', ''),
        "smb_path": os.environ.get('NAS_SMB_PATH', ''),
        "base_url": os.environ.get('NAS_BASE_URL', ''),
        "rel_path": rel_path,
        "title": title,
        "hint": hint,
    }
    if info["nas_path"] and rel_path:
        info["nas_path"] = os.path.join(info["nas_path"], rel_path).replace('\\', '/')
    if info["smb_path"] and rel_path:
        info["smb_path"] = os.path.join(info["smb_path"], rel_path).replace('/', '\\')
    return info


@app.post("/api/open-dir")
async def api_open_dir(req: OpenDirRequest):
    """打开文件所在目录（容器内返回路径信息由前端弹窗展示）"""
    import platform
    
    download_dir = get_download_dir()
    
    if req.path:
        # 安全验证文件路径
        try:
            filepath = safe_download_path(req.path, download_dir, check_exists=True)
        except (PathTraversalError, FileOutsideBaseError) as e:
            raise e
        dir_path = filepath.parent
    else:
        # 打开下载根目录
        dir_path = download_dir.resolve()
    
    # 确保目录存在
    if not dir_path.exists():
        raise HTTPException(404, "目录不存在")
    
    # ── 容器 / headless 模式：返回路径信息，由前端弹窗展示 ──
    if _is_container():
        return _build_headless_info(dir_path)
    
    # ── 桌面环境：直接调用系统文件管理器 ──
    try:
        if platform.system() == 'Windows':
            subprocess.Popen(['explorer', str(dir_path)])
        elif platform.system() == 'Darwin':
            subprocess.Popen(['open', str(dir_path)])
        else:
            subprocess.Popen(['xdg-open', str(dir_path)])
        return {"status": "opened", "path": str(dir_path)}
    except Exception as e:
        raise HTTPException(500, f"打开目录失败: {str(e)}")


def _resolve_open_file(path: str) -> Path:
    """把前端给的文件名或相对路径解析成下载目录内的真实文件。

    队列任务只记文件名（不带目录），而文件实际落在 videos/images/animated/music
    等分类子目录里，所以先按给定路径做标准安全解析（拦截遍历与越界），
    404 时再拿文件名在下载目录内递归查找。
    """
    download_dir = get_download_dir()

    path = (path or "").strip()
    if not path:
        raise HTTPException(400, "缺少文件路径")

    try:
        direct = safe_download_path(path, download_dir, check_exists=True)
    except HTTPException as e:
        # 只有「文件不存在」才允许走文件名递归查找；
        # 遍历（PathTraversalError）与越界（FileOutsideBaseError）必须原样抛出
        if e.status_code != 404:
            raise
    else:
        if direct.is_file():
            return direct
        raise HTTPException(400, "目标不是文件")

    # 404：可能只给了裸文件名 —— 在下载目录内按名字找（同名取排序第一个）
    name = Path(path).name
    if not name or name in ('.', '..'):
        raise HTTPException(404, "文件不存在或已被移动")
    matches = sorted(p for p in download_dir.rglob(name) if p.is_file())
    if not matches:
        raise HTTPException(404, "文件不存在或已被移动")
    return matches[0]


@app.post("/api/open-file")
async def api_open_file(req: OpenFileRequest):
    """打开下载目录内的文件（桌面调系统默认程序，容器内返回路径信息）"""
    import platform

    filepath = _resolve_open_file(req.path)

    # ── 容器 / headless 模式：返回路径信息，由前端弹窗展示 ──
    if _is_container():
        return _build_headless_info(filepath, title="文件位置",
                                    hint="该文件在 NAS 上的位置：")

    # ── 桌面环境：用系统默认程序打开文件 ──
    try:
        if platform.system() == 'Windows':
            os.startfile(str(filepath))  # noqa: S606
        elif platform.system() == 'Darwin':
            subprocess.Popen(['open', str(filepath)])
        else:
            subprocess.Popen(['xdg-open', str(filepath)])
        return {"status": "opened", "path": str(filepath)}
    except Exception as e:
        raise HTTPException(500, f"打开文件失败: {str(e)}")

@app.post("/api/utils/list-directories")
async def api_list_directories(req: ListDirectoriesRequest):
    """浏览目录：返回子目录列表"""
    dirs = []
    target = req.path.strip()

    if not target:
        # 返回常用系统目录
        home = Path.home()
        common_dirs = [
            ("Desktop", home / "Desktop"),
            ("Downloads", home / "Downloads"),
            ("Documents", home / "Documents"),
        ]
        for name, p in common_dirs:
            if p.is_dir():
                dirs.append({"name": name, "path": str(p)})

        # 用户主目录
        dirs.append({"name": "~", "path": str(home)})

        # Windows: 扫描所有盘符根目录
        if sys.platform == "win32":
            for letter in range(67, 91):  # C=67 .. Z=90
                drive = Path(f"{chr(letter)}:\\")
                if drive.exists():
                    dirs.append({"name": f"{chr(letter)}:\\", "path": str(drive)})
        else:
            # Unix: 根目录
            dirs.append({"name": "/", "path": "/"})

        # 当前工作目录
        cwd = Path.cwd()
        if any(d["path"] != str(cwd) for d in dirs):
            dirs.append({"name": "cwd", "path": str(cwd)})

        return {"directories": dirs}

    # 验证路径存在且是目录
    p = Path(target).expanduser()
    if not p.is_absolute():
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).parent
        else:
            base = Path.cwd()
        p = (base / p).resolve()
    else:
        p = p.resolve()

    if not p.exists():
        # 路径不存在 → 退回到常用目录，不报错
        home = Path.home()
        dirs = []
        for name in ("Desktop", "Downloads", "Documents"):
            dp = home / name
            if dp.is_dir():
                dirs.append({"name": name, "path": str(dp)})
        dirs.append({"name": "~", "path": str(home)})
        if sys.platform == "win32":
            for letter in range(67, 91):
                drive = Path(f"{chr(letter)}:\\")
                if drive.exists():
                    dirs.append({"name": f"{chr(letter)}:\\", "path": str(drive)})
        else:
            dirs.append({"name": "/", "path": "/"})
        return {"directories": dirs, "fallback": True, "original": target}

    if not p.is_dir():
        raise HTTPException(400, f"不是目录: {target}")

    # 列出子目录
    try:
        entries = sorted(p.iterdir(), key=lambda x: x.name.lower())
    except PermissionError:
        return {"directories": []}

    count = 0
    for entry in entries:
        if count >= 100:
            break
        if entry.name.startswith("."):
            continue
        if not entry.is_dir():
            continue
        # PermissionError guard on is_dir itself
        try:
            if entry.is_dir():
                dirs.append({"name": entry.name, "path": str(entry)})
                count += 1
        except PermissionError:
            continue

    return {"directories": dirs}


@app.post("/api/utils/pick-directory")
async def api_pick_directory(req: PickDirectoryRequest):
    """弹 Windows 原生文件夹选择对话框（FolderBrowserDialog），返回用户选中的路径

    实现方式：subprocess 调 powershell.exe -STA 启动 System.Windows.Forms.FolderBrowserDialog
    - 用户点 [确定]：stdout 输出选中的路径 → 返回 {ok: True, path: "..."}
    - 用户点 [取消]：stdout 为空 → 返回 {ok: False, cancelled: True}
    - 60 秒无响应：自动 kill 进程 → 返回超时错误
    """
    import subprocess
    from pathlib import Path

    # 处理 initial：相对路径展开 + 验证存在（不存在则回退到当前下载根目录）
    initial = (req.initial or "").strip()
    _fallback_dir = get_download_dir()
    if not _fallback_dir.is_dir():
        _fallback_dir = Path.home() / "Downloads"
    if initial:
        p = Path(initial).expanduser()
        if not p.is_absolute():
            if getattr(sys, "frozen", False):
                base = Path(sys.executable).parent
            else:
                base = Path.cwd()
            p = (base / p).resolve()
        if p.is_dir():
            initial = str(p)
        else:
            initial = str(_fallback_dir)
    else:
        initial = str(_fallback_dir)

    # PowerShell 单引号转义（避免注入：' → ''）
    initial_escaped = initial.replace("'", "''")

    # PowerShell 脚本：弹 FolderBrowserDialog，选中后输出路径到 stdout
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$dlg.Description = '请选择下载目录';"
        f"$dlg.SelectedPath = '{initial_escaped}';"
        "$dlg.ShowNewFolderButton = $true;"
        "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {"
        "  Write-Output $dlg.SelectedPath"
        "}"
    )

    try:
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            # 对话框本身是 GUI 窗口，照常弹出；这里只压掉 powershell 自己的控制台黑框
            creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        return {"ok": False, "error": "找不到 powershell.exe，请确认系统已安装"}
    except Exception as e:
        return {"ok": False, "error": f"启动 PowerShell 失败：{e}"}

    try:
        # 2026-10-20 审查 P0-C.1：proc.communicate(timeout=60) 是同步阻塞调用，
        # 在 async def 里直接卡死事件循环 60 秒。用 asyncio.to_thread 把它丢到
        # 线程池执行，事件循环继续处理其他请求。
        stdout, stderr = await asyncio.to_thread(proc.communicate, timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        # kill 后还要 reap，否则僵尸进程
        await asyncio.to_thread(proc.wait)
        proc.communicate()  # 清空管道
        return {"ok": False, "error": "选择超时（60 秒）"}

    if proc.returncode != 0:
        return {"ok": False, "error": f"PowerShell 异常退出（{proc.returncode}）：{stderr.strip()}"}

    selected = stdout.strip()
    if not selected:
        # 用户点取消
        return {"ok": False, "cancelled": True}

    return {"ok": True, "path": selected}


@app.post("/api/playlist")
async def api_playlist(req: PlaylistRequest):
    try:
        pl = await parse_playlist(req.url)
        return {
            "name": pl.name,
            "platform": pl.platform,
            "song_count": pl.song_count,
            "songs": [
                {
                    "title": s.title,
                    "artist": s.artist,
                    "album": s.album,
                    "platform": s.platform,
                    "song_id": s.song_id,
                }
                for s in pl.songs
            ],
        }
    except ValueError as e:
        raise HTTPException(400, str(e))


# --- 歌单批量下载 endpoints ---

class PlaylistBatchDownloadRequest(BaseModel):
    url: str
    batch_size: int = 5  # 同时下载的歌曲数（对应 download_queue 的并发数）


def _finalize_batch(batch_tid: str) -> None:
    """全部曲目到达终态后收尾。

    没有这一步的话 status 永远停在 "downloading"，前端
    pollBatchProgress 只在 done/cancelled/failed 时停止 → 进度条
    永远转下去，大歌单跑完也看不出结束。

    2026-10-19：从 api_playlist_batch_download 的闭包里提出来 ——
    「补下失败项」要用同一套收尾逻辑，闭包没法跨请求复用。
    """
    info = _downloads.get(batch_tid)
    if not info:
        return
    songs = info.get("songs", {})
    if len(songs) < info.get("total", 0):
        return
    if info.get("status") == "cancelled":
        # 用户已点「停止下载」：保持 cancelled 终态（别让收尾把它
        # 覆盖成 done），但 lane 归还照常做（release 幂等）。
        info["finished_at"] = time.time()
        download_queue.release_lane(f"batch:{batch_tid}")
        return
    statuses = [s.get("status") for s in songs.values()]
    if any(s == "paused" for s in statuses):
        info["status"] = "paused"
        return
    if all(s in ("completed", "failed", "cancelled") for s in statuses):
        # 全部终态才终结。cancelled 必须算终态：否则一键停止后
        # 剩余在跑的曲收尾时会把批状态从 cancelled 覆盖回 done。
        info["status"] = "done"
        info["finished_at"] = time.time()
    download_queue.release_lane(f"batch:{batch_tid}")


def _make_batch_download_func(song, idx: int, batch_tid: str):
    """构造某一首曲的 download_func（初次入队与补下失败项共用）。"""
    from downloadkit.exceptions import CancelException, PauseException

    song_task_id = f"{batch_tid}_s{idx}"

    async def _download_func(task: DownloadTask):
        try:
            result = await download_song(song, task_id=song_task_id)
            if result:
                _downloads[batch_tid]["songs"][idx] = {
                    "status": "completed",
                    "filename": result.name,
                }
                _downloads[batch_tid]["completed"] += 1
                task.status = TaskStatus.COMPLETED
                task.progress = 1.0
                task.filename = result.name
                _downloads[song_task_id] = {"status": "done", "filename": result.name}
            else:
                _downloads[batch_tid]["songs"][idx] = {
                    "status": "failed",
                    "error": "下载失败（无直链）",
                }
                _downloads[batch_tid]["failed"] += 1
                task.status = TaskStatus.FAILED
                task.error = "Download failed"
                _downloads[song_task_id] = {"status": "failed", "error": "Download failed"}
        except CancelException:
            _downloads[batch_tid]["songs"][idx] = {"status": "cancelled"}
            _downloads[song_task_id] = {"status": "cancelled"}
            raise
        except PauseException:
            _downloads[batch_tid]["songs"][idx] = {"status": "paused"}
            _downloads[song_task_id] = {"status": "paused"}
            raise
        except Exception as e:
            _downloads[batch_tid]["songs"][idx] = {
                "status": "failed",
                "error": str(e),
            }
            _downloads[batch_tid]["failed"] += 1
            task.status = TaskStatus.FAILED
            task.error = str(e)
            _downloads[song_task_id] = {"status": "failed", "error": str(e)}
            raise
        finally:
            _finalize_batch(batch_tid)

    return _download_func


@app.post("/api/playlist/batch-download")
async def api_playlist_batch_download(req: PlaylistBatchDownloadRequest):
    """解析歌单并批量加入下载队列，支持大歌单分批并发。"""
    from downloadkit.platforms.base import SongInfo
    from downloadkit.exceptions import CancelException, PauseException

    # Step 1: 解析歌单
    try:
        pl = await parse_playlist(req.url)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"歌单解析失败: {str(e)}")

    if not pl.songs:
        raise HTTPException(400, "歌单为空")

    total = len(pl.songs)
    batch_size = max(1, min(req.batch_size, total))

    # Step 2: 创建批任务记录
    # 同秒发两次歌单批量会撞 id，加随机后缀确保唯一
    task_id = f"playlist_batch_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    _downloads[task_id] = {
        "status": "downloading",
        "_updated_at": time.time(),
        "type": "playlist_batch",
        "total": total,
        "completed": 0,
        "failed": 0,
        "batch_size": batch_size,
        "playlist_name": pl.name,
        "platform": pl.platform,
        "songs": {},  # index -> {"status": ..., "filename": ..., "error": ...}
        # 原曲目留档：补下失败项时不用重新解析歌单（那要多打一次平台接口，
        # 且歌单可能在两次之间被改过）。SongInfo 是 dataclass，直接存对象即可。
        "_songs": list(pl.songs),
    }

    # 本批次的独立并发额度名。用独立额度而不是全局额度：UI 传的
    # batch_size 才能真正决定这一批的并发，且不挤占其他任务（视频等）
    # 的全局额度，反之亦然。
    lane_name = f"batch:{task_id}"

    async def _enqueue_one(song, idx: int):
        """把「第 idx 首」放进队列（初次入队与补下失败项共用）。"""
        dl_func = _make_batch_download_func(song, idx, task_id)
        await download_queue.add_task(
            task_id=f"{task_id}_s{idx}",
            url=str(song.song_id or ""),
            platform=song.platform or "soda",
            title=f"{idx + 1}. {song.title} - {song.artist}",
            download_func=dl_func,
            lane=lane_name,
            lane_size=batch_size,
        )

    for idx, song in enumerate(pl.songs):
        await _enqueue_one(song, idx)

    logger.info(
        f"[Playlist Batch] {pl.name}: {total} 首, 并发={batch_size}, "
        f"lane={lane_name}, task_id={task_id}"
    )
    return {
        "task_id": task_id,
        "playlist_name": pl.name,
        "platform": pl.platform,
        "total": total,
        "batch_size": batch_size,
    }



@app.get("/api/playlist/batch/{task_id}")
async def api_playlist_batch_status(task_id: str):
    """查询歌单批量下载进度。"""
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    if info.get("type") != "playlist_batch":
        raise HTTPException(400, "Not a playlist batch task")
    # _songs 是 SongInfo 对象列表，不能直接 JSON 序列化，且前端也不需要
    return {k: v for k, v in info.items() if not k.startswith("_")}


@app.post("/api/playlist/batch/{task_id}/retry-failed")
async def api_playlist_batch_retry_failed(task_id: str):
    """补下失败项（只重跑 status=failed 的那几首）。

    为什么需要它：批任务跑完 368 首、失败 5 首时，没有这个入口就只能
    整批重来 —— rename_strategy=skip 虽然会跳过已存在的文件，但每首
    都要重新走一遍解析链（8 个源逐个试），实际是白跑几分钟。

    语义：
      - 只挑 songs 里 status == "failed" 的 idx 重新入队；
      - 先把这些条目的记账清掉（songs 里 delete + failed 计数回退），
        否则 _finalize_batch 见到旧终态会以为它们早就完事了；
      - 批状态回到 downloading，lane 重新申请（上一轮收尾时已 release）；
      - 没有失败项时返回 retried=0，前端据此提示「没有需要补下的」。
    """
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    if info.get("type") != "playlist_batch":
        raise HTTPException(400, "Not a playlist batch task")

    songs_snapshot = info.get("_songs") or []
    songs_state = info.get("songs", {})
    failed_idx = sorted(
        idx for idx, s in songs_state.items()
        if isinstance(s, dict) and s.get("status") == "failed"
    )

    if not failed_idx:
        return {"task_id": task_id, "retried": 0,
                "message": "没有失败项需要补下"}

    # 重新入队前把旧终态清掉。不清的话：
    #   1. _finalize_batch 里 len(songs) < total 的判断会提前放行
    #   2. 前端状态点仍显示红色，看不出「又开始下了」
    for idx in failed_idx:
        songs_state.pop(idx, None)
    info["failed"] = 0

    if not songs_snapshot:
        # 老任务（本改动之前创建的）没有 _songs 留档，只能退回「重新解析」。
        # 这里不静默失败，明确告诉前端需要重新解析歌单。
        raise HTTPException(
            409,
            "这个批任务创建于旧版本，没有保留曲目信息，请重新解析歌单后再下载",
        )

    batch_size = max(1, min(info.get("batch_size") or 5, len(failed_idx)))
    lane_name = f"batch:{task_id}"
    # 上一轮收尾时 lane 已被 release，重新申请（ensure_lane 幂等）
    download_queue.ensure_lane(lane_name, info.get("batch_size") or 5)

    info["status"] = "downloading"
    info.pop("finished_at", None)

    for idx in failed_idx:
        if idx >= len(songs_snapshot):
            continue
        song = songs_snapshot[idx]
        dl_func = _make_batch_download_func(song, idx, task_id)
        await download_queue.add_task(
            task_id=f"{task_id}_s{idx}",
            url=str(song.song_id or ""),
            platform=song.platform or "soda",
            title=f"{idx + 1}. {song.title} - {song.artist}",
            download_func=dl_func,
            lane=lane_name,
            lane_size=info.get("batch_size") or 5,
        )

    logger.info(
        f"[Playlist Batch] 补下失败项 {task_id}: {len(failed_idx)} 首 "
        f"（原失败 {len(failed_idx)}）"
    )
    return {
        "task_id": task_id,
        "retried": len(failed_idx),
        "total": info.get("total", 0),
        "batch_size": batch_size,
    }


@app.post("/api/playlist/batch/{task_id}/cancel")
async def api_playlist_batch_cancel(task_id: str):
    """一键停止歌单批量下载（P0-1）。

    没有这个端点时，取消一批 368 首要逐首 POST 几百次
    /api/queue/{id}/cancel，GUI 上根本没有可操作的入口。

    语义（对齐 T3 实测踩到的坑）：
      - 尚未起跑的曲：置 cancelled 标志后**不消耗下载资源**——任务被
        _process_task 取出时 download_song 第一行就命中取消抛
        CancelException，直接记账终态；
      - 已在跑的曲：下个数据块边界命中取消（_stream_download 逐块检查），
        自然收尾；
      - 批状态立即置 cancelled、songs 里缺失条目补记 cancelled，前端
        pollBatchProgress 下一轮（≤2s）识别终态收起进度条；
      - lane 额度：收尾交给各曲 download_func 的 finally 归还，
        _finalize_batch 会因状态已是 cancelled 而不覆盖终态。
    """
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    if info.get("type") != "playlist_batch":
        raise HTTPException(400, "Not a playlist batch task")
    if info.get("status") in ("done", "cancelled", "failed"):
        # 幂等：已终结的批不重复操作
        return {"status": info["status"], "cancelled": 0,
                "already_final": True}

    total = info.get("total", 0)
    n_cancelled = 0
    for idx in range(total):
        song_task_id = f"{task_id}_s{idx}"
        # 到达终态的条目（已完成/已失败）跳过，其余全部置取消标志
        recorded = info.get("songs", {}).get(idx)
        if recorded and recorded.get("status") in ("completed", "failed",
                                                   "cancelled"):
            continue
        download_queue.cancel_task(song_task_id)
        if recorded is None:
            # 还没在 songs 里记账的（未起跑/在跑）：预先补一条 cancelled，
            # 若该曲实际在跑，其 download_func 会用真实终态覆盖它。
            info["songs"][idx] = {"status": "cancelled"}
            n_cancelled += 1
        else:
            n_cancelled += 1

    info["status"] = "cancelled"
    info["finished_at"] = time.time()
    logger.info(f"[Playlist Batch] 停止 {task_id}: 取消 {n_cancelled} 首"
                f"（已完成 {info.get('completed', 0)}，失败 {info.get('failed', 0)}）")
    return {"status": "cancelled", "cancelled": n_cancelled}


# --- 歌单收藏 endpoints ---
from downloadkit.collection import (
    list_collections as _list_collections,
    get_collection as _get_collection,
    create_collection as _create_collection,
    update_collection as _update_collection,
    delete_collection as _delete_collection,
    refresh_collection as _refresh_collection,
)

class CreateCollectionRequest(BaseModel):
    url: str
    name: str = ""

class UpdateCollectionRequest(BaseModel):
    name: str | None = None


@app.get("/api/collections")
async def api_collections_list():
    """获取所有收藏歌单列表"""
    return _list_collections()


@app.post("/api/collections")
async def api_collections_create(req: CreateCollectionRequest):
    """添加收藏歌单"""
    try:
        return _create_collection(url=req.url, name=req.name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/collections/{collection_id}")
async def api_collections_get(collection_id: int):
    """获取收藏歌单详情（含缓存曲目）"""
    result = _get_collection(collection_id)
    if not result:
        raise HTTPException(404, "收藏歌单不存在")
    return result


@app.put("/api/collections/{collection_id}")
async def api_collections_update(collection_id: int, req: UpdateCollectionRequest):
    """更新收藏歌单信息"""
    kwargs = {}
    if req.name is not None:
        kwargs["name"] = req.name
    result = _update_collection(collection_id, **kwargs)
    if not result:
        raise HTTPException(404, "收藏歌单不存在")
    return result


@app.delete("/api/collections/{collection_id}")
async def api_collections_delete(collection_id: int):
    """删除收藏歌单"""
    ok = _delete_collection(collection_id)
    if not ok:
        raise HTTPException(404, "收藏歌单不存在")
    return {"status": "deleted"}


@app.post("/api/collections/{collection_id}/refresh")
async def api_collections_refresh(collection_id: int):
    """刷新收藏歌单"""
    try:
        result = _refresh_collection(collection_id)
        if not result:
            raise HTTPException(404, "收藏歌单不存在")
        song_count = len(result.get("tracks", []))
        return {
            "collection": result,
            "status": "ok",
            "message": f"刷新成功，共 {song_count} 首歌曲",
        }
    except ValueError as e:
        raise HTTPException(400, str(e))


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


@app.post("/api/video/parse")
async def api_video_parse(req: VideoParseRequest):
    """统一视频解析接口"""
    url = req.url
    platform = detect_platform(url)
    
    if not platform:
        raise HTTPException(400, "不支持的平台链接")
    
    try:
        if platform == 'douyin':
            content = await fetch_content(url)
            # 实况照片：从 motion_photo_pairs 提取全部配对数据
            live_video_urls = []
            live_images = []
            if content.content_type == ContentType.ANIMATED and content.motion_photo_pairs:
                for pair in content.motion_photo_pairs:
                    live_images.append({
                        "url": pair.image.url,
                        "video_url": pair.video.url
                    })
                    live_video_urls.append(pair.video.url)
            else:
                live_images = [{"url": img.url} for img in content.images] if content.images else []
            
            ret = {
                "platform": "douyin",
                "title": content.title,
                "author": content.author,
                "cover": content.cover,
                "content_type": content.content_type.value,
                "video_url": content.video_url or (live_video_urls[0] if live_video_urls else None),
                "video_urls": live_video_urls or None,
                "images": live_images,
            }
            logger.info(f"[Parse] type={content.content_type.value}, video_url={str(ret['video_url'])[:100] if ret['video_url'] else 'None'}")
            return ret
        
        elif platform == 'bilibili':
            video = await parse_bilibili(url)
            return {
                "platform": "bilibili",
                "title": video.title,
                "author": video.author,
                "cover": video.cover,
                "content_type": "video",
                "duration": video.duration,
                "quality": video.quality,
            }
        
        elif platform == 'youtube':
            video = await parse_youtube(url)
            return {
                "platform": "youtube",
                "title": video.title,
                "author": video.author,
                "cover": video.cover,
                "content_type": "video",
                "duration": video.duration,
            }
        
        elif platform == 'xiaohongshu':
            content = await parse_xiaohongshu(url)
            return {
                "platform": "xiaohongshu",
                "title": content.title,
                "author": content.author,
                "cover": content.cover,
                "content_type": content.content_type.value,
                "video_url": content.video_url,
                "images": [{"url": url} for url in content.images],
            }
        
        elif platform == 'generic':
            # L0 直链 / L1 网页：yt-dlp generic extractor
            video = await parse_generic(url)
            ret = {
                "platform": "generic",
                "title": video.title,
                "author": video.author,
                "cover": video.cover,
                "content_type": "video",
                "duration": video.duration,
                "is_playlist": video.is_playlist,
                "entry_count": video.entry_count,
                "webpage_url": video.webpage_url,
                "formats": video.formats,
                # 预览将保存的文件名（剧名-第01集 / 网页标题 / web_URL末段）
                "suggested_name": build_file_stem(
                    hint=req.title_hint, title=video.title,
                    page_title=video.page_title, url=url,
                ),
            }
            # 只有 mp4 直链能被 <video> 直接播放；
            # m3u8 需要 hls.js，给出去只会黑屏，交给下载流程处理
            if is_direct_media_url(url) and video.ext == "mp4":
                ret["video_url"] = url
            logger.info(
                f"[Parse] generic, title={video.title[:60]}, "
                f"playlist={video.is_playlist}({video.entry_count}), "
                f"referer={video.referer[:70]}"
            )
            return ret
    
    except Exception as e:
        raise HTTPException(400, f"解析失败: {str(e)}")


@app.post("/api/video/download")
async def api_video_download(req: VideoDownloadRequest):
    """统一视频下载接口"""
    url = req.url
    platform = req.platform or detect_platform(url)
    
    if not platform:
        raise HTTPException(400, "不支持的平台链接")
    
    task_id = f"video_{platform}_{int(time.time())}_{id(req)}"
    _downloads[task_id] = {
        "status": "downloading", "_updated_at": time.time(), "filename": "", "files": [],
        "title": f"{platform} - {url[:50]}...",
        "url": url, "platform": platform,
        "progress": 0.0, "downloaded_size": 0, "file_size": 0,
    }
    
    # 定义下载函数，接收 DownloadTask 参数
    async def _download_func(task: DownloadTask):
        try:
            # 确定文件重名策略
            rename_strategy = req.rename_strategy
            if rename_strategy is None:
                cfg = load_config()
                rename_strategy = cfg.get('general', {}).get('rename_strategy', 'skip')

            if platform == 'douyin':
                content = await fetch_content(url)
                filepaths = await download_content(
                    content,
                    merge_motion_photo=req.merge_motion_photo,
                    apple_live_photo=req.apple_live_photo,
                    task_id=task_id,
                    rename_strategy=rename_strategy
                )
                filenames = [fp.name for fp in filepaths]
            
            elif platform == 'bilibili':
                video = await parse_bilibili(url)
                filepath = await download_bilibili_video(video, get_download_subdir('videos'), task_id=task_id, rename_strategy=rename_strategy)
                filenames = [filepath.name]
            
            elif platform == 'youtube':
                video = await parse_youtube(url)
                filepath = await download_youtube_video(video, get_download_subdir('videos'), req.quality, task_id=task_id, rename_strategy=rename_strategy)
                filenames = [filepath.name]
            
            elif platform == 'xiaohongshu':
                content = await parse_xiaohongshu(url)
                filepaths = await download_xhs_content(content, get_download_dir(), task_id=task_id, rename_strategy=rename_strategy)
                filenames = [fp.name for fp in filepaths]
            
            elif platform == 'generic':
                # referer：L2 嗅探拿到的真实来源页，解析与下载全程透传（R3 防盗链）
                video = await parse_generic(url, referer=req.referer or None)
                # 队列里显示真实标题（书签场景优先显示书签标题）
                display_title = req.filename_hint or video.title
                if display_title:
                    task.title = display_title
                out_dir = get_download_subdir('videos')
                sub = _folder_subpath(req.folder)
                if sub:
                    out_dir = out_dir / sub
                    out_dir.mkdir(parents=True, exist_ok=True)
                filepath = await download_generic_video(
                    video,
                    out_dir,
                    req.quality,
                    task_id=task_id,
                    rename_strategy=rename_strategy,
                    name_hint=req.filename_hint,
                )
                filenames = [filepath.name]
            
            else:
                raise ValueError("不支持的平台")
            
            # 更新任务状态
            task.status = TaskStatus.COMPLETED
            task.progress = 1.0
            task.filename = filenames[0] if filenames else ""
            
            # 同步到 _downloads：用 update 保留初始 url/platform/title，
            # 否则失败任务重试分支读不到 url、队列页把 platform 猜成 douyin
            _downloads[task_id].update({
                "status": "done",
                "filename": filenames[0] if filenames else "",
                "files": filenames,
                "progress": 1.0,
                "downloaded_size": task.downloaded_size or task.file_size,
                "file_size": task.file_size,
            })
            
            # 记录下载历史
            try:
                # 获取文件大小
                total_size = 0
                for fn in filenames:
                    # 根据平台确定文件路径
                    if platform == 'douyin':
                        # 动图文件在animated目录，视频在videos目录
                        for subdir in ['animated', 'videos', 'images']:
                            fpath = get_download_subdir(subdir) / fn
                            if fpath.exists():
                                total_size += fpath.stat().st_size
                                break
                    else:
                        fpath = get_download_subdir('videos') / fn
                        if fpath.exists():
                            total_size += fpath.stat().st_size
                
                # 提取标题
                title = filenames[0] if filenames else "未知"
                # 清理文件名中的扩展名和ID前缀
                import re
                title = re.sub(r'^douyin_\d+_', '', title)
                title = re.sub(r'\.(mp4|jpg|png)$', '', title)
                title = title.replace('_motion_', ' 实况照片 ')
                
                download_history.add_record(
                    url=url,
                    platform=platform,
                    title=title,
                    author="",
                    cover="",
                    file_path=filenames[0] if filenames else "",
                    file_size=total_size
                )
            except Exception as e:
                logger.warning(f"[History] 记录下载历史失败: {e}")
        
        except Exception as e:
            # 用户主动取消/暂停不是失败（对齐音乐下载接口 :290-295 的处理），
            # 否则前端会把"已取消"显示成"失败"。
            # 判定用队列集合而非异常类型：中止信号由各平台下载器抛出
            # （generic 抛 AbortDownload），类型不统一。
            if download_queue.is_cancelled(task_id):
                task.status = TaskStatus.CANCELLED
                _downloads[task_id].update({
                    "status": "cancelled", "error": str(e),
                    "progress": task.progress,
                })
            elif download_queue.is_paused(task_id):
                task.status = TaskStatus.PAUSED
                _downloads[task_id].update({
                    "status": "paused", "error": str(e),
                    "progress": task.progress,
                })
            else:
                task.status = TaskStatus.FAILED
                task.error = str(e)
                _downloads[task_id].update({
                    "status": "failed", "error": str(e),
                    "progress": task.progress,
                    "downloaded_size": task.downloaded_size,
                    "file_size": task.file_size,
                })
            raise
    
    # 通过队列管理任务
    task_title = f"{platform} - {url[:50]}..."
    await download_queue.add_task(
        task_id=task_id,
        url=url,
        platform=platform,
        title=task_title,
        download_func=_download_func
    )
    
    return {"task_id": task_id}


@app.get("/api/debug/last-parse")
async def debug_last_parse():
    """返回最近一次解析结果（调试用）"""
    from downloadkit.douyin import _last_parse_result
    if not _last_parse_result:
        return {"error": "无解析记录"}
    return _last_parse_result


@app.get("/api/media/proxy")
async def media_proxy(request: Request, url: str = Query(...), video_url: str = Query(None)):
    """代理获取媒体资源（透传Range头 + 全量缓冲）
    
    浏览器播放视频用 Range 分片请求（206 Partial Content），
    服务端需原样透传 Range/状态码/Content-Range/Content-Length。
    这里使用 client.get() 全量缓冲（Douyin 视频 5-20MB 内存足够）。

    抖音：
    - 前端传入 video_url → 直连快速路径，不重新解析
    - 只传分享链接 → 重新解析获取最新地址（刷新路径）
    - 解析结果接受 VIDEO 和 ANIMATED（实况视频）两种类型
    """
    # host→是否公网 判定缓存：拖进度条每次请求都会走到这里，
    # 同一个 host 没必要反复 getaddrinfo（第四轮 P6）。
    _host_public_cache = {}

    def _check_proxy_url(u: str):
        """代理目标必须是公网 http(s)，禁止内网/元数据地址（防 SSRF）。

        不做字符串前缀匹配（2130706433 / 0x7f000001 / ::ffff:127.0.0.1 都能绕过），
        而是把 host 解析成 IP 后用 ipaddress 判定：回环/私有/链路本地/保留段全拒。
        """
        import socket, ipaddress
        from urllib.parse import urlparse
        if not u.startswith(('http://', 'https://')):
            raise HTTPException(400, "不支持的URL协议")
        try:
            host = (urlparse(u).hostname or "").lower()
        except Exception:
            raise HTTPException(400, "URL 格式错误")
        if not host:
            raise HTTPException(400, "URL 格式错误")
        # localhost 名义地址直接拒
        if host == "localhost" or host.endswith(".localhost"):
            raise HTTPException(400, "不允许代理内网地址")
        if _host_public_cache.get(host):
            return  # 已确认公网，直接放行
        try:
            # getaddrinfo 会把十进制/十六进制 IPv4、IPv4映射IPv6 都解析成真实 IP
            infos = socket.getaddrinfo(host, None)
        except Exception:
            raise HTTPException(400, "URL 主机名无法解析")
        for fam, _, _, _, sockaddr in infos:
            ip_str = sockaddr[0]
            try:
                ip = ipaddress.ip_address(ip_str)
            except ValueError:
                raise HTTPException(400, "URL 主机名解析异常")
            if (ip.is_private or ip.is_loopback or ip.is_link_local
                    or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
                raise HTTPException(400, "不允许代理内网地址")
        # 全部 IP 都是公网才缓存（内网每次都拒绝，不吃缓存，避免 DNS 重绑定绕过）
        _host_public_cache[host] = True

    _check_proxy_url(url)

    # 快速路径：前端传了已解析的视频URL，直接使用（覆盖后必须重新校验）
    if video_url:
        url = video_url
        _check_proxy_url(url)
        logger.info(f"[Proxy] 快速路径：使用前端传入的视频地址: {url[:120]}...")
    # 刷新路径：只有分享链接，重新解析获取最新视频地址
    elif "douyin" in url.lower():
        try:
            from downloadkit.douyin import fetch_content, ContentType
            logger.info(f"[Proxy] 刷新路径：重新解析抖音分享链接...")
            content = await fetch_content(url)
            if content and content.video_url and content.content_type in (ContentType.VIDEO, ContentType.ANIMATED):
                url = content.video_url
                logger.info(f"[Proxy] 解析到最新视频地址: {url[:120]}...")
            else:
                logger.warning(f"[Proxy] 解析结果没有可用视频: type={content.content_type if content else 'None'}, video_url={bool(content and content.video_url)}")
        except Exception as e:
            logger.exception(f"[Proxy] 重新解析失败")
            # fall through，仍尝试用原始 URL 请求
    
    # 透传浏览器 Range 头，且对抖音 CDN 加上鉴权 Referer
    proxy_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    }
    url_lower = url.lower()
    if any(d in url_lower for d in ("douyin", "snssdk", "toutiao", "pstatp", "ixigua")):
        proxy_headers["Referer"] = "https://www.douyin.com/"
    range_header = request.headers.get("range")
    if range_header:
        proxy_headers["Range"] = range_header
    
    logger.info(f"[Proxy] 请求最终URL: {url[:120]}... Range: {range_header or '无'}")
    
    # 注意：client 绝不能放在 `async with` 里随 return 退出——StreamingResponse
    # 的 body 是惰性迭代的，等 Starlette 真正读 body 时 async with 早已关闭
    # 上游连接（httpx aclose 会清掉未消费的 stream 连接），视频直接播不了。
    # 改为手动创建，生命周期交给 body 生成器 finally + BackgroundTask 双兜底
    # （httpx 的 aclose 幂等，重复调用安全）。
    client = httpx.AsyncClient(timeout=120, follow_redirects=False, headers=proxy_headers)
    try:
        req = client.build_request("GET", url)
        resp = await client.send(req, stream=True)
        logger.info(f"[Proxy] 响应: {resp.status_code}, Type: {resp.headers.get('content-type','?')}, Len: {resp.headers.get('content-length','?')}")

        # ── 内容型白名单（2026-10-20 审查 P0-A，实测可利用）──────────
        # 代理把上游 Content-Type 原样内联回传曾是零点击 RCE 链的起点：
        # 恶意网页嵌 iframe 到本端点 → 上游 text/html 在应用源内渲染 →
        # 同源 JS 调用全部本地 API。本端点只为媒体播放服务，
        # 只放行 media 类型；其余一律按二进制附件返回（不渲染）。
        upstream_ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
        if upstream_ct.startswith(("video/", "audio/", "image/")):
            media_type = upstream_ct
        else:
            media_type = "application/octet-stream"
            logger.warning(
                f"[Proxy] 拦截非媒体 Content-Type: {upstream_ct!r} "
                f"（按 octet-stream 返回）url={url[:80]}"
            )

        # 构建响应头
        resp_headers = {"accept-ranges": "bytes"}
        for h in ("content-range", "content-length"):
            v = resp.headers.get(h)
            if v:
                resp_headers[h] = v

        async def _close_upstream():
            # BackgroundTask：即使生成器因客户端断开没走到 finally，也保证关闭
            await resp.aclose()
            await client.aclose()

        # 流式透传：不再把整段视频读进内存（实测单个作品 82MB，
        # 拖进度条每次 Range 都触发一次全量下载 → 卡顿/OOM）。
        async def _body():
            try:
                async for chunk in resp.aiter_bytes(chunk_size=64 * 1024):
                    yield chunk
            finally:
                await _close_upstream()

        return StreamingResponse(
            _body(),
            status_code=resp.status_code,
            media_type=media_type,
            headers=resp_headers,
            background=BackgroundTask(_close_upstream),
        )
    except httpx.TimeoutException:
        await client.aclose()
        raise HTTPException(504, "代理请求超时")
        raise HTTPException(504, "代理请求超时")
    except httpx.HTTPStatusError as e:
        await client.aclose()
        raise HTTPException(502, f"源站返回错误: {e.response.status_code}")
    except Exception as e:
        await client.aclose()
        logger.exception(f"[Proxy] 代理请求失败: {url[:80]}...")
        raise HTTPException(502, f"代理请求失败: {str(e)}")


@app.get("/api/video/{task_id}")
async def api_video_status(task_id: str):
    """查询视频下载状态"""
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    return info


# --- 批量解析下载接口 ---
@app.post("/api/video/batch-parse")
async def api_batch_parse(req: BatchParseRequest):
    """
    批量解析视频链接
    
    请求:
    {
        "urls": [
            "https://www.bilibili.com/video/BV1xx...",
            "https://www.youtube.com/watch?v=xxx"
        ]
    }
    """
    # R10-batch-parse-concurrent: 并发解析，gather 天然保序（结果下标对齐输入）。
    # 通用平台并发 4；抖音走全局共享 browser，必须串行拿 page 防串台（lock=1）。
    sem_io = asyncio.Semaphore(4)
    sem_douyin = asyncio.Semaphore(1)

    work_items = req.items if req.items else [BatchItem(url=u) for u in req.urls]

    async def parse_one(item) -> dict:
        url = item.url.strip()
        if not url:
            return {"url": url, "status": "failed", "error": "空链接"}

        try:
            platform = detect_platform(url)
            if not platform:
                return {"url": url, "status": "failed", "error": "不支持的平台"}

            # 抖音解析用全局共享 browser 的 page，必须串行
            if platform == "douyin":
                async with sem_douyin:
                    content = await fetch_content(url)
                return {
                    "url": url, "platform": platform,
                    "title": content.title, "author": content.author,
                    "cover": content.cover,
                    "content_type": content.content_type.value,
                    "status": "success",
                }

            # 其余平台：网络 IO，受 sem_io 限流并发
            async with sem_io:
                if platform == "bilibili":
                    video = await parse_bilibili(url)
                    return {
                        "url": url, "platform": platform,
                        "title": video.title, "author": video.author,
                        "cover": video.cover, "content_type": "video",
                        "duration": video.duration, "quality": video.quality,
                        "status": "success",
                    }
                if platform == "youtube":
                    video = await parse_youtube(url)
                    return {
                        "url": url, "platform": platform,
                        "title": video.title, "author": video.author,
                        "cover": video.cover, "content_type": "video",
                        "duration": video.duration, "status": "success",
                    }
                if platform == "xiaohongshu":
                    content = await parse_xiaohongshu(url)
                    return {
                        "url": url, "platform": platform,
                        "title": content.title, "author": content.author,
                        "cover": content.cover,
                        "content_type": content.content_type.value,
                        "status": "success",
                    }
                if platform == "generic":
                    video = await parse_generic(url, referer=item.referer or None)
                    return {
                        "url": url, "platform": platform,
                        "title": video.title, "author": video.author,
                        "cover": video.cover, "content_type": "video",
                        "duration": video.duration,
                        "is_playlist": video.is_playlist,
                        "entry_count": video.entry_count,
                        "suggested_name": build_file_stem(
                            hint=item.title, title=video.title,
                            page_title=video.page_title, url=url,
                        ),
                        "status": "success",
                    }
                return {"url": url, "status": "failed", "error": "未实现的平台"}
        except Exception as e:
            return {"url": url, "status": "failed", "error": str(e)}

    # 空链接的条目原本被 continue 跳过（不出现在结果里），这里保持一致
    tasks = [parse_one(item) for item in work_items if item.url.strip()]
    results = await asyncio.gather(*tasks)

    return {"results": results}


@app.post("/api/video/batch-download")
async def api_batch_download(req: BatchDownloadRequest):
    """
    批量下载视频
    
    请求:
    {
        "urls": ["https://...", "https://..."],
        "quality": "best"
    }
    """
    task_id = f"batch_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    # items（书签导入场景，带命名提示）优先；否则由 urls 构造
    work_items = req.items if req.items else [BatchItem(url=u) for u in req.urls]
    # R10 跨页去重（§4.3）：直链流按归一化 host+path 只入队一次——
    # 书签多页/多集命中同一 m3u8（签名参数不同）的主场景；网页 URL 各自
    # 解析后才知流地址，不在本层去重。
    seen_keys: set[str] = set()
    unique_items: list[BatchItem] = []
    skipped_dup = 0
    for it in work_items:
        u = it.url.strip()
        if u and is_direct_media_url(u):
            k = stream_key(u)
            if k in seen_keys:
                skipped_dup += 1
                continue
            seen_keys.add(k)
        unique_items.append(it)
    if skipped_dup:
        logger.info(f"[Batch] 跨页去重跳过 {skipped_dup} 条重复直链（R10）")
        work_items = unique_items
    _downloads[task_id] = {
        "status": "downloading",
        "_updated_at": time.time(),
        "type": "batch",
        "total": len(work_items),
        "completed": 0,
        "failed": 0,
        "files": []
    }
    
    # 定义下载函数，接收 DownloadTask 参数
    async def _download_func(task: DownloadTask):
        try:
            # 暂停→resume 会重新执行本函数：计数与产物记录重置，
            # 避免重跑后 completed 超过 total（重下会覆盖同名文件）
            _downloads[task_id]["completed"] = 0
            _downloads[task_id]["failed"] = 0
            _downloads[task_id]["files"] = []
            # 确定文件重名策略
            rename_strategy = req.rename_strategy
            if rename_strategy is None:
                cfg = load_config()
                rename_strategy = cfg.get('general', {}).get('rename_strategy', 'skip')

            for item in work_items:
                # 条目边界暂停（A4）：不在下载 hook 里硬中断 yt-dlp——
                # HLS fragment 并发下载被异常打断会残留文件句柄，resume 后
                # rename 必失败（实测 WinError 32）；当前条目下完才暂停。
                # 取消仍然即时中断（hook 里 AbortDownload）。
                if download_queue.is_paused(task_id):
                    raise RuntimeError("批量下载已暂停（条目边界）")
                url = item.url.strip()
                if not url:
                    continue
                
                try:
                    platform = detect_platform(url)
                    
                    if platform == 'douyin':
                        content = await fetch_content(url)
                        filepaths = await download_content(content, merge_motion_photo=req.merge_motion_photo, task_id=task_id, rename_strategy=rename_strategy)
                        _downloads[task_id]["files"].extend([fp.name for fp in filepaths])
                    
                    elif platform == 'bilibili':
                        video = await parse_bilibili(url)
                        filepath = await download_bilibili_video(video, get_download_subdir('videos'), task_id=task_id, rename_strategy=rename_strategy)
                        _downloads[task_id]["files"].append(filepath.name)
                    
                    elif platform == 'youtube':
                        video = await parse_youtube(url)
                        filepath = await download_youtube_video(video, get_download_subdir('videos'), req.quality, task_id=task_id, rename_strategy=rename_strategy)
                        _downloads[task_id]["files"].append(filepath.name)
                    
                    elif platform == 'xiaohongshu':
                        content = await parse_xiaohongshu(url)
                        filepaths = await download_xhs_content(content, get_download_dir(), task_id=task_id, rename_strategy=rename_strategy)
                        _downloads[task_id]["files"].extend([fp.name for fp in filepaths])
                    
                    elif platform == 'generic':
                        video = await parse_generic(url, referer=item.referer or None)
                        out_dir = get_download_subdir('videos')
                        sub = _folder_subpath(item.folder)
                        if sub:
                            out_dir = out_dir / sub
                            out_dir.mkdir(parents=True, exist_ok=True)
                        filepath = await download_generic_video(
                            video,
                            out_dir,
                            req.quality,
                            task_id=task_id,
                            rename_strategy=rename_strategy,
                            name_hint=item.title,
                        )
                        _downloads[task_id]["files"].append(filepath.name)
                    
                    else:
                        raise ValueError(f"不支持的平台: {platform}")
                    
                    _downloads[task_id]["completed"] += 1
                
                except Exception as e:
                    # 取消/暂停必须中断整个批量：这个内层 except 会吞掉中止
                    # 信号并继续下一个 URL，导致批量任务取消无效。
                    if download_queue.is_cancelled(task_id) or download_queue.is_paused(task_id):
                        raise
                    _downloads[task_id]["failed"] += 1
                    logger.error(f"[Batch] 下载失败 {url}: {e}")
            
            # 最后一条完成后仍带暂停标志 → 标记 paused（resume 重跑本函数，
            # 已完成条目会重新下载并覆盖，计数已在函数开头重置）
            if download_queue.is_paused(task_id):
                _downloads[task_id]["status"] = "paused"
                task.status = TaskStatus.PAUSED
                return
            # 更新任务状态
            task.status = TaskStatus.COMPLETED
            task.progress = 1.0
            _downloads[task_id]["status"] = "done"
        
        except Exception as e:
            # 同单个下载：取消/暂停不能记成失败
            if download_queue.is_cancelled(task_id):
                task.status = TaskStatus.CANCELLED
                _downloads[task_id]["status"] = "cancelled"
            elif download_queue.is_paused(task_id):
                task.status = TaskStatus.PAUSED
                _downloads[task_id]["status"] = "paused"
            else:
                task.status = TaskStatus.FAILED
                task.error = str(e)
                _downloads[task_id]["status"] = "failed"
            raise
    
    # 通过队列管理任务
    task_title = f"批量下载 {len(work_items)} 个视频"
    await download_queue.add_task(
        task_id=task_id,
        url=work_items[0].url if work_items else "",
        platform="batch",
        title=task_title,
        download_func=_download_func
    )
    
    return {"task_id": task_id}


@app.post("/api/bookmarks/import")
async def api_bookmarks_import(req: BookmarkImportRequest):
    """导入浏览器导出的书签 HTML（Netscape 格式），返回树结构与统计。

    前端用 FileReader 读文件文本后 JSON 提交（不走 multipart，零新依赖；
    结构标签为 ASCII，标题编码由浏览器 TextDecoder 处理）。
    返回: {"tree": [...], "links": N, "folders": M}
    """
    text = (req.html or "").lstrip("\ufeff")
    if not text.strip():
        raise HTTPException(400, "文件为空")
    try:
        tree, stats = parse_bookmarks_html(text)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if stats["links"] == 0:
        raise HTTPException(400, "未解析到任何书签链接，请确认这是浏览器导出的书签 HTML 文件")
    logger.info(f"[Bookmarks] 导入书签: {stats['links']} 链接 / {stats['folders']} 文件夹")
    return {"tree": tree, **stats}


@app.post("/api/sniff")
async def api_sniff(req: SniffRequest):
    """L2 浏览器深度嗅探（DrissionPage + 系统 Edge）。

    L0 直链 / L1 静态解析拿不到流时的最深层：真实浏览器打开页面，
    过 WAF 挑战 + 监听网络 + 跨域 iframe 播放器提升，抓 m3u8/mp4。
    返回 SniffResult：streams[] 每条带 referer/ua（可直接进下载接口）。
    单条串行（浏览器单例锁），批量并发探测属 P3。
    """
    url = (req.url or "").strip()
    if not is_http_url(url):
        raise HTTPException(400, "无效 URL")
    timeout = max(10.0, min(float(req.timeout or 30.0), 60.0))
    result = await sniff_l2(url, timeout=timeout)
    return result.to_dict()


# --- 批量探测（P3）：三层降级流水线 + 分层限流 + 可停止 ---
# L0/L1 是网络 IO 走 Semaphore(4)；L2 浏览器嗅探走 Semaphore(1)（单例锁，
# 信号量先把并发挡在 to_thread 之外，避免线程池被排队任务占满）。
_probes: dict[str, dict] = {}


async def _run_probe(pid: str, work: list, use_l2: bool) -> None:
    """后台探测任务：逐条三层降级，每完成一条即写入结果（前端轮询增量可见）。"""
    p = _probes[pid]
    sem_io = asyncio.Semaphore(4)
    sem_l2 = asyncio.Semaphore(1)

    async def record(res: dict) -> None:
        p["results"].append(res)
        p["done"] += 1
        if res.get("status") == "hit":
            p["hit"] += 1

    async def one(item) -> None:
        url = item.url.strip()
        t0 = time.monotonic()
        base = {"url": url, "title": item.title, "folder": item.folder}

        def miss(layer: str, why: str, title: str = "") -> dict:
            return {
                **base, "status": "miss", "layer": layer, "streams": [],
                "referer": "", "title": item.title or title,
                "elapsed": round(time.monotonic() - t0, 2), "error": why,
            }

        if p["cancelled"].is_set():
            return  # 已停止：静默跳过，进度按已完成条目计

        # L0：直链判定（~0s）
        if is_direct_media_url(url):
            await record({
                **base, "status": "hit", "layer": "L0", "streams": [url],
                "referer": "", "elapsed": round(time.monotonic() - t0, 2), "error": "",
            })
            return

        # L1：静态深挖（并发 4，单条 3s 预算）
        async with sem_io:
            if p["cancelled"].is_set():
                return
            st = await probe_static(url, timeout=3.0)
        if st["streams"]:
            await record({
                **base, "status": "hit", "layer": "L1",
                "streams": st["streams"], "referer": url,
                "title": item.title or st["title"],
                "elapsed": round(time.monotonic() - t0, 2), "error": "",
            })
            return

        # L2：浏览器嗅探（串行，单条 30s 预算）
        if use_l2 and not p["cancelled"].is_set():
            for attempt in (1, 2):
                async with sem_l2:
                    if p["cancelled"].is_set():
                        return
                    r = await sniff_l2(url, timeout=30.0)
                if r.ok:
                    break
                # 真站 WAF 挑战时长波动大（同站第1条过、第2条超时是常态），
                # 且重试时挑战 cookie 常已种上 → WAF 类 miss 自动重试一次
                if attempt == 1 and "WAF 挑战" in (r.error or ""):
                    logger.info(f"[Probe] WAF 类 miss 自动重试: {url[:70]}")
                    continue
                break
            if r.ok:
                await record({
                    **base, "status": "hit", "layer": "L2",
                    "streams": [s.url for s in r.streams[:8]],
                    "referer": r.referer,
                    "title": item.title or r.title,
                    "elapsed": round(time.monotonic() - t0, 2), "error": "",
                })
                return
            await record(miss("L2", r.error or "未嗅探到流", r.title))
            return

        await record(miss("L1", "静态无流" + ("" if use_l2 else "（未启用L2）")))

    try:
        await asyncio.gather(*(one(i) for i in work))
        p["status"] = "stopped" if p["cancelled"].is_set() else "done"
    except Exception as e:  # noqa: BLE001 — 单批失败不让任务消失
        logger.warning(f"[Probe] {pid} 异常终止: {type(e).__name__}: {e}")
        p["error"] = f"{type(e).__name__}: {str(e)[:200]}"
        p["status"] = "failed"


@app.post("/api/bookmarks/probe")
async def api_bookmarks_probe(req: ProbeRequest):
    """启动批量探测（后台异步执行，立即返回 probe_id）。

    轮询 GET /api/bookmarks/probe/{id} 取进度与全量结果；
    POST /api/bookmarks/probe/{id}/stop 随时停止（进行中的 L2 单条会收尾，
    最多再等 30s；未开始的条目直接跳过）。
    """
    items = req.items or [BatchItem(url=u) for u in req.urls]
    work = [i for i in items if is_http_url((i.url or "").strip())]
    if not work:
        raise HTTPException(400, "没有可探测的链接")
    # 防 _probes 无界增长：清理已结束的历史记录
    for k in [k for k, v in _probes.items() if v["status"] != "running"]:
        _probes.pop(k, None)
    pid = f"probe_{int(time.time() * 1000)}"
    _probes[pid] = {
        "status": "running", "total": len(work), "done": 0, "hit": 0,
        "results": [], "cancelled": asyncio.Event(), "error": "",
    }
    _track_task(_run_probe(pid, work, bool(req.l2)), name=f"probe-{pid}")
    logger.info(f"[Probe] 启动 {pid}: {len(work)} 条, l2={req.l2}")
    return {"probe_id": pid, "total": len(work)}


@app.get("/api/bookmarks/probe/{probe_id}")
async def api_bookmarks_probe_status(probe_id: str):
    """探测进度与结果（running/done/stopped/failed）。"""
    p = _probes.get(probe_id)
    if not p:
        raise HTTPException(404, "探测任务不存在或已被清理")
    return {
        "status": p["status"], "total": p["total"], "done": p["done"],
        "hit": p["hit"], "results": p["results"], "error": p["error"],
    }


@app.post("/api/bookmarks/probe/{probe_id}/stop")
async def api_bookmarks_probe_stop(probe_id: str):
    """停止探测（置取消标志，立即返回）。"""
    p = _probes.get(probe_id)
    if not p:
        raise HTTPException(404, "探测任务不存在或已被清理")
    p["cancelled"].set()
    if p["status"] == "running":
        p["status"] = "stopped"
    return {"status": p["status"], "done": p["done"], "hit": p["hit"]}


# ---------------- 选集展开（P4：§4.6 三级回退） ----------------

@app.get("/api/video/batch/{task_id}")
async def api_batch_status(task_id: str):
    """查询批量下载状态"""
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    return info


# --- 下载队列API ---
@app.get("/api/queue/status")
async def api_queue_status():
    """获取下载队列状态"""
    # 获取download_queue的状态
    queue_status = download_queue.get_queue_status()
    _prune_downloads()

    # 将_downloads中的任务也加入到队列状态中（dict 查表，避免 O(n^2)）
    _existing_ids = {t.get("task_id") for t in queue_status.get("tasks", [])}
    for task_id, info in _downloads.items():
        # 检查是否已经在queue_status中
        if task_id not in _existing_ids:
            # 状态映射（包含暂停和取消状态）
            status_map = {
                "downloading": "downloading",
                "done": "completed",
                "failed": "failed",
                "paused": "paused",
                "cancelled": "cancelled"
            }
            status = status_map.get(info.get("status", ""), "pending")
            
            # M1：孤儿任务（实体已被 cleanup 清掉）的进度/体积/platform/title
            # 优先取 _downloads 里存的真实值 —— 终态写回时已保留这些字段。
            # 旧值一律 0 + 猜 platform 的实现会让队列页显示 0%、速度 --，
            # 还把 bilibili/youtube 的任务全猜成 music/douyin。
            # 同时优先用 active_tasks 里的真实值（任务若仍在队列但不在
            # queue_status.tasks，比如状态刚翻转）。
            live = download_queue.active_tasks.get(task_id)
            task_info = {
                "task_id": task_id,
                "title": info.get("title") or (
                    info.get("filename", "").replace(".mp3", "").replace(".mp4", "")
                ),
                "platform": info.get("platform") or (
                    live.platform if live else
                    ("douyin" if "video_douyin" in task_id else "music")
                ),
                "status": status,
                "progress": (
                    info.get("progress") if info.get("progress") is not None
                    else (live.progress if live else (1.0 if status == "completed" else 0.0))
                ),
                "filename": info.get("filename", ""),
                "file_size": info.get("file_size") or (live.file_size if live else 0),
                "downloaded_size": info.get("downloaded_size") or (
                    live.downloaded_size if live else 0
                ),
                "error": info.get("error", ""),
                "url": info.get("url", ""),
            }
            queue_status["tasks"].append(task_info)
            
            # 更新统计
            if status == "downloading":
                queue_status["downloading"] += 1
            elif status == "completed":
                queue_status["completed"] += 1
            elif status == "failed":
                queue_status["failed"] += 1
            elif status == "paused":
                queue_status["paused"] = queue_status.get("paused", 0) + 1
    
    return queue_status


@app.post("/api/queue/{task_id}/pause")
async def api_pause_download(task_id: str):
    """暂停下载。

    批量任务只置队列标志，_downloads 状态由 download_func 在条目边界落盘：
    这里立即置 paused 会让调用方（轮询到暂停后立刻 resume）与仍在下载的
    旧执行并发，两个 yt-dlp 抢同一目标文件（实测 WinError 32 / Frag 清理失败）。
    非批量任务保持立即置状态（没有条目边界可等）。
    """
    download_queue.pause_task(task_id)
    info = _downloads.get(task_id)
    if info is not None and info.get("type") != "batch":
        info["status"] = "paused"
    return {"status": "paused"}


@app.post("/api/queue/{task_id}/resume")
async def api_resume_download(task_id: str):
    """恢复下载"""
    download_queue.resume_task(task_id)
    # 同时更新 _downloads 状态
    if task_id in _downloads:
        _downloads[task_id]["status"] = "downloading"
    return {"status": "resumed"}


@app.post("/api/queue/{task_id}/cancel")
async def api_cancel_download(task_id: str):
    """取消下载"""
    download_queue.cancel_task(task_id)
    # 同时更新 _downloads 状态
    if task_id in _downloads:
        _downloads[task_id]["status"] = "cancelled"
    return {"status": "cancelled"}


@app.post("/api/queue/{task_id}/retry")
async def api_retry_download(task_id: str):
    """重试失败的下载"""
    # 先尝试通过队列重试
    result = await download_queue.retry_task(task_id)
    if result:
        # 重置 _downloads 状态
        if task_id in _downloads:
            _downloads[task_id]["status"] = "downloading"
            _downloads[task_id].pop("error", None)
        return {"status": "retried"}
    
    # 如果队列中没有，检查 _downloads 中是否有此任务
    if task_id in _downloads:
        task_info = _downloads[task_id]
        if task_info.get("status") == "failed":
            # 重新创建下载任务
            url = task_info.get("url", "")
            platform = task_info.get("platform", "")
            if url and platform:
                # 音乐类孤儿任务存的 url 是 song_id，走视频接口必然再失败
                # （见 api_retry_failed 的说明）——如实返回 400，别制造假成功。
                _MUSIC_PLATFORMS = {"netease", "qqmusic", "migu", "kugou", "qishui", "soda"}
                if platform.lower() in _MUSIC_PLATFORMS:
                    raise HTTPException(
                        400,
                        "这个失败任务已经过期（音乐任务不能从原记录重试），请重新搜索后下载"
                    )
                new_req = VideoDownloadRequest(url=url, platform=platform)
                result = await api_video_download(new_req)
                return {"status": "retried", "new_task_id": result["task_id"]}
    
    raise HTTPException(400, "无法重试此任务")


@app.post("/api/queue/retry-failed")
async def api_retry_failed():
    """一键重试所有失败任务（P3-2）。

    只重试 download_queue 里还存在的 FAILED 任务（失败后约 5 分钟内，
    超时会被清理循环移出）。_downloads 里的孤儿 failed 卡不在此列：
    视频条目不存原链接无从重发，音乐条目存的 url 是 song_id、走视频
    接口必然立刻再失败 —— 硬发只会批量制造新的失败任务。
    所以把这类如实统计成 orphaned 报给前端，由它向用户说明白。

    Returns:
        {status, retried: 实际重新入队数, orphaned: 过期无法重试的失败卡数}
    """
    retried = 0
    for task_id in list(download_queue.active_tasks.keys()):
        # retry_task 内部只放行 FAILED，其余状态返回 False 自动跳过
        if await download_queue.retry_task(task_id):
            retried += 1
            if task_id in _downloads:
                _downloads[task_id]["status"] = "downloading"
                _downloads[task_id].pop("error", None)

    orphaned = sum(
        1 for task_id, info in _downloads.items()
        if info.get("status") == "failed"
        and task_id not in download_queue.active_tasks
    )
    return {"status": "ok", "retried": retried, "orphaned": orphaned}


@app.post("/api/queue/{task_id}/dismiss")
async def api_dismiss_task(task_id: str):
    """把已结束的任务从「进行中」列表移除（点已完成项打开文件后调用）。

    必须同时清 download_queue.active_tasks 和 _downloads：queue/status 会把
    _downloads 里队列中没有的任务再拼回列表，只删一边等于没删，刷新就复活。
    进行中（pending/downloading/paused）的任务拒绝移除 —— 任务实体还在跑，
    删了列表状态会和真实进度脱钩。
    """
    task = download_queue.active_tasks.get(task_id)
    if task is None and task_id not in _downloads:
        raise HTTPException(404, "任务不存在")
    if task is not None and task.status in (
        TaskStatus.PENDING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED
    ):
        raise HTTPException(409, "任务还在进行中，不能移除")

    download_queue.dismiss_task(task_id)
    _downloads.pop(task_id, None)
    return {"status": "dismissed"}


@app.post("/api/queue/cancel-active")
async def api_cancel_active():
    """一键取消所有进行中/等待中/已暂停的任务（M2 批量操作）。

    只动还活着的实体（pending/downloading/paused），已完成的不用碰。
    复用 cancel_task 的取消集合机制，各下载器会在自己的检查点响应中止，
    不会硬杀线程留下半截文件。返回取消条数给前端提示。
    """
    active_statuses = (TaskStatus.PENDING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED)
    ids = [
        tid for tid, t in download_queue.active_tasks.items()
        if t.status in active_statuses
    ]
    for tid in ids:
        download_queue.cancel_task(tid)
        if tid in _downloads:
            _downloads[tid]["status"] = "cancelled"
    return {"status": "ok", "cancelled": len(ids)}


# ========== 设置接口 ==========

@app.get("/api/settings/get")
async def api_settings_get():
    """获取当前配置。

    附带 proxy_system：系统代理探测结果（读注册表/环境变量，很快）。
    前端「跟随系统」态要回显「当前系统代理是什么」，不然用户看不到
    生效值，等于三态里有一态是黑盒。
    """
    from downloadkit.proxy import get_system_proxy
    try:
        system_proxy = get_system_proxy() or ""
    except Exception:
        system_proxy = ""
    return {"settings": load_config(), "proxy_system": system_proxy}


class ProxyTestRequest(BaseModel):
    proxy: str = ""   # 要测的代理地址；空 = 测直连
    url: str = ""     # 目标地址；空 = 用内置默认


@app.post("/api/proxy/test")
async def api_proxy_test(req: ProxyTestRequest):
    """测一个代理（或直连）的可用性与延迟（P3-1）。

    永远返回 200，可用性放在 body 的 ok 字段里 —— 「代理不通」是
    测试结果不是服务故障，抛 4xx/5xx 会让前端把两种情况混为一谈。

    Returns:
        {ok, latency_ms, message}，message 是给用户看的中文结论
    """
    target = (req.url or "").strip() or "http://www.baidu.com"
    proxy = (req.proxy or "").strip() or None
    timeout = 10.0
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(
            proxy=proxy, timeout=timeout, follow_redirects=True,
        ) as client:
            resp = await client.get(target)
        ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code < 400:
            msg = f"连接成功（HTTP {resp.status_code}），延迟 {ms} ms"
        else:
            msg = f"对端返回 HTTP {resp.status_code}，延迟 {ms} ms"
        return {"ok": resp.status_code < 400, "latency_ms": ms, "message": msg}
    except httpx.TimeoutException:
        ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": False, "latency_ms": ms,
            "message": f"连接超时（{int(timeout)} 秒无响应），代理地址或端口可能不对",
        }
    except httpx.ConnectError as e:
        # 连不上要分代理/直连说：前者九成是地址端口错或代理软件没开，
        # 后者是网络本身不通 —— 混成一句英文原文用户没法照着排查
        ms = int((time.monotonic() - t0) * 1000)
        if proxy:
            msg = f"连不上代理（{e}）—— 地址/端口可能不对，或代理软件没开"
        else:
            msg = f"网络不通（{e}）"
        return {"ok": False, "latency_ms": ms, "message": msg}
    except Exception as e:
        ms = int((time.monotonic() - t0) * 1000)
        return {"ok": False, "latency_ms": ms, "message": f"连接失败：{e}"}


@app.get("/api/settings/download-dir-info")
async def api_settings_download_dir_info(path: str = Query("")):
    """获取下载目录信息（实际解析后的绝对路径、是否存在、是否可写）

    Query:
        path: 用户输入的路径（空字符串表示当前配置值）

    create=False：GET 端点必须无副作用（2026-10-20 审查 P1）——
    目录不存在时只探测父目录可写性，不真建；创建动作留给
    POST /api/settings/update 之后的显式保存流程。
    """
    if not path or not path.strip():
        # 用当前配置值
        cfg = load_config()
        path = (cfg.get("general", {}) or {}).get("download_dir", "./downloads")

    result = validate_download_dir(path, create=False)
    result["input"] = path
    return result


class CookieLoadFromBrowserRequest(BaseModel):
    platform: str  # "douyin" / "bilibili" / "xhs" / "youtube"
    browser: str = "edge"  # "edge" / "chrome" / "firefox"


# ------------------------------------------------------------------
# 开机自启动
# ------------------------------------------------------------------
# 与 /api/settings/update 的区别：那个写 config.toml（应用自己的配置），
# 这个写 HKCU\...\Run（系统状态，决定登录时谁被拉起来）。
# 所以它是独立端点，不塞进 general 段里，也不跟着「保存」按钮一起提交 ——
# 用户勾完就该立即生效，攒着不保存会让人以为开关没反应。


@app.get("/api/settings/autostart")
async def api_settings_autostart_get():
    """查询开机自启动状态。

    源码运行时返回 available=False（没有可自启的程序），
    前端据此禁用开关并显示原因，而不是让用户点了没反应。
    """
    from downloadkit import autostart
    return autostart.get_status()


class AutostartSetRequest(BaseModel):
    enabled: bool


@app.post("/api/settings/autostart")
async def api_settings_autostart_set(req: AutostartSetRequest):
    """开启/关闭开机自启动（写/删 HKCU\\Software\\...\\Run\\DownloadKit）"""
    from downloadkit import autostart
    res = autostart.set_enabled(req.enabled)
    if not res.get("ok", True):
        raise HTTPException(400, res.get("message") or "设置开机启动失败")
    return res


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


class DouyinLoginStartRequest(BaseModel):
    timeout: int = 300  # 等待扫码的最长秒数


@app.get("/api/douyin/login/status")
async def api_douyin_login_status():
    """查询抖音登录态（只读 cookie，<100ms，可放心高频调用）"""
    from downloadkit.douyin import douyin_login_status
    try:
        return await douyin_login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@app.post("/api/douyin/login/start")
async def api_douyin_login_start(req: DouyinLoginStartRequest):
    """启动抖音扫码登录

    会弹出一个 Chromium 窗口让用户扫码。本接口立即返回，
    前端用 /api/douyin/login/status 轮询进度。
    """
    from downloadkit.douyin import douyin_start_login
    try:
        result = await douyin_start_login(timeout=req.timeout)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")

    # ok=False 是业务性拒绝（如下载中），用 409 让前端能区分「失败」和「被拒」。
    # already_logged / already_running 是「无需再登录」，不是拒绝 ——
    # 它们的 ok=True，不会走到这里，前端另有分支处理。
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@app.post("/api/douyin/login/cancel")
async def api_douyin_login_cancel():
    """取消正在进行的登录流程"""
    from downloadkit.douyin import douyin_cancel_login
    try:
        return await douyin_cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@app.post("/api/douyin/logout")
async def api_douyin_logout():
    """退出抖音登录"""
    from downloadkit.douyin import douyin_logout
    try:
        result = await douyin_logout()
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


# ------------------------------------------------------------------
# 网易云扫码登录
# ------------------------------------------------------------------
# 与抖音/B站不同：网易云不需要 Playwright 浏览器窗口。DLK 用 MDA 的 venv
# 调 scripts/mda_login.py（pyncm 生成二维码 → 轮询 → 写 MUSIC_U 到 MDA 的
# DPAPI）。本组接口起/停/查，二维码图片通过静态文件返回给前端 <img>。

class NeteaseLoginStartRequest(BaseModel):
    timeout: int = 300


@app.get("/api/netease/login/status")
async def api_netease_login_status():
    """查询网易云登录态（走 MDA account 子进程，+ 流程快照）"""
    from downloadkit.netease_login import netease_login_status
    try:
        return await netease_login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@app.post("/api/netease/login/start")
async def api_netease_login_start(req: NeteaseLoginStartRequest):
    """启动网易云扫码登录（MDA 子进程生成二维码，立即返回）"""
    from downloadkit.netease_login import netease_start_login
    try:
        result = await netease_start_login(timeout=req.timeout)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@app.post("/api/netease/login/cancel")
async def api_netease_login_cancel():
    """取消正在进行中的网易云登录"""
    from downloadkit.netease_login import netease_cancel_login
    try:
        return await netease_cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@app.post("/api/netease/logout")
async def api_netease_logout():
    """退出网易云登录（清空 MDA 凭据里的 MUSIC_U）"""
    from downloadkit.netease_login import netease_logout
    try:
        result = await netease_logout()
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@app.get("/api/netease/login/qr-image")
async def api_netease_login_qr_image():
    """返回当前扫码二维码 PNG（前端 <img src> 直接引用）。
    文件不存在/未就绪 → 404，前端轮询到 qr_ready 再加载。
    """
    from downloadkit.netease_login import qr_image_path
    p = qr_image_path()
    if p is None:
        raise HTTPException(404, "二维码尚未就绪")
    return FileResponse(p, media_type="image/png")


# ------------------------------------------------------------------
# 音乐试听（账号歌单里的单曲预览）
# ------------------------------------------------------------------
# 为什么走 token 而不是让前端直接传 URL：
#   1. 安全 —— 复用 /api/media/proxy 那套「客户端给任意 URL」形态等于新开
#      一个 SSRF 面。这里前端只交「歌名/歌手/平台」，URL 由后端解析，
#      只有我们自己解析出来的地址才会被回源。
#   2. 性能 —— 解析一条直链要 1~25 秒（多个源串行试），而 <audio> 拖进度条
#      每跳都发一次 Range 请求。不缓存的话拖一下进度条就重解一次。
#      token 把解析结果与一段 TTL 绑住，拖动只回源、不再解析。
#   3. 直链本身带签名/时效（酷狗 trackercdn、酷我 kw-er 的 hash 段都会过期），
#      暴露给前端没意义，过期了重新申请 token 即可。

_PREVIEW_TTL = 1800          # token 有效期（秒）；直链普遍 30 分钟量级
_PREVIEW_MAX = 64            # 同时缓存的 token 数上限（防长跑泄漏）
_preview_cache: dict[str, dict] = {}


def _preview_prune() -> None:
    """丢掉过期 token，并在超量时按最旧先丢。"""
    now = time.time()
    for k in [k for k, v in _preview_cache.items() if v["exp"] < now]:
        _preview_cache.pop(k, None)
    if len(_preview_cache) > _PREVIEW_MAX:
        for k in sorted(_preview_cache, key=lambda x: _preview_cache[x]["exp"])[:
                len(_preview_cache) - _PREVIEW_MAX]:
            _preview_cache.pop(k, None)


@app.post("/api/music/preview")
async def api_music_preview(req: PreviewRequest):
    """解析一条可试听的音频直链，返回回源用的 token（不落盘、不下载）。

    与下载链同一批源、同一优先级，但只解析不下载；解析不到（需付费/无版权/
    全部源失败）返回 404，前端据此提示「这首暂时不能试听」。
    """
    from downloadkit.platforms.base import SongInfo
    from downloadkit.downloader import resolve_play_url

    _preview_prune()
    song = SongInfo(title=req.title, artist=req.artist,
                    platform=req.platform, song_id=req.song_id,
                    duration=int(req.duration or 0))
    try:
        got = await resolve_play_url(song)
    except Exception as e:
        raise HTTPException(500, f"解析试听地址失败：{e}")
    if not got:
        raise HTTPException(404, "没有可用的试听地址（可能是付费曲或源全挂）")
    url, label = got
    token = uuid.uuid4().hex
    _preview_cache[token] = {"url": url, "exp": time.time() + _PREVIEW_TTL,
                             "source": label,
                             "title": f"{req.title} - {req.artist}"}
    return {"ok": True, "token": token, "source": label,
            "expires_in": _PREVIEW_TTL,
            "src": f"/api/music/preview/{token}"}


@app.get("/api/music/preview/{token}")
async def api_music_preview_stream(token: str, request: Request):
    """按 token 回源透传音频（支持 Range，供 <audio> 拖动进度条）。

    必须原样透传 Range / 206 / Content-Range / Content-Length，否则浏览器
    拖动进度条会整段重下（与 /api/media/proxy 同一套教训）。
    """
    rec = _preview_cache.get(token)
    if not rec or rec["exp"] < time.time():
        raise HTTPException(404, "试听地址已过期，请重新点一次播放")

    # 音乐 CDN 的鉴权头按域名给（与 downloader._stream_download 同口径）
    url = rec["url"]
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/120.0.0.0 Safari/537.36"}
    low = url.lower()
    if "163.com" in low:
        headers["Referer"] = "https://music.163.com/"
    elif "kuwo" in low:
        headers["Referer"] = "https://www.kuwo.cn/"
    elif "kugou" in low:
        headers["Referer"] = "https://www.kugou.com/"

    rng = request.headers.get("range")
    if rng:
        headers["Range"] = rng

    # client 不能在 async with 里随 return 关闭：StreamingResponse 的 body
    # 是惰性读的，届时连接早被 aclose 掉 → 播不出声（media_proxy 同教训）。
    client = httpx.AsyncClient(timeout=120, follow_redirects=True, headers=headers)
    try:
        resp = await client.send(client.build_request("GET", url), stream=True)
    except httpx.TimeoutException:
        await client.aclose()
        raise HTTPException(504, "源站响应超时")
    except Exception as e:
        await client.aclose()
        raise HTTPException(502, f"回源失败: {type(e).__name__}")

    # 内容型白名单：只放行 audio，其余按附件回传（与 media_proxy 一致的
    # 防内联渲染口径 —— 网易云对无版权曲会 302 到 text/html 的 404 页）。
    upstream_ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if upstream_ct.startswith("audio/"):
        media_type = upstream_ct
    else:
        media_type = "application/octet-stream"
        logger.warning(f"[Preview] 上游不是音频（ct={upstream_ct!r}），按附件返回 url={url[:80]}")

    resp_headers = {"accept-ranges": "bytes"}
    for h in ("content-range", "content-length"):
        v = resp.headers.get(h)
        if v:
            resp_headers[h] = v

    async def _close():
        await resp.aclose()
        await client.aclose()

    async def _body():
        try:
            async for chunk in resp.aiter_bytes(chunk_size=64 * 1024):
                yield chunk
        finally:
            await _close()

    return StreamingResponse(_body(), status_code=resp.status_code,
                             media_type=media_type, headers=resp_headers,
                             background=BackgroundTask(_close))


class AccountSongsRequest(BaseModel):
    """账号歌单里挑出来的一批曲目（差集预检与入队下载共用）。"""
    platform: str = ""
    songs: list[PreviewRequest] = []


@app.post("/api/account/missing")
async def api_account_missing(req: AccountSongsRequest):
    """差集预检：告诉前端「这些歌里哪些曲库还没有」，供「只选曲库缺的」用。

    只读（读 manifest 快照 + 扫暂存夹标签），不下载、不写任何文件。
    返回的 missing_indices 是入参 songs 的下标，前端据此直接勾选。
    """
    from downloadkit.library_diff import known_keys, song_key, DEFAULT_INDEX, DEFAULT_STAGED

    if not req.songs:
        return {"missing_indices": [], "have_count": 0, "total": 0}
    try:
        have = known_keys(DEFAULT_INDEX, DEFAULT_STAGED, missing_ok=True)
    except Exception as e:
        raise HTTPException(500, f"读取曲库索引失败：{e}")

    missing, seen = [], set()
    for i, s in enumerate(req.songs):
        k = song_key(s.title, s.artist)
        if not k:
            continue
        if k in have or k in seen:
            continue
        seen.add(k)
        missing.append(i)
    return {"missing_indices": missing, "have_count": len(have),
            "total": len(req.songs), "already_have": len(req.songs) - len(missing)}


class AccountDownloadRequest(AccountSongsRequest):
    skip_existing: bool = True   # 按 2026-12-06 约定：默认跳过曲库/暂存夹已有
    batch_size: int = 5


@app.post("/api/account/download")
async def api_account_download(req: AccountDownloadRequest):
    """把「账号歌单」里勾选的歌送进现有批量下载队列（跳过已有的）。

    与 /api/playlist/batch-download 的区别：那个要先有歌单链接并重新解析，
    这里曲目已经在手（账号接口返回的），所以直接入队，并且**先做曲库差集**
    —— 主人定的规矩是「只下缺的」，界面这条路径也必须守同一条判据，
    否则点一下全选就是 2000 首重下。
    """
    from downloadkit.platforms.base import SongInfo
    from downloadkit.library_diff import known_keys, DEFAULT_INDEX, DEFAULT_STAGED

    if not req.songs:
        raise HTTPException(400, "没有勾选任何歌曲")

    want = [SongInfo(title=s.title, artist=s.artist, album=s.album or "",
                     duration=int(s.duration or 0),
                     platform=s.platform or req.platform or "netease",
                     song_id=str(s.song_id or "")) for s in req.songs]

    skipped = 0
    todo = want
    if req.skip_existing:
        try:
            have = known_keys(DEFAULT_INDEX, DEFAULT_STAGED, missing_ok=True)
        except Exception as e:
            logger.warning(f"[AccountDL] 曲库索引读取失败，按「不跳过」处理: {e}")
            have = set()
        if have:
            from downloadkit.library_diff import song_key
            todo, seen = [], set()
            for s in want:
                k = song_key(s.title, s.artist)
                if k and (k in have or k in seen):
                    skipped += 1
                    continue
                if k:
                    seen.add(k)
                todo.append(s)

    if not todo:
        return {"task_id": None, "total": 0, "skipped": skipped,
                "message": f"勾选的 {len(want)} 首曲库里都已有了，无需下载"}

    task_id = f"account_batch_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    batch_size = max(1, min(req.batch_size, len(todo)))
    _downloads[task_id] = {
        "status": "downloading", "_updated_at": time.time(),
        "type": "playlist_batch",          # 复用现有进度/取消/补下接口
        "total": len(todo), "completed": 0, "failed": 0,
        "batch_size": batch_size,
        "playlist_name": "账号歌单勾选",
        "platform": req.platform or (todo[0].platform if todo else ""),
        "songs": {}, "_songs": list(todo),
        "skipped_existing": skipped,
    }
    lane_name = f"batch:{task_id}"
    # 不传 output_dir：download_song 默认落 get_download_subdir('music')，
    # 与三个脚本的 DEFAULT_OUT（...\DownloadKit\music）是同一个暂存夹 —— 直接
    # 复用 _make_batch_download_func，「补下失败项」那条既有接口也就照样能用。
    for idx, song in enumerate(todo):
        await download_queue.add_task(
            task_id=f"{task_id}_s{idx}",
            url=str(song.song_id or ""),
            platform=song.platform or "netease",
            title=f"{idx + 1}. {song.title} - {song.artist}",
            download_func=_make_batch_download_func(song, idx, task_id),
            lane=lane_name, lane_size=batch_size,
        )
    logger.info(f"[AccountDL] {len(todo)} 首入队, 跳过已有 {skipped}, lane={lane_name}")
    return {"task_id": task_id, "total": len(todo), "skipped": skipped,
            "batch_size": batch_size,
            "out_dir": str(get_download_subdir("music"))}


# ------------------------------------------------------------------
# 酷狗扫码登录 + 我的歌单
# ------------------------------------------------------------------
# 与网易云不同：酷狗不走 MDA（MDA 只认 netease/qq），DLK 用官方接口自研：
# login-user.kugou.com 出码/轮询拿 token+userid，存 ~/.downloadkit/cookies/
# kugou.json。签名口径对齐上游 MakcRe/KuGouMusicApi（见 platforms/kugou.py）。

class KugouLoginStartRequest(BaseModel):
    timeout: int = 300


@app.get("/api/kugou/login/status")
async def api_kugou_login_status():
    """查询酷狗登录态（本地 cookie + 流程快照）"""
    from downloadkit.kugou_login import kugou_login_status
    try:
        return kugou_login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@app.post("/api/kugou/login/start")
async def api_kugou_login_start(req: KugouLoginStartRequest):
    """启动酷狗扫码登录（后端出二维码，立即返回，前端轮询 status）"""
    from downloadkit.kugou_login import kugou_start_login
    try:
        result = await kugou_start_login(timeout=req.timeout)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@app.post("/api/kugou/login/cancel")
async def api_kugou_login_cancel():
    """取消正在进行中的酷狗登录"""
    from downloadkit.kugou_login import kugou_cancel_login
    try:
        return await kugou_cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@app.post("/api/kugou/logout")
async def api_kugou_logout():
    """退出酷狗登录（删除本地 token）"""
    from downloadkit.kugou_login import kugou_logout
    try:
        result = await kugou_logout()
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@app.get("/api/kugou/login/qr-image")
async def api_kugou_login_qr_image():
    """返回当前酷狗扫码二维码 PNG（前端 <img src> 引用）。"""
    from downloadkit.kugou_login import qr_image_path
    p = qr_image_path()
    if p is None:
        raise HTTPException(404, "二维码尚未就绪")
    return FileResponse(p, media_type="image/png")


@app.get("/api/kugou/playlists")
async def api_kugou_playlists(tracks: bool = Query(False)):
    """拉取已登录酷狗账号的「我的歌单」（tracks=false 只列歌单不展开曲目）。"""
    from downloadkit.kugou_login import fetch_account_playlists
    try:
        return await fetch_account_playlists(with_tracks=tracks)
    except Exception as e:
        raise HTTPException(500, f"读取酷狗歌单失败：{e}")


@app.get("/api/kugou/playlists/{collection_id}/tracks")
async def api_kugou_playlist_tracks(collection_id: str):
    """展开一个酷狗歌单的曲目（界面点开时用）。id 形如 collection_3_xxx_2_0。"""
    from downloadkit.kugou_login import fetch_playlist_tracks
    try:
        return await fetch_playlist_tracks(collection_id)
    except Exception as e:
        raise HTTPException(500, f"读取酷狗歌单曲目失败：{e}")


class HiddenPlaylistsRequest(BaseModel):
    ids: list[str] = []


def _hidden_playlist_keys() -> list[str]:
    """读已隐藏歌单的键列表（格式「平台:歌单ID」），容错损坏数据。"""
    cfg = load_config()
    sec = (cfg.get("hidden_playlists") or {})
    ids = sec.get("ids") or []
    if not isinstance(ids, list):
        return []
    return [str(x) for x in ids if isinstance(x, (str, int))]


@app.get("/api/playlists/hidden")
async def api_hidden_playlists_get():
    """返回已隐藏的账号歌单键列表（「平台:歌单ID」）。"""
    return {"ids": _hidden_playlist_keys()}


@app.post("/api/playlists/hidden")
async def api_hidden_playlists_set(req: HiddenPlaylistsRequest):
    """整体替换隐藏歌单键列表。键由前端按「平台:歌单ID」拼好传回。"""
    ids = [str(x).strip() for x in (req.ids or []) if str(x).strip()]
    # 去重保序
    seen, clean = set(), []
    for x in ids:
        if x not in seen:
            seen.add(x)
            clean.append(x)
    cfg = load_config()
    cfg.setdefault("hidden_playlists", {})["ids"] = clean
    save_config({"hidden_playlists": {"ids": clean}})
    return {"ok": True, "ids": clean}


@app.get("/api/netease/playlists")
async def api_netease_playlists(tracks: bool = Query(False)):
    """拉取已登录网易云账号的歌单（走 MDA 子进程，只读账号）。"""
    from downloadkit.netease_login import netease_account_playlists
    try:
        return await netease_account_playlists(with_tracks=tracks)
    except Exception as e:
        raise HTTPException(500, f"读取网易云歌单失败：{e}")


@app.get("/api/netease/playlists/{playlist_id}/tracks")
async def api_netease_playlist_tracks(playlist_id: str):
    """展开一个网易云歌单的曲目。"""
    from downloadkit.netease_login import netease_playlist_tracks
    try:
        return await netease_playlist_tracks(playlist_id)
    except Exception as e:
        raise HTTPException(500, f"读取网易云歌单曲目失败：{e}")


# ------------------------------------------------------------------
# B站扫码登录
# ------------------------------------------------------------------
# 与抖音同一套方案：Playwright 开有头窗口 → 用户扫码 → cookie 落在
# 程序自己的 profile 里。**不再走「从系统浏览器读 Cookie」** ——
# Edge/Chrome 的 App-Bound 加密会让读取直接抛
# "This operation requires admin"，用户明明登录了却读不到。

class BilibiliLoginStartRequest(BaseModel):
    timeout: int = 300


@app.get("/api/bilibili/login/status")
async def api_bilibili_login_status():
    """查询 B站登录态（只读落盘 cookie 文件，很快）"""
    from downloadkit import bilibili_login
    try:
        return await bilibili_login.login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@app.post("/api/bilibili/login/start")
async def api_bilibili_login_start(req: BilibiliLoginStartRequest):
    """启动 B站扫码登录（立即返回，前端轮询 status）"""
    from downloadkit import bilibili_login
    try:
        result = await bilibili_login.start_login(timeout=req.timeout)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")

    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@app.post("/api/bilibili/login/cancel")
async def api_bilibili_login_cancel():
    from downloadkit import bilibili_login
    try:
        return await bilibili_login.cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@app.post("/api/bilibili/logout")
async def api_bilibili_logout():
    from downloadkit import bilibili_login
    try:
        result = await bilibili_login.logout()
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@app.get("/api/system/browser-status")
async def system_browser_status():
    """预检抖音浏览器内核（Edge / Playwright Chromium）是否就位。

    前端在抖音页加载时调一次，缺内核就弹提示，而不是闷头卡半分钟才报错。
    """
    from downloadkit.douyin_browser import check_browser_available
    available, detail = check_browser_available()
    return {"available": available, "detail": detail}


@app.get("/api/system/engines")
async def system_engines(keyword: str = Query("稻香")):
    """引擎健康自查：并发探一次「搜索能不能搜到 / 下载源能不能拿到直链」。

    为什么需要它：各音乐源随时可能改接口或下线（2026-10-19 实测
    itzo 域名已解析不了、migu 返回 HTML、QQ 音乐旧端点 500），而这类
    失效在界面上只表现为「搜不到歌」「下载失败」，看不出是哪个源坏了。
    这个端点把每个源的实际响应摊开，一分钟就能定位。

    注意：会真的发起网络请求（约 5-15 秒），不要放在页面加载时调用。
    """
    import asyncio as _asyncio

    result: dict = {"keyword": keyword, "search": {}, "download": {}}

    # 搜索层
    from downloadkit.platforms import PLATFORMS

    async def _probe_search(p):
        try:
            songs = await _asyncio.wait_for(p.search(keyword, 3), timeout=20)
            return {"ok": True, "count": len(songs),
                    "sample": (f"{songs[0].title} - {songs[0].artist}" if songs else "")}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    pairs = await _asyncio.gather(*[_probe_search(p) for p in PLATFORMS],
                                  return_exceptions=True)
    for p, r in zip(PLATFORMS, pairs):
        result["search"][p.name] = (r if isinstance(r, dict)
                                    else {"ok": False, "error": str(r)})

    # 下载源（只探「能否拿到直链」，不真下文件）
    from downloadkit.platforms import gequbao, kuwo, kugou, soda

    async def _probe_dl(fn):
        try:
            url = await _asyncio.wait_for(fn(keyword, ""), timeout=25)
            return {"ok": bool(url), "url": (url or "")[:80]}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    dl_pairs = await _asyncio.gather(
        *[_probe_dl(fn) for fn in (
            gequbao.search_and_get_url, kuwo.search_and_get_url,
            kugou.search_and_get_url, soda.search_and_get_url)],
        return_exceptions=True)
    for name, r in zip(("gequbao", "kuwo", "kugou", "soda"), dl_pairs):
        result["download"][name] = (r if isinstance(r, dict)
                                    else {"ok": False, "error": str(r)})

    return result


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


class AddSubscriptionRequest(BaseModel):
    url: str
    fetch_profile: bool = True   # False = 只存 ID，不抓昵称头像（省一次页面加载）


class ToggleSubscriptionRequest(BaseModel):
    enabled: bool


@app.get("/api/subscriptions")
async def api_subscriptions_list():
    """列出全部订阅的创作者 + 总览统计"""
    from downloadkit.subscription_service import list_subscriptions
    try:
        return await list_subscriptions()
    except Exception as e:
        raise HTTPException(500, f"读取订阅列表失败：{e}")


@app.post("/api/subscriptions")
async def api_subscriptions_add(req: AddSubscriptionRequest):
    """订阅一个创作者

    传主页链接、短链或 sec_uid 都行。
    未登录抖音时返回 401，提示去设置页登录。
    """
    from downloadkit.douyin_browser import RateLimited
    from downloadkit.subscription_service import (
        LoginRequired, add_subscription,
    )
    try:
        rec = await add_subscription(req.url, fetch_profile=req.fetch_profile)
    except LoginRequired as e:
        return JSONResponse(status_code=401, content={"ok": False, "error": str(e)})
    except RateLimited as e:
        # 短链撞上验证码中间页：429 让前端原样展示，用户等窗口过
        # 或直接贴主页链接（主页不走短链域，不受这个限流影响）
        return JSONResponse(status_code=429, content={"ok": False, "error": str(e)})
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.error(f"添加订阅失败: {e}", exc_info=True)
        raise HTTPException(500, f"添加订阅失败：{e}")
    return {"ok": True, "creator": rec}


@app.delete("/api/subscriptions/{sec_uid}")
async def api_subscriptions_remove(sec_uid: str):
    """取消订阅。已发现的作品记录保留，重新加回不会重复下载。"""
    from downloadkit.subscription_service import remove_subscription
    try:
        ok = await remove_subscription(sec_uid)
    except Exception as e:
        raise HTTPException(500, f"取消订阅失败：{e}")
    if not ok:
        raise HTTPException(404, "没有订阅这个创作者")
    return {"ok": True}


@app.post("/api/subscriptions/{sec_uid}/toggle")
async def api_subscriptions_toggle(sec_uid: str, req: ToggleSubscriptionRequest):
    """暂停 / 恢复某个创作者的轮询"""
    from downloadkit.subscription_service import toggle_subscription
    try:
        return {"ok": True, "creator": await toggle_subscription(sec_uid, req.enabled)}
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, f"操作失败：{e}")


# ---------------- 下载范围（P2-1） ----------------

class ScopeSubscriptionRequest(BaseModel):
    scope: str                      # only_new / backfill_n / all
    param: str = ""                 # 仅 backfill_n 用的 N


@app.post("/api/subscriptions/{sec_uid}/scope")
async def api_subscriptions_scope(sec_uid: str, req: ScopeSubscriptionRequest):
    """设置某创作者的下载范围

    改完下次检查生效，不会立刻开任务。取值非法返回 400，
    创作者不存在返回 404 —— 都是业务状态，不抛 500。
    """
    from downloadkit.subscription_service import update_scope
    try:
        rec = await update_scope(sec_uid, req.scope, req.param)
    except ValueError as e:
        # 「没有订阅这个创作者」和「取值非法」都是 ValueError，
        # 按文案区分状态码太脆，这里统一 400 并把原因讲清楚
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"设置下载范围失败：{e}")
    return {"ok": True, "creator": rec}


# ---------------- 自动轮询（A5） ----------------
#
# ⚠ 必须注册在下面的 `/api/subscriptions/{sec_uid}` **之前**。
#   FastAPI 按注册顺序匹配，放后面的话 GET /poller 会被 `{sec_uid}`
#   这个路径参数先吃掉，返回 404「没有订阅这个创作者」（实测踩过）。
#   所有不带路径参数的静态子路由都要排在参数化路由前面。

class PollerConfigRequest(BaseModel):
    """轮询配置，None = 不改"""
    enabled: Optional[bool] = None
    mode: Optional[str] = None            # interval | daily_at（P2-2 双模式）
    daily_at: Optional[str] = None        # "HH:MM"，仅 daily_at 模式用
    interval_minutes: Optional[int] = None
    max_new_per_check: Optional[int] = None
    jitter_percent: Optional[int] = None


@app.get("/api/subscriptions/poller")
async def api_subscriptions_poller():
    """轮询状态（开关、下次执行时间、退避情况、上轮结果）"""
    from downloadkit import poller
    try:
        return poller.status()
    except Exception as e:
        logger.error(f"读取轮询状态失败: {e}", exc_info=True)
        raise HTTPException(500, f"读取失败：{e}")


@app.post("/api/subscriptions/poller")
async def api_subscriptions_poller_config(req: PollerConfigRequest):
    """开关/调整自动轮询。只更新传入的字段"""
    from downloadkit import poller
    try:
        # 先关再开要重置状态，避免「关掉再打开」还卡在旧的退避里
        before = poller.load_settings().get("enabled")
        settings = poller.save_settings(
            enabled=req.enabled,
            mode=req.mode,
            daily_at=req.daily_at,
            interval_minutes=req.interval_minutes,
            max_new_per_check=req.max_new_per_check,
            jitter_percent=req.jitter_percent,
        )
        after = settings.get("enabled")
        if before is False and after is True:
            poller.reset_for_enable()
        return {"status": "ok", "settings": settings, "poller": poller.status()}
    except Exception as e:
        logger.error(f"更新轮询配置失败: {e}", exc_info=True)
        raise HTTPException(500, f"更新失败：{e}")


@app.post("/api/subscriptions/{sec_uid}/refresh")
async def api_subscriptions_refresh(sec_uid: str):
    """只补抓创作者的头像/昵称，不抓作品、不建基线、不入队。

    订阅时没抓到头像的旧记录用这个入口补一张，避免卡片一直显示占位。
    """
    from downloadkit.subscription_service import (
        LoginRequired, refresh_creator_avatar,
    )
    try:
        avatar = await refresh_creator_avatar(sec_uid)
        return {"ok": True, "avatar": avatar}
    except LoginRequired as e:
        raise HTTPException(401, str(e))
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        logger.error(f"补抓头像失败: {e}", exc_info=True)
        raise HTTPException(500, f"补抓失败：{e}")


@app.get("/api/subscriptions/{sec_uid}")
async def api_subscriptions_detail(sec_uid: str, limit: int = 50):
    """单个创作者详情 + 已发现的作品列表"""
    from downloadkit.subscription_service import get_creator_detail
    try:
        return await get_creator_detail(sec_uid, limit=limit)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(500, f"读取详情失败：{e}")


class PreviewCreatorRequest(BaseModel):
    url: str
    max_scrolls: int = 3


class CheckCreatorRequest(BaseModel):
    download: bool = True       # False = 只检测不入队
    max_new: int = 3            # 本次最多入队几个，0 = 不限制
    max_scrolls: int = 3


@app.post("/api/subscriptions/{sec_uid}/check")
async def api_subscriptions_check(sec_uid: str, req: CheckCreatorRequest):
    """检查单个创作者有没有新作品

    ⚠ 首次检查只建立基线：把现有作品全部标记为「已见」但一个都不下载。
      之后只下载基线之后新增的作品。这是订阅功能的默认语义，
      不是临时限制——订阅一个 500 视频的博主不该把 500 个全下下来。
    """
    from downloadkit import subscription as store
    from downloadkit.subscription_service import (
        LoginRequired, RateLimited, check_creator,
    )
    try:
        return await check_creator(
            sec_uid,
            download=req.download,
            max_new=req.max_new,
            max_scrolls=req.max_scrolls,
        )
    except RateLimited as e:
        # 抖音触发风控，让前端提示「稍后再试」而不是当成 500 故障
        store.mark_creator_result(sec_uid, f"失败：{e}")
        return JSONResponse(status_code=429, content={"ok": False, "error": str(e)})
    except LoginRequired as e:
        store.mark_creator_result(sec_uid, f"失败：{e}")
        return JSONResponse(status_code=401, content={"ok": False, "error": str(e)})
    except ValueError as e:
        # 404「没有订阅」也走到 mark，函数对不存在的行静默返回 False
        store.mark_creator_result(sec_uid, f"失败：{e}")
        raise HTTPException(404, str(e))
    except Exception as e:
        logger.error(f"检查订阅失败: {e}", exc_info=True)
        store.mark_creator_result(sec_uid, f"失败：{e}")
        raise HTTPException(500, f"检查失败：{e}")


class CheckAllRequest(BaseModel):
    download: bool = True
    max_new: int = 3
    # P2-3 手动检查策略：scope 空 = 跟随各创作者自己设置的下载范围；
    # 给值则本轮临时覆盖（不落库）。backfill_n 必须配合法的 scope_param。
    scope: Optional[str] = None
    scope_param: str = ""


@app.post("/api/subscriptions/check-all")
async def api_subscriptions_check_all(req: CheckAllRequest):
    """检查所有启用的订阅（串行，避免撞抖音限流）

    走 poller.run_round(manual=True) 而不是直接调 check_all：
    自动轮询和手动点击共用同一把锁，两轮绝不会同时抓主页。
    手动触发不计入退避，用户说了算。
    """
    from downloadkit import poller
    from downloadkit.subscription import validate_scope
    try:
        # scope 校验放在这里而不是 run_round 里：非法值要 400 中文报错
        # 挡在开跑之前，不能等抓完主页才发现策略写错了
        scope, scope_param = "", ""
        if req.scope is not None:
            scope, scope_param = validate_scope(req.scope, req.scope_param)
        return await poller.run_round(
            manual=True,
            download=req.download,
            max_new=req.max_new,
            scope=scope,
            scope_param=scope_param,
        )
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.error(f"批量检查失败: {e}", exc_info=True)
        raise HTTPException(500, f"批量检查失败：{e}")


@app.post("/api/subscriptions/preview")
async def api_subscriptions_preview(req: PreviewCreatorRequest):
    """订阅前预览：抓一次主页看有多少作品，但不入库"""
    from downloadkit.douyin_browser import RateLimited
    from downloadkit.subscription_service import LoginRequired, preview_creator
    try:
        return await preview_creator(req.url, max_scrolls=req.max_scrolls)
    except LoginRequired as e:
        return JSONResponse(status_code=401, content={"ok": False, "error": str(e)})
    except RateLimited as e:
        return JSONResponse(status_code=429, content={"ok": False, "error": str(e)})
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        logger.error(f"预览创作者失败: {e}", exc_info=True)
        raise HTTPException(500, f"预览失败：{e}")


# 平台登录页 URL（用于"弹浏览器登录"流程）
_LOGIN_URLS = {
    "douyin": "https://www.douyin.com/",
    "bilibili": "https://passport.bilibili.com/login",
}


@app.get("/api/cookies/open-login")
async def api_cookies_open_login(platform: str = Query(...)):
    """在用户默认浏览器中打开指定平台的登录页

    流程：前端请求 → 后端调 webbrowser.open() 打开 URL → 返回 URL 让前端展示
    用户在浏览器里登录完成后，回到 app 点"已完成登录"，再调 /api/cookies/load-from-browser 读取。
    """
    if platform not in _LOGIN_URLS:
        raise HTTPException(400, f"不支持的平台: {platform}")
    url = _LOGIN_URLS[platform]
    try:
        import webbrowser
        opened = webbrowser.open(url, new=2)  # new=2: 新标签页
        return {"ok": True, "url": url, "opened": opened, "platform": platform}
    except Exception as e:
        # 打不开时仍把 URL 返给前端，让前端展示给用户自己复制
        return {"ok": False, "url": url, "platform": platform, "error": f"自动打开浏览器失败：{e}"}


@app.post("/api/cookies/load-from-browser")
async def api_cookies_load_from_browser(req: CookieLoadFromBrowserRequest):
    """从指定浏览器读取指定平台的 Cookie 列表

    用于 Cookie 设置页的"从浏览器读取"按钮，列出可用的 Cookie 项供用户选择保存。
    """
    if req.platform not in ("douyin", "bilibili", "xhs", "youtube"):
        raise HTTPException(400, f"不支持的平台: {req.platform}")

    # 延迟导入，避免 browser_cookie 在某些环境下加载失败
    try:
        from downloadkit.browser_cookie import (
            get_douyin_cookie_string,
            get_bilibili_cookie_string,
        )
    except Exception as e:
        raise HTTPException(500, f"无法加载 browser_cookie 模块: {e}")

    cookie_string = ""
    source_browser = ""
    if req.platform == "douyin":
        try:
            cookie_string = get_douyin_cookie_string(req.browser) or ""
            source_browser = req.browser
        except Exception as e:
            return {"ok": False, "platform": req.platform, "browser": req.browser,
                    "cookies": [], "count": 0, "cookie_string": "",
                    "error": f"从 {req.browser} 浏览器读取失败：{e}"}
    elif req.platform == "bilibili":
        try:
            cookie_string = get_bilibili_cookie_string(req.browser) or ""
            source_browser = req.browser
        except Exception as e:
            return {"ok": False, "platform": req.platform, "browser": req.browser,
                    "cookies": [], "count": 0, "cookie_string": "",
                    "error": f"从 {req.browser} 浏览器读取失败：{e}"}
    else:
        return {"ok": False, "platform": req.platform, "browser": req.browser,
                "cookies": [], "count": 0, "cookie_string": "",
                "error": f"{req.platform} 平台暂不支持浏览器自动读取，请使用文件方式"}

    # 解析为 dict（name -> value）让前端能展示
    cookies = {}
    if cookie_string:
        for part in cookie_string.split(";"):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                cookies[k.strip()] = v.strip()

    return {
        "ok": bool(cookies),
        "platform": req.platform,
        "browser": source_browser,
        "cookies": [{"name": k, "value": v} for k, v in cookies.items()],
        "count": len(cookies),
        "cookie_string": cookie_string,  # 同时返回原始字符串，方便直接保存
    }


class CookieSaveRequest(BaseModel):
    platform: str  # "douyin" / "bilibili"
    cookie_string: str  # Cookie 字符串
    save_to_config: bool = True  # 是否同时保存到 UI 配置路径
    custom_path: str = ""  # 自定义保存路径，为空时用默认路径


@app.post("/api/cookies/save")
async def api_cookies_save(req: CookieSaveRequest):
    """保存 Cookie 到文件（同时更新 UI 配置路径）"""
    from pathlib import Path

    if not req.cookie_string or not req.cookie_string.strip():
        raise HTTPException(400, "Cookie 字符串不能为空")

    if req.platform not in ("douyin", "bilibili"):
        raise HTTPException(400, f"不支持的平台: {req.platform}")

    # 决定保存路径。
    # 2026-10-20 审查 P1：custom_path 原先无任何约束 —— 本地单用户下接近
    # 「设计如此」，但与 media/proxy 的同源 XSS 组合即是 RCE 落点
    # （写 .bat 到启动文件夹）。现在把自定义路径钉死在 cookies 目录内：
    #   · 必须落在 ~/.downloadkit/cookies/ 之下（resolve + relative_to 双保险）
    #   · 只允许 .txt 扩展名（防 .bat/.hta/.vbs 等可执行后缀）
    #   · 老配置里已经指向外部的路径不受影响（读取端不设限），只是新写入被约束
    cookies_root = (Path.home() / ".downloadkit" / "cookies").resolve()

    if req.custom_path and req.custom_path.strip():
        save_path = Path(req.custom_path.strip()).expanduser()
        if save_path.suffix.lower() != ".txt":
            raise HTTPException(400, "自定义路径只能用 .txt 扩展名")
        resolved = save_path.resolve()
        try:
            resolved.relative_to(cookies_root)
        except ValueError:
            raise HTTPException(
                400,
                f"Cookie 文件只能保存在 {cookies_root} 目录内",
            )
        save_path = resolved
    else:
        save_path = cookies_root / f"{req.platform}.txt"

    try:
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_text(req.cookie_string.strip(), encoding="utf-8")
    except Exception as e:
        raise HTTPException(500, f"写入 Cookie 文件失败: {e}")

    # 同时保存到 config.toml 让 UI 路径生效
    if req.save_to_config:
        cfg = load_config()
        cfg.setdefault("cookie", {})[f"{req.platform}_path"] = str(save_path)
        save_config(cfg)

    return {"ok": True, "path": str(save_path), "message": f"已保存 {len(req.cookie_string)} 字符到 {save_path}"}


# ==================================================================
# 下载历史（P5-7b）
# ==================================================================
# history.db 在**服务端**的 ~/.downloadkit/ 下，CLI 不能直连——进程隔离时读
# 的是另一份文件，不隔离时两个进程共享同一 SQLite 也可能锁库。统一走 HTTP。


@app.get("/api/history")
async def api_history_list(limit: int = 50, offset: int = 0):
    """列出下载历史（分页）"""
    if limit < 0 or offset < 0:
        raise HTTPException(400, "limit 和 offset 必须是非负整数")
    records = download_history.get_records(limit=int(limit), offset=int(offset))
    return [r.__dict__ for r in records]


@app.post("/api/history/search")
async def api_history_search(keyword: str):
    """按标题或作者搜索下载历史"""
    if not keyword or not keyword.strip():
        raise HTTPException(400, "keyword 不能为空")
    records = download_history.search_records(keyword=keyword.strip())
    return [r.__dict__ for r in records]


@app.delete("/api/history/{record_id}")
async def api_history_delete(record_id: int):
    """删除一条下载记录"""
    download_history.delete_record(record_id=int(record_id))
    return {"status": "deleted"}


@app.post("/api/history/clear")
async def api_history_clear():
    """清空全部下载历史"""
    download_history.clear_history()
    return {"status": "cleared"}


@app.get("/api/history/count")
async def api_history_count():
    """获取历史总条数"""
    return {"count": download_history.get_total_count()}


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

class AgentDownloadRequest(BaseModel):
    """R4 统一下载接口请求。"""
    input: str = ""          # 链接或抖音分享文案
    kind: str = "auto"       # auto / douyin_work / douyin_creator / ...
    options: dict = {}       # {skip_existing, place_music, rename_strategy, ...}


@app.post("/api/agent/download")
async def api_agent_download(req: AgentDownloadRequest):
    from downloadkit.agent_service import agent_service
    return await agent_service.submit(req.input, kind=req.kind,
                                      options=req.options)


@app.get("/api/agent/tasks/{task_id}")
async def api_agent_task_status(task_id: str):
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.status(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")


@app.post("/api/agent/tasks/{task_id}/cancel")
async def api_agent_task_cancel(task_id: str):
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.cancel(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")


@app.post("/api/agent/tasks/{task_id}/pause")
async def api_agent_task_pause(task_id: str):
    """暂停 agent 任务（仅批量任务有效）。"""
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.pause(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")


@app.post("/api/agent/tasks/{task_id}/resume")
async def api_agent_task_resume(task_id: str):
    """恢复被暂停的 agent 任务。"""
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.resume(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")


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
