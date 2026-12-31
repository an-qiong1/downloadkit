"""酷狗音乐下载源 -- http://www.kugou.com/

搜索接口：https://songsearch.kugou.com/song_search_v2
直链获取：官方 trackercdn（实测可用）+ 官方 getSongInfo + 第三方兜底

2026-10-17 实测（原实现三个源全是第三方，且全部已失效）：
  - api.baka.plus        → SSL 证书主机名不匹配
  - music.lzmhhh.com     → 500
  - music-api.gdstudio.xyz → 连不上
  而官方源一直是好的，只是从没被接进来：
  - trackercdn.kugou.com/i/v2（key=md5(hash+"kgcloudv2")）→ 返回真 MP3
  - m.kugou.com/app/i/getSongInfo.php（模块里定义了却从未调用）→ 返回真 MP3

**关键前提：必须优先挑免费曲**。酷狗搜索结果里 VIP 曲的
`Privilege=10 / PayType=3`，官方接口对它们返回 `status:2`（无 url）或
`error:"需要付费"`。原实现 `_find_hash` 直接取 `items[0]`，命中的往往正是
VIP 曲，于是"每首歌都拿不到直链"。实测同一关键词里免费曲（Privilege=0）
的直链稳定可用（6/6 全部拿到 ID3 音频）。
"""

import base64
import hashlib
import json
import logging
import random
import re
import string
import time
import uuid as _uuid
from urllib.parse import unquote, urlencode

import httpx

from .matching import (
    TIER_ARTIST,
    TIER_EXACT,
    pick_best,
    split_title_artist,
)

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://songsearch.kugou.com/song_search_v2"
_SONG_INFO_URL = "https://m.kugou.com/app/i/getSongInfo.php"
_TRACKER_CDN_URL = "http://trackercdn.kugou.com/i/v2/"
_BAKA_API = "https://api.baka.plus/meting/"
_LZMHHH_API = "https://music.lzmhhh.com/api/music/url"
_GDSTUDIO_API = "https://music-api.gdstudio.xyz/api.php"

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# 搜索结果条数（2026-10-24 实测后从 10 提到 30）。
# 酷狗把 VIP 原唱排在免费原唱前面，而官方直链接口对 VIP 曲返回
# status=2（拿不到 url）。只取 10 条时免费原唱常常落在页外，
# 导致"搜到了但拿不到直链"。30 条能稳定覆盖到免费原唱。
_SEARCH_PAGE_SIZE = 30


def _is_free(item: dict) -> bool:
    """判断搜索结果是否免费可下载。

    酷狗用 Privilege/SQPrivilege 表示权限（0=免费，10=付费），
    PayType=3 表示付费曲。字段缺失时不算免费（宁可漏选不可错选）。
    """
    pay = item.get("PayType")
    priv = item.get("Privilege")
    if pay is not None and pay != 0:
        return False
    if priv is not None:
        try:
            return int(priv) == 0
        except (TypeError, ValueError):
            return False
    return pay == 0


def _item_candidates(items: list[dict]) -> list[tuple[dict, str, str]]:
    """把酷狗搜索结果转成 (item, 标题, 歌手) 三元组。

    **酷狗的 FileName 是「歌手 - 歌名」格式**（实测 `周杰伦 - 晴天`），
    与其他源的「歌名 - 歌手」相反。直接拿 FileName 当标题比对，
    归一化后是「周杰伦晴天」≠「晴天」—— 这就是 2026-10-24 实测
    kugou strict 匹配 **12/12 全灭** 的根因。
    这里按「先当歌名试、再按拆分后的歌名试」两种方式取标题。
    """
    out = []
    for item in items:
        raw_name = (item.get("FileName") or item.get("SongName") or "").strip()
        singer = (item.get("SingerName") or item.get("singername") or "").strip()
        # 两种标题候选：原样（去掉「歌手 - 」前缀后的歌名）与拆分结果
        head, tail = split_title_artist(raw_name)
        titles = [raw_name]
        # FileName 形如「歌手 - 歌名」时，尾段才是歌名；但也有「歌名 - 歌手」
        # 的写法，所以两段都试，由 assess() 决定谁匹配得上。
        if tail:
            titles.append(tail)
        if head and head != raw_name:
            titles.append(head)
        for t in titles:
            out.append((item, t, singer))
    return out


def _find_hash(items: list[dict], title: str, artist: str,
               strict: bool = False) -> str | None:
    """在搜索结果中匹配歌曲，返回 FileHash。

    strict=True：分级择优 —— 完全匹配 > 标题匹配（歌手写错）> 歌手匹配，
    依旧保持免费优先；全不满则返回 None。

    strict=False（默认，保留历史行为与既有单测）：匹配分两轮：先只找
    **免费**曲（否则会挑中 VIP 曲，官方接口必然拿不到直链），免费曲里
    没命中才退回任意匹配并记 warning —— 让"这首要付费"在日志里可见，
    而不是伪装成"源全挂"。
    """
    def _hash_of(item: dict) -> str | None:
        return item.get("FileHash") or item.get("hash")

    def _names(item: dict, raw: bool = False):
        name = (item.get("FileName") or item.get("SongName") or "").strip()
        singer = (item.get("SingerName") or item.get("singername") or "").strip()
        if raw:
            return name, singer
        return name.lower(), singer.lower()

    free_items = [i for i in items if _is_free(i)]
    paid_items = [i for i in items if not _is_free(i)]

    if strict:
        # 免费池优先：VIP 曲官方接口必然拿不到直链（status=2）。
        for pool in (free_items, paid_items):
            cands = _item_candidates(pool)
            best = pick_best(title, artist, cands,
                             allow_tiers=(TIER_EXACT, TIER_ARTIST))
            if best is None:
                continue
            h = _hash_of(best.item)
            if not h:
                continue
            if best.tier != TIER_EXACT:
                logger.warning(
                    f"[kugou] 降级命中（{best.tier_name}，{best.note}）: "
                    f"{best.title!r} / {best.artist!r}")
            if pool is paid_items:
                logger.warning(
                    f"[kugou] 只命中付费曲（可能拿不到直链）: {best.title!r}")
            return h
        return None

    clean_title = title.strip().lower()
    clean_artist = artist.split("/")[0].strip().lower()
    # 第一轮：免费曲里做精确/宽松标题匹配
    for pool in (free_items, paid_items):
        for item in pool:
            name, singer = _names(item)
            if clean_title in name and (not clean_artist or clean_artist in singer):
                h = _hash_of(item)
                if h:
                    if pool is paid_items:
                        logger.warning(
                            f"[kugou] 只找到付费曲目（可能拿不到直链）: "
                            f"{item.get('FileName')!r}"
                        )
                    return h

    for pool in (free_items, paid_items):
        for item in pool:
            name, _singer = _names(item)
            if clean_title in name:
                h = _hash_of(item)
                if h:
                    if pool is paid_items:
                        logger.warning(
                            f"[kugou] 只找到付费曲目（可能拿不到直链）: "
                            f"{item.get('FileName')!r}"
                        )
                    return h

    # 兜底：优先免费曲的第一条
    for pool in (free_items, paid_items):
        if pool:
            h = _hash_of(pool[0])
            if h:
                if pool is paid_items:
                    logger.warning(
                        f"[kugou] 只找到付费曲目（可能拿不到直链）: "
                        f"{pool[0].get('FileName')!r}"
                    )
                return h
    return None


async def _try_trackercdn_dl(file_hash: str) -> str | None:
    """官方 trackercdn v2 接口（2026-10-17 实测免费曲可用）。

    VIP 曲会返回 ``{"status": 2, ...}``（没有 url 字段），此时不算成功。
    """
    key = hashlib.md5((file_hash + "kgcloudv2").encode()).hexdigest()
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, trust_env=False) as c:
            for br in ("hq", "320", "128"):
                r = await c.get(
                    _TRACKER_CDN_URL,
                    params={"key": key, "hash": file_hash, "br": br,
                            "appid": "1005", "pid": "2", "cmd": "25",
                            "behavior": "play"},
                    headers={"User-Agent": _UA},
                )
                if r.status_code != 200:
                    logger.warning(f"[kugou] trackercdn ({br}) 返回 {r.status_code}")
                    continue
                try:
                    data = r.json()
                except Exception:
                    continue
                urls = data.get("url") or []
                if isinstance(urls, str):
                    urls = [urls]
                if urls:
                    logger.info(f"[kugou] trackercdn ({br}) 命中")
                    return urls[0]
                # status=2 通常是需要付费
                if data.get("status") == 2:
                    logger.warning(
                        f"[kugou] trackercdn ({br}) 无 url（该曲可能需要付费）"
                    )
    except Exception as e:
        logger.warning(f"[kugou] trackercdn 失败: {type(e).__name__}: {e}")
    return None


async def _try_official_song_info(file_hash: str) -> str | None:
    """官方 getSongInfo 接口（模块里原先定义了这个常量却没接进兜底链）。"""
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, trust_env=False) as c:
            r = await c.get(
                _SONG_INFO_URL,
                params={"cmd": "playInfo", "hash": file_hash},
                headers={"User-Agent": _UA},
            )
            if r.status_code != 200:
                logger.warning(f"[kugou] getSongInfo 返回 {r.status_code}")
                return None
            data = r.json()
            url = data.get("url") or ""
            if url.startswith("http"):
                logger.info("[kugou] getSongInfo 命中")
                return url
            err = data.get("error") or ""
            logger.warning(f"[kugou] getSongInfo 无 url: error={err!r}")
    except Exception as e:
        logger.warning(f"[kugou] getSongInfo 失败: {type(e).__name__}: {e}")
    return None


async def _try_baka_api(file_hash: str) -> str | None:
    """尝试 baka.plus 第三方 API（2026-10-17 实测 SSL 证书不匹配，已失效）。"""
    url = (
        f"{_BAKA_API}meting/?server=kugou&type=url&id={file_hash}&br=2000"
    )
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, trust_env=False) as c:
            r = await c.get(url, headers={"User-Agent": _UA})
            # baka 返回重定向，最终 URL 即为直链
            final_url = str(r.url)
            if final_url.startswith("http") and "error" not in final_url.lower():
                # 验证链接可达
                r2 = await c.head(final_url, headers={"User-Agent": _UA}, timeout=8)
                if r2.status_code in (200, 206):
                    return final_url
    except Exception as e:
        logger.warning(f"[kugou] baka 失败: {type(e).__name__}: {e}")
    return None


async def _try_lzmhhh_api(file_hash: str) -> str | None:
    """尝试 lzmhhh.com 第三方 API（2026-10-17 实测 500，已失效）。"""
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, trust_env=False) as c:
            r = await c.post(
                _LZMHHH_API,
                json={"id": file_hash, "type": "kg"},
                headers={
                    "User-Agent": _UA,
                    "Referer": "https://music.lzmhhh.com/",
                    "Origin": "https://music.lzmhhh.com",
                },
            )
            if r.status_code == 200:
                data = r.json()
                dl_url = data.get("data") or ""
                if dl_url and dl_url.startswith("http"):
                    return dl_url
            else:
                logger.warning(f"[kugou] lzmhhh 返回 {r.status_code}")
    except Exception as e:
        logger.warning(f"[kugou] lzmhhh 失败: {type(e).__name__}: {e}")
    return None


async def _try_gdstudio_api(file_hash: str) -> str | None:
    """尝试 gdstudio.xyz 第三方 API（2026-10-17 实测连不上）。"""
    url = f"{_GDSTUDIO_API}?types=url&id={file_hash}&source=kugou&br=999"
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True, trust_env=False) as c:
            r = await c.get(url, headers={"User-Agent": _UA})
            if r.status_code == 200:
                data = r.json()
                dl_url = data.get("url") or ""
                if dl_url and dl_url.startswith("http"):
                    return dl_url
    except Exception as e:
        logger.warning(f"[kugou] gdstudio 失败: {type(e).__name__}: {e}")
    return None


# ══════════════════════════════════════════════════════════════════════
# 登录态 VIP 官方取流（/v5/url）—— 2026-12-31 新增
#
# 背景：匿名接口（trackercdn / getSongInfo）对 VIP/付费曲返回 status=2，
# 不管账号有没有会员都拿不到直链。带上登录态 token/userid 走网关
# /v5/url（MakcRe/KuGouMusicApi module/song_url.js 同一套参数与签名）：
#   - 免费曲 / 账号有权益：status=1 + url 数组
#   - 付费曲无权益：status=2 + fail_process=["pkg","buy"]
#   - 签名错/风控：errcode（如 20028 需要先 register_dev 拿真 dfid）
# 3080 签名规则：android 签名 md5(SALT_ANDROID + sorted k=v + SALT_ANDROID)，
# key = md5(hash + KEY_SALT + appid + mid + userid)，见 util/helper.js signKey。
# ══════════════════════════════════════════════════════════════════════

_VIP_TRACKER_URL = "https://gateway.kugou.com/v5/url"
_VIP_KEY_SALT = "57ae12eb6890223e355ccfcb74edf70d"
_VIP_PAGE_ID = "151369488"
_VIP_PPAGE_ID = "463467626,350369493,788954147"
_VIP_QUALITY_ORDER = ("320", "128")

# ── 概念版（lite）取流参数 ──────────────────────────────────────────
# 概念版 VIP（busi_type=concept）与标准版 VIP 不互通：同一个账号的
# token，用标准版 appid=1005 请求 VIP 曲返回 status=2/fail_process=pkg,buy，
# 改用概念版 appid=3116 + 概念版签名盐（且 token 必须由概念版渠道扫码签发，
# account["login_appid"]==3116）才能拿到直链（CDN 为 fs.youthandroid2）。
# 2026-12-31 实测：概念版 token → 概念版参数 status=1 有 url；
#   概念版 token → 标准版参数：免费曲 status=1、VIP 曲 status=2（无权益）。
# 因此两条通道都要试：免费曲走标准版，概念版 VIP 曲走概念版。
_CONCEPT_APPID = 3116
_SALT_CONCEPT = "LnT6xpN3khm36zse0QzvmgTZ3waWdRSA"
_KEY_SALT_CONCEPT = "185672dd44712f60bb1736df5a377e82"
_VIP_PAGE_ID_CONCEPT = "967177915"
_VIP_PPAGE_ID_CONCEPT = "356753938,823673182,967485191"

# 每条通道：(名称, 参数, 签名盐, key 盐)；顺序按账号登录渠道动态排（见 _vip_profiles）
_VIP_PROFILES = {
    "standard": {
        "appid": "1005", "clientver": "11430", "pid": "2",
        "page_id": _VIP_PAGE_ID, "ppage_id": _VIP_PPAGE_ID,
        "salt": "OIlwieks28dk2k092lksi2UIkp", "key_salt": _VIP_KEY_SALT,
    },
    "concept": {
        "appid": str(_CONCEPT_APPID), "clientver": "11430", "pid": "411",
        "page_id": _VIP_PAGE_ID_CONCEPT, "ppage_id": _VIP_PPAGE_ID_CONCEPT,
        "salt": _SALT_CONCEPT, "key_salt": _KEY_SALT_CONCEPT,
    },
}


def _vip_profiles(login_appid: object) -> list[dict]:
    """按登录渠道定通道顺序：概念版扫码的 token 先走概念版通道（VIP 一步命中），
    标准版扫码的 token 先走标准版通道。"""
    try:
        is_concept = int(login_appid or 0) == _CONCEPT_APPID
    except (TypeError, ValueError):
        is_concept = False
    order = ("concept", "standard") if is_concept else ("standard", "concept")
    return [_VIP_PROFILES[name] for name in order]


def _playlist_channels() -> tuple[str, ...]:
    """歌单接口的通道顺序：概念版扫码账号先走概念版参数，其余先走标准版。"""
    login_appid = 0
    try:
        from downloadkit.kugou_login import load_account
        login_appid = int((load_account() or {}).get("login_appid") or 0)
    except Exception:  # noqa: BLE001
        login_appid = 0
    if login_appid == _CONCEPT_APPID:
        return ("concept", "standard")
    return ("standard", "concept")


def _vip_sign_key(file_hash: str, mid: str, userid: str, appid: str = "1005",
                  key_salt: str = _VIP_KEY_SALT) -> str:
    """signKey = md5(hash + KEY_SALT + appid + mid + userid)（概念版换 key 盐）。"""
    return _md5(f"{file_hash}{key_salt}{appid}{mid}{userid}")


async def _try_vip_url(file_hash: str, quality: str = "320") -> str | None:
    """带登录态取官方直链。无登录态 / 无权益 / 风控时返回 None（不抛异常）。

    支持同时保存普通版 + 概念版两个账号：逐个账号按各自登录渠道优先的
    通道顺序尝试（两个渠道 VIP 不互通）。
    """
    if not file_hash or not re.fullmatch(r"[0-9A-Fa-f]{32}", file_hash):
        return None
    accs: list[dict] = []
    try:
        from downloadkit.kugou_login import load_accounts
        accs = load_accounts() or []
    except Exception:
        accs = []
    if not accs:
        try:
            from downloadkit.kugou_login import load_account
            acc = load_account() or {}
            if acc.get("token"):
                accs = [acc]
        except Exception:
            accs = []

    for acc in accs:
        token = str(acc.get("token") or "")
        userid = str(acc.get("userid") or "")
        mid = str(acc.get("mid") or "")
        if not (token and userid and mid):
            continue
        dfid = str(acc.get("dfid") or "-") or "-"

        for profile in _vip_profiles(acc.get("login_appid")):
            for q in dict.fromkeys((quality, *_VIP_QUALITY_ORDER)):
                now = str(int(time.time()))
                appid = profile["appid"]
                params = {
                    "album_id": "0",
                    "area_code": "1",
                    "hash": file_hash.lower(),
                    "ssa_flag": "is_fromtrack",
                    "version": "11430",
                    "page_id": profile["page_id"],
                    "quality": str(q),
                    "album_audio_id": "0",
                    "behavior": "play",
                    "pid": profile["pid"],
                    "cmd": "26",
                    "pidversion": "3001",
                    "IsFreePart": "0",
                    "ppage_id": profile["ppage_id"],
                    "cdnBackup": "1",
                    "module": "",
                    "clientver": profile["clientver"],
                    "dfid": dfid,
                    "mid": mid,
                    "uuid": "-",
                    "appid": appid,
                    "clienttime": now,
                    "userid": userid,
                    "token": token,
                }
                params["key"] = _vip_sign_key(params["hash"], mid, userid, appid,
                                              profile["key_salt"])
                params["signature"] = _sign_android(params, salt=profile["salt"])
                headers = {
                    "User-Agent": _UA_ANDROID,
                    "dfid": dfid,
                    "clienttime": now,
                    "mid": mid,
                    "x-router": "trackercdn.kugou.com",
                    "kg-rc": "1",
                    "kg-thash": "5d816a0",
                    "kg-rec": "1",
                    "kg-rf": "B9EDA08A64250DEFFBCADDEE00F8F25F",
                }
                try:
                    async with httpx.AsyncClient(timeout=12, trust_env=False,
                                                headers=headers) as c:
                        r = await c.get(_VIP_TRACKER_URL, params=params)
                    if r.status_code != 200:
                        logger.warning(f"[kugou] VIP 取流返回 {r.status_code}")
                        break
                    data = r.json()
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[kugou] VIP 取流失败: {type(e).__name__}: {e}")
                    break

                urls = data.get("url") or []
                if isinstance(urls, str):
                    urls = [urls]
                if urls:
                    logger.info(f"[kugou] VIP 直链命中（appid={appid} quality={q}）")
                    return urls[0]
                fail = data.get("fail_process")
                if fail:
                    # pkg / buy：这个渠道对这首没有权益；换另一渠道（概念版/标准版）再试
                    logger.warning(
                        f"[kugou] VIP 直链被拒（appid={appid} 需要付费/无权益）: "
                        f"hash={file_hash[:8]}… fail_process={fail}")
                    break
                # 无 url 且无 fail_process（status=2/3 风控或通道不符）：不试低音质，直接换通道
                err = data.get("errcode") or data.get("error")
                logger.warning(f"[kugou] VIP 取流无 url（appid={appid}）: "
                               f"status={data.get('status')} err={err!r} "
                               f"err_code={data.get('error_code')}")
                break
    return None


async def search_and_get_url(title: str, artist: str,
                             song_hash: str = "") -> str | None:
    """搜索酷狗音乐并返回最佳匹配下载 URL。取不到时返回 None。

    song_hash（可选）：歌单里的原始 FileHash。给了就先拿它走登录态 VIP
    直链（原唱正品比搜索匹配更准），失败再回落到搜索 + 匿名源链。
    """
    keyword = f"{title} {artist}"

    # Step 0: 登录态 VIP 官方直链（用歌单原始 hash，最优先）
    if song_hash:
        vip_url = await _try_vip_url(song_hash)
        if vip_url:
            return vip_url

    async with httpx.AsyncClient(timeout=12, follow_redirects=True, trust_env=False) as c:
        # Step 1: 搜索
        #
        # 2026-10-24 实测：pagesize=10 时**免费原唱常常不在结果里**。
        # 搜「小幸运 田馥甄」前 6 条：
        #     [0] '田馥甄 - 小幸运'                 pay=3 priv=10  ← VIP 原唱
        #     [1] '田馥甄 - 小幸运 (网友改编)'        pay=0 priv=0   ← 免费但是改编
        #     [2] '田馥甄 - 小幸运 (2015如果巡回演唱会高雄站)' pay=3 priv=10
        #     [3] '田馥甄 - 小幸运 (Live)'           pay=3 priv=10
        #     [4] '飞轮海、田馥甄 - 只对你有感觉'      pay=3 priv=10
        #     [5] '田馥甄 - 小幸运'                 pay=0 priv=0   ← 免费原唱（第 6 条）
        # VIP 原唱排在前面 → 官方接口对它返回 status=2（拿不到直链），
        # 免费原唱排在第 6 条，只取 10 条时虽然能捞到，但排位随歌曲而变，
        # 常常正好落在页外。pagesize 提到 30 能稳定覆盖。
        try:
            r = await c.get(
                _SEARCH_URL,
                params={
                    "keyword": keyword,
                    "platform": "WebFilter",
                    "page": "1",
                    "pagesize": str(_SEARCH_PAGE_SIZE),
                },
                headers={"User-Agent": _UA},
            )
            if r.status_code != 200:
                logger.warning(f"[kugou] 搜索返回 {r.status_code}")
                return None
            data = r.json()
            items = data.get("data", {}).get("lists") or []
        except Exception as e:
            logger.warning(f"[kugou] 搜索失败: {type(e).__name__}: {e}")
            return None

        file_hash = _find_hash(items, title, artist, strict=True)
        if not file_hash:
            logger.warning(f"[kugou] 未找到匹配歌曲: {keyword}")
            return None

        logger.info(f"[kugou] 找到歌曲 FileHash={file_hash}")

        # Step 1.5: 搜索结果命中的 hash 也试一次登录态 VIP 直链
        # （歌单 hash 缺失/不是 32 位时，搜索命中的大概率是同一首原唱）
        if file_hash and file_hash.lower() != str(song_hash or "").lower():
            vip_url = await _try_vip_url(file_hash)
            if vip_url:
                return vip_url

        # Step 2: 依次尝试各下载源（官方源在前，实测可用）
        for try_fn in [_try_trackercdn_dl, _try_official_song_info,
                       _try_baka_api, _try_lzmhhh_api, _try_gdstudio_api]:
            url = await try_fn(file_hash)
            if url:
                return url

        logger.warning(f"[kugou] 所有下载源均不可用，跳过: {keyword}")
        return None


# ══════════════════════════════════════════════════════════════════════
# 酷狗概念版歌单解析（t1.kugou.com 短链）
#
# 2026-12-06 实测：概念版分享的歌单走 t1.kugou.com/<code> 短链，
# 一次性 302 到 activity.kugou.com/share/...?global_specialid=collection_3_xxx_13_0。
# 歌单列表要走 pubsongscdn.kugou.com 的签名接口，签名算法：
#   md5(salt + "".join(f"{k}={v}" for k in sorted(params)) + salt)
#  salt = NVPh5oo715z5DIWAeQlhMDsWXXQV4hwt
# 实测样本 https://t1.kugou.com/1wRkn2fG8V2 免登录拿到完整 726 首。
# 注意：这条只做「读歌单列表」，不碰 search_and_get_url 那条下载链。
# ══════════════════════════════════════════════════════════════════════

_SIGN_SALT = "NVPh5oo715z5DIWAeQlhMDsWXXQV4hwt"
_CONCEPT_LIST_URL = "https://pubsongscdn.kugou.com/v2/get_other_list_file"
_MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) "
              "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/15.0 "
              "Mobile/15E148 Safari/604.1")

# 匹配酷狗概念版歌单短链 / 分享落地页
KUGOU_PLAYLIST_PATTERNS = (
    "t1.kugou.com/",
    "activity.kugou.com/share/",
)


def _is_kugou_playlist_url(url: str) -> bool:
    """是不是酷狗概念版歌单链接。"""
    return isinstance(url, str) and any(p in url for p in KUGOU_PLAYLIST_PATTERNS)


def _extract_global_collection_id(url: str) -> str | None:
    """从短链或展开后的落地页 URL 里抠 global_specialid。

    落地页参数形如 ``global_specialid=collection_3_1739667364_13_0``。
    URL 编码过的（如 ``%5F``）先 unquote。
    """
    if not url:
        return None
    m = re.search(r"[?&]global_specialid=([^&#]+)", url)
    return unquote(m.group(1)) if m else None


def _concept_sign(params: dict) -> str:
    """酷狗 H5 接口签名。

    把除 signature 外的全部参数按 key 字典序拼成 ``k=v``（无分隔符直接相连），
    前后各拼一次 salt，整体 md5。
    """
    raw = _SIGN_SALT + "".join(f"{k}={params[k]}" for k in sorted(params)) + _SIGN_SALT
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


async def _resolve_kugou_short_url(client: httpx.AsyncClient, url: str) -> str:
    """跟 302 展开短链，返回最终 URL。"""
    resp = await client.get(url, headers={"User-Agent": _MOBILE_UA})
    return str(resp.url)


async def _fetch_concept_page(client: httpx.AsyncClient, gid: str,
                              page: int, pagesize: int = 20) -> dict:
    """拉一页概念版歌单，返回解析后的 JSON。"""
    t = str(int(time.time() * 1000))
    params = {
        "srcappid": "2919", "clientver": "20000", "clienttime": t,
        "mid": t, "uuid": t, "dfid": "-", "appid": "1058",
        "type": "0", "module": "playlist", "page": str(page),
        "pagesize": str(pagesize), "global_collection_id": gid,
    }
    params["signature"] = _concept_sign(params)
    resp = await client.get(_CONCEPT_LIST_URL, params=params,
                            headers={"User-Agent": _MOBILE_UA})
    resp.raise_for_status()
    return resp.json()


def _parse_concept_song(item: dict) -> dict | None:
    """把接口返回的歌曲对象转成统一 dict。

    歌名规则：``name`` 字段是「歌手 - 歌名」，按 ' - ' 拆分取后半段；
    歌手优先取 ``singerinfo[].name``（多歌手数组）。
    """
    raw_name = (item.get("name") or "").strip()
    parts = raw_name.split(" - ", 1)
    title = parts[1].strip() if len(parts) > 1 else raw_name
    artist = "/".join(
        s.get("name", "").strip()
        for s in (item.get("singerinfo") or [])
        if s.get("name", "").strip()
    )
    if not artist and len(parts) > 1:
        artist = parts[0].strip()
    if not title:
        return None
    return {
        "song_id": item.get("hash") or "",
        "name": title,
        "artist": artist,
        "album": (item.get("albuminfo") or {}).get("name") or "",
        "platform": "kugou",
    }


async def parse_playlist(url: str) -> dict | None:
    """解析酷狗概念版歌单短链，返回统一 dict。

    返回 ``{"name", "song_count", "songs":[{song_id,name,artist,album,platform}]}``；
    不是酷狗歌单链接或解析失败返回 None（由上层决定报错文案）。
    """
    if not _is_kugou_playlist_url(url):
        return None

    async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                 trust_env=False) as client:
        # 短链先跟 302 展开
        final_url = await _resolve_kugou_short_url(client, url)
        gid = _extract_global_collection_id(final_url) or _extract_global_collection_id(url)
        if not gid:
            logger.warning(f"[kugou] 无法从链接提取 global_specialid: {final_url}")
            return None

        songs: list[dict] = []
        page = 1
        total = None
        max_pages = 200  # 防御性上限：200*20=4000 首
        while page <= max_pages:
            try:
                data = await _fetch_concept_page(client, gid, page)
            except Exception as e:
                logger.warning(f"[kugou] 歌单第 {page} 页拉取失败: {type(e).__name__}: {e}")
                break
            if data.get("error_code") not in (0, None) or data.get("status") != 1:
                logger.warning(f"[kugou] 歌单接口返回异常: {data}")
                break
            payload = data.get("data") or {}
            if total is None:
                total = int(payload.get("count") or 0)
            infos = payload.get("info") or []
            if not infos:
                break
            for item in infos:
                parsed = _parse_concept_song(item)
                if parsed:
                    songs.append(parsed)
            if len(songs) >= total:
                break
            page += 1

        if not songs:
            logger.warning(f"[kugou] 概念版歌单没解析出歌曲: gid={gid}")
            return None

        logger.info(f"[kugou] 概念版歌单解析完成: {len(songs)}/{total} 首")
        return {
            "name": "酷狗概念版歌单",
            "platform": "kugou",
            "song_count": total or len(songs),
            "songs": songs,
        }


# ══════════════════════════════════════════════════════════════════════
# 登录态 + 我的歌单（2026-12-08 新增，纯 httpx 实现，不依赖 MDA）
#
# 与上游 MakcRe/KuGouMusicApi 的签名口径一致（util/helper.js + request.js）：
#   web 签名     md5(SALT_WEB + "".join(f"{k}={v}" for k in sorted(params)) + body + SALT_WEB)
#   android 签名 同结构，SALT 换成 SALT_ANDROID
#   mid = str(int(md5(guid).hexdigest(), 16))
# 2026-12-08 实测：login-user.kugou.com/v2/qrcode 出码返回 qrcode + base64 PNG；
# 轮询 get_userinfo_qrcode 未扫时返回 status=1（签名被接受）。
# r_register_dev 免登录调用返回 status=1 / data=[]，故设备注册作为尽力增强，
# 拿不到 dfid 时用 "-"（酷狗部分接口仍可放行）。
# ══════════════════════════════════════════════════════════════════════

_SALT_WEB = "NVPh5oo715z5DIWAeQlhMDsWXXQV4hwt"
_SALT_ANDROID = "OIlwieks28dk2k092lksi2UIkp"
_APPID = 1005
_CLIENTVER = 20489
_SRCAPPID = 2919
_UA_ANDROID = "Android15-1070-11083-46-0-DiscoveryDRADProtocol-wifi"
_QRCODE_URL = "https://login-user.kugou.com/v2/qrcode"
_POLL_URL = "https://login-user.kugou.com/v2/get_userinfo_qrcode"
_GATEWAY = "https://gateway.kugou.com"

# 标准版公钥（register_dev / cloudlist p 字段用），来自上游 util/crypto.js
_RSA_PUB_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDIAG7QOELSYoIJvTFJhMpe1s/g\n"
    "bjDJX51HBNnEl5HXqTW6lQ7LC8jr9fWZTwusknp+sVGzwd40MwP6U5yDE27M/X1+\n"
    "UR4tvOGOqp94TJtQ1EPnWGWXngpeIW5GxoQGao1rmYWAu6oi1z9XkChrsUdC6DJE\n"
    "5E221wf/4WLFxwAtRQIDAQAB\n"
    "-----END PUBLIC KEY-----"
)


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _calculate_mid(s: str) -> str:
    """calculateMid：md5 十六进制串按 16 进制大整数转十进制字符串。"""
    return str(int(_md5(s), 16))


def _rand_str(length: int = 6) -> str:
    pool = string.digits + string.ascii_uppercase
    return "".join(random.choice(pool) for _ in range(length))


def _sign_web(params: dict, body: str = "") -> str:
    ps = "".join(f"{k}={params[k]}" for k in sorted(params))
    return _md5(f"{_SALT_WEB}{ps}{body}{_SALT_WEB}")


def _sign_android(params: dict, body: str = "", salt: str = _SALT_ANDROID) -> str:
    def ser(v):
        if isinstance(v, (dict, list)):
            return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        return str(v)
    ps = "".join(f"{k}={ser(params[k])}" for k in sorted(params))
    return _md5(f"{salt}{ps}{body}{salt}")


def _base_params(mid: str, dfid: str = "-") -> dict:
    return {
        "appid": _APPID,
        "clientver": _CLIENTVER,
        "clienttime": int(time.time()),
        "dfid": dfid,
        "mid": mid,
        "uuid": "-",
    }


def _new_device() -> dict:
    """生成一套设备身份（guid/mid/dfid），登录流程与读接口复用同一份。

    dfid 先置 "-"（免注册可用）；register_device() 成功时会补上真 dfid。
    """
    guid = str(_uuid.uuid4())
    return {"guid": guid, "mid": _calculate_mid(guid), "dfid": "-"}


# ── 可选的 AES-CBC / RSA 工具（仅在装了 pycryptodome 时启用设备注册）──────
def _aes_encrypt(data, key6: str) -> str:
    """playlistAesEncrypt：key=md5(key6)[0:16]、iv=md5(key6)[16:32]、CBC/PKCS7。

    返回 base64 密文（不含 iv 前缀，与上游一致）。无 pycryptodome 时抛异常。
    """
    from Crypto.Cipher import AES
    from Crypto.Util.Padding import pad
    use = (json.dumps(data, ensure_ascii=False, separators=(",", ":"))
           if isinstance(data, (dict, list)) else str(data))
    h = _md5(key6)
    cipher = AES.new(h[:16].encode(), AES.MODE_CBC, h[16:32].encode())
    ct = cipher.encrypt(pad(use.encode("utf-8"), AES.block_size))
    return base64.b64encode(ct).decode()


def _aes_decrypt_b64(b64: str, key6: str) -> str:
    from Crypto.Cipher import AES
    h = _md5(key6)
    cipher = AES.new(h[:16].encode(), AES.MODE_CBC, h[16:32].encode())
    raw = cipher.decrypt(base64.b64decode(b64))
    n = raw[-1]
    return raw[:-n].decode("utf-8", "replace")


def _rsa_encrypt_hex(obj) -> str:
    """rsaEncrypt2：RSA-PKCS1v1.5 后转大写 hex。"""
    from Crypto.Cipher import PKCS1_v1_5
    from Crypto.PublicKey import RSA
    use = (json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
           if isinstance(obj, (dict, list)) else str(obj))
    key = RSA.import_key(_RSA_PUB_PEM)
    ct = PKCS1_v1_5.new(key).encrypt(use.encode("utf-8"))
    return ct.hex().upper()


_DEV_DATA = {
    "availableRamSize": 4983533568, "availableRomSize": 48114719,
    "availableSDSize": 48114717, "basebandVer": "", "batteryLevel": 100,
    "batteryStatus": 3, "brand": "Redmi", "buildSerial": "unknown",
    "device": "marble", "imsi": "", "manufacturer": "Xiaomi",
    "accelerometer": False, "accelerometerValue": "", "gravity": False,
    "gravityValue": "", "gyroscope": False, "gyroscopeValue": "",
    "light": False, "lightValue": "", "magnetic": False, "magneticValue": "",
    "orientation": False, "orientationValue": "", "pressure": False,
    "pressureValue": "", "step_counter": False, "step_counterValue": "",
    "temperature": False, "temperatureValue": "",
}


async def register_device(dev: dict) -> str:
    """尽力注册设备拿 dfid（userservice.kugou.com/risk/v3/r_register_dev）。

    失败/没装 pycryptodome/接口返回空 data → 返回 "-"（不阻断登录流程）。
    """
    try:
        aes_key = _rand_str(6).lower()
        dev_map = dict(_DEV_DATA)
        dev_map["imei"] = dev["guid"]
        dev_map["uuid"] = dev["guid"]
        body = _aes_encrypt(dev_map, aes_key)
        p = _rsa_encrypt_hex({"aes": aes_key, "uid": 0, "token": ""})
    except Exception as e:  # noqa: BLE001
        logger.info(f"[kugou] 跳过设备注册（{type(e).__name__}: {e}），用 dfid='-'")
        return "-"

    params = _base_params(dev["mid"], dev.get("dfid", "-"))
    params.update({"part": 1, "platid": 1, "p": p})
    params["signature"] = _sign_android(params, body)
    url = "https://userservice.kugou.com/risk/v3/r_register_dev?" + urlencode(params)
    try:
        async with httpx.AsyncClient(timeout=12, trust_env=False) as c:
            r = await c.post(url, content=body.encode(), headers={
                "User-Agent": _UA_ANDROID, "Content-Type": "application/json",
                "dfid": params["dfid"], "clienttime": str(params["clienttime"]),
                "mid": dev["mid"]})
            raw = r.content
            dfid = ""
            try:
                j = json.loads(raw.decode("utf-8", "replace"))
                if j.get("status") == 1 and isinstance(j.get("data"), dict):
                    dfid = j["data"].get("dfid", "") or ""
            except Exception:  # noqa: BLE001
                # 二进制 AES 响应：base64 后按同一 key 解密
                try:
                    j2 = json.loads(_aes_decrypt_b64(
                        base64.b64encode(raw).decode(), aes_key))
                    if isinstance(j2.get("data"), dict):
                        dfid = j2["data"].get("dfid", "") or ""
                except Exception:  # noqa: BLE001
                    dfid = ""
            if dfid:
                dev["dfid"] = dfid
                logger.info(f"[kugou] 设备注册成功 dfid={dfid[:12]}...")
                return dfid
    except Exception as e:  # noqa: BLE001
        logger.info(f"[kugou] 设备注册请求失败（用 dfid='-'）: {type(e).__name__}: {e}")
    return "-"


# ── 扫码登录：出码 + 轮询 ──────────────────────────────────────────
# 普通版（appid=1005）与概念版（appid=3116）VIP 不互通，各自出码：
# 用哪个 App 扫的码，token 就归哪个渠道。
def _login_appid(channel: object) -> int:
    return _CONCEPT_APPID if str(channel or "").lower() == "concept" else _APPID


async def fetch_login_qrcode(dev: dict, channel: str = "standard") -> dict | None:
    """取登录二维码。返回 {"key","qr_png_base64"}；失败返回 None。"""
    login_appid = _login_appid(channel)
    params = _base_params(dev["mid"], dev.get("dfid", "-"))
    params.update({
        "appid": 1001, "plat": 4, "type": 1, "srcappid": _SRCAPPID,
        "qrcode_txt": f"https://h5.kugou.com/apps/loginQRCode/html/index.html?appid={login_appid}&",
    })
    params["signature"] = _sign_web(params)
    url = _QRCODE_URL + "?" + urlencode(params)
    try:
        async with httpx.AsyncClient(timeout=12, trust_env=False) as c:
            r = await c.get(url, headers={"User-Agent": _UA_ANDROID,
                                          "Referer": "https://www.kugou.com/"})
            data = r.json()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[kugou] 出码失败: {type(e).__name__}: {e}")
        return None
    d = data.get("data") or {}
    key = d.get("qrcode") or ""
    if data.get("status") != 1 or not key:
        logger.warning(f"[kugou] 出码接口异常: {str(data)[:200]}")
        return None
    return {"key": key, "qr_png_base64": d.get("qrcode_img", "")}


def qr_scan_target(key: str, channel: str = "standard") -> str:
    """二维码内容 URL（接口给的 base64 图即编码此链接，留作兜底/说明）。"""
    return (f"https://h5.kugou.com/apps/loginQRCode/html/index.html"
            f"?appid={_login_appid(channel)}&qrcode={key}")


async def poll_login_qrcode(dev: dict, key: str, channel: str = "standard") -> dict:
    """轮询扫码状态。返回 {"status":0/1/2/4,"token","userid","message"}。

    status 语义（实测对齐上游）：0=二维码过期 1=等待扫码 2=待确认 4=登录成功。
    """
    params = _base_params(dev["mid"], dev.get("dfid", "-"))
    params.update({"appid": _login_appid(channel), "plat": 4, "srcappid": _SRCAPPID,
                   "qrcode": key, "dev": ""})
    params["signature"] = _sign_web(params)
    url = _POLL_URL + "?" + urlencode(params)
    msgs = {0: "二维码已过期", 1: "等待扫码", 2: "已扫码，请在手机上确认", 4: "登录成功"}
    try:
        async with httpx.AsyncClient(timeout=12, trust_env=False) as c:
            r = await c.get(url, headers={"User-Agent": _UA_ANDROID})
            data = r.json()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[kugou] 轮询失败: {type(e).__name__}: {e}")
        return {"status": 1, "message": "轮询出错，继续等待"}
    d = data.get("data") or {}
    st = d.get("status")
    try:
        st = int(st)
    except (TypeError, ValueError):
        st = 1
    out = {"status": st, "message": msgs.get(st, "等待扫码")}
    if st == 4:
        out["token"] = d.get("token", "")
        out["userid"] = str(d.get("userid") or "")
    return out


# ── 我的歌单：列表 + 曲目（需登录态 token/userid）────────────────────
async def _android_post(dev: dict, path: str, x_router: str,
                        body_map: dict, token: str, userid: str,
                        extra_params: dict | None = None,
                        channel: str | None = None) -> dict | None:
    """向 gateway.kugou.com 发一个带 android 签名、x-router 路由的 POST。

    body 参与签名（JSON.stringify 后原样发送），返回解析后的 JSON；失败 None。
    channel="concept" 时改用概念版（appid=3116 / clientver=11430 / 概念版签名盐），
    因为扫码登录现在走概念版渠道，token 对应的是概念版身份。
    """
    body = json.dumps(body_map, ensure_ascii=False, separators=(",", ":"))
    params = _base_params(dev["mid"], dev.get("dfid", "-"))
    if channel == "concept":
        params.update({"appid": str(_CONCEPT_APPID), "clientver": "11430"})
        sign_salt = _SALT_CONCEPT
    else:
        sign_salt = _SALT_ANDROID
    params.update({"token": token, "userid": userid, "plat": 1})
    if extra_params:
        params.update(extra_params)
    params["signature"] = _sign_android(params, body, salt=sign_salt)
    url = _GATEWAY + path + "?" + urlencode(params)
    try:
        async with httpx.AsyncClient(timeout=15, trust_env=False) as c:
            r = await c.post(url, content=body.encode("utf-8"), headers={
                "User-Agent": _UA_ANDROID, "Content-Type": "application/json",
                "x-router": x_router, "dfid": params["dfid"],
                "clienttime": str(params["clienttime"]), "mid": dev["mid"]})
            return r.json()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[kugou] {path} 请求失败: {type(e).__name__}: {e}")
        return None


def _extract_songs(rows: list) -> list[dict]:
    """把 get_other_list_file_nofilt 的 data.songs[] 转成统一 dict 列表。

    实测（2026-12-08 真实账号）：
      name      = 「歌手，歌手 - 歌名」（多歌手用中文逗号连接）
      singerinfo = [{name, ...}]            # 取歌手名优先用它
      timelen   = 毫秒（duration 字段是 None，别用）
      hash      = 歌曲 id；albuminfo.name = 专辑名
    """
    songs = []
    for row in rows or []:
        raw = (row.get("name") or "").strip()
        if " - " in raw:
            head, title = raw.split(" - ", 1)
        else:
            head, title = "", raw
        title = title.strip()
        artist = "/".join(
            s.get("name", "").strip() for s in (row.get("singerinfo") or [])
            if isinstance(s, dict) and s.get("name", "").strip())
        if not artist and head:
            artist = head.strip()
        if not title:
            continue
        album_info = row.get("albuminfo")
        album = (album_info.get("name", "") if isinstance(album_info, dict)
                 else (row.get("album_name") or ""))
        # timelen 实测是毫秒（205818 ≈ 3:26），别当秒再乘 1000
        dur = int(row.get("timelen") or 0) or int(row.get("duration") or 0) * 1000
        songs.append({
            "id": str(row.get("hash") or ""),
            "title": title,
            "artist": artist,
            "album": album,
            "duration_ms": dur,
            "platform": "kugou",
        })
    return songs


async def get_account_playlists(dev: dict, token: str, userid: str,
                                with_tracks: bool = True) -> dict:
    """拉「我的歌单」（自建 + 收藏）并展开曲目。返回与 netease 同步脚本同构的 payload。

    实测 get_all_list 返回 data.info[]，每项字段：
      global_collection_id（拉曲目要的 id）、name、count、pic、is_def
      is_def=1「默认收藏」、is_def=2「喜欢的」，其余为自建/收藏歌单。
    """
    playlists: list[dict] = []
    page = 1
    pagesize = 50
    # 扫码登录现在走概念版渠道，token 属于概念版身份；优先用概念版参数，
    # 失败再回落标准版（老 STANDARD token 继续可用）。通道一旦命中就固定。
    channels = _playlist_channels()
    channel: str | None = None
    last_err = None
    while True:
        body = {"userid": userid, "token": token, "total_ver": 979,
                "type": 2, "page": page, "pagesize": pagesize}
        if page == 1:
            data = None
            for ch in channels:
                try:
                    got = await _android_post(dev, "/v7/get_all_list",
                                              "cloudlist.service.kugou.com",
                                              body, token, userid, channel=ch)
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[kugou] get_all_list({ch}) 异常: {type(e).__name__}: {e}")
                    got = None
                if got and got.get("error_code") in (0, None):
                    data, channel = got, ch
                    break
                last_err = got if got is not None else last_err
        else:
            data = await _android_post(dev, "/v7/get_all_list",
                                       "cloudlist.service.kugou.com", body, token, userid,
                                       channel=channel)
        if not data or data.get("error_code") not in (0, None):
            if page == 1:
                ec = (data or last_err or {}).get("error_code")
                logger.warning(f"[kugou] get_all_list 首页失败: {str(data or last_err)[:200]}")
                if ec in (20001, 20017, 20018, 20028):
                    return {"success": False, "error_code": "expired",
                            "error": "酷狗登录态失效或被风控，请重新扫码登录。"}
                return {"success": False, "error_code": "list_failed",
                        "error": f"读取酷狗歌单失败: {str(data or last_err)[:160]}"}
            break
        d = data.get("data") or {}
        rows = d.get("info") or []
        if not rows:
            break
        for row in rows:
            name = row.get("name") or ""
            is_def = row.get("is_def")
            playlists.append({
                "id": str(row.get("global_collection_id") or ""),
                "name": name,
                "track_count": int(row.get("count") or 0),
                "creator": row.get("list_create_username") or "",
                "cover": row.get("pic") or "",
                "listid": row.get("listid"),
                "subscribed": False,
                # 「喜欢的」/「默认收藏」= 红心收藏；也兜名字含 喜欢/收藏
                "liked": bool(is_def in (1, 2) or "喜欢" in name or "收藏" in name),
            })
        if len(rows) < pagesize:
            break
        page += 1
        if page > 100:  # 防御
            break

    if with_tracks:
        for entry in playlists:
            try:
                songs = await _fetch_playlist_tracks(dev, token, userid, entry["id"],
                                                     channel=channel)
                entry["songs"] = songs
                if not entry.get("track_count"):
                    entry["track_count"] = len(songs)
            except Exception as e:  # noqa: BLE001
                entry["error"] = f"{type(e).__name__}: {e}"

    return {"success": True, "provider": "kugou",
            "nickname": "", "userid": userid,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "playlists": playlists, "total": len(playlists)}


async def _fetch_playlist_tracks(dev: dict, token: str, userid: str,
                                collection_id: str,
                                channel: str | None = None) -> list[dict]:
    """展开一个酷狗歌单的全部曲目（pubsongs/v2/get_other_list_file_nofilt）。

    实测：曲目在 data.songs[]，data.count 是总数；翻页用 begin_idx 递增。
    channel 与 get_account_playlists 保持一致（概念版/标准版参数）。
    """
    songs: list[dict] = []
    begin = 0
    pagesize = 50
    total = None
    while True:
        params = _base_params(dev["mid"], dev.get("dfid", "-"))
        if channel == "concept":
            params.update({"appid": str(_CONCEPT_APPID), "clientver": "11430"})
            sign_salt = _SALT_CONCEPT
        else:
            sign_salt = _SALT_ANDROID
        params.update({
            "area_code": 1, "begin_idx": begin, "plat": 1, "type": 1,
            "mode": 1, "personal_switch": 1, "pagesize": pagesize,
            "global_collection_id": collection_id,
            "token": token, "userid": userid,
        })
        params["signature"] = _sign_android(params, "", salt=sign_salt)
        url = (_GATEWAY + "/pubsongs/v2/get_other_list_file_nofilt?" + urlencode(params))
        try:
            async with httpx.AsyncClient(timeout=15, trust_env=False) as c:
                r = await c.get(url, headers={
                    "User-Agent": _UA_ANDROID, "dfid": params["dfid"],
                    "clienttime": str(params["clienttime"]), "mid": dev["mid"]})
                data = r.json()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[kugou] 展开歌单 {collection_id} 失败: {type(e).__name__}: {e}")
            break
        if data.get("error_code") not in (0, None) or data.get("status") != 1:
            break
        d = data.get("data") or {}
        if total is None:
            total = int(d.get("count") or 0)
        rows = d.get("songs") or []
        if not rows:
            break
        songs.extend(_extract_songs(rows))
        if total and len(songs) >= total:
            break
        begin += pagesize
        if begin > 5000:  # 防御上限
            break
    return songs
