"""歌单解析 / 批量下载 / 补下失败项 / 一键停止路由。

从 server.py 拆出：/api/playlist、/api/playlist/batch-download、
/api/playlist/batch/{task_id}[ /retry-failed | /cancel ]。
_finalize_batch / _make_batch_download_func 是本域内部件，但 account 域的
/api/account/download（账号歌单勾选入队）会复用，因此一并暴露。
共享状态 _downloads 来自 downloadkit.routes._state（与 server 同一实例）。
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import asyncio
import time
import uuid
import logging

from downloadkit.playlist import parse_playlist
from downloadkit.downloader import download_song, get_last_failure_reason
from downloadkit.download_queue import (
    download_queue, TaskStatus, DownloadTask,
    AUTO_RETRY_MAX, RETRYABLE_ERROR_KINDS,
    classify_download_error, compute_auto_retry_delay,
)
from downloadkit.routes._state import _downloads
from downloadkit.routes.music import PlaylistRequest

logger = logging.getLogger(__name__)

router = APIRouter()

# 歌单批次级自动补下定时器：batch_tid -> asyncio.Task（仅进程内）
_batch_retry_tasks: dict[str, asyncio.Task] = {}

@router.post("/api/playlist")
async def api_playlist(req: PlaylistRequest):
    try:
        pl = await parse_playlist(req.url)
        return {
            "name": pl.name,
            "platform": pl.platform,
            "song_count": pl.song_count,
            "songs": [
                {
                    "title": s.title,
                    "artist": s.artist,
                    "album": s.album,
                    "platform": s.platform,
                    "song_id": s.song_id,
                }
                for s in pl.songs
            ],
        }
    except ValueError as e:
        raise HTTPException(400, str(e))


# --- 歌单批量下载 endpoints ---

class PlaylistBatchDownloadRequest(BaseModel):
    url: str
    batch_size: int = 5  # 同时下载的歌曲数（对应 download_queue 的并发数）


def _cancel_batch_auto_retry(batch_tid: str) -> None:
    handle = _batch_retry_tasks.pop(batch_tid, None)
    if handle is not None and not handle.done():
        handle.cancel()


def _entry_retry_count(info: dict, idx: int, entry=None) -> int:
    """该曲目已用掉的自动补下次数（批次级计数 + 条目计数取大）。"""
    try:
        batch_side = int((info.get("_song_retry_counts") or {}).get(idx, 0) or 0)
    except (TypeError, ValueError):
        batch_side = 0
    try:
        entry_side = int((entry or {}).get("retry_count", 0) or 0)
    except (TypeError, ValueError):
        entry_side = 0
    return max(batch_side, entry_side)


def _maybe_schedule_batch_auto_retry(batch_tid: str, info: dict) -> bool:
    """批次收尾时判断是否有可重试失败项，有则安排下一轮自动补下。

    只挑失败分类在白名单内的条目；已完成曲目不动。批次级与条目级
    同时记录 retry_count / next_retry_at，前端横幅据此显示
    “自动补下中（1/2 次）”。
    """
    if info.get("auto_retry_pending"):
        return False
    if info.get("status") == "cancelled":
        return False
    songs_state = info.get("songs", {})
    retryable_idx = []
    for idx, s in songs_state.items():
        if not isinstance(s, dict) or s.get("status") != "failed":
            continue
        kind = s.get("last_error_kind") or classify_download_error(s.get("error"))
        s["last_error_kind"] = kind
        if kind in RETRYABLE_ERROR_KINDS:
            retryable_idx.append(idx)
    if not retryable_idx:
        info["auto_retry_pending"] = False
        info.pop("next_retry_at", None)
        return False

    round_done = int(info.get("retry_count", 0) or 0)
    if round_done >= AUTO_RETRY_MAX:
        info["auto_retry_pending"] = False
        info.pop("next_retry_at", None)
        logger.info(
            f"[Playlist Batch] 自动补下已达上限 {AUTO_RETRY_MAX} 次，"
            f"保留 {len(retryable_idx)} 首失败等待手动补下: {batch_tid}"
        )
        return False

    next_round = round_done + 1
    delay = compute_auto_retry_delay(round_done)
    next_at = time.time() + delay
    info["auto_retry_pending"] = True
    info["retry_count"] = next_round
    info["next_retry_at"] = next_at
    for idx in retryable_idx:
        entry = songs_state[idx]
        entry["retry_count"] = next_round
        entry["next_retry_at"] = next_at
    if not _schedule_batch_auto_retry(batch_tid, next_round, delay):
        logger.warning(
            f"[Playlist Batch] 无法挂自动补下定时器（无事件循环）: {batch_tid}"
        )
        return False
    logger.info(
        f"[Playlist Batch] {batch_tid} 有 {len(retryable_idx)} 首临时失败，"
        f"将在 {delay:.1f}s 后自动补下（第 {next_round}/{AUTO_RETRY_MAX} 次）"
    )
    return True


def _schedule_batch_auto_retry(batch_tid: str, round_no: int, delay: float) -> bool:
    _cancel_batch_auto_retry(batch_tid)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    handle = loop.create_task(_batch_auto_retry_waiter(batch_tid, round_no, delay))
    _batch_retry_tasks[batch_tid] = handle
    return True


async def _batch_auto_retry_waiter(batch_tid: str, round_no: int,
                                   delay: float) -> None:
    current = asyncio.current_task()
    try:
        if delay > 0:
            await asyncio.sleep(delay)
        await _auto_requeue_failed(batch_tid, round_no)
    except asyncio.CancelledError:
        raise
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[Playlist Batch] 自动补下调度异常 {batch_tid}: {e}")
    finally:
        if _batch_retry_tasks.get(batch_tid) is current:
            _batch_retry_tasks.pop(batch_tid, None)


async def _auto_requeue_failed(task_id: str, round_no: int) -> int:
    """自动补下：复用「只重跑失败项」的重置逻辑，重新入队本轮可重试条目。"""
    info = _downloads.get(task_id)
    if not isinstance(info, dict) or info.get("type") != "playlist_batch":
        return 0
    if info.get("status") == "cancelled":
        info["auto_retry_pending"] = False
        info.pop("next_retry_at", None)
        return 0
    if int(info.get("retry_count", 0) or 0) != round_no:
        return 0
    if not info.get("auto_retry_pending"):
        return 0

    info["auto_retry_pending"] = False
    info.pop("next_retry_at", None)

    songs_snapshot = info.get("_songs") or []
    songs_state = info.get("songs", {})
    targets = []
    for idx, s in songs_state.items():
        if not isinstance(s, dict) or s.get("status") != "failed":
            continue
        if s.get("retry_count") != round_no or not s.get("next_retry_at"):
            continue
        kind = s.get("last_error_kind") or classify_download_error(s.get("error"))
        if kind in RETRYABLE_ERROR_KINDS:
            targets.append(idx)
    targets.sort()

    if not targets or not songs_snapshot:
        info["status"] = "done"
        info["finished_at"] = time.time()
        return 0

    # 清掉失败终态 + 回退失败计数（只回退本轮重跑的条目，永久失败保留）
    for idx in targets:
        songs_state.pop(idx, None)
    info["failed"] = max(0, int(info.get("failed", 0) or 0) - len(targets))
    counts = info.setdefault("_song_retry_counts", {})
    for idx in targets:
        counts[idx] = round_no

    lane_name = f"batch:{task_id}"
    download_queue.ensure_lane(lane_name, info.get("batch_size") or 5)
    info["status"] = "downloading"
    info.pop("finished_at", None)

    for idx in targets:
        if idx >= len(songs_snapshot):
            continue
        song = songs_snapshot[idx]
        dl_func = _make_batch_download_func(song, idx, task_id)
        await download_queue.add_task(
            task_id=f"{task_id}_s{idx}",
            url=str(song.song_id or ""),
            platform=song.platform or "soda",
            title=f"{idx + 1}. {song.title} - {song.artist}",
            download_func=dl_func,
            lane=lane_name,
            lane_size=info.get("batch_size") or 5,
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
                "lane_size": info.get("batch_size") or 5,
            },
        )
    logger.info(
        f"[Playlist Batch] 自动补下 {task_id}: 第 {round_no}/{AUTO_RETRY_MAX} 次，"
        f"重新入队 {len(targets)} 首（已完成的不重下）"
    )
    return len(targets)


def _finalize_batch(batch_tid: str) -> None:
    """全部曲目到达终态后收尾。

    没有这一步的话 status 永远停在 "downloading"，前端
    pollBatchProgress 只在 done/cancelled/failed 时停止 → 进度条
    永远转下去，大歌单跑完也看不出结束。

    2026-10-19：从 api_playlist_batch_download 的闭包里提出来 ——
    「补下失败项」要用同一套收尾逻辑，闭包没法跨请求复用。
    2026-12-27：收尾时接自动补下（仅临时性失败，最多 AUTO_RETRY_MAX 次）。
    """
    info = _downloads.get(batch_tid)
    if not info:
        return
    songs = info.get("songs", {})
    if len(songs) < info.get("total", 0):
        return
    if info.get("status") == "cancelled":
        # 用户已点「停止下载」：保持 cancelled 终态（别让收尾把它
        # 覆盖成 done），但 lane 归还照常做（release 幂等）。
        _cancel_batch_auto_retry(batch_tid)
        info["auto_retry_pending"] = False
        info.pop("next_retry_at", None)
        info["finished_at"] = time.time()
        download_queue.release_lane(f"batch:{batch_tid}")
        return
    statuses = [s.get("status") for s in songs.values()]
    if any(s == "paused" for s in statuses):
        info["status"] = "paused"
        return
    if all(s in ("completed", "failed", "cancelled") for s in statuses):
        # 全部终态才终结。cancelled 必须算终态：否则一键停止后
        # 剩余在跑的曲收尾时会把批状态从 cancelled 覆盖回 done。
        info["status"] = "done"
        info["finished_at"] = time.time()
        _maybe_schedule_batch_auto_retry(batch_tid, info)
    download_queue.release_lane(f"batch:{batch_tid}")


def _make_batch_download_func(song, idx: int, batch_tid: str):
    """构造某一首曲的 download_func（初次入队与补下失败项共用）。"""
    from downloadkit.exceptions import CancelException, PauseException

    song_task_id = f"{batch_tid}_s{idx}"

    async def _download_func(task: DownloadTask):
        info = _downloads.get(batch_tid) or {}
        songs_state = info.get("songs", {})
        prev_entry = songs_state.get(idx) if isinstance(songs_state, dict) else None
        try:
            result = await download_song(song, task_id=song_task_id)
            if result:
                _downloads[batch_tid]["songs"][idx] = {
                    "status": "completed",
                    "filename": result.name,
                    "retry_count": _entry_retry_count(info, idx, prev_entry),
                }
                _downloads[batch_tid]["completed"] += 1
                task.status = TaskStatus.COMPLETED
                task.progress = 1.0
                task.filename = result.name
                _downloads[song_task_id] = {"status": "done", "filename": result.name}
            else:
                # 记录精确失败原因 + 分类 + 自动重试计数（供批收尾处决定补下）
                err_msg = get_last_failure_reason(song_task_id) or "下载失败（无直链）"
                kind = classify_download_error(err_msg)
                _downloads[batch_tid]["songs"][idx] = {
                    "status": "failed",
                    "error": err_msg,
                    "last_error_kind": kind,
                    "retry_count": _entry_retry_count(info, idx, prev_entry),
                    "next_retry_at": 0.0,
                }
                _downloads[batch_tid]["failed"] += 1
                task.status = TaskStatus.FAILED
                task.error = err_msg
                task.last_error_kind = kind
                _downloads[song_task_id] = {"status": "failed", "error": err_msg}
        except CancelException:
            _downloads[batch_tid]["songs"][idx] = {"status": "cancelled"}
            _downloads[song_task_id] = {"status": "cancelled"}
            raise
        except PauseException:
            _downloads[batch_tid]["songs"][idx] = {"status": "paused"}
            _downloads[song_task_id] = {"status": "paused"}
            raise
        except Exception as e:
            err_msg = str(e)
            kind = classify_download_error(err_msg)
            _downloads[batch_tid]["songs"][idx] = {
                "status": "failed",
                "error": err_msg,
                "last_error_kind": kind,
                "retry_count": _entry_retry_count(info, idx, prev_entry),
                "next_retry_at": 0.0,
            }
            _downloads[batch_tid]["failed"] += 1
            task.status = TaskStatus.FAILED
            task.error = err_msg
            task.last_error_kind = kind
            _downloads[song_task_id] = {"status": "failed", "error": err_msg}
            raise
        finally:
            _finalize_batch(batch_tid)

    return _download_func


@router.post("/api/playlist/batch-download")
async def api_playlist_batch_download(req: PlaylistBatchDownloadRequest):
    """解析歌单并批量加入下载队列，支持大歌单分批并发。"""
    from downloadkit.platforms.base import SongInfo
    from downloadkit.exceptions import CancelException, PauseException

    # Step 1: 解析歌单
    try:
        pl = await parse_playlist(req.url)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"歌单解析失败: {str(e)}")

    if not pl.songs:
        raise HTTPException(400, "歌单为空")

    total = len(pl.songs)
    batch_size = max(1, min(req.batch_size, total))

    # Step 2: 创建批任务记录
    # 同秒发两次歌单批量会撞 id，加随机后缀确保唯一
    task_id = f"playlist_batch_{int(time.time())}_{uuid.uuid4().hex[:8]}"
    _downloads[task_id] = {
        "status": "downloading",
        "_updated_at": time.time(),
        "type": "playlist_batch",
        "total": total,
        "completed": 0,
        "failed": 0,
        "batch_size": batch_size,
        "playlist_name": pl.name,
        "platform": pl.platform,
        "songs": {},  # index -> {"status": ..., "filename": ..., "error": ..., ...}
        # 自动补下（批次级）：retry_count 是已自动补下的轮数，
        # auto_retry_pending 表示已安排下一轮（前端据此显示横幅）
        "retry_count": 0,
        "auto_retry_pending": False,
        "max_retry_count": AUTO_RETRY_MAX,
        # 原曲目留档：补下失败项时不用重新解析歌单（那要多打一次平台接口，
        # 且歌单可能在两次之间被改过）。SongInfo 是 dataclass，直接存对象即可。
        "_songs": list(pl.songs),
    }

    # 本批次的独立并发额度名。用独立额度而不是全局额度：UI 传的
    # batch_size 才能真正决定这一批的并发，且不挤占其他任务（视频等）
    # 的全局额度，反之亦然。
    lane_name = f"batch:{task_id}"

    async def _enqueue_one(song, idx: int, persist: bool = True):
        """把「第 idx 首」放进队列（初次入队与补下失败项共用）。"""
        dl_func = _make_batch_download_func(song, idx, task_id)
        await download_queue.add_task(
            task_id=f"{task_id}_s{idx}",
            url=str(song.song_id or ""),
            platform=song.platform or "soda",
            title=f"{idx + 1}. {song.title} - {song.artist}",
            download_func=dl_func,
            lane=lane_name,
            lane_size=batch_size,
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
            persist=persist,
        )

    # 大歌单逐首入队：跳过逐条全量落盘，循环结束后统一写一次，
    # 避免 O(n²) 重写状态文件卡死事件循环（几百首时尤其明显）。
    for idx, song in enumerate(pl.songs):
        await _enqueue_one(song, idx, persist=False)
    download_queue.persist_now()

    logger.info(
        f"[Playlist Batch] {pl.name}: {total} 首, 并发={batch_size}, "
        f"lane={lane_name}, task_id={task_id}"
    )
    return {
        "task_id": task_id,
        "playlist_name": pl.name,
        "platform": pl.platform,
        "total": total,
        "batch_size": batch_size,
    }



@router.get("/api/playlist/batch/{task_id}")
async def api_playlist_batch_status(task_id: str):
    """查询歌单批量下载进度。"""
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    if info.get("type") != "playlist_batch":
        raise HTTPException(400, "Not a playlist batch task")
    # _songs 是 SongInfo 对象列表，不能直接 JSON 序列化，且前端也不需要
    return {k: v for k, v in info.items() if not k.startswith("_")}


@router.post("/api/playlist/batch/{task_id}/retry-failed")
async def api_playlist_batch_retry_failed(task_id: str):
    """补下失败项（只重跑 status=failed 的那几首）。

    为什么需要它：批任务跑完 368 首、失败 5 首时，没有这个入口就只能
    整批重来 —— rename_strategy=skip 虽然会跳过已存在的文件，但每首
    都要重新走一遍解析链（8 个源逐个试），实际是白跑几分钟。

    语义：
      - 只挑 songs 里 status == "failed" 的 idx 重新入队；
      - 先把这些条目的记账清掉（songs 里 delete + failed 计数回退），
        否则 _finalize_batch 见到旧终态会以为它们早就完事了；
      - 批状态回到 downloading，lane 重新申请（上一轮收尾时已 release）；
      - 没有失败项时返回 retried=0，前端据此提示「没有需要补下的」。
    """
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    if info.get("type") != "playlist_batch":
        raise HTTPException(400, "Not a playlist batch task")

    songs_snapshot = info.get("_songs") or []
    songs_state = info.get("songs", {})
    failed_idx = sorted(
        idx for idx, s in songs_state.items()
        if isinstance(s, dict) and s.get("status") == "failed"
    )

    if not failed_idx:
        return {"task_id": task_id, "retried": 0,
                "message": "没有失败项需要补下"}

    # 手动补下 = 用户主动兜底：取消未执行的自动补下定时器，清空自动
    # 重试计数，重新获得完整的自动补下额度。
    _cancel_batch_auto_retry(task_id)
    info["auto_retry_pending"] = False
    info.pop("next_retry_at", None)
    info["retry_count"] = 0
    info.pop("_song_retry_counts", None)

    # 重新入队前把旧终态清掉。不清的话：
    #   1. _finalize_batch 里 len(songs) < total 的判断会提前放行
    #   2. 前端状态点仍显示红色，看不出「又开始下了」
    for idx in failed_idx:
        songs_state.pop(idx, None)
    info["failed"] = 0

    if not songs_snapshot:
        # 老任务（本改动之前创建的）没有 _songs 留档，只能退回「重新解析」。
        # 这里不静默失败，明确告诉前端需要重新解析歌单。
        raise HTTPException(
            409,
            "这个批任务创建于旧版本，没有保留曲目信息，请重新解析歌单后再下载",
        )

    batch_size = max(1, min(info.get("batch_size") or 5, len(failed_idx)))
    lane_name = f"batch:{task_id}"
    # 上一轮收尾时 lane 已被 release，重新申请（ensure_lane 幂等）
    download_queue.ensure_lane(lane_name, info.get("batch_size") or 5)

    info["status"] = "downloading"
    info.pop("finished_at", None)

    for idx in failed_idx:
        if idx >= len(songs_snapshot):
            continue
        song = songs_snapshot[idx]
        dl_func = _make_batch_download_func(song, idx, task_id)
        await download_queue.add_task(
            task_id=f"{task_id}_s{idx}",
            url=str(song.song_id or ""),
            platform=song.platform or "soda",
            title=f"{idx + 1}. {song.title} - {song.artist}",
            download_func=dl_func,
            lane=lane_name,
            lane_size=info.get("batch_size") or 5,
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
                "lane_size": info.get("batch_size") or 5,
            },
        )

    logger.info(
        f"[Playlist Batch] 补下失败项 {task_id}: {len(failed_idx)} 首 "
        f"（原失败 {len(failed_idx)}）"
    )
    return {
        "task_id": task_id,
        "retried": len(failed_idx),
        "total": info.get("total", 0),
        "batch_size": batch_size,
    }


@router.post("/api/playlist/batch/{task_id}/cancel")
async def api_playlist_batch_cancel(task_id: str):
    """一键停止歌单批量下载（P0-1）。

    没有这个端点时，取消一批 368 首要逐首 POST 几百次
    /api/queue/{id}/cancel，GUI 上根本没有可操作的入口。

    语义（对齐 T3 实测踩到的坑）：
      - 尚未起跑的曲：置 cancelled 标志后**不消耗下载资源**——任务被
        _process_task 取出时 download_song 第一行就命中取消抛
        CancelException，直接记账终态；
      - 已在跑的曲：下个数据块边界命中取消（_stream_download 逐块检查），
        自然收尾；
      - 批状态立即置 cancelled、songs 里缺失条目补记 cancelled，前端
        pollBatchProgress 下一轮（≤2s）识别终态收起进度条；
      - lane 额度：收尾交给各曲 download_func 的 finally 归还，
        _finalize_batch 会因状态已是 cancelled 而不覆盖终态。
    """
    info = _downloads.get(task_id)
    if not info:
        raise HTTPException(404, "Task not found")
    if info.get("type") != "playlist_batch":
        raise HTTPException(400, "Not a playlist batch task")
    pending_auto = bool(info.get("auto_retry_pending"))
    if info.get("status") in ("done", "cancelled", "failed") and not pending_auto:
        # 幂等：已终结的批不重复操作
        return {"status": info["status"], "cancelled": 0,
                "already_final": True}
    if pending_auto:
        # 批次在等自动补下时点停止：取消定时器，保持已终止/已取消状态
        _cancel_batch_auto_retry(task_id)
        info["auto_retry_pending"] = False
        info.pop("next_retry_at", None)
        if info.get("status") == "done":
            info["status"] = "cancelled"
            info["finished_at"] = time.time()
            return {"status": "cancelled", "cancelled": 0}

    total = info.get("total", 0)
    n_cancelled = 0
    for idx in range(total):
        song_task_id = f"{task_id}_s{idx}"
        # 到达终态的条目（已完成/已失败）跳过，其余全部置取消标志
        recorded = info.get("songs", {}).get(idx)
        if recorded and recorded.get("status") in ("completed", "failed",
                                                   "cancelled"):
            continue
        download_queue.cancel_task(song_task_id)
        if recorded is None:
            # 还没在 songs 里记账的（未起跑/在跑）：预先补一条 cancelled，
            # 若该曲实际在跑，其 download_func 会用真实终态覆盖它。
            info["songs"][idx] = {"status": "cancelled"}
            n_cancelled += 1
        else:
            n_cancelled += 1

    info["status"] = "cancelled"
    info["finished_at"] = time.time()
    logger.info(f"[Playlist Batch] 停止 {task_id}: 取消 {n_cancelled} 首"
                f"（已完成 {info.get('completed', 0)}，失败 {info.get('failed', 0)}）")
    return {"status": "cancelled", "cancelled": n_cancelled}
