import re
import json
import base64
import logging
import httpx
from .base import BasePlatform, SongInfo, PlaylistInfo

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"  # 已废弃，见下
_SEARCH_URL_V2 = "https://u.y.qq.com/cgi-bin/musicu.fcg"
_SONG_URL = "https://u.y.qq.com/cgi-bin/musicu.fcg"
_PLAYLIST_URL = "https://c.y.qq.com/v8/fcg-bin/fcg_v8_playlist_cp.fcg"
# 单曲详情：musicu 的 uinner_get_song_detail 已失效（返回 code=500001），
# 改用仍可用的旧版 fcg_play_single_song 接口（2026-12-31 实测可返回
# 专辑/封面/年份/时长）。
_SONG_DETAIL_URL = "https://c.y.qq.com/v8/fcg-bin/fcg_play_single_song.fcg"
_LYRICS_URL = "https://i.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg"

# 2026-10-19 实测：旧的 client_search_cp 端点已彻底废弃，对所有查询返回
# HTTP 500 + text/html（不是 JSON），导致 QQ 音乐搜索 100% 失败、报
# JSONDecodeError。可用的是 u.y.qq.com 的 musicu.fcg 新协议端点。
_SEARCH_BODY = {
    "comm": {"ct": 19, "cv": 1859, "uin": "0"},
    "req": {
        "method": "DoSearchForQQMusicDesktop",
        "module": "music.search.SearchCgiService",
        "param": {"num_per_page": 20, "page_num": 1, "query": "", "search_type": 0},
    },
}


def _parse_song_detail(track: dict, platform: str = "qqmusic") -> "SongInfo | None":
    """解析 fcg_play_single_song 返回的单曲详情对象。"""
    if not isinstance(track, dict) or not track:
        return None
    singers = track.get("singer") or []
    album = track.get("album") or {}
    year = 0
    time_public = track.get("time_public") or album.get("time_public") or ""
    if isinstance(time_public, str) and len(time_public) >= 4:
        try:
            year = int(time_public[:4])
        except ValueError:
            year = 0
    album_mid = album.get("mid") or ""
    return SongInfo(
        title=track.get("title") or track.get("name") or "",
        artist="/".join(s.get("name", "") for s in singers if s.get("name")),
        album=album.get("name") or "",
        duration=int(track.get("interval") or 0),
        platform=platform,
        song_id=str(track.get("mid") or ""),
        cover=(f"https://y.qq.com/music/photo_new/T002R500x500M000{album_mid}.jpg"
               if album_mid else ""),
        track_number=int(track.get("index_album") or track.get("track") or 0),
        year=year,
    )


class QQMusicPlatform(BasePlatform):
    name = "qqmusic"
    display_name = "QQ Music"

    def __init__(self):
        self._client = httpx.AsyncClient(
            timeout=30,
            follow_redirects=True,
            trust_env=False,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Referer": "https://y.qq.com/",
            },
        )

    async def search(self, keyword: str, limit: int = 20) -> list[SongInfo]:
        """搜索歌曲。

        2026-10-19：旧端点 `c.y.qq.com/soso/fcgi-bin/client_search_cp` 已废弃
        （对所有查询返回 HTTP 500 + text/html），改用 `u.y.qq.com` 的
        musicu.fcg 新协议。响应结构与旧版不同：
            req.data.body.song.list[] 里
              name / title   歌名
              mid            歌曲 mid（下载要用它）
              interval       时长（秒）
              singer[].name  歌手
              album.name / album.mid

        ⚠️ num_per_page 有下限：实测传 5 时接口返回 req.code=2001 且
        song.list 为空（看着像「没搜到」），传 20 才正常返回。
        所以这里固定请求 20 条，再在本地按 limit 截断。
        """
        body = json.loads(json.dumps(_SEARCH_BODY))  # 深拷贝，避免污染模板
        param = body["req"]["param"]
        param["query"] = keyword
        # 不能小于 20（见上面的 docstring）
        param["num_per_page"] = max(20, min(limit, 50))

        try:
            resp = await self._client.post(_SEARCH_URL_V2, json=body)
            data = resp.json()
        except Exception as e:
            logger.warning(f"[QQMusic] 搜索请求失败: {type(e).__name__}: {e}")
            return []

        if data.get("code") != 0:
            logger.warning(f"[QQMusic] 搜索返回 code={data.get('code')}")
            return []

        req = data.get("req") or {}
        if req.get("code") not in (0, 2001):  # 2001 = 无结果但协议正常
            logger.warning(f"[QQMusic] req.code={req.get('code')}")
            return []

        items = (((req.get("data") or {}).get("body") or {}).get("song") or {}).get("list") or []
        songs: list[SongInfo] = []
        for item in items:
            mid = item.get("mid") or item.get("songmid") or ""
            if not mid:
                continue
            album = item.get("album") or {}
            singers = item.get("singer") or []
            songs.append(SongInfo(
                title=item.get("name") or item.get("title") or "",
                artist="/".join(s.get("name", "") for s in singers if s.get("name")),
                album=album.get("name", ""),
                duration=int(item.get("interval") or 0),
                platform=self.name,
                song_id=mid,
                cover=(f"https://y.qq.com/music/photo_new/T002R300x300M000"
                       f"{album.get('mid', '')}.jpg") if album.get("mid") else "",
            ))
        return songs[:limit]

    async def get_song_url(self, song: SongInfo) -> str | None:
        payload = {
            "req_0": {
                "module": "vkey.GetVkeyServer",
                "method": "CgiGetVkey",
                "param": {
                    "guid": "10000",
                    "songmid": [song.song_id],
                    "songtype": [0],
                    "uin": "0",
                    "loginflag": 1,
                    "platform": "20",
                },
            },
        }
        resp = await self._client.post(
            _SONG_URL,
            params={"format": "json", "data": json.dumps(payload)},
        )
        data = resp.json()
        midurlinfo = data.get("req_0", {}).get("data", {}).get("midurlinfo", [])
        if not midurlinfo:
            return None
        purl = midurlinfo[0].get("purl", "")
        if not purl:
            return None
        sip = data.get("req_0", {}).get("data", {}).get("sip", [])
        prefix = sip[0] if sip else "http://ws.stream.qqmusic.qq.com/"
        return prefix + purl

    def _client_headers(self) -> dict:
        return {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Referer": "https://y.qq.com/",
        }

    async def get_song_detail(self, song_id: str) -> SongInfo | None:
        """获取歌曲完整元数据（含专辑、封面、年份、时长）。

        2026-12-31：原 musicu 的 `uinner_get_song_detail` 返回
        `{"code":500001}`，导致详情/专辑/封面全部丢失；改用旧版
        `fcg_play_single_song` 接口（实测可用）。
        """
        if not song_id:
            return None
        try:
            resp = await self._client.get(
                _SONG_DETAIL_URL,
                params={
                    "songmid": song_id, "platform": "yqq",
                    "format": "json", "tpl": "yqq_song_detail",
                },
                headers=self._client_headers(),
            )
            data = resp.json()
            rows = data.get("data") or []
            track = rows[0] if rows and isinstance(rows[0], dict) else None
            if not track:
                return None
            return _parse_song_detail(track, self.name)
        except Exception as e:
            logger.warning(f"[QQMusic] 获取歌曲详情失败: {e}")
        return None

    async def get_lyrics(self, song_id: str) -> tuple[str, str] | None:
        """获取歌词，返回 (原文歌词, 翻译歌词)。"""
        if not song_id:
            return None
        try:
            resp = await self._client.get(
                _LYRICS_URL,
                params={"songmid": song_id, "format": "json"},
            )
            data = resp.json()
            if data.get("code") != 0:
                return None

            original = ""
            translation = ""

            lyric_b64 = data.get("lyric", "")
            if lyric_b64:
                try:
                    original = base64.b64decode(lyric_b64).decode("utf-8", errors="replace")
                except Exception:
                    pass

            trans_b64 = data.get("trans", "")
            if trans_b64:
                try:
                    translation = base64.b64decode(trans_b64).decode("utf-8", errors="replace")
                except Exception:
                    pass

            if not original:
                return None

            return (original, translation)
        except Exception as e:
            logger.warning(f"[QQMusic] 获取歌词失败: {e}")
            return None

    async def get_playlist(self, playlist_id: str) -> PlaylistInfo:
        params = {
            "id": playlist_id, "type": 1, "newsong": 1,
            "format": "json", "platform": "yqq.json",
        }
        resp = await self._client.get(_PLAYLIST_URL, params=params)
        data = resp.json()
        if data.get("code") != 0:
            raise ValueError(f"Failed to fetch playlist: {data}")
        cd = data.get("data", {}).get("cdlist", [{}])[0]
        songs = []
        for item in cd.get("songlist", []):
            singers = item.get("singer", [])
            songs.append(SongInfo(
                title=item.get("name", "") or item.get("title", ""),
                artist="/".join(s.get("name", "") for s in singers),
                album=(item.get("album") or {}).get("name", ""),
                duration=item.get("interval", 0),
                platform=self.name,
                song_id=item.get("mid", ""),
                cover=f"https://y.qq.com/music/photo_new/T002R300x300M000{(item.get('album') or {}).get('mid', '')}.jpg",
            ))
        return PlaylistInfo(
            name=cd.get("dissname", ""),
            description=cd.get("desc", "") or "",
            cover=cd.get("logo", ""),
            platform=self.name,
            song_count=cd.get("total_song_num", len(songs)),
            songs=songs,
        )

    @staticmethod
    def match_url(url: str) -> bool:
        return bool(re.search(r"y\.qq\.com", url))

    @staticmethod
    def extract_playlist_id(url: str) -> str:
        m = re.search(r"[?&]id=(\d+)", url)
        if m: return m.group(1)
        m = re.search(r"/(?:playlist|playlistDetail|taoge)/(\d+)", url)
        if m: return m.group(1)
        raise ValueError(f"Cannot extract playlist ID from URL: {url}")
