"""Download engine -- 平台直链 → gequbao → gequke → kuwo → kugou → migu → soda → yt-dlp。

2026-10-19 实测后剔除 itzo（域名下线）；migu 当时因接口失效移除，
2026-12-31 换新接口（search_all.do + listen-url，带 App 头）后复活（kugou 之后、soda 之前）；
同日新增 gequke（歌曲宝同级备源，紧跟 gequbao 之后）。
顺序按实测成功率与耗时重排，详见 _run_download_chain 的 docstring。
"""

import asyncio
import logging
import shutil
from pathlib import Path
import httpx
from .platforms import PLATFORM_MAP
from .platforms.base import SongInfo
# 2026-10-19：itzo 实测长期失效（域名下线）已从下载链移除，这里不再 import。
from .platforms.gequbao import search_and_get_url as gequbao_search
# 2026-12-31 新增：歌曲客，歌曲宝同级备源（POST /api/music 换酷我 CDN 直链）
from .platforms.gequke import search_and_get_url as gequke_search
from .platforms.kuwo import search_and_get_url as kuwo_search
from .platforms.kugou import search_and_get_url as kugou_search
# 2026-12-31 复活（search_all.do 搜索 + listen-url PQ 直链，需 App 头）
from .platforms.migu import search_and_get_url as migu_search
from .platforms.soda import search_and_get_url as soda_search
from .platforms.soda import search_and_get_info as soda_search_info
from .platforms.soda import _get_audio_info as soda_get_info_by_id
from .utils import sanitize_filename, get_download_dir, get_download_subdir, resolve_ffmpeg, resolve_ffprobe, CREATE_NO_WINDOW
from .download_queue import download_queue
from .exceptions import PauseException, CancelException
from .utils import check_download_status
from .enricher import enrich_metadata
from .tagger import write_tags

logger = logging.getLogger(__name__)

# 半截文件当前属于哪个源（filepath -> URL）。
# 断点续传只在同一个源上安全：换了源还带 Range，后一源会从半截处接着写
# （服务器回 206 时），结果是两段不同的音频被拼进同一个文件。来源不明的
# 残留一律重下——宁可多下一次，也不产出拼接出来的坏文件。
_partial_source: dict[str, str] = {}

# 2026-12-27：记录某个任务最近一次下载失败的**具体原因**（task_id -> 文本）。
# download_song 历史上把临时故障都吞成 return None，上层只看到
# "Download failed" 无法判断该不该自动重试；这里只记原因、不改下载
# 链的返回值/异常契约（超时仍 return None，不触发自动重试的误判只看分类）。
_failure_reasons: dict[str, str] = {}


def _note_failure(task_id, reason: str) -> None:
    if task_id and reason:
        _failure_reasons[str(task_id)] = str(reason)


def get_last_failure_reason(task_id) -> str:
    """读取（不清除）某任务最近一次下载失败的具体原因。"""
    if not task_id:
        return ""
    return _failure_reasons.get(str(task_id), "")


def _clear_failure_reason(task_id) -> None:
    if task_id:
        _failure_reasons.pop(str(task_id), None)

# 单首歌的总下载预算（秒）。8 个源串行、每源 8-15s 超时，死歌最坏
# 60-100 秒；这个闸门把它压到 90 秒内，让大批量歌单不至于被个别
# 死链拖住整体进度。正常歌（第一个源就命中）通常 2-10 秒，远够用。
DOWNLOAD_TOTAL_BUDGET_SEC = 90

# yt-dlp 单次调用的整体超时（秒）—— 2026-12-05 第五轮提取为常量，
# 便于测试用极小值快速触发超时路径（验证 kill+wait 不留僵尸）。
# --socket-timeout 只管 socket 层，这个总闸防死链挂住下载槽位。
YTDLP_TOTAL_TIMEOUT_SEC = 900

# ── VIP（网易云登录态）下载闸 ─────────────────────────────────
# 2026-12-08 新增：登录网易云后走 MDA 的签名接口下官方直链，能拿到
# 账号权益的真 320k（实测 ffprobe bit_rate=320000，非 128k 插值）。
# 未登录 / MDA 未装 / 非网易云 → 整段跳过，链路行为与从前完全一致。
#
# 登录态判定是**子进程**（MDA account 命令，约 2-4 秒），一首歌查一次
# 会把整批下载拖垮，所以这里加 TTL 缓存：窗口内复用上次结论。
_VIP_PROBE_TTL_SEC = 300
_vip_probe = {"ts": 0.0, "ok": False}

# VIP 这一级的独立超时（秒）。
# 不能贪大：整首只有 DOWNLOAD_TOTAL_BUDGET_SEC = 90s 的总预算，是**所有源共享**
# 的。若这里给到 70s，VIP 卡住就只剩 20s 给后面 6 级（单级就要 12~25s），
# 结果是「本来能靠第三方源下成功的歌」因为加了 VIP 反而整体失败 —— 那是净退步。
# 实测正常路径：起 MDA 子进程（import pyncm 约 2~4s）+ 下完 7.5MB ≈ 6s，
# 取 25s 已有 4 倍余量，与第三方源同级，最坏情况也只吃掉一份预算。
_SOURCE_TIMEOUT_VIP = 25


def _vip_config_on() -> bool:
    """配置开关（只读 config，便宜）。关掉就绝不去碰昂贵的登录态探测。"""
    try:
        from .utils import load_config
        cfg = load_config().get("music") or {}
        return bool(cfg.get("vip_enabled", True))
    except Exception:  # noqa: BLE001
        return False


def vip_enabled() -> bool:
    """本次是否该尝试 VIP 下载：配置开 且 网易云确实登录。

    顺序是刻意的：先判配置（纯本地读文件），再判登录态。后者要起 MDA
    子进程（2~4 秒），若放在前面，用户把开关关掉后每首歌仍白等一次探测。
    """
    if not _vip_config_on():
        return False
    return bool(_ensure_vip_probe())


def _ensure_vip_probe() -> bool:
    """刷新登录态缓存（超过 TTL 才真去探测），返回当前结论。"""
    import time as _t
    now = _t.monotonic()
    if _vip_probe["ts"] and now - _vip_probe["ts"] < _VIP_PROBE_TTL_SEC:
        return bool(_vip_probe["ok"])
    ok = False
    try:
        from .netease_login import is_logged_in
        ok = bool(is_logged_in())
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[vip] 登录态探测失败（按未登录处理）: {e}")
        ok = False
    _vip_probe["ts"] = now
    _vip_probe["ok"] = ok
    return ok


def reset_vip_probe_cache() -> None:
    """登录/退出后清缓存，让下一首歌立刻按新登录态判定。"""
    _vip_probe["ts"] = 0.0
    _vip_probe["ok"] = False

# 单源超时上限（秒）—— 2026-10-24 新增。
#
# 整首 90s 预算是所有源**共享**的，而各源的耗时波动极大：
# 歌曲宝实测 2.2s ~ 27.3s（偶尔整站不回包），酷狗/酷我/汽水都要多次
# 网络往返。一级卡住就能把 90s 吃光 —— 后面的源一个都轮不到，整首歌
# 直接判失败（实测「晴天」就是这样挂的：gequbao 卡住 → 90s 超预算）。
#
# 给每级单独封顶后，卡住的级只损失自己那一份预算，链路继续往下走。
# 6 个源 × 25s = 150s > 90s，所以源级上限必须明显小于整首预算，
# 否则封顶没有意义。取 25s：够覆盖正常情况（实测绝大多数 < 10s），
# 又能在两级之内让出预算给后面的源。
_SOURCE_TIMEOUT_THIRD_PARTY = 25
# 平台自身直链（Step 1）很快，给更小的上限
_SOURCE_TIMEOUT_PLATFORM = 12


async def download_song(song: SongInfo, progress=None, task_id: str = None, output_dir: str | None = None) -> Path | None:
    _clear_failure_reason(task_id)
    filename = sanitize_filename(f"{song.title} - {song.artist}")
    if output_dir:
        download_dir = Path(output_dir)
        download_dir.mkdir(parents=True, exist_ok=True)
    else:
        download_dir = get_download_subdir('music')
    filepath = download_dir / f"{filename}.mp3"

    # 检查取消/暂停状态
    if task_id:
        if download_queue.is_cancelled(task_id):
            raise CancelException("下载已取消")
        while download_queue.is_paused(task_id):
            await asyncio.sleep(0.5)
            if download_queue.is_cancelled(task_id):
                raise CancelException("下载已取消")

    result: Path | None = None

    try:
        # 整首总预算：8 个源串行，每个源超时 8-15s，死歌最坏要 60-100 秒
        # 才判失败。368 首里若有 20 首死的，就是多等 20-30 分钟。
        # 用 wait_for 在外面套一层总闸，超时即判失败、立刻进下一首。
        #
        # 注意：wait_for 取消的是 _run_download_chain 这个协程，
        # 抛的是 asyncio.CancelledError（不是我们的 CancelException）。
        # 两者必须分开处理 —— 把 CancelledError 当成用户取消往上抛，
        # 会让整个队列以为任务被取消了。
        result = await asyncio.wait_for(
            _run_download_chain(song, filepath, task_id),
            timeout=DOWNLOAD_TOTAL_BUDGET_SEC,
        )
    except asyncio.TimeoutError:
        _drop_empty_artifact(filepath)
        logger.warning(
            f"[DL] 整首超过 {DOWNLOAD_TOTAL_BUDGET_SEC}s 预算，判失败: "
            f"{song.title} - {song.artist}"
        )
        _note_failure(task_id, f"下载超时（超过 {DOWNLOAD_TOTAL_BUDGET_SEC}s 整首预算）")
        return None
    except (PauseException, CancelException):
        _drop_empty_artifact(filepath)
        raise
    except asyncio.CancelledError:
        # 外部真的取消了（任务被 cancel）—— 语义等同 CancelException
        _drop_empty_artifact(filepath)
        raise CancelException("下载已取消")
    if not result:
        _drop_empty_artifact(filepath)
        if not get_last_failure_reason(task_id):
            _note_failure(task_id, "未找到可用音源")

    # ── 后处理：元数据补全 + ID3 打标签 ──────────────────────────
    if result and result.exists():
        try:
            enriched = await enrich_metadata(song)
            # 打标签是同步 IO（mutagen 读写 MP3 + 内嵌封面），丢到线程避免
            # 阻塞事件循环（第五轮待办6）。流式下载块写入不改：每块必写，
            # to_thread 反而引入文件句柄竞态。
            await asyncio.to_thread(write_tags, result, enriched)
        except Exception as e:
            logger.warning(f"[post] 打标签失败（不影响下载）: {e}")

    return result


# P0-2 试听片段拦截的字节阈值：128kbps ≈ 16 KB/秒，5 秒试听 ≈ 80 KB，
# 完整歌（≥30 秒）≥ 480 KB。取 300 KB 留余量：低于它的几乎必然是
# 试听/预览片段（2026-10-17 T3 实测：3 首 5-6 秒试听均 ≈ 83 KB，
# 完整歌曲平均 3.3 MB）。
_PREVIEW_MAX_BYTES = 300 * 1024
# 歌单解析出了真实时长时用的比例判据：实际字节 < 期望的 20% 判试听
# （128k 假设下期望字节 = duration × 16KB；30% 容差已足够宽容低码率源）
_PREVIEW_RATIO = 0.20

# ── 精确时长判据（2026-10-24 新增）──────────────────────────────
# 字节启发式对汽水完全失效：实测汽水的 30/60 秒试听分别是 487 KB /
# 972 KB，转成 mp3 后更涨到 1.5 MB —— 全都高于 300 KB 兜底线，
# 而整曲时长（238s / 202s）远大于它们，比例判据也抓不住。
# 结果：60 秒试听伪装成"下载成功的完整歌曲"落盘。
#
# 真正的判据是**解码出真实时长**：ffprobe 实测
#   钢琴版  试听 60.0s / 整曲 238.1s
#   因为爱情 试听 56.7s / 整曲 202.1s
#   晴天    完整 75.8s / 整曲  75.8s
# 试听片段的时长严格小于整曲时长的这个比例。
_PREVIEW_DURATION_RATIO = 0.75
# 反方向判据（2026-12-31 新增）：实际时长超过整曲时长的这个比例 → 判错配。
# 背景：酷狗歌单 15 首官方 2~5 分钟的歌，前 7 级源全失效后落到 yt-dlp 的
# B 站搜索，命中同名的「1 小时循环 / 合集」长视频（11~138 分钟）并当成功
# 落盘。旧逻辑只拦"短"（试听片段）不拦"长"，这是超长错配漏网的根本原因。
_OVERLONG_DURATION_RATIO = 1.35
# ffprobe 探测超时（秒）。探不动就退回字节启发式，不能卡住下载。
_FFPROBE_TIMEOUT = 10


async def _probe_duration(path: Path) -> float:
    """用 ffprobe 解码出音频真实时长（秒）。失败返回 0.0。

    只取 format=duration（容器层元数据），不解码音频帧 —— 快得多，
    对 mp3/m4a 都适用。ffprobe 不存在（精简安装）时返回 0.0。
    """
    ffprobe = resolve_ffprobe()
    if not ffprobe:
        return 0.0
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            ffprobe, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=nw=1:nk=1", str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW)
        stdout, _ = await asyncio.wait_for(proc.communicate(),
                                           timeout=_FFPROBE_TIMEOUT)
    except asyncio.TimeoutError:
        # 超时必须 kill+wait，否则卡住的 ffprobe 成僵尸累积（第三轮审查 P1-2）
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        logger.warning(f"[Preview] ffprobe 探测超时（{_FFPROBE_TIMEOUT}s），"
                       f"退回字节判据: {path.name}")
        return 0.0
    except Exception as e:
        logger.debug(f"[Preview] ffprobe 探测失败: {type(e).__name__}: {e}")
        return 0.0
    try:
        return float((stdout or b"").decode(errors="replace").strip())
    except (TypeError, ValueError):
        return 0.0


async def probe_audio_bitrate(path: Path) -> int:
    """用 ffprobe 测音频**真实**码率（kbps）。

    2026-10-24：需求「MP3 320k + 真实码率标注」。第三方源声称的码率不可信，
    直链转码后必须实测。读 `stream[0].bit_rate`（解码层字节，非容器估算）。
    失败返回 0（表示无法确定），调用方据此记日志/降级，绝不谎报。
    """
    ffprobe = resolve_ffprobe()
    if not ffprobe:
        return 0
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            ffprobe, "-v", "error", "-select_streams", "a:0",
            "-show_entries", "stream=bit_rate", "-of", "default=nw=1:nk=1",
            str(path),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW)
        stdout, _ = await asyncio.wait_for(proc.communicate(),
                                           timeout=_FFPROBE_TIMEOUT)
    except asyncio.TimeoutError:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        logger.debug(f"[DL] 码率探测超时（{_FFPROBE_TIMEOUT}s）: {path.name}")
        return 0
    except Exception as e:
        logger.debug(f"[DL] 码率探测失败: {type(e).__name__}: {path.name}")
        return 0
    try:
        raw = (stdout or b"").decode(errors="replace").strip()
        if not raw:
            return 0
        return int(float(raw) / 1000)
    except (TypeError, ValueError):
        return 0


async def _looks_like_preview_async(path: Path, duration_sec: int = 0) -> bool:
    """判定产物是否为试听片段（异步版：可用 ffprobe 精确解码时长）。

    三层判据，从强到弱：
      1. **精确时长**：ffprobe 解出真实时长，与歌单给的整曲时长（duration_sec）
         比，短于 _PREVIEW_DURATION_RATIO 即判试听。这一层能抓住汽水的
         30/60 秒试听（字节启发式抓不住），也不会误杀短歌。
      2. **比例字节**：duration_sec 已知时，体积 < 期望值的 20% 判试听。
      3. **绝对字节**：无任何时长信息时，体积 < 300 KB 判试听。

    时长信息缺失（duration_sec=0）时只用第 3 层 —— 宁可漏判也不误杀
    正常的短音频。
    """
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True  # 空壳当然不是完整歌

    # 第 1 层：ffprobe 精确时长
    if duration_sec > 0:
        actual = await _probe_duration(path)
        if actual > 0:
            if actual < duration_sec * _PREVIEW_DURATION_RATIO:
                logger.info(
                    f"[Preview] 解码时长 {actual:.1f}s < 整曲 {duration_sec}s "
                    f"的 {_PREVIEW_DURATION_RATIO:.0%}，判试听: {path.name}"
                )
                return True
            # 时长够了 —— 完整歌，不误杀
            return False

    # 第 2 层：比例字节
    if duration_sec > 0:
        expected = duration_sec * 16_000  # 128kbps ≈ 16 KB/s
        return size < expected * _PREVIEW_RATIO

    # 第 3 层：绝对字节兜底
    return size < _PREVIEW_MAX_BYTES


async def _looks_like_overlong_async(path: Path, duration_sec: int = 0) -> bool:
    """判定产物是否"长得不对"（错配的循环/合集/串烧）。

    与 _looks_like_preview_async 反向：实际时长超过整曲时长的
    _OVERLONG_DURATION_RATIO 倍即判错配。只看 duration_sec > 0 且
    ffprobe 测得时长的场景；缺失任一时不判（宁可漏判不误杀）。
    """
    if duration_sec <= 0:
        return False
    actual = await _probe_duration(path)
    if actual <= 0:
        return False
    if actual > duration_sec * _OVERLONG_DURATION_RATIO:
        logger.info(
            f"[Mismatch] 解码时长 {actual:.1f}s > 整曲 {duration_sec}s 的 "
            f"{_OVERLONG_DURATION_RATIO:.0%}，判错配（循环/合集）: {path.name}"
        )
        return True
    return False


def _looks_like_preview(path: Path, duration_sec: int = 0) -> bool:
    """同步版试听判定（仅字节启发式）。

    保留给不需要精确解码的调用方与既有单测；下载主路径走
    _looks_like_preview_async。
    """
    try:
        size = path.stat().st_size
    except OSError:
        return False
    if size == 0:
        return True  # 空壳当然不是完整歌
    if duration_sec > 0:
        expected = duration_sec * 16_000  # 128kbps ≈ 16 KB/s
        if size < expected * _PREVIEW_RATIO:
            return True
        return False
    return size < _PREVIEW_MAX_BYTES


def _drop_empty_artifact(filepath: Path) -> None:
    """删掉 0 字节的产物空壳。

    _stream_download 先 open(wb) 再流式写入：若在第一个字节写出前
    失败/被取消，磁盘上就留下一个 0 字节的 .mp3 —— 文件列表里显示成
    一首"能看见、播不了"的假歌（2026-10-17 打包版取消测试实测）。
    空壳对断点续传也没有任何价值（续传看的是已有字节数，0 即从头下），
    一律删掉。非 0 的半截文件**必须保留**：那是同源重试续传的依据。
    """
    try:
        if filepath.exists() and filepath.stat().st_size == 0:
            filepath.unlink()
            logger.info(f"[DL] 清理 0 字节产物空壳: {filepath.name}")
    except OSError as e:
        logger.warning(f"[DL] 清理空壳失败: {type(e).__name__}: {e}")


async def _watch_vip_progress(vip_dir: Path, task_id: str | None,
                              duration: int) -> None:
    """VIP 直链由 MDA 子进程写临时文件，不经过 _stream_download，进度要单独采。

    MDA 先写隐藏的 .xxx.part 再改名；这里定时累加临时目录里所有文件大小。
    按 mp3_320（≈40 kB/s）和歌曲秒数估算总量只用于显示百分比，
    最终是否成功仍以 MDA 返回、试听校验和产物落盘为准。
    """
    if not task_id:
        return
    expected = max(0, int(duration or 0)) * 40000
    while True:
        total = 0
        try:
            for f in vip_dir.rglob("*"):
                try:
                    if f.is_file():
                        total += f.stat().st_size
                except OSError:
                    pass
        except OSError:
            pass
        if total > 0:
            pct = min(total / expected, 0.999) if expected else 0.0
            download_queue.update_progress(
                task_id, progress=pct, downloaded_size=total, file_size=expected)
        await asyncio.sleep(0.2)


async def _run_download_chain(song: SongInfo, filepath: Path,
                              task_id: str | None) -> Path | None:
    """按源优先级逐个尝试，第一个成功即返回。

    2026-10-19 实测后重新排序并剔除两个长期失效的源：
      · itzo.cn  —— 域名解析失败（getaddrinfo failed），站点已下线，
                    每次尝试都要白等一次 DNS 超时。**已移除**
      · migu     —— 搜索接口返回 text/html 而非 JSON，源已失效。
                    **已移除**
    保留的顺序按实测成功率和速度排：
      1. 平台自身直链（网易云/QQ/酷我，视 song.platform 而定）
      2. gequbao  实测 1.9s 拿到真 MP3
      2.5 gequke  2026-12-31 新增，歌曲宝同级备源（换链后落酷我 CDN）
      3. kuwo     实测 1.4s，antiserver 返回真 MP3
      4. kugou    实测 1.3s
      4.5 migu    2026-12-31 复活（search_all.do + listen-url，128k mp3 整曲）
      5. soda     实测 2.6s，返回 audio/mp4（后面会转 mp3）
      6. yt-dlp   兜底（视频向/特殊源）
    """
    result: Path | None = None
    check_download_status(task_id)

    async def _try(label: str, coro_factory, expect_duration: int = 0,
                   source_timeout: int = 0) -> None:
        """跑一个源；取消/暂停必须原样透出，其余异常记日志后跳过。

        expect_duration：该源承诺的**整曲**时长（秒）。汽水这类源只给
        试听片段的直链，必须有整曲时长做基准才能识别出"下到的不是整首"。
        优先级：源自报 > 歌单/搜索给的 song.duration。

        source_timeout：这一级的**独立**超时上限（秒）。
        2026-10-24 实测：歌曲宝响应波动极大（2.2s ~ 27.3s），偶尔整站
        不回包，一级卡住就够吃掉整首的 90s 预算 —— 后面的源一个都轮不到，
        整首歌直接判失败。给每级单独封顶后，卡住的级只损失自己那一份
        预算，链路继续往下走。
        """
        nonlocal result
        if result:
            return
        # 用户已点停止：不能再启动下一级源（尤其 VIP 线程返回后往往已过取消点）
        check_download_status(task_id)
        logger.info(f"[{label}] Searching...")
        try:
            if source_timeout:
                u = await asyncio.wait_for(coro_factory(), timeout=source_timeout)
            else:
                u = await coro_factory()
            if not u:
                return
            check_download_status(task_id)
            # 试听判据用的时长基准：源自报优先，其次用 song.duration
            baseline = expect_duration or song.duration
            if u and await _stream_download(u, filepath, task_id, baseline):
                result = filepath
        except asyncio.TimeoutError:
            logger.warning(
                f"[{label}] 超过 {source_timeout}s 源级预算，跳过该源")
            _note_failure(task_id, f"{label} 源级超时")
        except (PauseException, CancelException):
            raise
        except Exception as e:
            logger.error(f"[{label}] Error: {e}")
            _note_failure(task_id, f"{label}: {type(e).__name__}: {e}")

    # Step 0: VIP 官方直链（网易云已登录时优先）
    # ── 2026-12-08 新增 ─────────────────────────────────────────────
    # 登录态下 MDA 走签名接口，命中账号权益（黑胶 VIP → 真 320k）。
    # 只在网易云曲子上试：其它平台的登录态 DLK 没有；song_id 缺失时
    # MDA 也无从签名。任何失败静默往下走原有链路，行为与未加此级一致。
    #
    # 产物先落**独立临时目录**再搬进 filepath：超时后 MDA 线程仍会继续
    # 写盘（wait_for 取消不了 to_thread 里的线程），若让它直接写最终路径，
    # 就会把已经回退成功的文件覆盖掉、并与另一源的流式写入撞成坏文件。
    if song.platform == "netease" and song.song_id and vip_enabled():
        logger.info("[vip] 网易云已登录，尝试官方直链（VIP 音质）…")
        import tempfile
        vip_dir = Path(tempfile.mkdtemp(prefix="dlk_vip_"))
        fut = None

        def _cleanup_vip_dir(_fut=None) -> None:
            """无论线程何时收尾，清掉临时目录（失败/超时都不留垃圾）。"""
            try:
                shutil.rmtree(vip_dir, ignore_errors=True)
            except Exception:  # noqa: BLE001
                pass

        try:
            from .platforms.mda import MDAPlatform
            mda = MDAPlatform()
            fut = asyncio.ensure_future(
                asyncio.to_thread(mda.vip_download, song, vip_dir))
            watch_task = (asyncio.create_task(_watch_vip_progress(
                vip_dir, task_id, song.duration)) if task_id else None)
            timed_out = False
            try:
                # shield：超时不取消线程（to_thread 里的子进程取消不掉），
                # 只放弃这次结果，临时目录交给 done_callback 收尾。
                got = await asyncio.wait_for(
                    asyncio.shield(fut), timeout=_SOURCE_TIMEOUT_VIP)
            except asyncio.TimeoutError:
                timed_out = True
                got = None
                logger.warning(f"[vip] 超过 {_SOURCE_TIMEOUT_VIP}s 源级预算，回退原有链路")
            finally:
                if watch_task is not None:
                    watch_task.cancel()
                    try:
                        await watch_task
                    except asyncio.CancelledError:
                        pass

            # VIP 子进程线程无法硬杀，但结果回来时若任务已停止/暂停，
            # 不得把产物落盘，也不得继续回退后面的第三方源。
            check_download_status(task_id)

            if isinstance(got, (str, Path)) and Path(got).is_file():
                cand = Path(got)
                if (await _looks_like_preview_async(cand, song.duration)
                        or await _looks_like_overlong_async(cand, song.duration)):
                    logger.warning(f"[vip] 产物时长异常（试听或错配循环），弃用并回退原有链路: {cand.name}")
                else:
                    filepath.parent.mkdir(parents=True, exist_ok=True)
                    cand.replace(filepath)
                    _partial_source.pop(str(filepath), None)
                    result = filepath
                    logger.info(f"[vip] VIP 直链已就位: {filepath.name}")

            if fut.done():
                _cleanup_vip_dir()
            elif timed_out:
                fut.add_done_callback(_cleanup_vip_dir)
        except (PauseException, CancelException):
            if fut is not None and not fut.done():
                fut.cancel()
            _cleanup_vip_dir()
            raise
        except Exception as e:  # noqa: BLE001
            if fut is not None and not fut.done():
                fut.add_done_callback(_cleanup_vip_dir)
            else:
                _cleanup_vip_dir()
            logger.info(f"[vip] 未拿到 VIP 直链（回退原有链路）: {type(e).__name__}: {e}")

    # Step 1: 平台自身直链（网易云 / QQ音乐 / 酷我 / 汽水）
    # ── 2026-10-20 审查 P1-13 修正 ─────────────────────────────────────
    # 早先 Step 1 直接在裸 try 外调用 _get_download_url —— QQ 音乐的
    # get_song_url 没有内部 try/except，resp.json() 抛异常时整条链路直接
    # 废掉，后面 5 个后备源一个都不试。现在统一走 _try 包装，异常记日志
    # 后跳到下一源。
    await _try("platform", lambda: _get_download_url(song),
               source_timeout=_SOURCE_TIMEOUT_PLATFORM)

    # Step 2~4: 第三方源（只给 URL 的源）
    await _try("gequbao", lambda: gequbao_search(song.title, song.artist),
               source_timeout=_SOURCE_TIMEOUT_THIRD_PARTY)
    # 2026-12-31：歌曲宝同级备源（歌曲宝人机验证/超时是主要瓶颈）
    await _try("gequke", lambda: gequke_search(song.title, song.artist),
               source_timeout=_SOURCE_TIMEOUT_THIRD_PARTY)
    await _try("kuwo", lambda: kuwo_search(song.title, song.artist),
               source_timeout=_SOURCE_TIMEOUT_THIRD_PARTY)
    await _try("kugou", lambda: kugou_search(song.title, song.artist, song.song_id or ""),
               source_timeout=_SOURCE_TIMEOUT_THIRD_PARTY)
    # 2026-12-31：咪咕复活（无登录态只给 PQ 128k mp3，整曲非试听）
    await _try("migu", lambda: migu_search(song.title, song.artist),
               source_timeout=_SOURCE_TIMEOUT_THIRD_PARTY)

    # Step 5: soda —— 这一级自带整曲时长与试听区间，必须单独处理。
    # 汽水的直链是**分段试听**（实测 30/60 秒），不给基准的话片段会
    # 伪装成完整歌曲落盘（2026-10-24 实测：60 秒试听转 mp3 后 1.5 MB，
    # 远超 300 KB 兜底线，字节启发式完全抓不住）。
    #
    # ── 2026-10-24：汽水歌曲若带 track_id（歌单解析出来的都带），
    # 直接用 track_id 取直链，**完全绕开搜索**。
    # 原因：汽水搜索根本不返回原唱（实测 80 条 0 原唱），搜索匹配这条路
    # 对汽水注定选到翻唱；而 track_id 是精确的。
    if not result:
        logger.info("[soda] Searching...")
        try:
            info = None
            if song.platform == "soda" and song.song_id:
                # 有 track_id：走精确路径
                info = await asyncio.wait_for(
                    soda_get_info_by_id(song.song_id),
                    timeout=_SOURCE_TIMEOUT_THIRD_PARTY)
            if not info:
                info = await asyncio.wait_for(
                    soda_search_info(song.title, song.artist),
                    timeout=_SOURCE_TIMEOUT_THIRD_PARTY)
            if info:
                dur = int(info.get("duration") or 0)
                if dur:
                    logger.info(f"[soda] 整曲时长 {dur}s，试听区间 "
                                f"[{info.get('preview_start')}, {info.get('preview_end')}]")
                if await _stream_download(info["url"], filepath, task_id,
                                          dur or song.duration):
                    result = filepath
        except asyncio.TimeoutError:
            logger.warning(f"[soda] 超过 {_SOURCE_TIMEOUT_THIRD_PARTY}s 源级预算，"
                           f"跳过该源")
            _note_failure(task_id, "soda 源级超时")
        except (PauseException, CancelException):
            raise
        except Exception as e:
            logger.error(f"[soda] Error: {e}")
            _note_failure(task_id, f"soda: {type(e).__name__}: {e}")

    # Step 6: yt-dlp 兜底
    if not result:
        logger.info("[yt-dlp] Searching...")
        try:
            result = await _download_via_ytdlp(song, filepath)
        except (PauseException, CancelException):
            raise
        except Exception as e:
            logger.error(f"[yt-dlp] Failed: {e}")
            _note_failure(task_id, f"yt-dlp: {type(e).__name__}: {e}")

    return result


async def _stream_download(url: str, filepath: Path, task_id: str = None,
                           duration_sec: int = 0) -> bool:
    try:
        check_download_status(task_id)
        headers = {}
        if "music.163.com" in url or "163.com" in url:
            headers["Referer"] = "https://music.163.com/"
        headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        
        # 断点续传：只有这份半截文件确实是同一个源留下来的才续，
        # 否则（换了源 / 来源不明）视为「上次已完整下载」直接跳过重下。
        #
        # ── 2026-10-20 审查 P0 修正 ─────────────────────────────────────
        # 早先的 else 分支是无条件 unlink —— 一首歌成功下载后
        # _partial_source 已 pop，用户重试 / 重复点击 / 歌单含重复曲目时，
        # 完整产物会被当作「残留」删掉；若本次 6 级链路恰好全失败，
        # 用户已下载的文件就凭空消失。同名同歌手两首 + batch_size≥2 时
        # 更会两个任务并发 open("wb") 同一文件交错写坏。
        # 现在：不在 _partial_source 里的现存文件 = 上次完整下载的产物，
        # 直接返回 True（download_song 会照常做后处理打标签）。
        # 想强制重下：先删文件再点下载（rename_strategy=overwrite 的语义
        # 也由调用方在删除时体现，音乐链保持「已存在即跳过」）。
        downloaded_bytes = 0
        if filepath.exists():
            if _partial_source.get(str(filepath)) == url:
                downloaded_bytes = filepath.stat().st_size
            if downloaded_bytes > 0:
                headers["Range"] = f"bytes={downloaded_bytes}-"
                logger.info(f"[Resume] 同源续传，从 {downloaded_bytes} 字节继续")
            else:
                size = filepath.stat().st_size
                if size > 0:
                    logger.info(
                        f"[Skip] 产物已存在（{size} B，非半截残留），跳过下载: "
                        f"{filepath.name}"
                    )
                    _partial_source.pop(str(filepath), None)
                    return True
                # 0 字节的空壳才删（与 _drop_empty_artifact 同一语义）
                filepath.unlink(missing_ok=True)
        _partial_source[str(filepath)] = url

        async with httpx.AsyncClient(timeout=120, follow_redirects=True, headers=headers) as client:
            async with client.stream("GET", url) as resp:
                # 处理 Range 响应
                if downloaded_bytes > 0 and resp.status_code == 416:
                    # 服务器返回 416 表示请求范围无效，通常意味着文件已完整下载
                    # 但需要检查是否为试听片段（P1-14 修复）
                    if await _looks_like_preview_async(filepath, duration_sec):
                        logger.warning(f"[Preview] 文件已下载但疑似试听片段: {filepath.name}")
                        _note_failure(task_id, "试听片段（会员/版权限制）")
                        filepath.unlink(missing_ok=True)
                        _partial_source.pop(str(filepath), None)
                        return False
                    # 2026-12-31：续传"已完成"的 416 分支同样要拦超长错配
                    # （此前只拦了试听，循环/合集产物会在这里被当成完整文件收下）
                    if await _looks_like_overlong_async(filepath, duration_sec):
                        logger.warning(
                            "[DL] 时长异常（疑似错配的循环/合集视频），丢弃并让位下一级源: "
                            + filepath.name
                        )
                        _note_failure(task_id, "音频时长异常（疑似错配/循环/合集）")
                        filepath.unlink(missing_ok=True)
                        _partial_source.pop(str(filepath), None)
                        return False
                    logger.info("[Resume] 文件已下载完成")
                    _partial_source.pop(str(filepath), None)
                    return await _ensure_mp3(filepath)
                
                if resp.status_code == 206:
                    # 服务器支持 Range 请求，追加写入
                    mode = "ab"
                else:
                    # 服务器不支持 Range，重新下载
                    if downloaded_bytes > 0:
                        logger.warning("[Resume] 服务器不支持 Range 请求，重新下载")
                    downloaded_bytes = 0
                    mode = "wb"
                
                resp.raise_for_status()
                # Verify it's actually audio, not HTML error page
                ct = resp.headers.get("content-type", "")
                if "text/html" in ct:
                    # 没写入任何字节，半截文件（若有）仍属于同一源，保留以便续传
                    logger.warning("[DL error] Got HTML instead of audio (wrong Referer?)")
                    _note_failure(task_id, "格式不支持：返回网页而非音频")
                    return False

                # 总大小：Content-Length 是本次响应的长度，加上已续传的字节
                # 才是整首的大小。服务器没给（chunked）就按 0 处理 —— 此时
                # 进度保持「未知」，只能显示已下字节数，不能瞎猜百分比。
                total_bytes = 0
                try:
                    cl = int(resp.headers.get("content-length") or 0)
                except (TypeError, ValueError):
                    cl = 0
                if cl > 0:
                    total_bytes = downloaded_bytes + cl

                with open(filepath, mode) as f:
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        # 检查取消/暂停状态
                        check_download_status(task_id)
                        f.write(chunk)

                        # 更新下载进度。
                        # 早先这里把 progress 写死 0.0，前端 queue.js 用
                        # `task.progress * 100` 算进度条宽度 → 音乐任务的
                        # 进度条永远是空条、ETA 永远是 --，只有速度在动。
                        # 视频走 yt-dlp 有真实进度，对比之下特别像 bug。
                        if task_id:
                            downloaded_bytes += len(chunk)
                            pct = (downloaded_bytes / total_bytes) if total_bytes > 0 else 0.0
                            download_queue.update_progress(
                                task_id,
                                progress=min(pct, 0.999),  # 1.0 留给完成态
                                downloaded_size=downloaded_bytes,
                                file_size=total_bytes,
                            )
        
        # 产物扩展名固定 .mp3，必须保证内容真的是 MP3：itzo 的 QQ 源给的是
        # m4a，这里转一道，避免"文件名写 mp3、里面装 AAC"（tagger 也打不进去）
        if not await _ensure_mp3(filepath):
            logger.warning("[DL error] 产物不是可接受的 MP3，丢弃")
            _note_failure(task_id, "不支持的音频格式")
            filepath.unlink(missing_ok=True)
            _partial_source.pop(str(filepath), None)
            return False
        # 2026-10-24：实测并记录真实码率。第三方源声称的码率不可信，
        # 转码/落盘后必须实测。注意：CBR 320 转码不会把 128k 源"变胖"成
        # 真 320k —— 这里报的是 ffprobe 解出来的实际 bit_rate。
        actual_kbps = await probe_audio_bitrate(filepath)
        if actual_kbps:
            logger.info(f"[DL] 真实码率 {actual_kbps}kbps: {filepath.name}")
        else:
            logger.warning(f"[DL] 无法探测真实码率（无 ffprobe 或探测失败）: {filepath.name}")
        # P0-2：试听片段拦截。版权曲的源给的就是几秒预览（T3 实测 3 首
        # 5-6s / ≈83KB，判据见 _looks_like_preview_async），魔数是合法 MP3、
        # 下载也"成功"，落盘却是一首假歌。判为试听则删除并返回 False，
        # 让下载链把这一级当失败、继续试下一级源。
        #
        # 2026-10-24：改用 ffprobe 精确时长判据。字节启发式对汽水的
        # 30/60 秒试听完全失效（972 KB / 转码后 1.5 MB，都在 300 KB
        # 兜底线之上），60 秒试听会伪装成完整歌曲落盘。
        if await _looks_like_preview_async(filepath, duration_sec):
            logger.warning(
                f"[DL] 疑似试听片段（{filepath.stat().st_size} B"
                + (f"，整曲≈{duration_sec}s" if duration_sec else "")
                + "），丢弃并让位下一级源: "
                + filepath.name
            )
            _note_failure(task_id, "试听片段（会员/版权限制）")
            filepath.unlink(missing_ok=True)
            _partial_source.pop(str(filepath), None)
            return False
        if await _looks_like_overlong_async(filepath, duration_sec):
            logger.warning(
                f"[DL] 时长异常（疑似错配的循环/合集视频），丢弃并让位下一级源: "
                + filepath.name
            )
            _note_failure(task_id, "音频时长异常（疑似错配/循环/合集）")
            filepath.unlink(missing_ok=True)
            _partial_source.pop(str(filepath), None)
            return False
        _partial_source.pop(str(filepath), None)
        return True
    except (PauseException, CancelException):
        # 取消/暂停必须往上抛，否则会被当成"这一级失败"继续试下一级
        raise
    except Exception as e:
        logger.error(f"[DL error] {type(e).__name__}: {e}")
        _note_failure(task_id, f"网络错误: {type(e).__name__}: {e}")
        return False


def _looks_like_mp3(path: Path) -> bool:
    """按魔数判断是否 MP3（ID3 标签头或帧同步字）。"""
    try:
        with path.open("rb") as f:
            head = f.read(3)
    except OSError:
        return False
    if len(head) < 3:
        return False
    if head[:3] == b"ID3":
        return True
    return head[0] == 0xFF and (head[1] & 0xE0) == 0xE0


async def _ensure_mp3(path: Path) -> bool:
    """确保落盘的是 MP3；非 MP3（如 m4a）用 ffmpeg 转码。"""
    if not path.exists() or path.stat().st_size == 0:
        return False
    if _looks_like_mp3(path):
        return True
    return await _transcode_to_mp3(path)


async def _transcode_to_mp3(path: Path, bitrate: int = 320) -> bool:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        logger.warning("[DL] 未找到 ffmpeg，无法把非 MP3 音频转成 MP3")
        return False
    tmp = path.with_name(path.name + ".tmp.mp3")
    # 剥掉原容器元数据，标签交给 tagger 统一写。
    # 2026-10-24：从 `-q:a 0`（VBR"最好"）改为 CBR `-b:a {bitrate}k`。
    # 原因：需求「MP3 320k 优先，不够降级」。用 CBR 320 转码，源质量足够
    # 时产物就是真 320k；源是 128k 时转出来仍是 128k（不会凭空长胖），
    # 真实码率由调用方用 ffprobe 测出并标注，不在文件名/标签里撒谎。
    cmd = [ffmpeg, "-y", "-i", str(path), "-vn", "-map_metadata", "-1",
           "-codec:a", "libmp3lame", "-b:a", f"{bitrate}k", str(tmp)]
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW)
        _, stderr = await asyncio.wait_for(proc.communicate(), timeout=180)
    except asyncio.TimeoutError:
        # P1-17 修复：超时后必须显式终止子进程，否则 ffmpeg 会继续运行
        if proc and proc.returncode is None:
            logger.warning("[DL] ffmpeg 转码超时，终止子进程")
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        tmp.unlink(missing_ok=True)
        return False
    except Exception as e:
        logger.warning(f"[DL] 转码失败: {type(e).__name__}: {e}")
        # P1-17 修复：异常时也要清理子进程
        if proc and proc.returncode is None:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
        tmp.unlink(missing_ok=True)
        return False
    if proc.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
        tail = (stderr or b"").decode(errors="replace").strip()[-200:]
        logger.warning(f"[DL] 转码失败 (rc={proc.returncode}): {tail}")
        tmp.unlink(missing_ok=True)
        return False
    tmp.replace(path)
    return True


async def _get_download_url(song: SongInfo) -> str | None:
    if song.url: return song.url
    platform = PLATFORM_MAP.get(song.platform)
    if not platform: return None
    url = await platform.get_song_url(song)
    if url: song.url = url
    return url


async def resolve_play_url(song: SongInfo) -> tuple[str, str] | None:
    """只解析「可试听的音频直链」，不下载 —— 给播放器的试听/预览用。

    与 _run_download_chain 用同一批源、同一优先级（平台直链 → 歌曲宝 →
    酷我 → 酷狗），但**拿到音频 URL 就返回**，不做 _stream_download 落盘。
    这样前端 <audio> 直接吃这条 URL，能拖进度条、秒开。

    必须验真：网易云的 outer 外链对无版权/VIP 曲会 302 到
    ``music.163.com/404``（返回 200 + text/html 107KB 网页）。只看
    「有没有 URL」会把 404 网页当成可播直链交给 <audio>，表现是点了
    没声音还不报错。所以这里用一次小 Range 请求探内容类型。

    返回 (url, source_label)；全失败返回 None。
    汽水是分段试听（实测 30/60 秒），不能当整曲预览源，这里不接它。
    """
    cands: list[tuple[str, any]] = []
    if song.platform in PLATFORM_MAP:
        cands.append(("platform", lambda: _get_download_url(song)))
    cands += [
        ("gequbao", lambda: gequbao_search(song.title, song.artist)),
        ("gequke", lambda: gequke_search(song.title, song.artist)),
        ("kuwo", lambda: kuwo_search(song.title, song.artist)),
        ("kugou", lambda: kugou_search(song.title, song.artist, song.song_id or "")),
        ("migu", lambda: migu_search(song.title, song.artist)),
    ]
    for label, factory in cands:
        try:
            u = await asyncio.wait_for(factory(), timeout=_SOURCE_TIMEOUT_THIRD_PARTY)
        except asyncio.TimeoutError:
            logger.warning(f"[preview] {label} 解析超时，换下一源")
            continue
        except Exception as e:  # noqa: BLE001
            logger.info(f"[preview] {label} 失败: {type(e).__name__}: {e}")
            continue
        if not u:
            continue
        if await _is_playable_audio(u):
            return u, label
        logger.info(f"[preview] {label} 给的地址不是可播音频（多为无版权/需付费），换下一源")
    return None


async def _is_playable_audio(url: str) -> bool:
    """小 Range 探测：这条 URL 是否真给音频。

    只看 Content-Type 是否 audio/*，并接受 200/206。HEAD 有些 CDN 不支持，
    所以用 GET + bytes=0-2047（拿 2KB 就断），既验类型又不拖带宽。
    """
    try:
        async with httpx.AsyncClient(timeout=12, follow_redirects=True,
                                     trust_env=False) as c:
            r = await c.get(url, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36",
                "Referer": "https://music.163.com/",
                "Range": "bytes=0-2047"})
            ct = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
            return r.status_code in (200, 206) and ct.startswith("audio/")
    except Exception as e:  # noqa: BLE001
        logger.info(f"[preview] 探流失败: {type(e).__name__}: {e}")
        return False


async def _download_via_ytdlp(song: SongInfo, filepath: Path) -> Path:
    from .generic_video import _yt_dlp_cmd

    cmd_base = _yt_dlp_cmd()
    if not cmd_base:
        raise RuntimeError("yt-dlp 不可用：未找到独立 yt-dlp 且当前为打包环境")
    query = f"{song.title} {song.artist}"
    output_template = str(filepath.with_suffix("")) + ".%(ext)s"
    errors: list[str] = []
    # 跑之前先记下已有产物，成功必须是本次新写出来的（否则上次中断留下的
    # 半截文件会被当成成功）
    before = _artifact_state(filepath, song)
    for search_prefix in ["ytsearch1", "bilisearch1"]:
        cmd = [*cmd_base, "-f", "bestaudio", "--extract-audio", "--audio-format", "mp3",
               "--audio-quality", "0", "-o", output_template, "--no-playlist",
               "--max-downloads", "1", "--socket-timeout", "15",
               f"{search_prefix}:{query}"]
        _ff = resolve_ffmpeg()
        if _ff:
            cmd += ["--ffmpeg-location", str(Path(_ff).parent)]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            creationflags=CREATE_NO_WINDOW)
        try:
            # 整体超时（--socket-timeout 只管 socket 层），防死链挂住下载槽位
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=YTDLP_TOTAL_TIMEOUT_SEC)
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise  # 取消信号必须继续上抛，不能吞
        except asyncio.TimeoutError:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            logger.warning(f"[DL] yt-dlp 整体超时（{YTDLP_TOTAL_TIMEOUT_SEC}s）: {query}")
            continue

        # 成功与否只看产物，不看退出码：--max-downloads 1 命中后 yt-dlp 以
        # 101 (Aborting remaining downloads) 退出，音频其实已完整落盘
        # （2026-10-14 实测：rc=101 + 文件 7.26MiB 完好）。老逻辑要求
        # rc==0，把下成功的歌报成 "All yt-dlp sources exhausted"。
        actual, state = _artifact_state(filepath, song, return_path=True)
        if actual and state != before and actual.stat().st_size > 0:
            # P1-4 修复：yt-dlp 产物也要检查试听片段和 MP3 格式
            if await _looks_like_preview_async(actual, song.duration):
                logger.warning(f"[Preview] yt-dlp 产物疑似试听片段: {actual.name}")
                _drop_empty_artifact(actual)
                continue  # 尝试下一个源
            if await _looks_like_overlong_async(actual, song.duration):
                logger.warning(
                    f"[Mismatch] yt-dlp 产物时长异常（疑似循环/合集视频），弃用: {actual.name}"
                )
                actual.unlink(missing_ok=True)
                continue  # 尝试下一个源
            # 确保是 MP3 格式（可能需要转码）
            if not await _ensure_mp3(actual):
                logger.warning(f"[DL] yt-dlp 产物格式校验失败: {actual.name}")
                _drop_empty_artifact(actual)
                continue
            return actual

        tail = (stderr or b"").decode(errors="replace").strip()[-300:]
        errors.append(f"{search_prefix} rc={proc.returncode}: {tail}")
        logger.warning(f"[yt-dlp] {search_prefix} 未产出文件 (rc={proc.returncode}): {tail[:200]}")
    raise RuntimeError("All yt-dlp sources exhausted: " + " | ".join(errors))


def _artifact_state(filepath: Path, song: SongInfo, return_path: bool = False):
    """定位产物文件并返回 (路径, 状态指纹)；无产物时路径为 None。

    指纹用 (大小, 修改时间) ，用来区分"本次新写"与"历史残留"。
    """
    actual = filepath if filepath.exists() else None
    if actual is None:
        candidates = list(filepath.parent.glob(sanitize_filename(f"{song.title} - {song.artist}.*")))
        actual = candidates[0] if candidates else None
    state = (actual.stat().st_size, actual.stat().st_mtime_ns) if actual else None
    return (actual, state) if return_path else state


async def download_batch(songs, progress=None):
    ok, fail = 0, 0
    for song in songs:
        if await download_song(song, progress): ok += 1
        else: fail += 1
    return ok, fail
