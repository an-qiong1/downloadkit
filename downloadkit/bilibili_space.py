# -*- coding: utf-8 -*-
"""B站创作者空间采集（订阅功能用）。

职责：
  1. 从 space.bilibili.com/{mid} / b23.tv 链接里提取 UP 主 mid
  2. 拉作者资料（昵称 / 头像）—— /x/web-interface/card 免登录免签名
  3. 拉最近投稿列表 —— /x/space/wbi/arc/search 需要 WBI 签名（w_rid）

WBI 签名说明（2026-12 实测可用）：
  B站 2023 起对 space 接口强制 wbi 签名：把 img_key/sub_key 混成
  mixin_key，对查询串（附加 wts）重排后 md5 出 w_rid。密钥从
  /x/web-interface/nav 的 wbi_img 拿，缓存 1 小时（官方轮换很慢）。

  排序键：作品用 pubdate（发布时间戳）当单调递增的数值排序键，
  bvid 本身不是数字，不能直接进订阅的水位线比较（见 subscription.py）。

边界：
  · 未登录也能看公开投稿列表；登录 cookie（若有）会带上提额度。
  · 全部走 httpx 异步，失败抛 BilibiliSpaceError（消息直接给用户看）。
"""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from typing import Optional
from urllib.parse import urlencode

import httpx

from .logger import get_logger

logger = get_logger("bilibili-space")

_API = "https://api.bilibili.com"

# WBI mixin 表（官方前端混淆表的固定顺序，别手改）
_MIXIN_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

_wbi_cache: dict = {"keys": None, "ts": 0.0}
_WBI_TTL = 3600.0


class BilibiliSpaceError(Exception):
    """B站空间采集失败（文案直接展示给用户）。"""


@dataclass
class BilibiliWork:
    """一条投稿：bvid 是作品 ID，pubdate 是排序键。"""
    bvid: str
    title: str = ""
    pubdate: int = 0          # 发布时间戳（秒），订阅排序键
    author: str = ""


@dataclass
class BilibiliCreator:
    mid: str
    nickname: str = ""
    avatar: str = ""
    video_ids: list[str] = field(default_factory=list)   # bvid 列表，新→旧
    works: list[BilibiliWork] = field(default_factory=list)


def extract_mid(text: str) -> Optional[str]:
    """从 space.bilibili.com/{mid} / space.bilibili.com/{mid}/... 提取 mid。

    也接受裸 mid（纯数字，4~12 位）。b23.tv 短链不在本函数处理
    （短链要发请求跳转，走 resolve_short）。
    """
    text = (text or "").strip()
    if not text:
        return None
    m = re.search(r"(?:space\.bilibili\.com|bilibili\.com/space)/(\d{4,12})",
                  text, re.IGNORECASE)
    if m:
        return m.group(1)
    if re.fullmatch(r"\d{4,12}", text):
        return text
    return None


def _headers() -> dict:
    """带 B站 cookie（若有）的请求头。cookie 从登录配置读，读不到就不带。"""
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/131.0.0.0 Safari/537.36"),
        "Referer": "https://space.bilibili.com/",
        "Accept": "application/json",
    }
    try:
        from .bilibili import get_headers_with_cookie
        cookie = get_headers_with_cookie().get("Cookie", "")
        if cookie:
            headers["Cookie"] = cookie
    except Exception:
        pass
    return headers


def _mixin_key(img_key: str, sub_key: str) -> str:
    raw = img_key + sub_key
    return "".join(raw[i] for i in _MIXIN_TAB if i < len(raw))[:32]


def _wbi_keys(client: "httpx.Client") -> tuple[str, str]:
    """拿（缓存的）img_key / sub_key。client 需已带 buvid cookie。"""
    now = time.time()
    if _wbi_cache["keys"] and now - _wbi_cache["ts"] < _WBI_TTL:
        return _wbi_cache["keys"]
    r = client.get(f"{_API}/x/web-interface/nav")
    data = r.json()
    wbi = (data.get("data") or {}).get("wbi_img") or {}
    img = (wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
    sub = (wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
    if not img or not sub:
        raise BilibiliSpaceError("B站 WBI 密钥拉取失败（接口返回异常）")
    _wbi_cache["keys"] = (img, sub)
    _wbi_cache["ts"] = now
    return img, sub


def _sign_params(params: dict, client: "httpx.Client") -> dict:
    """给查询参数加 wbi 签名（wts + w_rid）。"""
    img, sub = _wbi_keys(client)
    mixin = _mixin_key(img, sub)
    signed = dict(params)
    signed["wts"] = int(time.time())
    # 官方要求按 key 排序后过滤掉 !'()* 这几个字符再 md5
    query = urlencode({k: str(v).replace("!", "").replace("'", "")
                       .replace("(", "").replace(")", "").replace("*", "")
                       for k, v in sorted(signed.items())})
    w_rid = hashlib.md5((query + mixin).encode()).hexdigest()
    signed["w_rid"] = w_rid
    return signed


def _data(resp_json: dict, what: str) -> dict:
    code = resp_json.get("code")
    if code != 0:
        msg = resp_json.get("message") or str(code)
        if code == -412:
            raise BilibiliSpaceError(f"B站触发风控（-412），稍后再试。{msg}")
        raise BilibiliSpaceError(f"B站接口返回异常：{what}（{msg}）")
    return resp_json.get("data") or {}


async def fetch_creator(mid: str, max_scrolls: int = 3) -> BilibiliCreator:
    """抓 UP 主资料 + 最近投稿（订阅检查用）。

    Args:
        mid: UP 主的 mid
        max_scrolls: 兼容抖音签名的参数；B站一次请求翻一页，
            这里当「翻几页」用（每页 30 条）
    """
    mid = (mid or "").strip()
    if not mid:
        raise BilibiliSpaceError("mid 不能为空")
    creator = BilibiliCreator(mid=mid)

    def _fetch() -> None:
        with httpx.Client(timeout=20, headers=_headers(),
                          follow_redirects=True) as client:
            # 0) 先摸一次主站拿 buvid3 等 cookie：wbi 接口没 cookie
            #    会回「风控校验失败」（实测），密钥和列表必须同一会话
            client.get("https://www.bilibili.com/")

            # 1) 作者资料：card 接口免签名
            card = _data(client.get(
                f"{_API}/x/web-interface/card",
                params={"mid": mid, "photo": "false"},
            ).json(), "作者资料")
            info = card.get("card") or {}
            creator.nickname = info.get("name") or ""
            creator.avatar = info.get("face") or ""
            if not creator.nickname:
                raise BilibiliSpaceError(f"没找到 UP 主（mid={mid}），"
                                         "请确认 space.bilibili.com 链接")

            # 2) 最近投稿：wbi 签名，翻页（密钥取自同一 client，cookie 一致）
            pages = max(1, min(int(max_scrolls or 1), 3))
            seen_bvids: set[str] = set()
            for pn in range(1, pages + 1):
                signed = _sign_params({
                    "mid": mid, "ps": 30, "pn": pn, "order": "pubdate",
                }, client)
                resp = client.get(f"{_API}/x/space/wbi/arc/search",
                                  params=signed)
                data = _data(resp.json(), "投稿列表")
                vlist = ((data.get("list") or {}).get("vlist")) or []
                if not vlist:
                    break
                for v in vlist:
                    bvid = v.get("bvid") or ""
                    if not bvid or bvid in seen_bvids:
                        continue
                    seen_bvids.add(bvid)
                    work = BilibiliWork(
                        bvid=bvid,
                        title=v.get("title") or "",
                        pubdate=int(v.get("created") or 0),
                        author=creator.nickname,
                    )
                    creator.works.append(work)
                # 接口按 pubdate 降序返回；一页 30 条对「查新」足够，
                # 没翻满也不必强求（订阅语义是「订阅之后的新作品」）

    # httpx 异步上下文里跑同步客户端会阻塞事件循环，
    # 但阻塞时间 < 2s（两三个 JSON 接口），比维护另一套 async client 简单；
    # 真出现卡顿再换 AsyncClient。
    import anyio
    await anyio.to_thread.run_sync(_fetch)
    creator.video_ids = [w.bvid for w in creator.works]
    return creator


async def resolve_mid_from_short(text: str) -> Optional[str]:
    """b23.tv 短链跳转解析出 mid（不走浏览器，纯 http）。"""
    text = (text or "").strip()
    m = re.search(r"(?:https?://)?b23\.tv/[A-Za-z0-9]+", text, re.IGNORECASE)
    if not m:
        return None
    url = m.group(0)
    if not url.startswith("http"):
        url = "https://" + url

    def _fetch() -> Optional[str]:
        with httpx.Client(timeout=20, headers=_headers(),
                          follow_redirects=False) as client:
            resp = client.get(url)
            final = str(resp.headers.get("location") or resp.url)
        return extract_mid(final)

    import anyio
    return await anyio.to_thread.run_sync(_fetch)
