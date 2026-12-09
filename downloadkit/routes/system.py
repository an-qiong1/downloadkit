"""系统自检路由（/api/system/*）。

从 server.py 拆出：浏览器内核预检、音乐源引擎健康自查。
"""
from fastapi import APIRouter, Query

router = APIRouter()


@router.get("/api/system/browser-status")
async def system_browser_status():
    """预检抖音浏览器内核（Edge / Playwright Chromium）是否就位。

    前端在抖音页加载时调一次，缺内核就弹提示，而不是闷头卡半分钟才报错。
    """
    from downloadkit.douyin_browser import check_browser_available
    available, detail = check_browser_available()
    return {"available": available, "detail": detail}


@router.get("/api/system/engines")
async def system_engines(keyword: str = Query("稻香")):
    """引擎健康自查：并发探一次「搜索能不能搜到 / 下载源能不能拿到直链」。

    为什么需要它：各音乐源随时可能改接口或下线（2026-10-19 实测
    itzo 域名已解析不了、migu 返回 HTML、QQ 音乐旧端点 500），而这类
    失效在界面上只表现为「搜不到歌」「下载失败」，看不出是哪个源坏了。
    这个端点把每个源的实际响应摊开，一分钟就能定位。

    注意：会真的发起网络请求（约 5-15 秒），不要放在页面加载时调用。
    """
    import asyncio as _asyncio

    result: dict = {"keyword": keyword, "search": {}, "download": {}}

    # 搜索层
    from downloadkit.platforms import PLATFORMS

    async def _probe_search(p):
        try:
            songs = await _asyncio.wait_for(p.search(keyword, 3), timeout=20)
            return {"ok": True, "count": len(songs),
                    "sample": (f"{songs[0].title} - {songs[0].artist}" if songs else "")}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    pairs = await _asyncio.gather(*[_probe_search(p) for p in PLATFORMS],
                                  return_exceptions=True)
    for p, r in zip(PLATFORMS, pairs):
        result["search"][p.name] = (r if isinstance(r, dict)
                                    else {"ok": False, "error": str(r)})

    # 下载源（只探「能否拿到直链」，不真下文件）
    from downloadkit.platforms import gequbao, kuwo, kugou, soda

    async def _probe_dl(fn):
        try:
            url = await _asyncio.wait_for(fn(keyword, ""), timeout=25)
            return {"ok": bool(url), "url": (url or "")[:80]}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    dl_pairs = await _asyncio.gather(
        *[_probe_dl(fn) for fn in (
            gequbao.search_and_get_url, kuwo.search_and_get_url,
            kugou.search_and_get_url, soda.search_and_get_url)],
        return_exceptions=True)
    for name, r in zip(("gequbao", "kuwo", "kugou", "soda"), dl_pairs):
        result["download"][name] = (r if isinstance(r, dict)
                                    else {"ok": False, "error": str(r)})

    return result
