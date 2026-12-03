"""元数据补全引擎 -- 下载后从平台拉取完整的歌曲元数据（详情、歌词、封面）。"""

import logging
from typing import Optional

from .platforms.base import SongInfo, BasePlatform
from .platforms import PLATFORM_MAP
# 录音版本一致性硬校验（2026-10-24）：专辑 + 版本标记 + 时长综合判定。
# fallback 搜出候选后，只有 metadata_match 才自动接受；否则降级处理，
# 不能让「翻唱/Live/伴奏」冒充原版混进来。
from .platforms.matching import RecordingVerdict, verify_recording
# 歌词/封面「优先 MDA、回退现有平台」：MDA 有登录态，封面/歌词更全；
# 它不在就用 DownloadKit 自带平台。GPL-3.0 → 只做子进程调用。
from .platforms.mda import MDAPlatform

logger = logging.getLogger(__name__)

# fallback 匹配时允许的时长误差（秒）
_DURATION_TOLERANCE = 3


async def enrich_metadata(song: SongInfo) -> SongInfo:
    """补全歌曲元数据。

    流程:
      1. 如果 song 已有 song_id → 直接调 get_song_detail + get_lyrics
      2. 如果没有 song_id → 搜索平台匹配 → 用匹配到的 song_id 补全
      3. 将补全的数据合并到原 SongInfo 返回

    Args:
        song: 原始 SongInfo（至少包含 title 和 artist）

    Returns:
        补全后的 SongInfo（缺失的字段留空，不阻塞）。
    """
    platform = _get_platform(song.platform)
    if not platform:
        return song

    enriched = SongInfo(
        title=song.title,
        artist=song.artist,
        platform=song.platform,
        url=song.url,
        song_id=song.song_id,
    )

    # ── 有 song_id：直接补全 ──────────────────────────────────
    if song.song_id:
        detail = await platform.get_song_detail(song.song_id)
        if detail:
            _merge_detail(enriched, detail)

        lyrics = await _get_lyrics_prefer_mda(song.song_id, song.platform,
                                              platform.get_lyrics)
        if lyrics:
            enriched.lyrics, enriched.lyrics_trans = lyrics
        return enriched

    # ── 无 song_id：搜索匹配 ────────────────────────────────────
    matched = await _search_and_match(platform, song.title, song.artist,
                                      song.duration, song.album)
    if matched and matched.song_id:
        enriched.song_id = matched.song_id
        # 补全详情
        detail = await platform.get_song_detail(matched.song_id)
        if detail:
            _merge_detail(enriched, detail)
        # 补全歌词
        lyrics = await _get_lyrics_prefer_mda(matched.song_id, matched.platform,
                                              platform.get_lyrics)
        if lyrics:
            enriched.lyrics, enriched.lyrics_trans = lyrics
        logger.info(f"[enricher] fallback 匹配成功: {song.title} - {song.artist} → {matched.song_id}")
    else:
        # fallback 匹配失败：只写基础信息，不上封面/歌词
        logger.info(f"[enricher] fallback 匹配失败，写基础标签: {song.title} - {song.artist}")

    return enriched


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
    """将 detail 的非空字段合并到 target。"""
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
        results = await platform.search(keyword, limit=10)
    except Exception as e:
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
