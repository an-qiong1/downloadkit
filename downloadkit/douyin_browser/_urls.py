"""抖音链接解析：sec_uid / aweme_id 提取与短链解析。"""
import asyncio
import re
import urllib.parse
from typing import Optional

from ._util import RateLimited, looks_like_captcha, _SHORT_URL_CACHE, logger

def extract_sec_uid(url: str) -> Optional[str]:
    """
    从抖音链接中提取创作者稳定 ID (sec_uid)

    支持的链接格式：
      · https://www.douyin.com/user/MS4wLjABAAAA...
      · https://www.douyin.com/share/user/MS4wLjABAAAA...
      · https://www.iesdouyin.com/share/user/MS4wLjABAAAA...
      · https://v.douyin.com/XXXX/  （短链，无法直接解析，需先跳转）
      · 含 sec_user_id= / sec_uid= 参数的分享链接

    Args:
        url: 抖音链接

    Returns:
        sec_uid，提取失败返回 None
    """
    if not url:
        return None

    # URL 参数优先：短链跳转后的 URL 往往同时带路径和参数，
    # 参数最可靠
    for pat in (
        r"[?&]sec_?user_?id=([A-Za-z0-9_\-]{20,})",
        r"[?&]sec_uid=([A-Za-z0-9_\-]{20,})",
    ):
        m = re.search(pat, url)
        if m:
            return m.group(1)

    # 路径形式：/user/<sec_uid> 和 /share/user/<sec_uid>
    # （兼容 www.douyin.com 与 www.iesdouyin.com）
    m = re.search(r"douyin\.com/(?:share/)?user/([A-Za-z0-9_\-]{20,})", url)
    if m:
        return m.group(1)

    return None


def extract_aweme_id(url_or_text: str) -> Optional[str]:
    """
    从链接或分享文案中提取作品 ID

    支持：
      · https://www.douyin.com/video/7689023840848006451
      · https://v.douyin.com/XXXX/  （短链，需先跳转）
      · 整段分享文案（含链接）

    Args:
        url_or_text: 链接或分享文案

    Returns:
        aweme_id，提取失败返回 None
    """
    if not url_or_text:
        return None

    m = re.search(r"/video/(\d{15,25})", url_or_text)
    if m:
        return m.group(1)

    m = re.search(r"[?&]modal_id=(\d{15,25})", url_or_text)
    if m:
        return m.group(1)

    m = re.search(r"\b(7\d{18})\b", url_or_text)
    if m:
        return m.group(1)

    return None


async def resolve_short_url(
    url: str,
    retries: int = 3,
    browser: Optional["DouyinBrowser"] = None,
) -> str:
    """
    解析抖音短链，返回最终 URL

    用 httpx 跟随跳转即可，不需要浏览器。
    实测 7/7 短链解析成功（见验证报告 2.1）。

    ⚠️ 已知限制：v.douyin.com 短链域名有严格限流。
    实测约 1 分钟内只放行 1~2 次请求，超出会 ConnectError
    （注意是连接层被拒，不是 HTTP 4xx/5xx）。

    对策：
      1. 进程内缓存已解析结果（短链内容不变，可长期缓存）
      2. httpx 带指数退避重试
      3. 回退到浏览器跳转

    生产环境的正确做法是：用户添加订阅/下载任务时解析一次并入库，
    之后都用完整 URL，不再重复请求短链域名。

    Args:
        url: 短链，如 https://v.douyin.com/XXXX/
        retries: httpx 重试次数
        browser: 可选的浏览器实例，用于回退方案

    Returns:
        最终 URL；全部失败时返回原 url
    """
    import httpx

    # 入口规整：调用方可能传进整段分享文案，或没带 scheme 的裸链接。
    # httpx 对无 scheme 的输入不会在 build_request 时报错，而是拼出一个
    # 相对路径，直到 send 时才抛 UnsupportedProtocol —— 于是白跑满 retries
    # 次指数退避（2s+4s），再走一次注定失败的浏览器回退，最后返回原文，
    # 调用方只能拿到一句「没找到创作者 ID」的误导性报错。
    raw = (url or "").strip()
    if raw and not raw.startswith(("http://", "https://")):
        m = re.search(
            r"[a-z0-9.-]*douyin\.com/[^\s一-鿿，。！？、）)]+",
            raw,
            re.IGNORECASE,
        )
        raw = "https://" + m.group(0) if m else ""
    if not raw or "v.douyin.com" not in raw:
        return url
    url = raw

    # 1) 缓存命中
    cached = _SHORT_URL_CACHE.get(url)
    if cached:
        logger.debug(f"短链缓存命中: {url}")
        return cached

    def _useless_landing(final: str) -> bool:
        """落到裸首页 = 被风控拦了，不是创作者主页。

        v.douyin.com 风控时会把无 JS/无 cookie 的请求直接重定向到
        www.douyin.com/ —— 跳是跳了，但提不出 sec_uid。这种结果
        一旦写进缓存，整个进程都拿首页去提 ID，怎么提都是
        「短链跳转后没找到创作者 ID」。2026-09-27 用户实测：
        预览刚成功、紧接着订阅就 400，坏落地/坏缓存就是元凶。
        """
        try:
            return urllib.parse.urlparse(final).path in ("", "/")
        except Exception:
            return True

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    }

    for attempt in range(1, retries + 1):
        try:
            async with httpx.AsyncClient(
                timeout=30, follow_redirects=True, headers=headers
            ) as client:
                resp = await client.get(url)
                final = str(resp.url)
                if final.rstrip("/") == url.rstrip("/"):
                    raise RuntimeError("短链未跳转")
                if _useless_landing(final):
                    # 落到裸首页 = 确定性拦截（验证码/风控降级），不是
                    # 瞬时网络错：重试只会白白消耗 v.douyin.com 的限流
                    # 额度、加重风控，直接 break 去浏览器回退（带 cookie）
                    logger.info(f"短链被拦到首页（疑似风控），转浏览器回退: {final[:80]}")
                    break
                _SHORT_URL_CACHE[url] = final
                logger.info(f"短链解析: {url} -> {final[:80]}")
                return final
        except Exception as e:
            if attempt < retries:
                delay = 2 ** attempt
                logger.debug(
                    f"短链解析失败({attempt}/{retries}) {url}: {e}，{delay}s 后重试"
                )
                await asyncio.sleep(delay)
            else:
                logger.warning(f"短链解析失败({retries}次) {url}: {e}")

    # 回退：让浏览器去跳转
    if browser is not None:
        try:
            await browser.start()
            page = await browser._get_page(reuse=False)
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                final = page.url
                if _useless_landing(final):
                    # 落首页先看是不是验证码中间页 —— 两种情况处置完全不同：
                    # 验证码要按风控语义上报（RateLimited 穿透出去，调用方
                    # 退避，继续请求只会让风控更严）；普通落首页按链接无效
                    # 处理（不缓存坏结果，返回原文让调用方引导贴主页链接）。
                    try:
                        title = (await page.title() or "").strip()
                    except Exception:
                        title = ""
                    if looks_like_captcha(title, final):
                        raise RateLimited(
                            f"短链触发抖音风控验证：{title or final[:80]}"
                        )
                    raise RuntimeError(f"浏览器回退也落到首页: {final[:80]}")
                _SHORT_URL_CACHE[url] = final
                logger.info(f"短链解析(浏览器回退): {url} -> {final[:80]}")
                return final
            finally:
                await page.close()
        except RateLimited:
            raise
        except Exception as e:
            logger.warning(f"短链浏览器回退失败 {url}: {e}")

    return url


async def parse_creator_url(
    url: str,
    browser: Optional["DouyinBrowser"] = None,
) -> Optional[str]:
    """
    解析任意抖音链接，返回 sec_uid

    会自动处理短链。

    Args:
        url: 创作者主页链接或分享文案
        browser: 可选浏览器实例，短链限流时作为回退

    Returns:
        sec_uid；失败返回 None
    """
    sec = extract_sec_uid(url)
    if sec:
        return sec

    # 尝试从短链跳转结果中提取
    m = re.search(r"https?://[^\s]*douyin\.com/[^\s]*", url)
    if m:
        final = await resolve_short_url(m.group(0), browser=browser)
        return extract_sec_uid(final)

    return None


async def parse_video_url(
    url_or_text: str,
    browser: Optional["DouyinBrowser"] = None,
) -> Optional[str]:
    """
    解析任意抖音链接或分享文案，返回 aweme_id

    会自动处理短链。

    Args:
        url_or_text: 视频链接或整段分享文案
        browser: 可选浏览器实例，短链限流时作为回退

    Returns:
        aweme_id；失败返回 None
    """
    aid = extract_aweme_id(url_or_text)
    if aid:
        return aid

    m = re.search(r"https?://[^\s]*douyin\.com/[^\s]*", url_or_text)
    if m:
        final = await resolve_short_url(m.group(0), browser=browser)
        return extract_aweme_id(final)

    return None
