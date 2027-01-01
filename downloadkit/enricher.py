"""元数据补全引擎 -- 下载后从平台拉取完整的歌曲元数据（详情、歌词、封面）。

2026-12-31 跨平台补齐：
  - 原实现只认「下载源自己的平台」。酷我/汽水没有详情/歌词接口，
    从这些源下的歌就完全没有封面和歌词；QQ 详情接口失效时还会把搜索
    结果里原本有的封面冲掉。现在：
      1. 以原始 SongInfo 为底，只补缺失字段（不丢已有封面/专辑）；
      2. 先问本平台详情 + 歌词；
      3. 仍缺封面/歌词/专辑时，到网易云 / QQ 音乐按「歌名 + 歌手」搜索，
         只接受 `pick_best(TIER_EXACT)` 完全一致的录音，避免拿翻唱/伴奏
         的封面歌词张冠李戴；
      4. 两家都搜不到（例如版权曲匿名搜索不返回原唱）且本机装了 MDA 时，
         用 MDA 的跨源 `match` 找正确的平台 ID，再回本平台取详情/歌词。
"""

import asyncio
import logging
from dataclasses import replace
from typing import Optional

from .platforms.base import SongInfo, BasePlatform
from .platforms import PLATFORM_MAP
# 录音版本一致性硬校验（2026-10-24）：专辑 + 版本标记 + 时长综合判定。
# fallback 搜出候选后，只有 metadata_match 才自动接受；否则降级处理，
# 不能让「翻唱/Live/伴奏」冒充原版混进来。
from .platforms.matching import (
    RecordingVerdict,
    verify_recording,
    pick_best,
    assess,
    TIER_EXACT,
)
# 歌词/封面「优先 MDA、回退现有平台」：MDA 有登录态，封面/歌词更全；
# 它不在就用 DownloadKit 自带平台。GPL-3.0 → 只做子进程调用。
from .platforms.mda import MDAPlatform

logger = logging.getLogger(__name__)

# fallback 匹配时允许的时长误差（秒）
_DURATION_TOLERANCE = 3

# 单次元数据网络调用的上限（秒）。补全是在下载完成后做的后处理，
# 不能因为某个接口卡死把整批队列拖住。
_META_CALL_TIMEOUT = 15
# 跨平台搜索时每个平台的候选数
_META_SEARCH_LIMIT = 20
# 作为补全来源的其它平台（顺序：网易云 → QQ）
_META_PROVIDERS = ("netease", "qqmusic")


async def enrich_metadata(song: SongInfo) -> SongInfo:
    """补全歌曲元数据。

    流程:
      1. 复制原始 SongInfo（保留已有封面、专辑、时长等，不丢数据）
      2. 有 song_id → 调本平台 get_song_detail + get_lyrics
      3. 没有 song_id → 搜索平台匹配 → 用匹配到的 song_id 补全
      4. 仍缺封面/歌词/专辑 → 网易云/QQ 跨平台精确匹配补齐，最后可回退 MDA

    Args:
        song: 原始 SongInfo（至少包含 title 和 artist）

    Returns:
        补全后的 SongInfo（缺失的字段留空，不阻塞）。
    """
    platform = _get_platform(song.platform)
    # 关键：以原对象为底复制，cover/album/duration 等搜索阶段已有字段不丢。
    # 旧实现在这里新建空 SongInfo，QQ 详情失败时连搜索给的封面都被冲没了。
    enriched = replace(song)
    enriched.cover = song.cover or ""
    enriched.lyrics = song.lyrics or ""
    enriched.lyrics_trans = song.lyrics_trans or ""

    # ── 有 song_id：直接补全 ──────────────────────────────────
    if platform and song.song_id:
        await _fill_from_platform(enriched, platform, song.song_id)
    # ── 无 song_id：搜索匹配 ────────────────────────────────────
    elif platform:
        matched = await _search_and_match(platform, song.title, song.artist,
                                          song.duration, song.album)
        if matched and matched.song_id:
            enriched.song_id = matched.song_id
            _merge_detail(enriched, matched)
            await _fill_from_platform(enriched, platform, matched.song_id)
            logger.info(f"[enricher] fallback 匹配成功: {song.title} - {song.artist} → {matched.song_id}")
        else:
            logger.info(f"[enricher] fallback 匹配失败，写基础标签: {song.title} - {song.artist}")

    # ── 跨平台补齐封面 / 歌词 / 专辑 ─────────────────────────────
    if _missing_fields(enriched):
        await _fill_from_other_platforms(enriched)

    return enriched


def _missing_fields(song: SongInfo) -> list[str]:
    """返回仍缺失的关键元数据字段名。"""
    missing = []
    if not song.cover:
        missing.append("cover")
    if not song.lyrics:
        missing.append("lyrics")
    if not song.album:
        missing.append("album")
    return missing


async def _call(coro, timeout: float = _META_CALL_TIMEOUT):
    """带超时与异常吞掉的接口调用，失败返回 None（不阻塞补全）。"""
    try:
        return await asyncio.wait_for(coro, timeout=timeout)
    except asyncio.TimeoutError:
        logger.debug("[enricher] 元数据接口超时，跳过该步")
        return None
    except Exception as e:  # noqa: BLE001 - 元数据失败不影响下载
        logger.debug(f"[enricher] 元数据接口失败: {type(e).__name__}: {e}")
        return None


async def _fill_from_platform(target: SongInfo, platform: BasePlatform,
                              song_id: str) -> None:
    """用指定平台的 song_id 取详情 + 歌词，只补 target 缺的字段。"""
    if not song_id:
        return

    detail = await _call(platform.get_song_detail(song_id))
    if detail:
        _merge_detail(target, detail)

    if not target.lyrics:
        platform_name = getattr(platform, "name", "") or target.platform
        lyrics = await _call(
            _get_lyrics_prefer_mda(song_id, platform_name, platform.get_lyrics),
            timeout=45,  # MDA 子进程本身可能跑 4-10 秒
        )
        if lyrics:
            target.lyrics, target.lyrics_trans = lyrics


async def _fill_from_other_platforms(target: SongInfo) -> None:
    """本平台缺封面/歌词/专辑时，到其它平台按歌名+歌手精确匹配补齐。"""
    for name in _META_PROVIDERS:
        if not _missing_fields(target):
            return
        if name == target.platform:
            continue
        plat = _get_platform(name)
        if not plat:
            continue
        cand = await _find_exact_candidate(plat, target)
        if not cand or not cand.song_id:
            continue
        # 只接受标题+歌手完全一致的录音（见 matching.assess TIER_EXACT）
        if cand.cover and not target.cover:
            target.cover = cand.cover
        _merge_detail(target, cand)
        await _fill_from_platform(target, plat, cand.song_id)
        logger.info(
            f"[enricher] 跨平台补全: {target.title} - {target.artist} "
            f"← {name}:{cand.song_id} (剩缺: {_missing_fields(target) or '无'})"
        )

    if _missing_fields(target):
        await _fill_from_mda_match(target)


async def _find_exact_candidate(platform: BasePlatform,
                                target: SongInfo) -> Optional[SongInfo]:
    """在指定平台搜索并挑出标题+歌手完全一致的候选。"""
    keyword = f"{target.title} {target.artist}".strip()
    if not keyword:
        return None
    results = await _call(platform.search(keyword, limit=_META_SEARCH_LIMIT),
                          timeout=20)
    if not results:
        return None
    best = pick_best(
        target.title, target.artist,
        [(r, r.title, r.artist) for r in results],
        allow_tiers=(TIER_EXACT,),
    )
    return best.item if best else None


async def _fill_from_mda_match(target: SongInfo) -> None:
    """最后兜底：用本机 MDA 的跨源 match 找到正确平台 ID 再取详情/歌词。

    匿名搜索对版权曲（如周杰伦）常常不返回原唱，但 MDA 的 match 走 QQ
    等源可以拿到正确 mid（2026-12-31 实测「晴天」命中 qq:0039MnYb0qxYhV）。
    MDA 未安装/失败时静默跳过。
    """
    if not target.title:
        return
    candidates = await _mda_match_candidates(target.title, target.artist)
    for track in candidates:
        provider = _normalize_provider(track.get("provider") or "")
        plat = _get_platform(provider)
        song_id = str(track.get("id") or "")
        if not plat or not song_id:
            continue
        tier, _note = assess(target.title, target.artist,
                             track.get("title") or "", track.get("artist") or "")
        if tier != TIER_EXACT:
            continue
        _merge_detail(target, SongInfo(
            title=track.get("title") or "",
            artist=track.get("artist") or "",
            album=track.get("album") or "",
            duration=int(track.get("duration_ms") or 0) // 1000,
            platform=provider,
            song_id=song_id,
        ))
        await _fill_from_platform(target, plat, song_id)
        logger.info(
            f"[enricher] MDA 跨源补全: {target.title} - {target.artist} "
            f"← {provider}:{song_id} (剩缺: {_missing_fields(target) or '无'})"
        )
        if not _missing_fields(target):
            return


def _normalize_provider(name: str) -> str:
    return {"qq": "qqmusic", "qqmusic": "qqmusic"}.get(name.lower(), name.lower())


async def _mda_match_candidates(title: str, artist: str) -> list[dict]:
    """调 MDA `match` 拿候选（失败/未安装返回空列表）。"""
    try:
        from .platforms.mda import MDARuntime, call_mda, asyncio_to_thread
        if not MDARuntime.detect().available:
            return []
        args = ["match", "--title", title, "--provider", "auto",
                "--anonymous", "--limit", "6"]
        if artist:
            args += ["--artist", artist]
        data = await asyncio.wait_for(
            asyncio_to_thread(call_mda, args, 30), timeout=35)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[enricher] MDA match 不可用/失败: {type(e).__name__}: {e}")
        return []
    out: list[dict] = []
    for cand in data.get("candidates") or []:
        if not isinstance(cand, dict):
            continue
        match = cand.get("match") or {}
        if match.get("status") == "different_recording":
            continue
        track = cand.get("track") or {}
        if isinstance(track, dict) and track.get("id"):
            out.append(track)
    return out


async def _get_lyrics_prefer_mda(song_id: str, platform, native_get_lyrics):
    """取歌词：优先 MDA（登录态、更全），失败回退现有平台。

    MDA 与 DownloadKit 平台共用 song_id 时（netease/qq 源）优先让 MDA 试，
    拿不到就回退。MDA 不可用（未安装/子进程失败）时静默回退。
    只对 netease / qq 源的 song_id 尝试 —— 酷我/汽水的 id 对 MDA 无意义，
    试了也只是浪费一次子进程调用。
    """
    if str(platform).lower() not in ("netease", "qqmusic", "qq"):
        return await native_get_lyrics(song_id)
    try:
        mda = MDAPlatform()  # 探测不可用时返回空实现，get_lyrics 返回 None
        mda_lyrics = await mda.get_lyrics(song_id)
        if mda_lyrics:
            logger.info(f"[enricher] MDA 命中歌词: song={song_id}")
            return mda_lyrics
    except Exception as e:
        logger.debug(f"[enricher] MDA 歌词失败，回退原生: {type(e).__name__}: {e}")
    return await native_get_lyrics(song_id)


def _get_platform(name: str) -> Optional[BasePlatform]:
    """按名称获取平台实例。"""
    if not name:
        return None
    return PLATFORM_MAP.get(name)


def _merge_detail(target: SongInfo, detail: SongInfo):
    """将 detail 的非空字段合并到 target。

    标题/歌手只在 target 为空时补；专辑/封面/时长/年份等以 detail 为准
    （平台详情比搜索/文件名更权威），detail 为空则保留 target 原值。
    """
    if detail.title and not target.title:
        target.title = detail.title
    if detail.artist and not target.artist:
        target.artist = detail.artist
    if detail.album:
        target.album = detail.album
    if detail.cover:
        target.cover = detail.cover
    if detail.duration:
        target.duration = detail.duration
    if detail.track_number:
        target.track_number = detail.track_number
    if detail.year:
        target.year = detail.year
    if detail.genre:
        target.genre = detail.genre
    if detail.song_id and not target.song_id:
        target.song_id = detail.song_id


async def _search_and_match(
    platform: BasePlatform, title: str, artist: str, duration: int,
    album: str = "",
) -> Optional[SongInfo]:
    """搜索平台并用录音一致性校验交叉验证，返回最佳匹配。

    策略（2026-10-24 版本一致性硬校验接入）：
      1. 用 title + artist 搜索，取前 N 个候选
      2. 逐个用 `verify_recording`（标题+歌手+版本标记+专辑+时长）判定：
         - 优先接受 `metadata_match`
         - 全部不同/证据不足时才降级
      3. 降级命中时记日志并标注 degraded，而不是静默放行

    Args:
        album: 目标专辑（供专辑一致性判定，可选）

    Returns:
        最佳匹配 SongInfo；找不到返回 None。
    """
    keyword = f"{title} {artist}"
    try:
        results = await _call(platform.search(keyword, limit=10), timeout=20)
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[enricher] 搜索失败: {e}")
        return None

    if not results:
        return None

    # 一级：版本一致（metadata_match）
    best: Optional[SongInfo] = None
    for r in results:
        verdict = _judge_recording(title, artist, album, duration, r)
        if verdict.status == "metadata_match":
            logger.debug(f"[enricher] 版本一致: {r.title} - {r.artist}")
            return r
        if best is None and verdict.status == "needs_confirmation":
            best = r  # 记住唯一可能可用的降级候选

    # 二级：没有完全一致的 → 用时长容差兜底（老逻辑）
    if best is None and duration > 0:
        for r in results:
            if r.duration > 0 and abs(r.duration - duration) <= _DURATION_TOLERANCE:
                best = r
                break

    if best is not None:
        logger.warning(
            f"[enricher] 无完全一致录音，降级接受候选: {best.title} - {best.artist} "
            f"(可能下到不同版本)")
    return best


def _judge_recording(title: str, artist: str, album: str, duration: int,
                     cand: SongInfo) -> RecordingVerdict:
    """对单个候选跑录音一致性判定。"""
    # 时长容差：SongInfo.duration 是秒，verify_recording 用毫秒
    return verify_recording(
        target_title=title, target_artist=artist, target_album=album,
        target_dur_ms=int(duration or 0) * 1000,
        cand_title=cand.title or "", cand_artist=cand.artist or "",
        cand_album=cand.album or "", cand_dur_ms=int(cand.duration or 0) * 1000,
    )
