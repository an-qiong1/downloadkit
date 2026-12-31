"""账号歌单试听 / 差集 / 批量下载 / 歌单隐藏路由。

从 server.py 拆出：/api/music/preview*、/api/account/*、/api/kugou|netease/playlists*、
/api/playlists/hidden。私有状态 _preview_cache 随本模块迁移。
URL 永远后端解析，前端只交歌名/歌手/平台（防 SSRF）。
"""
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.background import BackgroundTask
from pydantic import BaseModel

import time
import uuid
import logging

import httpx

from downloadkit.download_queue import download_queue
from downloadkit.utils import get_download_subdir, load_config, save_config
from downloadkit.routes._state import _downloads

logger = logging.getLogger(__name__)

router = APIRouter()


class PreviewRequest(BaseModel):
    """试听/下载单曲的最小曲目信息（账号歌单接口返回的那几个字段）。"""
    title: str
    artist: str = ""
    album: str = ""
    platform: str = ""
    song_id: str = ""
    duration: int = 0   # 秒，给试听判据当基准用


# ------------------------------------------------------------------
# 音乐试听（账号歌单里的单曲预览）
# ------------------------------------------------------------------
# 为什么走 token 而不是让前端直接传 URL：
#   1. 安全 —— 复用 /api/media/proxy 那套「客户端给任意 URL」形态等于新开
#      一个 SSRF 面。这里前端只交「歌名/歌手/平台」，URL 由后端解析，
#      只有我们自己解析出来的地址才会被回源。
#   2. 性能 —— 解析一条直链要 1~25 秒（多个源串行试），而 <audio> 拖进度条
#      每跳都发一次 Range 请求。不缓存的话拖一下进度条就重解一次。
#      token 把解析结果与一段 TTL 绑住，拖动只回源、不再解析。
#   3. 直链本身带签名/时效（酷狗 trackercdn、酷我 kw-er 的 hash 段都会过期），
#      暴露给前端没意义，过期了重新申请 token 即可。

_PREVIEW_TTL = 1800          # token 有效期（秒）；直链普遍 30 分钟量级
_PREVIEW_MAX = 64            # 同时缓存的 token 数上限（防长跑泄漏）
_preview_cache: dict[str, dict] = {}


def _preview_prune() -> None:
    """丢掉过期 token，并在超量时按最旧先丢。"""
    now = time.time()
    for k in [k for k, v in _preview_cache.items() if v["exp"] < now]:
        _preview_cache.pop(k, None)
    if len(_preview_cache) > _PREVIEW_MAX:
        for k in sorted(_preview_cache, key=lambda x: _preview_cache[x]["exp"])[:
                len(_preview_cache) - _PREVIEW_MAX]:
            _preview_cache.pop(k, None)


@router.post("/api/music/preview")
async def api_music_preview(req: PreviewRequest):
    """解析一条可试听的音频直链，返回回源用的 token（不落盘、不下载）。

    与下载链同一批源、同一优先级，但只解析不下载；解析不到（需付费/无版权/
    全部源失败）返回 404，前端据此提示「这首暂时不能试听」。
    """
    from downloadkit.platforms.base import SongInfo
    from downloadkit.downloader import resolve_play_url

    _preview_prune()
    song = SongInfo(title=req.title, artist=req.artist,
                    platform=req.platform, song_id=req.song_id,
                    duration=int(req.duration or 0))
    try:
        got = await resolve_play_url(song)
    except Exception as e:
        raise HTTPException(500, f"解析试听地址失败：{e}")
    if not got:
        raise HTTPException(404, "没有可用的试听地址（可能是付费曲或源全挂）")
    url, label = got
    token = uuid.uuid4().hex
    _preview_cache[token] = {"url": url, "exp": time.time() + _PREVIEW_TTL,
                             "source": label,
                             "title": f"{req.title} - {req.artist}"}
    return {"ok": True, "token": token, "source": label,
            "expires_in": _PREVIEW_TTL,
            "src": f"/api/music/preview/{token}"}


@router.get("/api/music/preview/{token}")
async def api_music_preview_stream(token: str, request: Request):
    """按 token 回源透传音频（支持 Range，供 <audio> 拖动进度条）。

    必须原样透传 Range / 206 / Content-Range / Content-Length，否则浏览器
    拖动进度条会整段重下（与 /api/media/proxy 同一套教训）。
    """
    rec = _preview_cache.get(token)
    if not rec or rec["exp"] < time.time():
        raise HTTPException(404, "试听地址已过期，请重新点一次播放")

    # 音乐 CDN 的鉴权头按域名给（与 downloader._stream_download 同口径）
    url = rec["url"]
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                             "AppleWebKit/537.36 (KHTML, like Gecko) "
                             "Chrome/120.0.0.0 Safari/537.36"}
    low = url.lower()
    if "163.com" in low:
        headers["Referer"] = "https://music.163.com/"
    elif "kuwo" in low:
        headers["Referer"] = "https://www.kuwo.cn/"
    elif "kugou" in low:
        headers["Referer"] = "https://www.kugou.com/"

    rng = request.headers.get("range")
    if rng:
        headers["Range"] = rng

    # client 不能在 async with 里随 return 关闭：StreamingResponse 的 body
    # 是惰性读的，届时连接早被 aclose 掉 → 播不出声（media_proxy 同教训）。
    client = httpx.AsyncClient(timeout=120, follow_redirects=True, headers=headers)
    try:
        resp = await client.send(client.build_request("GET", url), stream=True)
    except httpx.TimeoutException:
        await client.aclose()
        raise HTTPException(504, "源站响应超时")
    except Exception as e:
        await client.aclose()
        raise HTTPException(502, f"回源失败: {type(e).__name__}")

    # 内容型白名单：只放行 audio，其余按附件回传（与 media_proxy 一致的
    # 防内联渲染口径 —— 网易云对无版权曲会 302 到 text/html 的 404 页）。
    upstream_ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if upstream_ct.startswith("audio/"):
        media_type = upstream_ct
    else:
        media_type = "application/octet-stream"
        logger.warning(f"[Preview] 上游不是音频（ct={upstream_ct!r}），按附件返回 url={url[:80]}")

    resp_headers = {"accept-ranges": "bytes"}
    for h in ("content-range", "content-length"):
        v = resp.headers.get(h)
        if v:
            resp_headers[h] = v

    async def _close():
        await resp.aclose()
        await client.aclose()

    async def _body():
        try:
            async for chunk in resp.aiter_bytes(chunk_size=64 * 1024):
                yield chunk
        finally:
            await _close()

    return StreamingResponse(_body(), status_code=resp.status_code,
                             media_type=media_type, headers=resp_headers,
                             background=BackgroundTask(_close))


class AccountSongsRequest(BaseModel):
    """账号歌单里挑出来的一批曲目（差集预检与入队下载共用）。"""
    platform: str = ""
    songs: list[PreviewRequest] = []


@router.post("/api/account/missing")
async def api_account_missing(req: AccountSongsRequest):
    """差集预检：告诉前端「这些歌里哪些曲库还没有」，供「只选曲库缺的」用。

    只读（读 manifest 快照 + 扫暂存夹标签），不下载、不写任何文件。
    返回的 missing_indices 是入参 songs 的下标，前端据此直接勾选。
    """
    from downloadkit.library_diff import known_keys, song_key

    if not req.songs:
        return {"missing_indices": [], "have_count": 0, "total": 0}
    try:
        # 默认只扫描本项目设置里的音乐下载目录（+ 可选 library_index）
        have = known_keys(missing_ok=True)
    except Exception as e:
        raise HTTPException(500, f"读取曲库索引失败：{e}")

    missing, seen = [], set()
    for i, s in enumerate(req.songs):
        k = song_key(s.title, s.artist)
        if not k:
            continue
        if k in have or k in seen:
            continue
        seen.add(k)
        missing.append(i)
    return {"missing_indices": missing, "have_count": len(have),
            "total": len(req.songs), "already_have": len(req.songs) - len(missing)}


class AccountDownloadRequest(AccountSongsRequest):
    skip_existing: bool = True   # 按 2026-12-06 约定：默认跳过曲库/暂存夹已有
    batch_size: int = 5


@router.post("/api/account/download")
async def api_account_download(req: AccountDownloadRequest):
    """把「账号歌单」里勾选的歌送进现有批量下载队列（跳过已有的）。

    与 /api/playlist/batch-download 的区别：那个要先有歌单链接并重新解析，
    这里曲目已经在手（账号接口返回的），所以直接入队，并且**先做曲库差集**
    —— 主人定的规矩是「只下缺的」，界面这条路径也必须守同一条判据，
    否则点一下全选就是 2000 首重下。
    """
    from downloadkit.platforms.base import SongInfo
    from downloadkit.library_diff import known_keys
    # 复用歌单批处理的下载函数工厂（局部 import：playlist 模块也 import music 模型）
    from downloadkit.routes.playlist import _make_batch_download_func

    if not req.songs:
        raise HTTPException(400, "没有勾选任何歌曲")

    want = [SongInfo(title=s.title, artist=s.artist, album=s.album or "",
                     duration=int(s.duration or 0),
                     platform=s.platform or req.platform or "netease",
                     song_id=str(s.song_id or "")) for s in req.songs]

    skipped = 0
    todo = want
    if req.skip_existing:
        try:
            have = known_keys(missing_ok=True)
        except Exception as e:
            logger.warning(f"[AccountDL] 曲库索引读取失败，按「不跳过」处理: {e}")
            have = set()
        if have:
            from downloadkit.library_diff import song_key
            todo, seen = [], set()
            for s in want:
                k = song_key(s.title, s.artist)
                if k and (k in have or k in seen):
                    skipped += 1
                    continue
                if k:
                    seen.add(k)
                todo.append(s)

    if not todo:
        return {"task_id": None, "total": 0, "skipped": skipped,
                "message": f"勾选的 {len(want)} 首曲库里都已有了，无需下载"}

    task_id = f"account_batch_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    batch_size = max(1, min(req.batch_size, len(todo)))
    _downloads[task_id] = {
        "status": "downloading", "_updated_at": time.time(),
        "type": "playlist_batch",          # 复用现有进度/取消/补下接口
        "total": len(todo), "completed": 0, "failed": 0,
        "batch_size": batch_size,
        "playlist_name": "账号歌单勾选",
        "platform": req.platform or (todo[0].platform if todo else ""),
        "songs": {}, "_songs": list(todo),
        "skipped_existing": skipped,
    }
    lane_name = f"batch:{task_id}"
    # 不传 output_dir：download_song 默认落 get_download_subdir('music')，
    # 与三个脚本的 DEFAULT_OUT（...\DownloadKit\music）是同一个暂存夹 —— 直接
    # 复用 _make_batch_download_func，「补下失败项」那条既有接口也就照样能用。
    for idx, song in enumerate(todo):
        await download_queue.add_task(
            task_id=f"{task_id}_s{idx}",
            url=str(song.song_id or ""),
            platform=song.platform or "netease",
            title=f"{idx + 1}. {song.title} - {song.artist}",
            download_func=_make_batch_download_func(song, idx, task_id),
            lane=lane_name, lane_size=batch_size,
            task_kind="playlist_song",
            payload={
                "song": {
                    "title": song.title or "",
                    "artist": song.artist or "",
                    "album": getattr(song, "album", "") or "",
                    "duration": int(getattr(song, "duration", 0) or 0),
                    "platform": song.platform or "",
                    "song_id": str(song.song_id or ""),
                    "cover": getattr(song, "cover", "") or "",
                },
                "idx": idx,
                "batch_tid": task_id,
                "lane_size": batch_size,
            },
            # 与 /api/playlist/batch-download 一致：逐首入队时不落盘，循环后统一
            # 写一次。否则大歌单（如「只选曲库缺的」几百首）每加一首就全量重写
            # 状态文件，O(n²) 卡死事件循环，前端表现为提交后一直没反应。
            persist=False,
        )
    download_queue.persist_now()
    logger.info(f"[AccountDL] {len(todo)} 首入队, 跳过已有 {skipped}, lane={lane_name}")
    return {"task_id": task_id, "total": len(todo), "skipped": skipped,
            "batch_size": batch_size,
            "out_dir": str(get_download_subdir("music"))}


# ------------------------------------------------------------------
# 酷狗扫码登录 + 我的歌单
# ------------------------------------------------------------------
# 与网易云不同：酷狗不走 MDA（MDA 只认 netease/qq），DLK 用官方接口自研：
# login-user.kugou.com 出码/轮询拿 token+userid，存 ~/.downloadkit/cookies/
# kugou.json。签名口径对齐上游 MakcRe/KuGouMusicApi（见 platforms/kugou.py）。

class KugouLoginStartRequest(BaseModel):
    timeout: int = 300
    channel: str = "standard"   # standard=酷狗音乐（普通版），concept=酷狗概念版


class KugouLogoutRequest(BaseModel):
    channel: str = ""   # 传则只退该渠道；空=全部退出


@router.get("/api/kugou/login/status")
async def api_kugou_login_status():
    """查询酷狗登录态（本地 cookie + 流程快照）"""
    from downloadkit.kugou_login import kugou_login_status
    try:
        return kugou_login_status()
    except Exception as e:
        raise HTTPException(500, f"查询登录态失败：{e}")


@router.post("/api/kugou/login/start")
async def api_kugou_login_start(req: KugouLoginStartRequest):
    """启动酷狗扫码登录（后端出二维码，立即返回，前端轮询 status）

    channel=standard 走普通版（酷狗音乐 App，appid=1005）；
    channel=concept 走概念版（酷狗概念版 App，appid=3116）。两者 VIP 不互通。
    """
    from downloadkit.kugou_login import kugou_start_login
    try:
        result = await kugou_start_login(timeout=req.timeout, channel=req.channel)
    except Exception as e:
        raise HTTPException(500, f"启动登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@router.post("/api/kugou/login/cancel")
async def api_kugou_login_cancel():
    """取消正在进行中的酷狗登录"""
    from downloadkit.kugou_login import kugou_cancel_login
    try:
        return await kugou_cancel_login()
    except Exception as e:
        raise HTTPException(500, f"取消登录失败：{e}")


@router.post("/api/kugou/logout")
async def api_kugou_logout(req: KugouLogoutRequest = KugouLogoutRequest()):
    """退出酷狗登录（传 channel 只退普通版/概念版之一，不传清空全部）"""
    from downloadkit.kugou_login import kugou_logout
    try:
        result = await kugou_logout(channel=req.channel or None)
    except Exception as e:
        raise HTTPException(500, f"退出登录失败：{e}")
    if not result.get("ok"):
        return JSONResponse(status_code=409, content=result)
    return result


@router.get("/api/kugou/login/qr-image")
async def api_kugou_login_qr_image():
    """返回当前酷狗扫码二维码 PNG（前端 <img src> 引用）。"""
    from downloadkit.kugou_login import qr_image_path
    p = qr_image_path()
    if p is None:
        raise HTTPException(404, "二维码尚未就绪")
    return FileResponse(p, media_type="image/png")


@router.get("/api/kugou/playlists")
async def api_kugou_playlists(tracks: bool = Query(False)):
    """拉取已登录酷狗账号的「我的歌单」（tracks=false 只列歌单不展开曲目）。"""
    from downloadkit.kugou_login import fetch_account_playlists
    try:
        return await fetch_account_playlists(with_tracks=tracks)
    except Exception as e:
        raise HTTPException(500, f"读取酷狗歌单失败：{e}")


@router.get("/api/kugou/playlists/{collection_id}/tracks")
async def api_kugou_playlist_tracks(collection_id: str):
    """展开一个酷狗歌单的曲目（界面点开时用）。id 形如 collection_3_xxx_2_0。"""
    from downloadkit.kugou_login import fetch_playlist_tracks
    try:
        return await fetch_playlist_tracks(collection_id)
    except Exception as e:
        raise HTTPException(500, f"读取酷狗歌单曲目失败：{e}")


class HiddenPlaylistsRequest(BaseModel):
    ids: list[str] = []


def _hidden_playlist_keys() -> list[str]:
    """读已隐藏歌单的键列表（格式「平台:歌单ID」），容错损坏数据。"""
    cfg = load_config()
    sec = (cfg.get("hidden_playlists") or {})
    ids = sec.get("ids") or []
    if not isinstance(ids, list):
        return []
    return [str(x) for x in ids if isinstance(x, (str, int))]


@router.get("/api/playlists/hidden")
async def api_hidden_playlists_get():
    """返回已隐藏的账号歌单键列表（「平台:歌单ID」）。"""
    return {"ids": _hidden_playlist_keys()}


@router.post("/api/playlists/hidden")
async def api_hidden_playlists_set(req: HiddenPlaylistsRequest):
    """整体替换隐藏歌单键列表。键由前端按「平台:歌单ID」拼好传回。"""
    ids = [str(x).strip() for x in (req.ids or []) if str(x).strip()]
    # 去重保序
    seen, clean = set(), []
    for x in ids:
        if x not in seen:
            seen.add(x)
            clean.append(x)
    cfg = load_config()
    cfg.setdefault("hidden_playlists", {})["ids"] = clean
    save_config({"hidden_playlists": {"ids": clean}})
    return {"ok": True, "ids": clean}


@router.get("/api/netease/playlists")
async def api_netease_playlists(tracks: bool = Query(False)):
    """拉取已登录网易云账号的歌单（走 MDA 子进程，只读账号）。"""
    from downloadkit.netease_login import netease_account_playlists
    try:
        return await netease_account_playlists(with_tracks=tracks)
    except Exception as e:
        raise HTTPException(500, f"读取网易云歌单失败：{e}")


@router.get("/api/netease/playlists/{playlist_id}/tracks")
async def api_netease_playlist_tracks(playlist_id: str):
    """展开一个网易云歌单的曲目。"""
    from downloadkit.netease_login import netease_playlist_tracks
    try:
        return await netease_playlist_tracks(playlist_id)
    except Exception as e:
        raise HTTPException(500, f"读取网易云歌单曲目失败：{e}")
