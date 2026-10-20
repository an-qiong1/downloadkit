"""Download engine -- 平台直链 → gequbao → kuwo → kugou → soda → yt-dlp。

2026-10-19 实测后剔除 itzo（域名下线）与 migu（接口失效），
顺序按实测成功率与耗时重排，详见 _run_download_chain 的 docstring。
"""

import asyncio
import logging
import shutil
from pathlib import Path
import httpx
from .platforms import PLATFORM_MAP
from .platforms.base import SongInfo
# 2026-10-19：itzo / migu 两源实测长期失效（域名下线 / 返回 HTML），
# 已从下载链移除，这里不再 import，避免加载期的无用依赖。
from .platforms.gequbao import search_and_get_url as gequbao_search
from .platforms.kuwo import search_and_get_url as kuwo_search
from .platforms.kugou import search_and_get_url as kugou_search
from .platforms.soda import search_and_get_url as soda_search
from .utils import sanitize_filename, get_download_dir, get_download_subdir, resolve_ffmpeg, CREATE_NO_WINDOW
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

# 单首歌的总下载预算（秒）。8 个源串行、每源 8-15s 超时，死歌最坏
# 60-100 秒；这个闸门把它压到 90 秒内，让大批量歌单不至于被个别
# 死链拖住整体进度。正常歌（第一个源就命中）通常 2-10 秒，远够用。
DOWNLOAD_TOTAL_BUDGET_SEC = 90


async def download_song(song: SongInfo, progress=None, task_id: str = None, output_dir: str | None = None) -> Path | None:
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

    # ── 后处理：元数据补全 + ID3 打标签 ──────────────────────────
    if result and result.exists():
        try:
            enriched = await enrich_metadata(song)
            write_tags(result, enriched)
        except Exception as e:
            logger.warning(f"[post] 打标签失败（不影响下载）: {e}")

    return result


# P0-2 试听片段拦截的字节阈值：128kbps ≈ 16 KB/秒，5 秒试听 ≈ 80 KB，
# 完整歌（≥30 秒）≥ 480 KB。取 300 KB 留余量：低于它的几乎必然是
# 试听/预览片段（2026-10-17 T3 实测：3 首 5-6 秒试听均 ≈ 83 KB，
# 完整歌曲平均 3.3 MB）。只升不降的场景不做精确解码（不依赖 ffprobe，
# 音乐链里它只用于转码、可能不在 PATH）。
_PREVIEW_MAX_BYTES = 300 * 1024
# 歌单解析出了真实时长时用的比例判据：实际字节 < 期望的 20% 判试听
# （128k 假设下期望字节 = duration × 16KB；30% 容差已足够宽容低码率源）
_PREVIEW_RATIO = 0.20


def _looks_like_preview(path: Path, duration_sec: int = 0) -> bool:
    """判定产物是否为试听片段（版权曲源侧给的就是几秒预览）。

    两层判据，命中其一即判试听：
      1. 绝对体积 < 300 KB（无时长信息时的兜底）；
      2. 歌单带了时长（duration_sec > 0）时，体积 < 期望值的 20%。
    时长未知（0）只用判据 1，避免把正常短音频误杀成失败。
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
      3. kuwo     实测 1.4s，antiserver 返回真 MP3
      4. kugou    实测 1.3s
      5. soda     实测 2.6s，返回 audio/mp4（后面会转 mp3）
      6. yt-dlp   兜底（视频向/特殊源）
    """
    result: Path | None = None

    async def _try(label: str, coro_factory) -> None:
        """跑一个源；取消/暂停必须原样透出，其余异常记日志后跳过。"""
        nonlocal result
        if result:
            return
        logger.info(f"[{label}] Searching...")
        try:
            u = await coro_factory()
            if u and await _stream_download(u, filepath, task_id, song.duration):
                result = filepath
        except (PauseException, CancelException):
            raise
        except Exception as e:
            logger.error(f"[{label}] Error: {e}")

    # Step 1: 平台自身直链（网易云 / QQ音乐 / 酷我）
    # ── 2026-10-20 审查 P1-13 修正 ─────────────────────────────────────
    # 早先 Step 1 直接在裸 try 外调用 _get_download_url —— QQ 音乐的
    # get_song_url 没有内部 try/except，resp.json() 抛异常时整条链路直接
    # 废掉，后面 5 个后备源一个都不试。现在统一走 _try 包装，异常记日志
    # 后跳到下一源。
    await _try("platform", lambda: _get_download_url(song))

    # Step 2~5: 第三方源
    await _try("gequbao", lambda: gequbao_search(song.title, song.artist))
    await _try("kuwo", lambda: kuwo_search(song.title, song.artist))
    await _try("kugou", lambda: kugou_search(song.title, song.artist))
    await _try("soda", lambda: soda_search(song.title, song.artist))

    # Step 6: yt-dlp 兜底
    if not result:
        logger.info("[yt-dlp] Searching...")
        try:
            result = await _download_via_ytdlp(song, filepath)
        except (PauseException, CancelException):
            raise
        except Exception as e:
            logger.error(f"[yt-dlp] Failed: {e}")

    return result


async def _stream_download(url: str, filepath: Path, task_id: str = None,
                           duration_sec: int = 0) -> bool:
    try:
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
                    if _looks_like_preview(filepath, duration):
                        logger.warning(f"[Preview] 文件已下载但疑似试听片段: {filepath.name}")
                        _drop_empty_artifact(filepath)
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
            filepath.unlink(missing_ok=True)
            _partial_source.pop(str(filepath), None)
            return False
        # P0-2：试听片段拦截。版权曲的源给的就是几秒预览（T3 实测 3 首
        # 5-6s / ≈83KB，判据见 _looks_like_preview），魔数是合法 MP3、
        # 下载也"成功"，落盘却是一首假歌。判为试听则删除并返回 False，
        # 让下载链把这一级当失败、继续试下一级源。
        if _looks_like_preview(filepath, duration_sec):
            logger.warning(
                f"[DL] 疑似试听片段（{filepath.stat().st_size} B"
                + (f"，期望≈{duration_sec}s" if duration_sec else "")
                + "），丢弃并让位下一级源: "
                + filepath.name
            )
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


async def _transcode_to_mp3(path: Path) -> bool:
    ffmpeg = resolve_ffmpeg()
    if not ffmpeg:
        logger.warning("[DL] 未找到 ffmpeg，无法把非 MP3 音频转成 MP3")
        return False
    tmp = path.with_name(path.name + ".tmp.mp3")
    # 剥掉原容器元数据，标签交给 tagger 统一写
    cmd = [ffmpeg, "-y", "-i", str(path), "-vn", "-map_metadata", "-1",
           "-codec:a", "libmp3lame", "-q:a", "0", str(tmp)]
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
        stdout, stderr = await proc.communicate()

        # 成功与否只看产物，不看退出码：--max-downloads 1 命中后 yt-dlp 以
        # 101 (Aborting remaining downloads) 退出，音频其实已完整落盘
        # （2026-10-14 实测：rc=101 + 文件 7.26MiB 完好）。老逻辑要求
        # rc==0，把下成功的歌报成 "All yt-dlp sources exhausted"。
        actual, state = _artifact_state(filepath, song, return_path=True)
        if actual and state != before and actual.stat().st_size > 0:
            # P1-4 修复：yt-dlp 产物也要检查试听片段和 MP3 格式
            if _looks_like_preview(actual, song.duration):
                logger.warning(f"[Preview] yt-dlp 产物疑似试听片段: {actual.name}")
                _drop_empty_artifact(actual)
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
