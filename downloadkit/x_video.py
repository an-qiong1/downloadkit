# -*- coding: utf-8 -*-
"""X（Twitter）视频解析下载模块

基于 yt-dlp 的 twitter extractor：
  · 支持 x.com / twitter.com 的单条帖文链接（/status/<id>）
  · 公开帖文免登录；涉及年龄限制/敏感内容时需在配置里提供 Cookie
  · 下载为 progressive mp4（X 的视频直链通常自带音轨，无需 ffmpeg 合并）
"""
from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from .download_queue import download_queue
from .utils import load_config, resolve_ffmpeg, sanitize_filename
from .ytdlp_auth import friendly_ytdlp_error, ytdlp_auth_options

logger = logging.getLogger(__name__)

# 允许的 X/Twitter 域名（host 精确/子域匹配，避免 "netflix.com" 被 "x.com" 子串误伤）
X_HOSTS = ("x.com", "twitter.com")


@dataclass
class XVideo:
    """X 视频信息（字段对齐 YouTubeVideo，前端复用同一套渲染）"""
    video_id: str
    title: str
    description: str
    author: str
    cover: str
    duration: int
    url: str
    file_ext: str = "mp4"


def is_x_url(url: str) -> bool:
    """判断链接的 host 是否属于 X/Twitter。"""
    if not isinstance(url, str):
        return False
    try:
        host = (urlparse(url.strip()).hostname or "").lower()
    except ValueError:
        return False
    return any(host == h or host.endswith("." + h) for h in X_HOSTS)


def extract_tweet_id(url: str) -> Optional[str]:
    """从帖文链接中提取 status id；主页/搜索等非帖文链接返回 None。"""
    if not isinstance(url, str):
        return None
    m = re.search(r"/(?:status|statuses)/(\d+)", url)
    if m:
        return m.group(1)
    # x.com/i/status/<id> 已包含在上面的正则里；/i/web/status/<id> 同样命中
    return None


def _pick_entry(info: dict) -> dict:
    """多条视频的帖文 yt-dlp 会返回 playlist，只取第一条可下载的视频。"""
    if info.get("entries") is not None and not info.get("formats"):
        for entry in info.get("entries") or []:
            if isinstance(entry, dict) and entry:
                return entry
    return info


async def parse_x(url: str) -> XVideo:
    """解析 X 帖文中的视频（不下载）。

    Raises:
        ValueError: 非帖文链接 / 帖文没有视频
        RuntimeError: 平台返回登录校验、需要 Cookie 等（已翻译为中文提示）
    """
    if not is_x_url(url):
        raise ValueError("不是有效的 X/Twitter 链接")
    tweet_id = extract_tweet_id(url)
    if not tweet_id:
        raise ValueError("X 链接需为单条帖文（形如 https://x.com/<用户>/status/<数字>）")

    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("yt-dlp未安装，请运行: pip install yt-dlp")

    def _extract():
        with ytdlp_auth_options("x", load_config(), cookie_key="x_path",
                                cookie_domain=".x.com") as auth_opts:
            ydl_opts = {
                "quiet": True,
                "noprogress": True,
                "no_warnings": True,
                "extract_flat": False,
                "noplaylist": True,
                **auth_opts,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(url, download=False)

    loop = asyncio.get_event_loop()
    try:
        info = await loop.run_in_executor(None, _extract)
    except Exception as e:  # noqa: BLE001 — 统一转中文可操作提示
        raise RuntimeError(friendly_ytdlp_error(e, "x")) from e

    if not info:
        raise ValueError("获取 X 视频信息失败")
    info = _pick_entry(info)
    if not info:
        raise ValueError("该 X 帖文不包含可下载的视频")

    title = (info.get("title") or "").strip()
    if not title:
        # 无文本时退化成「作者 - 帖文ID」，避免文件名出现 None
        title = f"{info.get('uploader') or 'x'}_{tweet_id}"
    duration = info.get("duration") or 0
    try:
        duration = int(duration)
    except (TypeError, ValueError):
        duration = 0

    return XVideo(
        video_id=tweet_id or str(info.get("id") or ""),
        title=title,
        description=info.get("description") or "",
        author=info.get("uploader") or info.get("channel") or "",
        cover=info.get("thumbnail") or "",
        duration=duration,
        url=url,
    )


def _format_str(quality: str) -> str:
    """按画质选格式：优先带音轨的 mp4（progressive），避免无 ffmpeg 时失败。"""
    if quality in ("1080", "720", "480", "360"):
        h = int(quality)
        return (f"best[height<={h}][ext=mp4]/best[height<={h}]"
                f"/best[ext=mp4]/best")
    return "best[ext=mp4]/best"


async def download_x_video(
    video: XVideo,
    output_dir: Path,
    quality: str = "best",
    task_id: str | None = None,
    progress_callback=None,
    rename_strategy: str | None = None,
) -> Path:
    """下载 X 视频到 output_dir，返回产物路径。"""
    try:
        import yt_dlp
    except ImportError:
        raise RuntimeError("yt-dlp未安装，请运行: pip install yt-dlp")

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    filename = sanitize_filename(f"x_{video.video_id}_{video.title}")
    fmt = _format_str(quality)

    def progress_hook(d):
        if d.get("status") == "downloading":
            if task_id and download_queue.is_paused(task_id):
                raise yt_dlp.utils.DownloadError("下载已暂停")
            if task_id and download_queue.is_cancelled(task_id):
                raise yt_dlp.utils.DownloadError("下载已取消")
            total = d.get("total_bytes") or d.get("total_bytes_estimate", 0)
            downloaded = d.get("downloaded_bytes", 0)
            if total > 0:
                progress = downloaded / total
                if progress_callback:
                    progress_callback(progress)
                if task_id:
                    download_queue.update_progress(task_id, progress, downloaded, total)
        elif d.get("status") == "finished":
            if progress_callback:
                progress_callback(1.0)
            if task_id:
                download_queue.update_progress(task_id, 1.0)

    def _download():
        with ytdlp_auth_options("x", load_config(), cookie_key="x_path",
                                cookie_domain=".x.com") as auth_opts:
            ydl_opts = {
                "format": fmt,
                "outtmpl": str(output_dir / f"{filename}.%(ext)s"),
                "merge_output_format": "mp4",
                "quiet": True,
                "noprogress": True,
                "no_warnings": True,
                "continuedl": True,
                "part": True,
                "noplaylist": True,
                "progress_hooks": [progress_hook],
                **auth_opts,
            }
            ffmpeg = resolve_ffmpeg()
            if ffmpeg:
                ydl_opts["ffmpeg_location"] = str(Path(ffmpeg).parent)
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([video.url])

    loop = asyncio.get_event_loop()
    try:
        await loop.run_in_executor(None, _download)
    except Exception as e:  # noqa: BLE001
        if task_id and (download_queue.is_paused(task_id) or download_queue.is_cancelled(task_id)):
            raise
        raise RuntimeError(friendly_ytdlp_error(e, "x")) from e

    for f in sorted(output_dir.glob(f"{filename}.*")):
        if f.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov"):
            logger.info(f"[X] 下载完成: {f.name}")
            return f
    raise RuntimeError("下载失败，未找到输出文件")


async def fetch_and_download(url: str, output_dir: Path, quality: str = "best") -> Path:
    """一站式解析下载（供脚本/订阅类调用方使用）。"""
    video = await parse_x(url)
    return await download_x_video(video, output_dir, quality)
