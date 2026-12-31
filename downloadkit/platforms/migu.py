"""咪咕音乐下载源 -- 搜索 API + listen-url 直链。

2026-12-31 复活（此前 10-17 判定"只有搜索没有直链"已过时）
---------------------------------------------------------
**老路为什么死**：``m.music.migu.cn/migu/remoting/scr_search_tag`` 返回
SPA 壳 HTML；10 月试的 ``listen-url`` 变体带 ``channel/toneFlag`` 仍吃
``299996 路由请求不支持``，是因为缺**正确的 App 请求头**，不是没接口。

**现在走通的两条**（2026-12-31 本机实测）：

1. 搜索 ``pd.musicapp.migu.cn/MIGUM2.0/v1.0/content/search_all.do``
   参数 ``ua=Android_migu & version=7.41.13 & text & pageNo & pageSize &
   searchSwitch={"song":1}``，返回 ``songResultData.result[]``，
   每条带 ``contentId / name / singers[] / rateFormats[]``。
2. 直链 ``c.musicapp.migu.cn/MIGUM2.0/v2.1/content/listen-url``
   参数 ``netType=01 & resourceType=2 & contentId=<id> & toneFlag=<tone>``，
   **必须带 App 头**：``User-Agent: Android_migu/7.41.13 okhttp/3.12.13``
   + ``channel: 0146832`` + ``version: 7.41.13``，缺了就是一个 299996。

**音质**：无登录态只有 ``PQ`` 给 url（实测 128k mp3，3.5~5MB，
``audio/mpeg``，Range 206，Content-Range 全长 ≈ rateFormats.PQ.size）。
``HQ`` / ``SQ`` 一律 ``code=000000`` 但 ``data.cannotCode=440006``
（需要会员登录态），所以只请求 PQ 一档，不做无意义的重试。

**匹配**：搜索结果第一个不一定是原唱（实测「平凡之路 朴树」首条是
「平凡之路(恒大音乐节)」），所以走 ``matching.pick_best`` 分级择优，
只收 TIER_EXACT / TIER_ARTIST，和 kuwo 同一标准。
"""

import logging
import time

import httpx

from .matching import TIER_ARTIST, TIER_EXACT, pick_best

logger = logging.getLogger(__name__)

# 搜索（2026-12-31 实测可用）
SEARCH_URL = "https://pd.musicapp.migu.cn/MIGUM2.0/v1.0/content/search_all.do"
# 直链（必须配 APP_HEADERS，缺头返回 299996）
LISTEN_URL = "https://c.musicapp.migu.cn/MIGUM2.0/v2.1/content/listen-url"

# 搜索接口没要求 App 头，普通浏览器头即可
_SEARCH_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://music.migu.cn/",
}

# listen-url 的身份证：User-Agent 里的版本号、channel、version 三者缺一不可
APP_HEADERS = {
    "User-Agent": "Android_migu/7.41.13 okhttp/3.12.13",
    "channel": "0146832",
    "version": "7.41.13",
    "Referer": "https://music.migu.cn/",
}

_REQUEST_TIMEOUT = 8
_PAGE_SIZE = 10

# 源失效短路：接口返回非 JSON（改版 / 被墙）后，同一进程里没必要每首歌
# 都再烧一次请求；冷却窗口过后自动重试一次，源恢复即自愈。
_DEAD_COOLDOWN = 600.0
_source_dead_until: float = 0.0


def _source_cooling(now: float | None = None) -> bool:
    t = time.time() if now is None else now
    return _source_dead_until > t


def _mark_source_dead(now: float | None = None) -> None:
    global _source_dead_until
    _source_dead_until = (time.time() if now is None else now) + _DEAD_COOLDOWN
    logger.warning(f"[migu] 接口失效，进入 {int(_DEAD_COOLDOWN)}s 冷却")


def _clean_artist(artist: str) -> str:
    """提取第一个歌手名。"""
    return artist.split("/")[0].strip()


def _item_candidates(items: list[dict]) -> list[tuple[dict, str, str]]:
    """把搜索结果转成 pick_best 要的 (item, 标题, 歌手) 三元组。"""
    out: list[tuple[dict, str, str]] = []
    for it in items or []:
        if not isinstance(it, dict):
            continue
        if not it.get("contentId"):
            continue
        title = str(it.get("name") or "").strip()
        if not title:
            continue
        singers = it.get("singers") or []
        artist = "/".join(
            str(s.get("name") or "").strip() for s in singers
            if isinstance(s, dict) and s.get("name")
        )
        out.append((it, title, artist))
    return out


def _pick_song(items: list[dict], title: str, artist: str) -> dict | None:
    """按可信度挑出原唱条目；完全匹配/标题+歌手匹配才收，避免下到伴奏/Live。"""
    best = pick_best(title, artist, _item_candidates(items),
                     allow_tiers=(TIER_EXACT, TIER_ARTIST))
    if best is None:
        return None
    if best.tier != TIER_EXACT:
        logger.info(
            f"[migu] 降级命中（{best.tier_name}，{best.note}）: "
            f"{best.title!r} / {best.artist!r}"
        )
    return best.item


async def _fetch_url(client: httpx.AsyncClient, content_id: str,
                     tone: str = "PQ") -> str | None:
    """向 listen-url 要直链。无登录态只有 PQ 有 url，HQ/SQ 回 cannotCode=440006。"""
    params = {
        "netType": "01",
        "resourceType": "2",
        "contentId": content_id,
        "toneFlag": tone,
    }
    try:
        resp = await client.get(LISTEN_URL, params=params, headers=APP_HEADERS)
        data = resp.json()
    except Exception as e:  # noqa: BLE001 - 单曲失败交给上层换源
        logger.info(f"[migu] 取直链失败({tone}): {type(e).__name__}: {e}")
        return None
    body = data.get("data") or {}
    url = body.get("url")
    if isinstance(url, str) and url.startswith("http"):
        return url
    if body.get("cannotCode"):
        logger.info(f"[migu] {tone} 无直链（cannotCode={body.get('cannotCode')}，多为需会员）")
    return None


async def search_and_get_url(title: str, artist: str) -> str | None:
    """搜索咪咕音乐并返回最佳匹配下载 URL。取不到时返回 None。"""
    if _source_cooling():
        logger.debug("[migu] 源失效冷却中，跳过")
        return None

    keyword = f"{title} {_clean_artist(artist)}".strip()
    params = {
        "ua": "Android_migu",
        "version": "7.41.13",
        "text": keyword,
        "pageNo": "1",
        "pageSize": str(_PAGE_SIZE),
        "searchSwitch": '{"song":1}',
    }

    try:
        async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT, follow_redirects=True,
                                     trust_env=False) as client:
            try:
                resp = await client.get(SEARCH_URL, params=params, headers=_SEARCH_HEADERS)
            except Exception as e:  # noqa: BLE001 - 网络异常交给上层换源
                logger.info(f"[migu] 搜索请求失败，跳过该源: {type(e).__name__}: {e}")
                return None

            text = resp.text.lstrip()
            if resp.status_code != 200 or not text.startswith("{"):
                logger.warning(
                    f"[migu] 搜索接口返回非 JSON (status={resp.status_code}, "
                    f"ct={resp.headers.get('content-type', '-')})，源可能已失效"
                )
                _mark_source_dead()
                return None
            try:
                data = resp.json()
            except Exception as e:  # noqa: BLE001
                logger.info(f"[migu] 响应无法解析为 JSON，跳过该源: {e}")
                _mark_source_dead()
                return None

            result = (data.get("songResultData") or {}).get("result") or []
            best = _pick_song(result, title, artist)
            if not best:
                logger.info(f"[migu] 未找到原唱条目: {keyword}")
                return None

            url = await _fetch_url(client, str(best["contentId"]), "PQ")
            if url:
                logger.info(
                    f"[migu] 命中: {best.get('name')} / "
                    f"{'/'.join(s.get('name', '') for s in (best.get('singers') or []))} "
                    f"({best['contentId']})"
                )
            return url
    except Exception as e:  # noqa: BLE001
        logger.info(f"[migu] 异常跳过: {type(e).__name__}: {e}")
        return None
