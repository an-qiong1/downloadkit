"""歌曲客下载源 -- https://www.gequke.com

2026-12-31 新增：歌曲宝同级备源（针对歌曲宝人机验证/超时导致的大量缺歌）。

协议（本机实测）：
1. 搜索 ``GET /search?s=<关键词>``：HTML 表格，每行
   ``/song/<id>`` 链接 + 标题 + 最后一列歌手。
2. 歌曲页 ``GET /song/<id>``：内联 ``play_id = '<md5>'``、``mp3_type = 0``
   与 ``appData = {"mp3_id":..,"mp3_title":..,"mp3_author":..}``
   （appData 是换链时的真实歌曲信息，用来做后置校验，跟歌曲宝同一招）。
3. 换直链 ``POST /api/music``，表单 ``id=<play_id>&type=<mp3_type>``。
   请求头有讲究：``X-Requested-With`` 必须是 ``Http``（不是
   ``XMLHttpRequest``），外加 ``X-Custom-Header: Key`` / ``Origin`` /
   ``Referer``；少任何一项直接 403。
4. 返回 ``data.url`` 落在酷我 CDN（car-er.kuwo.cn 等）：实测
   ``audio/mpeg``、206、Content-Range 全长 4.3MB（128k 整曲）；偶尔给
   ``.aac``（同样整曲，交给下载链的 ``_ensure_mp3`` 转码）。
   和歌曲宝一样：酷我 CDN **不能**带第三方 Referer（会 403），下载时
   只给 UA 就行 —— downloader._stream_download 正好只对 163 加 Referer。

匹配：和 kuwo/gequbao 同标准，走 ``matching.rank_candidates`` 只收
TIER_EXACT / TIER_ARTIST；某条候选换链失败（``code=100`` 在线播放加载
失败）时顺延到下一条候选（最多试 ``_MAX_CANDIDATES`` 条），不在一棵树上
吊死。2026-12-31 抽测日志里 6 首失败曲：小幸运/逆光/光辉岁月/牛仔很忙/
晴天 5 首命中，离歌 首条无链（交给下一级源）。
"""

import json
import logging
import re

import httpx

from .matching import TIER_ARTIST, TIER_EXACT, rank_candidates

logger = logging.getLogger(__name__)

BASE_URL = "https://www.gequke.com"
SEARCH_URL = BASE_URL + "/search"
SONG_URL = BASE_URL + "/song/{sid}"
API_URL = BASE_URL + "/api/music"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36")

HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

# 换直链的 XHR 头：X-Requested-With=Http 与 X-Custom-Header=Key 是站点校验，
# 缺了返回 403 空体。
AJAX_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "X-Requested-With": "Http",
    "X-Custom-Header": "Key",
    "Origin": BASE_URL,
}

_REQUEST_TIMEOUT = 8
_PLAY_TIMEOUT = 6
_TRIES = 2
# 换链失败时顺延试下一条候选的上限：候选多但多数是翻唱/串烧，试多了白等
_MAX_CANDIDATES = 2

_ROW_RE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_SONG_LINK_RE = re.compile(
    r'<a[^>]*href=["\']/song/(\d+)["\'][^>]*>\s*(.*?)\s*</a>', re.S | re.I)
_TD_RE = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def _clean(fragment: str) -> str:
    return re.sub(r"\s+", " ", _TAG_RE.sub("", fragment or "")).strip()


def _parse_rows(html: str) -> list[tuple[str, str, str]]:
    """解析搜索表格 → [(song_id, 标题, 歌手), ...]。"""
    out: list[tuple[str, str, str]] = []
    for row in _ROW_RE.findall(html or ""):
        m = _SONG_LINK_RE.search(row)
        if not m:
            continue
        sid, title = m.group(1), _clean(m.group(2))
        if not title:
            continue
        tds = _TD_RE.findall(row)
        artist = _clean(tds[-1]) if len(tds) >= 2 else ""
        out.append((sid, title, artist))
    return out


def _pick_candidates(html: str, title: str, artist: str) -> list[str]:
    """按可信度筛出可用的 song_id 列表（已排序，最多 _MAX_CANDIDATES 条）。"""
    rows = _parse_rows(html)
    if not rows:
        return []
    ranked = rank_candidates(
        title, artist, [(sid, ct, ca) for sid, ct, ca in rows])
    picked = [c for c in ranked if c.tier in (TIER_EXACT, TIER_ARTIST)]
    out: list[str] = []
    for c in picked[:_MAX_CANDIDATES]:
        if c.tier != TIER_EXACT:
            logger.info(f"[gequke] 降级命中（{c.tier_name}，{c.note}）: "
                        f"{c.title!r} / {c.artist!r}")
        out.append(c.item)
    return out


def _parse_play_page(html: str) -> dict:
    """从歌曲页抽 play_id / mp3_type / appData。"""
    info: dict = {}
    m = re.search(r"play_id\s*=\s*['\"]([0-9a-fA-F]+)['\"]", html or "")
    if m:
        info["play_id"] = m.group(1)
    m = re.search(r"mp3_type\s*=\s*['\"]?(\d+)['\"]?", html or "")
    if m:
        info["mp3_type"] = m.group(1)
    m = re.search(r"appData\s*=\s*(\{[^\n]*?\})\s*;?", html or "")
    if m:
        try:
            info["app"] = json.loads(m.group(1))
        except Exception:  # noqa: BLE001 - 解析不了就跳过校验
            pass
    return info


def _verify_app(app: dict, title: str, artist: str) -> bool:
    """歌曲页 appData 的真实 mp3_title/mp3_author 后置校验；缺字段不阻断。"""
    from .matching import artist_ok, normalize_title

    if not app:
        return True
    real_title = str(app.get("mp3_title") or "").strip()
    real_author = str(app.get("mp3_author") or "").strip()
    if real_title and normalize_title(real_title) != normalize_title(title):
        logger.info(f"[gequke] 标题不符，丢弃: appData={real_title!r} 目标={title!r}")
        return False
    if real_author and not artist_ok(artist, real_author):
        logger.info(f"[gequke] 歌手不符，丢弃: appData={real_author!r} 目标={artist!r}")
        return False
    return True


async def _get(client: httpx.AsyncClient, url: str, params=None) -> httpx.Response | None:
    for attempt in range(_TRIES):
        try:
            return await client.get(url, params=params, headers=HEADERS)
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[gequke] GET {url} 第{attempt + 1}次失败: {type(e).__name__}: {e}")
    return None


async def _resolve_play_url(client: httpx.AsyncClient, play_id: str,
                            mp3_type: str, referer: str) -> str | None:
    headers = {**AJAX_HEADERS, "Referer": referer}
    for attempt in range(_TRIES):
        try:
            resp = await client.post(API_URL, data={"id": play_id, "type": mp3_type},
                                     headers=headers, timeout=_PLAY_TIMEOUT)
            data = resp.json()
        except Exception as e:  # noqa: BLE001
            logger.debug(f"[gequke] 换直链第{attempt + 1}次失败: {type(e).__name__}: {e}")
            continue
        url = (data.get("data") or {}).get("url") or ""
        if isinstance(url, str) and url.startswith("http"):
            return url
        logger.info(f"[gequke] 无直链（code={data.get('code')} msg={data.get('msg')}）")
        return None
    return None


async def search_and_get_url(title: str, artist: str) -> str | None:
    """搜索歌曲客并返回最佳匹配下载 URL。取不到时返回 None。"""
    keyword = f"{title} {artist}".strip()
    async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT, follow_redirects=True,
                                 trust_env=False) as client:
        resp = await _get(client, SEARCH_URL, params={"s": keyword})
        if resp is None or resp.status_code != 200:
            logger.info(f"[gequke] 搜索失败 status={getattr(resp, 'status_code', '-')}")
            return None

        sids = _pick_candidates(resp.text, title, artist)
        if not sids:
            logger.info(f"[gequke] strict 无匹配，交给下一级源: {keyword}")
            return None

        for sid in sids:
            page_url = SONG_URL.format(sid=sid)
            page = await _get(client, page_url)
            if page is None or page.status_code != 200:
                continue
            info = _parse_play_page(page.text)
            if not info.get("play_id"):
                continue
            if not _verify_app(info.get("app") or {}, title, artist):
                continue
            url = await _resolve_play_url(client, info["play_id"],
                                          info.get("mp3_type", "0"), page_url)
            if url:
                return url
    return None
