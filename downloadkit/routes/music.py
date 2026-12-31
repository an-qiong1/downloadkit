"""音乐搜索 / 单曲解析 / 下载路由。

从 server.py 拆出：/api/search、/api/song-info、/api/download、/api/download/{task_id}。
共享状态 _downloads 来自 downloadkit.routes._state。
"""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from pathlib import Path

import asyncio
import time
import uuid
import logging

import httpx

from downloadkit.download_queue import download_queue, DownloadTask, TaskStatus
from downloadkit.downloader import download_song
from downloadkit.exceptions import CancelException, PauseException
from downloadkit.routes._state import _downloads, _track_task
from downloadkit.utils import get_download_dir, get_download_subdir, sanitize_filename

logger = logging.getLogger(__name__)

router = APIRouter()


class DownloadRequest(BaseModel):
    title: str
    artist: str
    platform: str
    song_id: str
    duration: int = 0  # 秒；仅用于进度条估算 VIP 直链的总大小，不传也能下载

class PlaylistRequest(BaseModel):
    url: str




class VideoParseRequest(BaseModel):
    url: str
    title_hint: str = ""  # 命名提示（书签标题等），用于返回 suggested_name

class SongInfoRequest(BaseModel):
    url: str  # 单曲链接


@router.get("/api/search")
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

@router.post("/api/song-info")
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

def _make_music_download_func(task_id: str, song):
    """构造单曲下载函数（路由入队与队列重启恢复共用）。"""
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
                # 带上 downloader 记录的具体失败原因（超时/429/试听限制等），
                # 队列层才能按白名单判断是否值得自动重试
                from downloadkit import downloader as _downloader
                err_msg = _downloader.get_last_failure_reason(task_id) or "Download failed"
                task.status = TaskStatus.FAILED
                task.error = err_msg
                _downloads[task_id].update({
                    "status": "failed", "error": err_msg,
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

    return _download_func


@router.post("/api/download")
async def api_download(req: DownloadRequest):
    from downloadkit.platforms.base import SongInfo
    song = SongInfo(
        title=req.title,
        artist=req.artist,
        platform=req.platform,
        song_id=req.song_id,
        duration=max(0, int(req.duration or 0)),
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

    download_func = _make_music_download_func(task_id, song)
    # 通过队列管理任务
    task_title = f"{song.title} - {song.artist}"
    await download_queue.add_task(
        task_id=task_id,
        url=req.song_id,
        platform=req.platform,
        title=task_title,
        download_func=download_func,
        task_kind="music",
        payload={"song": {
            "title": song.title,
            "artist": song.artist,
            "album": song.album,
            "duration": song.duration,
            "platform": song.platform,
            "song_id": song.song_id,
            "cover": song.cover,
        }},
    )
    
    return {"task_id": task_id}

@router.get("/api/download/{task_id}")
async def api_download_status(task_id: str):
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    # _downloads 只在初始和终态写入；下载中的真实进度由 downloader 每读一块
    # 写到队列任务上（download_queue.update_progress）。轮询接口合并这份实时值，
    # 否则前端只能看到 progress=0/size=0，无法显示百分比。
    live = getattr(download_queue, "active_tasks", {}).get(task_id)
    if live is not None and info.get("status") == "downloading":
        return {
            **info,
            "progress": live.progress,
            "downloaded_size": live.downloaded_size,
            "file_size": live.file_size,
        }
    return info
