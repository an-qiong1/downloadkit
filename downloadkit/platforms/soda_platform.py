"""汽水音乐平台适配层（BasePlatform）

**为什么值得单独加（2026-10-24 实测）**

汽水的搜索质量是四个源里最差的：搜「晴天 周杰伦」前 80 条里**原唱一首
都没有**，全是翻唱/钢琴版/DJ 版/抖音热歌版。因为汽水是抖音系的 UGC
平台，翻唱版权在搜索权重里压过原唱。

但汽水**歌单接口直接给 track_id** —— 歌单里是什么就是什么，不需要
"用歌名+歌手去搜"。这让汽水走了一条完全不同的路：

    歌单解析 → track_id → 分享页 → 直链（附带整曲时长与试听区间）

完全绕开搜索匹配，也就绕开了"匹配到翻唱"这个根因。

**但必须注意：汽水的直链是分段试听**

实测分享页 JSON 里精确标注了试听区间：

    因为爱情 / 周杰伦·那英   duration=202.052  preview=[145.344, 202.039]
    钢琴版                   duration=238.098  preview=[132.672, 192.673]
    晴天（杰伦）              duration= 75.840  preview=[  0.000,  75.840]

直链给的是**区间内那一段**。整曲时长必须透传给下载层做试听判定，
否则 60 秒试听会伪装成"下载成功的完整歌曲"落盘（见 downloader.
_looks_like_preview_async）。

`group_download_level == "pay"` 表示该曲下载需要会员 —— 这种曲只有
试听片段可用，属于平台的版权限制，非本工具能绕过的。
"""

from __future__ import annotations

import re

from .base import BasePlatform, SongInfo, PlaylistInfo
from . import soda


class SodaPlatform(BasePlatform):
    name = "soda"
    display_name = "汽水音乐"

    async def search(self, keyword: str, limit: int = 20) -> list[SongInfo]:
        """搜索汽水音乐。

        注意：汽水搜索**不返回原唱**（实测 80 条 0 原唱），结果里大量是
        翻唱与衍生版本。搜索层的用途是"给用户看有哪些版本"，不是
        "定位原唱直链" —— 后者请用歌单路径（有 track_id）。
        """
        rows = await soda.search_songs(keyword, limit)
        out = []
        for r in rows:
            out.append(SongInfo(
                title=r.get("name") or "",
                artist=r.get("artist") or "",
                album=r.get("album") or "",
                duration=int(r.get("duration_ms") or 0) // 1000,
                platform=self.name,
                song_id=r.get("track_id") or "",
            ))
        return out

    async def get_song_url(self, song: SongInfo) -> str | None:
        """按 track_id 取直链（不经过搜索）。

        汽水歌单解析出来的歌都带 track_id，这条路比"用歌名+歌手去搜"
        可靠得多 —— 搜是搜不到原唱的，而 track_id 是精确的。
        """
        if not song.song_id:
            return None
        info = await soda._get_audio_info(song.song_id)
        return info["url"] if info else None

    async def get_playlist(self, playlist_id: str) -> PlaylistInfo:
        """解析汽水歌单。"""
        result = await soda.parse_playlist(
            f"https://music.douyin.com/qishui/share/playlist?playlist_id={playlist_id}")
        if not result:
            raise ValueError("无法解析该汽水歌单，可能歌单不存在或已失效")
        songs = []
        for s in result.get("songs", []):
            songs.append(SongInfo(
                title=s.get("name") or "",
                artist=s.get("artist") or "",
                album=s.get("album") or "",
                duration=int(s.get("duration_ms") or 0) // 1000,
                platform=self.name,
                song_id=s.get("track_id") or "",
            ))
        return PlaylistInfo(
            name=result.get("name") or "汽水歌单",
            platform=self.name,
            song_count=result.get("song_count") or len(songs),
            songs=songs,
        )

    @staticmethod
    def match_url(url: str) -> bool:
        return bool(re.search(r"qishui\.douyin\.com|music\.douyin\.com/qishui", url))

    @staticmethod
    def extract_playlist_id(url: str) -> str:
        m = re.search(r"[?&]playlist_id=([^&]+)", url)
        if m:
            return m.group(1)
        raise ValueError(f"Cannot extract playlist ID: {url}")
