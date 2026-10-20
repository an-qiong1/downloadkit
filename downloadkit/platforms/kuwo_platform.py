"""酷我音乐搜索平台（BasePlatform 适配层）

为什么单独加一个「平台」而不是直接用 kuwo.search_songs：
    `platforms/__init__.py` 的 `PLATFORMS` 是搜索层的数据源，要求实现
    BasePlatform（search / get_song_url / get_playlist / match_url /
    extract_playlist_id）。酷我原本只有 `search_and_get_url(title, artist)`
    这种「一步到直链」的接口，形状对不上，所以这里做一层适配。

    搜索可用、直链也可用（antiserver 实测返回真 MP3），但**酷我没有公开的
    歌单接口**，所以 get_playlist 直接抛 ValueError —— 上层解析歌单时会
    跳过它，不影响其它平台。
"""

from __future__ import annotations

import re

from .base import BasePlatform, SongInfo, PlaylistInfo
from . import kuwo


class KuwoPlatform(BasePlatform):
    name = "kuwo"
    display_name = "酷我音乐"

    async def search(self, keyword: str, limit: int = 20) -> list[SongInfo]:
        return await kuwo.search_songs(keyword, limit)

    async def get_song_url(self, song: SongInfo) -> str | None:
        """按 song_id 取直链：复用 kuwo 模块里已验证的下载链。"""
        if not song.song_id:
            return None
        # search_and_get_url 内部会重新搜索；直接用 song_id 走各下载源更快
        for fn in (kuwo._try_antiserver_dl, kuwo._try_official_dl,
                   kuwo._try_lxmusic_dl, kuwo._try_nxinxz_dl):
            try:
                url = await fn(song.song_id)
                if url:
                    return url
            except Exception:
                continue
        return None

    async def get_playlist(self, playlist_id: str) -> PlaylistInfo:
        raise ValueError("酷我不支持歌单解析（无公开歌单接口）")

    @staticmethod
    def match_url(url: str) -> bool:
        return bool(re.search(r"kuwo\.cn", url))

    @staticmethod
    def extract_playlist_id(url: str) -> str:
        raise ValueError("酷我不支持歌单解析")
