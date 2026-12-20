"""抖音内容数据模型（自 douyin.py 拆出，对外仍经 downloadkit.douyin 导出）。"""
from dataclasses import dataclass, field
from enum import Enum
from typing import List

class ContentType(Enum):
    VIDEO = "video"
    IMAGE = "image"
    ANIMATED = "animated"  # 实况照片/动态照片


@dataclass
class MediaItem:
    url: str
    type: str = "image"  # "image" 或 "video"
    file_ext: str = "jpg"


@dataclass
class MotionPhotoPair:
    """实况照片配对（一张图片对应一段短视频）"""
    image: MediaItem
    video: MediaItem


@dataclass
class DouyinContent:
    item_id: str
    content_type: ContentType = ContentType.VIDEO
    title: str = ""
    author: str = ""
    cover: str = ""
    description: str = ""

    video_url: str = ""
    video_url_watermark: str = ""
    video_quality: str = ""

    images: List[MediaItem] = field(default_factory=list)
    motion_photo_pairs: List[MotionPhotoPair] = field(default_factory=list)

    file_ext: str = "mp4"
    file_path: str = ""

    # 视频发布日期 YYYY-MM-DD（页面「发布时间」/ 详情 create_time）；
    # 取不到为空串 —— 文件命名层会回落 douyin_<作品ID>，不硬造日期
    publish_date: str = ""

    # ---- 浏览器后端新增字段（2026-09-26）----
    # backend: "browser" 或 "legacy"，标识解析路径
    backend: str = "legacy"
    # author_sec_uid: 作者稳定 ID，订阅功能用
    author_sec_uid: str = ""
    # stream_size: 视频实际总长（字节），来自 Content-Range
    stream_size: int = 0
