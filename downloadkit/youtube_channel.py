# -*- coding: utf-8 -*-
"""YouTube 频道采集（订阅功能用）。

用 yt-dlp 的 flat 提取拉频道最近投稿：
  · 不下载任何媒体，只拿 id / 标题 / 时间戳，快且省流量
  · 代理沿用资源解析那条链路（get_yt_dlp_proxy('youtube')），
    没配代理走直连
  · 排序键：entry 的 timestamp（发布时间戳）。YouTube 视频 ID
    和 B站 bvid 一样不是数字，订阅水位线必须用时间戳（见 subscription.py）

边界：
  · @handle 频道 yt-dlp 会自己解析成 UC 频道，不用手动转
  · 直播/Shorts 混入也算作品；频道无公开投稿时返回空列表
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from typing import Optional

import httpx

from .logger import get_logger

logger = get_logger("youtube-channel")


class YouTubeChannelError(Exception):
    """YouTube 频道采集失败（文案直接展示给用户）。"""


@dataclass
class YouTubeWork:
    video_id: str
    title: str = ""
    timestamp: int = 0        # 发布时间戳（秒），订阅排序键
    author: str = ""


@dataclass
class YouTubeCreator:
    channel_ref: str
    channel_id: str = ""      # UC 开头的稳定频道 ID（拿得到就记）
    nickname: str = ""
    avatar: str = ""
    video_ids: list[str] = field(default_factory=list)   # 新→旧
    works: list[YouTubeWork] = field(default_factory=list)


_CHANNEL_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?youtube\.com/"
    r"(?:@[\w.\-]{3,30}|channel/UC[\w\-]{20,26}|c/[\w.\-]{2,50}|user/[\w.\-]{2,50})"
    r"(/[^\s]*)?",
    re.IGNORECASE,
)


def extract_channel(text: str) -> Optional[str]:
    """从粘贴内容里提取频道 URL（@handle / channel / c / user 都认）。

    裸 UC 频道 ID 也接受。返回形如 youtube.com/@xxx 或
    youtube.com/channel/UCxxxx 的规范 URL。
    """
    text = (text or "").strip()
    if not text:
        return None
    m = _CHANNEL_RE.search(text)
    if m:
        path = m.group(0).rstrip("/")
        # 丢掉末尾的视频路径，只留频道根，再强制指到 /videos
        path = re.sub(r"/(videos|featured|streams|shorts|about|community).*$",
                      "", path, flags=re.IGNORECASE)
        if not path.startswith("http"):
            path = "https://" + path
        return path
    if re.fullmatch(r"UC[\w\-]{20,26}", text):
        return f"https://www.youtube.com/channel/{text}"
    return None


def _proxy() -> Optional[str]:
    try:
        from .utils import load_config
        from .proxy import get_yt_dlp_proxy
        return get_yt_dlp_proxy("youtube", load_config())
    except Exception:
        return None


def _ydl_opts(proxy: Optional[str], playlist_items: Optional[str] = None) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,          # 只拿列表元数据，绝不碰媒体
        "skip_download": True,
        "lazy_playlist": False,
    }
    if playlist_items:
        opts["playlist_items"] = playlist_items
    if proxy:
        opts["proxy"] = proxy
    return opts


def _feed_timestamps(channel_id: str) -> dict[str, int]:
    """从官方 RSS feed 补发布时间戳（最新 15 条）。

    flat 提取的条目没有 timestamp（实测字段是 None），但订阅
    水位线必须有单调递增的数字排序键。feed 的 <published> 是
    UTC 时间，转 epoch 当排序键，和 B站 pubdate 同一套口径。
    拿不到 timestamp 的条目按 0 处理 —— 排到水位线之下被拦掉，
    不会误下载。
    """
    import xml.etree.ElementTree as ET

    try:
        from .utils import load_config
        from .proxy import get_yt_dlp_proxy
        proxy = get_yt_dlp_proxy("youtube", load_config())
    except Exception:
        proxy = None

    out: dict[str, int] = {}
    try:
        client_kwargs: dict = {"timeout": 20, "follow_redirects": True}
        if proxy:
            client_kwargs["proxy"] = proxy
        with httpx.Client(**client_kwargs) as client:
            resp = client.get(
                f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}")
            resp.raise_for_status()
        ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
        root = ET.fromstring(resp.text)
        for entry in root.findall("a:entry", ns):
            vid = entry.findtext("yt:videoId", "", ns)
            pub = entry.findtext("a:published", "", ns)
            if not vid or not pub:
                continue
            try:
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(pub.replace("Z", "+00:00"))
                out[vid] = int(dt.timestamp())
            except ValueError:
                continue
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"YouTube feed 时间戳拉取失败（不影响订阅，只是排序退化）: {exc}")
    return out


def _fetch_sync(channel_url: str, pages: int) -> YouTubeCreator:
    try:
        import yt_dlp
    except ImportError:
        raise YouTubeChannelError("yt-dlp 未安装，YouTube 订阅不可用")

    url = channel_url.rstrip("/") + "/videos"
    creator = YouTubeCreator(channel_ref=channel_url)

    # flat 模式下一次拉整页也会把全部视频元数据吐回来；
    # 用 playlistend 控制条数（一页 ≈ 30 条），足够「查新」语义
    limit = max(1, min(int(pages or 1), 3)) * 30
    opts = _ydl_opts(_proxy())
    opts["playlistend"] = limit

    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    if not info:
        raise YouTubeChannelError("频道信息拉取失败（可能被墙/需要代理），请重试")
    creator.nickname = (info.get("uploader") or info.get("channel")
                        or info.get("title") or "")
    creator.channel_id = info.get("channel_id") or info.get("id") or ""
    if creator.channel_id.startswith("UC"):
        creator.avatar = ""
    entries = info.get("entries") or []
    seen: set[str] = set()
    for e in entries:
        if not e:
            continue
        vid = e.get("id") or ""
        if not vid or vid in seen:
            continue
        seen.add(vid)
        work = YouTubeWork(
            video_id=vid,
            title=e.get("title") or "",
            timestamp=int(e.get("timestamp") or e.get("release_timestamp") or 0),
            author=creator.nickname,
        )
        creator.works.append(work)
    creator.video_ids = [w.video_id for w in creator.works]

    # flat 条目没有时间戳（实测 None），从官方 RSS feed 补发布时间；
    # feed 只有最新 15 条，更老的拿不到就按 0（水位线之下，只标已见不下）
    if creator.channel_id.startswith("UC"):
        ts_map = _feed_timestamps(creator.channel_id)
        for w in creator.works:
            w.timestamp = ts_map.get(w.video_id, w.timestamp or 0)
        # feed 顺序（新→旧）重排，保证 video_ids 新→旧
        creator.works.sort(key=lambda w: w.timestamp, reverse=True)
        creator.video_ids = [w.video_id for w in creator.works]
    return creator


async def fetch_channel(channel_url: str, pages: int = 3) -> YouTubeCreator:
    """拉频道资料 + 最近投稿（订阅检查用）。"""
    url = (channel_url or "").strip()
    if not url:
        raise YouTubeChannelError("频道链接不能为空")
    # 订阅库里存的是裸频道 ID（UCxxx，见 subscription_service._add_youtube），
    # 而 _fetch_sync 要的是完整 URL（它会拼 "/videos"）。裸 ID 直接传进来会被
    # yt-dlp 当 generic 链接报 "[generic] UCxxx/videos is not a valid URL"。
    # extract_channel 同时认裸 ID 与完整 URL，并剥掉 /videos 等尾缀，统一规范化。
    normalized = extract_channel(url)
    if normalized:
        url = normalized
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, _fetch_sync, url, pages)
