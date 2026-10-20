import asyncio
from .platforms import PLATFORMS
from .platforms.base import SongInfo
from .search_group import group_songs

# 平台优先级：QQ音乐 > 网易云 > 其他
PLATFORM_PRIORITY = {
    'qqmusic': 0,
    'netease': 1,
}


def _match_score(keyword: str, title: str, artist: str) -> int:
    """计算关键词匹配度，分数越高越匹配。"""
    kw = keyword.strip().lower()
    t = title.strip().lower()
    a = artist.strip().lower()
    
    # 完全匹配标题
    if kw == t:
        return 100
    # 标题包含关键词
    if kw in t:
        return 80
    # 歌手包含关键词
    if kw in a:
        return 60
    # 标题或歌手部分匹配
    for word in kw.split():
        if word in t or word in a:
            return 40
    return 0


async def search_all(keyword: str, limit: int = 20) -> list[SongInfo]:
    tasks = [p.search(keyword, limit) for p in PLATFORMS]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    all_songs: list[SongInfo] = []
    seen: set[tuple[str, str]] = set()
    for songs in results:
        if isinstance(songs, Exception):
            continue
        for song in songs:
            # 上游先去一次「完全相同」的重（同平台重复返回同一首），
            # 跨平台的近似重复留给 group_songs 处理 —— 那里的判据更严
            # （看时长、看版本标记），不会把 Live 并进录音室版。
            key = (
                song.platform,
                song.song_id,
                song.title.strip().lower(),
                song.artist.strip().lower(),
            )
            if key not in seen:
                seen.add(key)
                all_songs.append(song)

    # 排序：**匹配度优先**，平台优先级只作为同分时的次级键。
    #
    # 早先把平台优先级放在第一位（qqmusic=0, netease=1），匹配度成了
    # 平台内的次级排序 —— 搜「稻香」时 QQ 音乐里匹配度 0 的结果会排在
    # 网易云完美匹配前面，只因为平台编号小。匹配度才是用户想要的顺序。
    all_songs.sort(key=lambda s: (
        -_match_score(keyword, s.title, s.artist),
        PLATFORM_PRIORITY.get(s.platform, 99),
    ))

    return all_songs


async def search_grouped(keyword: str, limit: int = 20) -> list:
    """搜索并按「同一个录音」跨平台合并，返回 SongGroup 列表。

    search_all 保持原样（返回扁平 SongInfo 列表）—— CLI 与既有调用方
    依赖它的形状；合并只在 API 层做，前端拿分组结果。
    """
    songs = await search_all(keyword, limit)
    return group_songs(songs)

