"""抖音浏览器后端的数据模型与异常。"""

from dataclasses import dataclass, field

@dataclass
class CreatorInfo:
    """创作者信息"""
    sec_uid: str
    nickname: str = ""
    avatar: str = ""
    video_ids: list[str] = field(default_factory=list)
    # 链接是 /note/ 或 /slides/ 的作品 ID：全是图文/实况类，
    # 订阅下载时必须直接走 /note/ 链接，不能一律拼 /video/
    # （/video/ 页会捕获到实况小视频流，误当普通视频下成 mp4）
    note_ids: set[str] = field(default_factory=set)


@dataclass
class VideoItem:
    """视频作品信息"""
    aweme_id: str
    title: str = ""
    author: str = ""
    author_sec_uid: str = ""
    cover: str = ""
    stream_url: str = ""
    size: int = 0
    # 发布日期 YYYY-MM-DD（页面「发布时间：…」字段，取不到为空串）
    publish_date: str = ""


class DouyinLoginRequired(Exception):
    """需要用户登录抖音"""


class _StreamExpired(Exception):
    """
    视频流签名过期（内部异常）

    抖音 CDN 的流地址带短时效签名，实测有效期约 5~15 秒。
    过期后同一 URL 返回 403，此时需要重新解析拿新地址并断点续传。
    """

