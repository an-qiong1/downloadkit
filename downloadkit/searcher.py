import asyncio
import logging
import time

from .platforms import PLATFORMS
from .platforms.base import SongInfo
from .search_group import group_songs

logger = logging.getLogger(__name__)

# 平台优先级：QQ音乐 > 网易云 > 其他
PLATFORM_PRIORITY = {
    'qqmusic': 0,
    'netease': 1,
}

# ── 多源检索容错（2026-12-27） ─────────────────────────────────
# 单源独立超时：慢源只丢自己的结果，不拖住其余源合并返回。
SEARCH_SOURCE_TIMEOUT_SEC = 3.8
# 故障源轻量健康状态（仅进程内，不落盘）：
# 连续超时/连接失败 2 次 → 冷却 60s；冷却结束后只放一次探测请求，
# 成功即恢复，失败继续冷却一轮。普通空结果算成功，不算故障。
SEARCH_FAILURE_THRESHOLD = 2
SEARCH_SOURCE_COOLDOWN_SEC = 60.0
_search_health: dict[str, dict] = {}


def reset_search_health() -> None:
    """清空搜索源健康状态（测试/手动恢复用）。"""
    _search_health.clear()


def get_search_health() -> dict[str, dict]:
    """返回健康状态快照（排查/测试用；修改副本不影响内部状态）。"""
    return {name: dict(state) for name, state in _search_health.items()}


def _health_for(name: str) -> dict:
    state = _search_health.get(name)
    if state is None:
        state = {"failures": 0, "cooldown_until": 0.0, "probing": False}
        _search_health[name] = state
    return state


def _note_search_failure(name: str, state: dict, probing: bool,
                         reason: str, elapsed: float) -> None:
    """记录一次源失败；连续失败达到阈值或探测失败时进入/续期冷却。"""
    state["probing"] = False
    state["failures"] = int(state.get("failures", 0) or 0) + 1
    now = time.time()
    if probing:
        state["cooldown_until"] = now + SEARCH_SOURCE_COOLDOWN_SEC
        logger.debug(
            f"[search] {name} 探测失败（{reason}，{elapsed:.2f}s），"
            f"继续冷却 {int(SEARCH_SOURCE_COOLDOWN_SEC)}s"
        )
    elif state["failures"] >= SEARCH_FAILURE_THRESHOLD:
        state["cooldown_until"] = now + SEARCH_SOURCE_COOLDOWN_SEC
        logger.debug(
            f"[search] {name} 连续失败 {state['failures']} 次（{reason}，"
            f"{elapsed:.2f}s），进入 {int(SEARCH_SOURCE_COOLDOWN_SEC)}s 冷却"
        )
    else:
        logger.debug(
            f"[search] {name} 失败 {state['failures']}/{SEARCH_FAILURE_THRESHOLD}"
            f"（{reason}，{elapsed:.2f}s）"
        )


async def _search_one(platform, keyword: str, limit: int,
                      timeout: float | None = None) -> list[SongInfo]:
    """单源搜索：带独立超时 + 故障冷却/探测恢复；失败/跳过返回空列表。"""
    if timeout is None:
        timeout = SEARCH_SOURCE_TIMEOUT_SEC
    name = getattr(platform, "name", None) or type(platform).__name__
    state = _health_for(name)
    now = time.time()
    if state.get("cooldown_until", 0.0) > now:
        remain = state["cooldown_until"] - now
        logger.debug(f"[search] {name} 冷却中，跳过（剩余 {remain:.1f}s）")
        return []

    probing = False
    if state.get("cooldown_until", 0.0) > 0:
        # 冷却时间已到：只放一次探测请求，成功即恢复
        if state.get("probing"):
            logger.debug(f"[search] {name} 探测请求进行中，跳过")
            return []
        state["probing"] = True
        probing = True
        logger.debug(f"[search] {name} 冷却结束，放一次探测请求")

    started = time.monotonic()
    try:
        songs = await asyncio.wait_for(platform.search(keyword, limit),
                                       timeout=timeout)
    except asyncio.CancelledError:
        state["probing"] = False
        raise
    except asyncio.TimeoutError:
        elapsed = time.monotonic() - started
        _note_search_failure(name, state, probing,
                             f"超时 >{timeout:.1f}s", elapsed)
        return []
    except Exception as e:  # noqa: BLE001 - 单源故障不能影响其余源
        elapsed = time.monotonic() - started
        _note_search_failure(name, state, probing,
                             f"{type(e).__name__}: {str(e)[:80]}", elapsed)
        return []

    elapsed = time.monotonic() - started
    result = list(songs or [])
    # 成功（包括正常的空结果）即恢复/清零故障计数
    state["failures"] = 0
    state["cooldown_until"] = 0.0
    state["probing"] = False
    logger.debug(
        f"[search] {name} 完成 {elapsed:.2f}s，{len(result)} 条"
        + ("（探测恢复成功）" if probing else "")
    )
    return result


def _match_score(keyword: str, title: str, artist: str) -> int:
    """计算关键词匹配度，分数越高越匹配。"""
    kw = keyword.strip().lower()
    t = title.strip().lower()
    a = artist.strip().lower()
    
    # 完全匹配标题
    if kw == t:
        return 100
    # 标题包含关键词
    if kw in t:
        return 80
    # 歌手包含关键词
    if kw in a:
        return 60
    # 标题或歌手部分匹配
    for word in kw.split():
        if word in t or word in a:
            return 40
    return 0


async def search_all(keyword: str, limit: int = 20) -> list[SongInfo]:
    # 每个源独立超时/冷却隔离：慢源或故障源只丢自己的结果
    tasks = [_search_one(p, keyword, limit) for p in PLATFORMS]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    all_songs: list[SongInfo] = []
    seen: set[tuple[str, str]] = set()
    for songs in results:
        if isinstance(songs, Exception):
            continue
        for song in songs:
            # 上游先去一次「完全相同」的重（同平台重复返回同一首），
            # 跨平台的近似重复留给 group_songs 处理 —— 那里的判据更严
            # （看时长、看版本标记），不会把 Live 并进录音室版。
            key = (
                song.platform,
                song.song_id,
                song.title.strip().lower(),
                song.artist.strip().lower(),
            )
            if key not in seen:
                seen.add(key)
                all_songs.append(song)

    # 排序：**匹配度优先**，平台优先级只作为同分时的次级键。
    #
    # 早先把平台优先级放在第一位（qqmusic=0, netease=1），匹配度成了
    # 平台内的次级排序 —— 搜「稻香」时 QQ 音乐里匹配度 0 的结果会排在
    # 网易云完美匹配前面，只因为平台编号小。匹配度才是用户想要的顺序。
    all_songs.sort(key=lambda s: (
        -_match_score(keyword, s.title, s.artist),
        PLATFORM_PRIORITY.get(s.platform, 99),
    ))

    return all_songs


async def search_grouped(keyword: str, limit: int = 20) -> list:
    """搜索并按「同一个录音」跨平台合并，返回 SongGroup 列表。

    search_all 保持原样（返回扁平 SongInfo 列表）—— CLI 与既有调用方
    依赖它的形状；合并只在 API 层做，前端拿分组结果。
    """
    songs = await search_all(keyword, limit)
    return group_songs(songs)

