"""歌曲宝下载源 -- https://www.gequbao.com

2026-10-14 站点改版适配：
  - 搜索页 /s/{keyword} 不再有 ``data-aid``，只剩 ``/music/{aid}`` 链接
  - 音乐页不再内嵌 mp3 直链，改成内联 ``window.appData`` +
    ``POST /member/common-play-url``（id=appData.play_id, purpose=play）换直链
  - 换到的直链落在酷我 CDN（kw-er.kuwo.cn），**带 gequbao 的 Referer 会 403**，
    只给 User-Agent 才 200 —— downloader._stream_download 只对 163 加 Referer，
    正好符合；如果以后统一加 Referer，这里会重新挂掉。
"""

import json
import logging
import re

import httpx

from .matching import split_title_artist

logger = logging.getLogger(__name__)

SEARCH_URL = "https://www.gequbao.com/s/{keyword}"
MUSIC_URL = "https://www.gequbao.com/music/{aid}"
PLAY_URL = "https://www.gequbao.com/member/common-play-url"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://www.gequbao.com/",
}

# 换直链要按 XHR 身份发，否则走不到业务分支
AJAX_HEADERS = {
    **HEADERS,
    "X-Requested-With": "XMLHttpRequest",
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
}

_TRIES = 3

# 单次请求超时（秒）。
#
# 2026-10-24 实测：歌曲宝响应时间波动很大（2.2s ~ 27.3s），偶尔整站
# 还会不回包。单次 25s × 3 次重试 = 75s，再叠上换直链的 3 次重试，
# 一首歌能吃掉 150s —— 而下载链的**整首预算只有 90s**
# （downloader.DOWNLOAD_TOTAL_BUDGET_SEC），于是这级一卡，整首歌直接
# 超预算判失败，后面的源一个都轮不到。
#
# 收紧单次超时 + 减少重试，让这一级"失败得快"而不是"卡死整首"：
# 搜索页/音乐页超时就直接放弃这一级，交给下一个源。
_REQUEST_TIMEOUT = 8
_PLAY_TIMEOUT = 6


async def _get(client: httpx.AsyncClient, url: str, headers=None) -> httpx.Response | None:
    """GET + 有限重试。站点偶发不回包（Server disconnected），单独重开连接再试。"""
    last: Exception | None = None
    for attempt in range(_TRIES):
        try:
            return await client.get(url, headers=headers)
        except Exception as e:  # noqa: BLE001 - 网络层异常全部兜住交给上层
            last = e
            logger.debug(f"[gequbao] GET {url} 第{attempt + 1}次失败: {type(e).__name__}: {e}")
    logger.warning(f"[gequbao] GET {url} 重试{_TRIES}次仍失败: {type(last).__name__}: {last}")
    return None


async def search_and_get_url(title: str, artist: str) -> str | None:
    """在歌曲宝搜索歌曲，返回下载链接。取不到时返回 None（交给下一级源）。"""
    keyword = f"{title} {artist}"

    async with httpx.AsyncClient(timeout=_REQUEST_TIMEOUT, follow_redirects=True,
                                 trust_env=False) as client:
        # Step 1: 搜索页拿 aid
        resp = await _get(client, SEARCH_URL.format(keyword=keyword))
        if resp is None or resp.status_code != 200:
            return None

        aids = re.findall(r'data-aid="(\d+)"', resp.text)
        aid = _find_aid(resp.text, title, artist, strict=True)
        if not aid:
            logger.info(f"[gequbao] strict 无匹配（共 {len(aids)} 个 aid），交给下一级源: {keyword}")
            return None

        # Step 2: 音乐页拿内联 appData
        page = await _get(client, MUSIC_URL.format(aid=aid))
        if page is None or page.status_code != 200:
            return None

        app = _parse_app_data(page.text)
        if app and not _verify_appdata(app, title, artist):
            return None
        if not app:
            logger.debug(f"[gequbao] aid={aid} 页面无 appData，回落旧正则")
            return _extract_download_url(page.text)

        # Step 3: play_id 换直链
        url = await _resolve_play_url(client, app)
        if url:
            return url

        # 老结构兜底（万一回滚）
        return _extract_download_url(page.text)


async def _resolve_play_url(client: httpx.AsyncClient, app: dict) -> str | None:
    play_id = app.get("play_id")
    if not play_id:
        return None

    last_msg = ""
    for attempt in range(_TRIES):
        try:
            resp = await client.post(
                PLAY_URL, data={"id": play_id, "purpose": "play"},
                headers=AJAX_HEADERS, timeout=_PLAY_TIMEOUT
            )
        except Exception as e:  # noqa: BLE001
            last_msg = f"{type(e).__name__}: {e}"
            logger.debug(f"[gequbao] 换直链第{attempt + 1}次失败: {last_msg}")
            continue

        try:
            data = resp.json()
        except Exception:  # noqa: BLE001
            last_msg = f"非 JSON 响应 status={resp.status_code}"
            continue

        code = data.get("code")
        if code == 1:
            url = (data.get("data") or {}).get("url") or ""
            return url or None
        if code in (2, 3):
            # 人机验证：匿名流程解不了，直接放弃这一级
            logger.info(f"[gequbao] 需人机验证，跳过该源: {data.get('msg', '')}")
            return None
        if code == 4:
            logger.info(f"[gequbao] 今日免费次数用完，跳过该源: {data.get('msg', '')}")
            return None
        if code == 5:
            last_msg = "解析繁忙"
            continue
        last_msg = data.get("msg") or f"code={code}"

    logger.info(f"[gequbao] 取直链失败({last_msg})，跳过该源")
    return None


def _parse_app_data(html: str) -> dict | None:
    """解析音乐页内联的 ``window.appData = JSON.parse('{...}')``。"""
    m = re.search(r"window\.appData\s*=\s*JSON\.parse\('(.*?)'\);", html, re.S)
    if not m:
        return None
    # 外层是 JS 单引号字符串字面量：JSON 里的双引号被写成 \\u0022，
    # 斜杠写成 \\/。这两步还原成合法 JSON 后再交给 json.loads。
    raw = m.group(1).replace("\\u0022", '"').replace("\\/", "/")
    try:
        return json.loads(raw)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[gequbao] appData 解析失败: {e}")
        return None


_SONG_LINK_RE = re.compile(
    r'<a[^>]*href="(/music/(\d+))"[^>]*>\s*(.*?)\s*</a>',
    re.DOTALL | re.I,
)


def _entry_pairs(html: str) -> list[tuple[str, str]]:
    """搜索页 (aid, 可见文本) 对；同 aid 只留首个带「 - 」的标题行。

    搜索页每个条目会出现两行链接（标题行 + 「播放&下载」行），
    后者不是歌名，拿去校验会全量误判。
    """
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for m in _SONG_LINK_RE.finditer(html):
        aid = m.group(2)
        text = " ".join(re.sub(r"<[^>]+>", " ", m.group(3)).split())
        if not text or aid in seen or " - " not in text:
            continue
        seen.add(aid)
        pairs.append((aid, text))
    return pairs


# appData 里的中文是双重转义的 `\uXXXX` 字面串（_parse_app_data 只还原了
# `\u0022` 与 `\/`），不解开的话标题永远不相等、会把正常候选全部误杀。
_U4_RE = re.compile(r"\\u([0-9a-fA-F]{4})")


def _decode_u4(s: str) -> str:
    r"""把字面的 \uXXXX 序列解成字符（只动合法的 \u + 4 位 hex，其余原样）。"""
    if not s or "\\u" not in s:
        return s
    return _U4_RE.sub(lambda m: chr(int(m.group(1), 16)), s)


def _verify_appdata(app: dict, title: str, artist: str) -> bool:
    """用音乐页 appData 的真实 mp3_title/mp3_author 做后置校验。

    搜索页文本可能和实际音频对不上，这一层才是落到耳朵里的东西。
    appData 缺失字段时不阻断（校验不否 = 不否）。
    """
    if not app:
        return True
    from .matching import artist_ok, normalize_title

    real_title = _decode_u4(str(app.get("mp3_title") or "")).strip()
    real_author = _decode_u4(str(app.get("mp3_author") or "")).strip()
    if real_title and normalize_title(real_title) != normalize_title(title):
        logger.info(f"[gequbao] 标题不符，丢弃: appData={real_title!r} 目标={title!r}")
        return False
    if real_author and not artist_ok(artist, real_author):
        logger.info(f"[gequbao] 歌手不符，丢弃: appData={real_author!r} 目标={artist!r}")
        return False
    return True


def _find_aid(html: str, title: str, artist: str,
              strict: bool = False) -> str | None:
    """在搜索页匹配 aid。

    strict=True：分级择优 —— 完全匹配 > 标题匹配（歌手写错）。
      歌曲宝的条目文本是「歌名 - 歌手」，与酷狗的「歌手 - 歌名」相反，
      所以按歌曲宝的格式拆（split_title_artist 返回 head/tail），
      两个方向都试，由 assess() 判定谁匹配得上。
      （gequbao 在回退链里排在 kuwo 前面，这级不收紧的话 strict 根轮不到。）
    strict=False（默认，保留历史行为）：三级宽松兜底，Strategy 3
      甚至连文本都不看就直接取第一个 aid。
    """
    if strict:
        from .matching import TIER_ARTIST, TIER_EXACT, pick_best

        pairs = _entry_pairs(html)
        cands = []
        for aid, text in pairs:
            head, tail = split_title_artist(text)
            # 歌曲宝的格式是「歌名 - 歌手」，但别处见过「歌手 - 歌名」，
            # 两个方向都作为候选交给 assess() 判定。
            for t, a in ((head, tail), (tail, head)):
                if t:
                    cands.append(((aid, text), t, a))
        best = pick_best(title, artist, cands,
                         allow_tiers=(TIER_EXACT, TIER_ARTIST))
        if best is None:
            return None
        if best.tier != TIER_EXACT:
            logger.warning(
                f"[gequbao] 降级命中（{best.tier_name}，{best.note}）: "
                f"{best.title!r} / {best.artist!r}")
        return best.item[0]

    clean_title = title.strip().lower()
    clean_artist = artist.split("/")[0].strip().lower()

    # Strategy 1: Find song links and match by title text
    song_pattern = re.compile(
        r'<a[^>]*href="(/music/(\d+))"[^>]*>\s*(.*?)\s*</a>',
        re.DOTALL | re.I,
    )
    for m in song_pattern.finditer(html):
        aid = m.group(2)
        link_text = re.sub(r"<[^>]+>", "", m.group(3)).strip().lower()
        if clean_title in link_text and (not clean_artist or clean_artist in link_text):
            return aid

    # Strategy 2: Fallback - just match title
    for m in song_pattern.finditer(html):
        aid = m.group(2)
        link_text = re.sub(r"<[^>]+>", "", m.group(3)).strip().lower()
        if clean_title in link_text:
            return aid

    # Strategy 3: 2026-10 改版后搜索页只剩裸链接，没有可见文案
    m = re.search(r'href="(/music/(\d+))"', html, re.I)
    return m.group(2) if m else None


def _extract_download_url(html: str) -> str | None:
    # Strategy 1: Direct MP3 links
    m = re.search(r'(?:href|src)=["\']([^"\']*\.mp3[^"\']*)["\']', html, re.I)
    if m:
        url = m.group(1)
        if url.startswith("//"):
            url = "https:" + url
        return url

    # Strategy 2: window.open or JavaScript redirects
    m = re.search(r"window\.(?:open|location)\s*[=\(]\s*['\"]([^'\"]+)['\"]", html, re.I)
    if m:
        return m.group(1)

    # Strategy 3: data-url or url attributes
    m = re.search(r'data-(?:url|src|mp3)\s*=\s*["\']([^"\']+)["\']', html, re.I)
    if m:
        return m.group(1)

    # Strategy 4: Any link containing 'down' or 'play'
    m = re.search(r'href=["\']([^"\']*(?:down|play|get)\w*\.php\?[^"\']*)["\']', html, re.I)
    if m:
        return m.group(1)

    return None
