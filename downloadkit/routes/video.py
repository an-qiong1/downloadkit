"""视频域路由（/api/video/*、/api/bookmarks/*、/api/sniff、/api/media/proxy、/api/debug/*）。

从 server.py 拆出：视频解析/下载、批量解析下载、书签导入、书签探测、媒体代理。
共享状态 _downloads 来自 downloadkit.routes._state（与 server 同一实例）。

模型 VideoDownloadRequest / BatchItem / BookmarkImportRequest / SniffRequest /
ProbeRequest / BatchParseRequest / BatchDownloadRequest 与 _folder_subpath 随域搬入。
"""
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from starlette.requests import Request
from pydantic import BaseModel

import asyncio
import time
import uuid
import logging

import httpx

from downloadkit.video_service import detect_platform
from downloadkit.bilibili import parse_bilibili, download_bilibili_video
from downloadkit.youtube import parse_youtube, download_youtube_video
from downloadkit.x_video import parse_x, download_x_video
from downloadkit.xiaohongshu import parse_xiaohongshu, download_xhs_content
from downloadkit.douyin import fetch_content, download_content, ContentType
from downloadkit.generic_video import (
    parse_generic, download_generic_video,
    is_http_url, is_direct_media_url, build_file_stem, probe_static,
)
from downloadkit.bookmarks import parse_bookmarks_html
from downloadkit.sniffer import sniff as sniff_l2
from downloadkit.stream_filter import stream_key
from downloadkit.download_queue import download_queue, TaskStatus, DownloadTask
from downloadkit.history import download_history
from downloadkit.routes._state import _downloads, _track_task
from downloadkit.utils import get_download_dir, get_download_subdir, load_config, sanitize_filename
from downloadkit.routes.music import VideoParseRequest

logger = logging.getLogger(__name__)

router = APIRouter()


def _locate_result_file(filename: str):
    """在扁平分类目录或统一归档作者目录下定位刚下载的产物文件。

    抖音单作品/批量下载在统一归档后落 <作者>/<videos|images|animated>/，
    旧的 B 站/YouTube/generic 仍是顶层 videos/。找不到返回 None。
    """
    for subdir in ('videos', 'animated', 'images', 'music'):
        fpath = get_download_subdir(subdir) / filename
        if fpath.exists() and fpath.is_file():
            return fpath
    base = get_download_dir()
    try:
        top_entries = list(base.iterdir())
    except OSError:
        top_entries = []
    for author in top_entries:
        try:
            if not author.is_dir() or author.name in (
                    'videos', 'animated', 'images', 'music'):
                continue
        except OSError:
            continue
        for subdir in ('videos', 'animated', 'images', 'music'):
            fpath = author / subdir / filename
            if fpath.is_file():
                return fpath
    return None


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


@router.post("/api/video/parse")
async def api_video_parse(req: VideoParseRequest):
    """统一视频解析接口"""
    url = req.url
    platform = detect_platform(url)
    
    if not platform:
        raise HTTPException(400, "不支持的平台链接")
    
    try:
        if platform == 'douyin':
            content = await fetch_content(url)
            # 实况照片：展示全部图片，其中命中 motion_pairs 的挂 video_url。
            # 2026-12-16 修复：此前只遍历 motion_pairs（1 对），把轮播里其它
            # 普通图全丢了 —— 3 图 1 实况只显示 1 张。现改为以 content.images
            # 全集为准，用实况对的 img url 反查匹配（resolve_note 的 images 是
            # 全部图、motion_pairs 是其中带实况的那几张，URL 一致）。
            live_video_urls = []
            live_images = []
            if content.content_type == ContentType.ANIMATED:
                # img url -> video url（实况对）
                motion_by_img = {}
                for pair in content.motion_photo_pairs or []:
                    motion_by_img[pair.image.url] = pair.video.url
                    live_video_urls.append(pair.video.url)
                # 正常轮播 resolve_note 会填满 images；若为空则退回实况对的图兜底
                source_images = list(content.images or [])
                if not source_images:
                    source_images = [pair.image for pair in (content.motion_photo_pairs or [])]
                for img in source_images:
                    item = {"url": img.url}
                    if img.url in motion_by_img:
                        item["video_url"] = motion_by_img[img.url]
                    live_images.append(item)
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

        elif platform == 'x':
            video = await parse_x(url)
            return {
                "platform": "x",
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


def _make_video_download_func(task_id: str, req: VideoDownloadRequest):
    """构造单视频下载函数（路由入队与队列重启恢复共用）。"""
    url = req.url
    platform = req.platform or detect_platform(url)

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
                    None,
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

            elif platform == 'x':
                video = await parse_x(url)
                filepath = await download_x_video(video, get_download_subdir('videos'), req.quality, task_id=task_id, rename_strategy=rename_strategy)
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

            # 完成后回填真实文件大小。
            # B 站 DASH 是「视频轨 + 音频轨」两段下载，下载器最后一次
            # update_progress 上报的是**音频轨**的大小（1MB 级），
            # 合并成单个 mp4 后真实体积是视频+音频（7MB 级）——
            # 不回填的话队列页显示的文件大小只有真实值的 1/7。
            # 这里统一按落盘产物实测大小回填，各平台都适用。
            try:
                _real_total = 0
                for fn in filenames:
                    fpath = _locate_result_file(fn)
                    if fpath is not None:
                        _real_total += fpath.stat().st_size
                if _real_total > 0:
                    task.file_size = _real_total
                    task.downloaded_size = _real_total
            except Exception as _e:
                logger.warning(f"[Task] 回填真实文件大小失败: {_e}")
            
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
                        # 统一归档后落 <作者>/<分类>/，兼容旧的扁平分类目录
                        fpath = _locate_result_file(fn)
                        if fpath is not None:
                            total_size += fpath.stat().st_size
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
    return _download_func


@router.post("/api/video/download")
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
    
    download_func = _make_video_download_func(task_id, req)
    # 通过队列管理任务
    task_title = f"{platform} - {url[:50]}..."
    await download_queue.add_task(
        task_id=task_id,
        url=url,
        platform=platform,
        title=task_title,
        download_func=download_func,
        task_kind="video",
        payload={"req": req.model_dump()},
    )
    
    return {"task_id": task_id}


@router.get("/api/debug/last-parse")
async def debug_last_parse():
    """返回最近一次解析结果（调试用）"""
    from downloadkit.douyin import _last_parse_result
    if not _last_parse_result:
        return {"error": "无解析记录"}
    return _last_parse_result


def _check_proxy_url(u: str):
    """代理目标必须是公网 http(s)，禁止内网/元数据地址（防 SSRF）。

    不做字符串前缀匹配（2130706433 / 0x7f000001 / ::ffff:127.0.0.1 都能绕过），
    而是把 host 解析成 IP 后用 ipaddress 判定：回环/私有/链路本地/保留段全拒。

    安全口径：**每次调用都重新 getaddrinfo 并逐 IP 判定，不做任何缓存**。
    早期版本试过「TTL 内复用上轮同 host 的公网结论」，但一旦把上一轮解析到的
    IP 集合当成可复用事实，DNS 重绑定（同一域名先后解析到公网与内网）即可绕过，
    属于典型 TOCTOU 窗口。故删除缓存，宁可多解析一次，也不留绕过面。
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


@router.get("/api/media/proxy")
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
    # 每次请求都重新解析并逐 IP 校验，不做任何缓存（防 DNS 重绑定绕过 SSRF 防护）。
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

    # 刷新路径覆盖后必须重新校验（与快速路径一致）：
    # 解析出的内网/元数据地址必须在此拒绝，不能被上面 except 吞掉。
    _check_proxy_url(url)
    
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


@router.get("/api/video/{task_id}")
async def api_video_status(task_id: str):
    """查询视频下载状态"""
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    # 与音乐单曲同一口径：视频下载器（yt-dlp hooks / 抖音分块）把实时进度
    # 写在队列任务上，_downloads 只有初态与终态；不合并就会整段显示 0%。
    live = getattr(download_queue, "active_tasks", {}).get(task_id)
    if live is not None and info.get("status") == "downloading":
        return {
            **info,
            "progress": live.progress,
            "downloaded_size": live.downloaded_size,
            "file_size": live.file_size,
        }
    return info


# --- 批量解析下载接口 ---
@router.post("/api/video/batch-parse")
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
                if platform == "x":
                    video = await parse_x(url)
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


def _make_batch_video_download_func(task_id: str, req: BatchDownloadRequest,
                                    work_items: list[BatchItem]):
    """构造批量视频下载函数（路由入队与队列重启恢复共用）。"""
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
                        filepaths = await download_content(content, None, merge_motion_photo=req.merge_motion_photo, task_id=task_id, rename_strategy=rename_strategy)
                        _downloads[task_id]["files"].extend([fp.name for fp in filepaths])
                    
                    elif platform == 'bilibili':
                        video = await parse_bilibili(url)
                        filepath = await download_bilibili_video(video, get_download_subdir('videos'), task_id=task_id, rename_strategy=rename_strategy)
                        _downloads[task_id]["files"].append(filepath.name)
                    
                    elif platform == 'youtube':
                        video = await parse_youtube(url)
                        filepath = await download_youtube_video(video, get_download_subdir('videos'), req.quality, task_id=task_id, rename_strategy=rename_strategy)
                        _downloads[task_id]["files"].append(filepath.name)

                    elif platform == 'x':
                        video = await parse_x(url)
                        filepath = await download_x_video(video, get_download_subdir('videos'), req.quality, task_id=task_id, rename_strategy=rename_strategy)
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
    return _download_func


@router.post("/api/video/batch-download")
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
    
    download_func = _make_batch_video_download_func(task_id, req, work_items)
    # 通过队列管理任务
    task_title = f"批量下载 {len(work_items)} 个视频"
    await download_queue.add_task(
        task_id=task_id,
        url=work_items[0].url if work_items else "",
        platform="batch",
        title=task_title,
        download_func=download_func,
        task_kind="video_batch",
        payload={
            "req": req.model_dump(),
            "items": [item.model_dump() for item in work_items],
        },
    )
    
    return {"task_id": task_id}


@router.post("/api/bookmarks/import")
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


@router.post("/api/sniff")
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


@router.post("/api/bookmarks/probe")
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


@router.get("/api/bookmarks/probe/{probe_id}")
async def api_bookmarks_probe_status(probe_id: str):
    """探测进度与结果（running/done/stopped/failed）。"""
    p = _probes.get(probe_id)
    if not p:
        raise HTTPException(404, "探测任务不存在或已被清理")
    return {
        "status": p["status"], "total": p["total"], "done": p["done"],
        "hit": p["hit"], "results": p["results"], "error": p["error"],
    }


@router.post("/api/bookmarks/probe/{probe_id}/stop")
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

@router.get("/api/video/batch/{task_id}")
async def api_batch_status(task_id: str):
    """查询批量下载状态"""
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    return info
