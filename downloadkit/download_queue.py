"""
下载队列模块
支持并发控制、暂停/恢复/取消、断点续传
"""

import asyncio
import logging
import random
import re
import threading
import time
from pathlib import Path
from typing import Callable, Any, Optional
from dataclasses import dataclass, field
from enum import Enum
from .exceptions import CancelException, PauseException

logger = logging.getLogger(__name__)


# ── 失败任务自动补下（2026-12-27） ──────────────────────────────
# 白名单：只有明确属于临时性故障的才自动重试，未知错误默认不补，
# 避免在源站风控/死链上反复敲。
AUTO_RETRY_MAX = 2
# 第 1 次自动重试等 15~30s，第 2 次等 60~90s（区间内随机抖动）
AUTO_RETRY_DELAY_RANGES = ((15.0, 30.0), (60.0, 90.0))

RETRYABLE_ERROR_KINDS = frozenset({
    "timeout", "source_timeout", "network", "rate_limited",
    "server_error", "stream_interrupted", "incomplete_chunk",
})
PERMANENT_ERROR_KINDS = frozenset({
    "login_required", "vip_required", "preview_only", "invalid_link",
    "parse_failed", "unsupported_format",
})

# 顺序很重要：先判永久性错误（如「登录失效 401」不能被 5xx/429 误判），
# 再判可重试的临时错误；都不命中返回 unknown（不自动重试）。
_ERROR_KIND_PATTERNS = (
    ("login_required", re.compile(
        r"登录失效|登录态失效|未登录|请先登录|重新扫码|login required|"
        r"not logged in|cookie\s*(?:失效|过期|expired)", re.I)),
    ("preview_only", re.compile(r"试听|preview", re.I)),
    ("vip_required", re.compile(
        r"\bvip\b|会员|付费|黑胶|需要购买|paywall", re.I)),
    ("invalid_link", re.compile(
        r"无效链接|链接无效|链接.*失效|invalid url|url.*invalid", re.I)),
    ("unsupported_format", re.compile(
        r"不支持|unsupported|格式错误|非音频|返回\s*html|网页而非音频", re.I)),
    ("parse_failed", re.compile(
        r"解析不到|解析失败|无法解析|parse failed|cannot parse|"
        r"no playable|未找到可用音源|无直链|未找到.*音源", re.I)),
    ("incomplete_chunk", re.compile(
        r"未完成分片|分片.*未完成|incomplete.*chunk|incompletechunkedread", re.I)),
    ("rate_limited", re.compile(
        r"\b429\b|too many requests|rate[\s_-]?limit|限流|请求过于频繁", re.I)),
    ("server_error", re.compile(
        r"\b5\d{2}\b|bad gateway|service unavailable|gateway timeout|"
        r"internal server error|服务器错误", re.I)),
    ("source_timeout", re.compile(r"源级超时|源级预算|source[\s_-]?timeout", re.I)),
    ("timeout", re.compile(r"timeout|timed out|超时", re.I)),
    ("stream_interrupted", re.compile(
        r"流中断|stream interrupted|incomplete read|unexpected eof|"
        r"peer closed|broken pipe|connection.*(?:reset|aborted|closed)|"
        r"remotedisconnected|unexpected end of", re.I)),
    ("network", re.compile(
        r"connecterror|connection error|connection failed|连接失败|"
        r"连接被重置|网络错误|network|getaddrinfo|econn|\bdns\b", re.I)),
)


def classify_download_error(error: Any) -> str:
    """把下载失败信息归类成固定的 error kind。

    只有 RETRYABLE_ERROR_KINDS 中的类型才自动补下；永久性错误与未知错误
    都不自动重试（仍保留手动重试/补下入口）。
    """
    text = str(error or "").strip()
    if not text:
        return "unknown"
    for kind, pattern in _ERROR_KIND_PATTERNS:
        if pattern.search(text):
            return kind
    return "unknown"


# 兼容别名
def classify_error_kind(error: Any) -> str:
    return classify_download_error(error)


def compute_auto_retry_delay(attempt_index: int) -> float:
    """第 attempt_index+1 次自动重试前的等待秒数（带区间随机抖动）。"""
    ranges = AUTO_RETRY_DELAY_RANGES
    if not ranges:
        return 0.0
    idx = max(0, min(int(attempt_index), len(ranges) - 1))
    lo, hi = ranges[idx]
    if hi < lo:
        lo, hi = hi, lo
    return random.uniform(lo, hi)


class TaskStatus(Enum):
    """任务状态"""
    PENDING = "pending"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    PAUSED = "paused"
    CANCELLED = "cancelled"


@dataclass
class DownloadTask:
    """下载任务"""
    task_id: str
    url: str
    platform: str
    title: str
    status: TaskStatus = TaskStatus.PENDING
    progress: float = 0.0
    filename: str = ""
    error: str = ""
    file_size: int = 0
    downloaded_size: int = 0
    download_func: Callable = None  # 保存下载函数引用，用于重试
    # 独立并发额度（lane）。空串 = 走全局额度。
    # 歌单批量下载用它把 batch_size 变成真实并发，而不被全局
    # max_concurrent 卡住、也不挤占其他任务（视频等）的额度。
    lane: str = ""
    # start() 取到的额度对象，release 时按同一对象归还，避免中途换额度导致失衡
    _limiter: Any = None
    # 持久化/恢复用：task_kind + payload 决定重启后如何重建 download_func。
    # 不传这两个字段的任务（旧调用方/测试/外部登记）不落盘，保持原行为。
    task_kind: str = ""
    payload: dict = field(default_factory=dict)
    # 失败任务自动补下（运行时字段；可持久化以在重启后继续待重试任务）：
    # retry_count = 已安排的自动重试次数（0~AUTO_RETRY_MAX）；
    # next_retry_at = 下次自动重试时间戳（0 表示没有待执行的自动重试）；
    # last_error_kind = 最近一次失败分类（classify_download_error 的结果）。
    retry_count: int = 0
    next_retry_at: float = 0.0
    last_error_kind: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    _external: bool = False
    _inflight: bool = False


class DownloadQueue:
    """下载队列"""
    
    def __init__(self, max_concurrent: int = 3, cleanup_interval: int = 300):
        self.max_concurrent = max_concurrent
        self.cleanup_interval = cleanup_interval  # 清理间隔（秒）
        self.queue = asyncio.Queue()
        self.active_tasks: dict[str, DownloadTask] = {}
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._running = False
        self._paused_tasks: set[str] = set()
        self._cancelled_tasks: set[str] = set()
        self._cleanup_callbacks: list[Callable] = []  # 清理回调函数
        # lane（按批独立额度）：lane 名 -> Semaphore，以及其额度大小（用于状态展示）
        self._lane_limiters: dict[str, asyncio.Semaphore] = {}
        self._lane_sizes: dict[str, int] = {}
        # 队列持久化（默认关闭；由 server 启动时调用 set_state_path 开启，
        # 避免单测直接构造 DownloadQueue 时写进真实用户目录）。
        self._state_path: Path | None = None
        self._persist_enabled: bool = False
        self._persist_lock = threading.Lock()
        self._last_progress_persist = 0.0
        self.restored_count: int = 0
        # 已安排的自动重试定时任务 task_id -> asyncio.Task
        self._auto_retry_tasks: dict[str, asyncio.Task] = {}

    # ---------------- 并发额度（全局 + 按批 lane） ----------------

    def set_max_concurrent(self, max_concurrent: int) -> int:
        """调整全局并发上限，返回实际生效值。

        只换全局 Semaphore 对象：调用方应在启动阶段（无在跑任务）使用，
        或接受"在跑的任务持旧对象、新任务按新额度"的过渡。
        """
        value = max(1, int(max_concurrent))
        self.max_concurrent = value
        self._semaphore = asyncio.Semaphore(value)
        return value

    def ensure_lane(self, lane: str, size: int | None = None) -> asyncio.Semaphore:
        """取得（必要时创建）某批次的独立额度。

        额度一旦创建就不再改变——已经入队的任务正等着它，中途换对象会让
        等待者永远等不到。size 只在该 lane 首次创建时生效。
        """
        limit = max(1, int(size)) if size else self.max_concurrent
        limiter = self._lane_limiters.get(lane)
        if limiter is None:
            limiter = asyncio.Semaphore(limit)
            self._lane_limiters[lane] = limiter
            self._lane_sizes[lane] = limit
            logger.info(f"[Queue] 新建并发额度 lane={lane} size={limit}")
        elif size is not None and self._lane_sizes.get(lane) != limit:
            logger.warning(
                f"[Queue] lane={lane} 已有额度 {self._lane_sizes.get(lane)}，"
                f"忽略新的 size={limit}（在跑任务正等旧额度）"
            )
        return limiter

    def release_lane(self, lane: str) -> bool:
        """批次结束后释放额度对象，避免 _lane_limiters 无界增长。"""
        self._lane_sizes.pop(lane, None)
        existed = self._lane_limiters.pop(lane, None) is not None
        if existed:
            logger.info(f"[Queue] 释放并发额度 lane={lane}")
        return existed

    def _limiter_for(self, task: DownloadTask) -> asyncio.Semaphore:
        """任务该用哪个额度：有 lane 用独立额度，否则用全局。"""
        if task.lane:
            limiter = self._lane_limiters.get(task.lane)
            if limiter is None:
                limiter = self.ensure_lane(task.lane)
            return limiter
        return self._semaphore

    @property
    def lane_sizes(self) -> dict[str, int]:
        """当前活跃的按批额度（仅供状态展示/排查）。"""
        return dict(self._lane_sizes)
    
    def add_cleanup_callback(self, callback: Callable):
        """添加清理回调函数"""
        self._cleanup_callbacks.append(callback)

    # ---------------- 队列持久化（M1） ----------------

    def set_state_path(self, path: str | Path | None) -> None:
        """启用/切换持久化状态文件；传 None 关闭（默认关闭）。"""
        self._state_path = Path(path) if path is not None else None
        self._persist_enabled = self._state_path is not None

    @staticmethod
    def _status_value(task: DownloadTask) -> str:
        status = getattr(task, "status", None)
        return status.value if hasattr(status, "value") else str(status)

    def _is_restorable(self, task: DownloadTask) -> bool:
        """外部协程登记的任务 / 未声明 task_kind 的任务不落盘。"""
        return bool(getattr(task, "task_kind", "") and not getattr(task, "_external", False))

    def persist_now(self) -> None:
        """立即落盘一次（批量入队等场景跳过逐条落盘后统一调用）。"""
        self._persist(force=True)

    def _persist(self, force: bool = True) -> None:
        """把未完成的可恢复任务写入状态文件；进度更新默认节流（~1.5s）。"""
        if not self._persist_enabled or self._state_path is None:
            return
        now = time.time()
        if not force and now - self._last_progress_persist < 1.5:
            return
        try:
            from . import queue_persistence as qp

            records: list[dict] = []
            for task in list(self.active_tasks.values()):
                if not self._is_restorable(task):
                    continue
                if self._status_value(task) not in qp.PERSISTED_STATUSES:
                    continue
                records.append(qp.task_to_record(task))
            if len(records) > qp.MAX_PERSISTED_TASKS:
                records = records[:qp.MAX_PERSISTED_TASKS]
            payload = qp.build_persist_payload(records, now=now)
            with self._persist_lock:
                ok = qp.save_state_file(self._state_path, payload)
            if ok:
                self._last_progress_persist = now
        except Exception as exc:  # noqa: BLE001 - 持久化失败不能中断下载
            logger.warning(f"[QueuePersist] 持久化失败: {exc}")

    def restore_state(self, resume_interrupted: bool = True) -> dict:
        """启动时恢复上次未完成任务，返回恢复摘要。

        状态处理：
          - pending / downloading：resume_interrupted=True → 重新入队（pending）；
            False → 恢复为 paused（界面显示「恢复」按钮，由用户手动继续）
          - paused：保持 paused（可手动恢复）
          - failed：保持 failed（可重试/删除）
          - completed / cancelled：不恢复（完成项由下载历史负责）
        """
        self.restored_count = 0
        empty = {"restored": 0, "requeued": 0, "paused": 0, "failed": 0, "skipped": 0}
        if not self._persist_enabled or self._state_path is None:
            return empty
        from . import queue_persistence as qp

        data = qp.load_state_file(self._state_path)
        if not data:
            return empty
        records = data.get("tasks")
        if not isinstance(records, list):
            records = []

        summary = dict(empty)
        restored_status_map: dict[str, str] = {}
        seen_ids: set[str] = set()
        now = time.time()
        for rec in records:
            if len(seen_ids) >= qp.MAX_PERSISTED_TASKS:
                summary["skipped"] += 1
                continue
            if not isinstance(rec, dict):
                summary["skipped"] += 1
                continue
            task_id = str(rec.get("task_id") or "")
            kind = str(rec.get("task_kind") or "")
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            if not task_id or not kind or task_id in seen_ids:
                summary["skipped"] += 1
                continue
            try:
                saved_status = TaskStatus(str(rec.get("status") or "pending"))
            except ValueError:
                saved_status = TaskStatus.PENDING
            if saved_status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED):
                summary["skipped"] += 1
                continue
            if kind == "playlist_song":
                parent_tid = str(payload.get("batch_tid") or "")
                downloads_snapshot = data.get("downloads")
                parent_snapshot = (
                    downloads_snapshot.get(parent_tid)
                    if isinstance(downloads_snapshot, dict) and parent_tid else None
                )
                # 父记录必须是能承接子任务写回的歌单批快照（_make_batch_download_func /
                # _finalize_batch 会读写 songs/completed/failed/total）。缺失、类型不对或
                # 缺字段时跳过子任务，而不是把注定在运行期崩溃的孤儿任务放进队列。
                if (not isinstance(parent_snapshot, dict)
                        or parent_snapshot.get("type") != "playlist_batch"
                        or not isinstance(parent_snapshot.get("songs"), dict)
                        or not isinstance(parent_snapshot.get("total"), int)
                        or isinstance(parent_snapshot.get("total"), bool)
                        or not isinstance(parent_snapshot.get("completed"), int)
                        or isinstance(parent_snapshot.get("completed"), bool)
                        or not isinstance(parent_snapshot.get("failed"), int)
                        or isinstance(parent_snapshot.get("failed"), bool)):
                    logger.warning(
                        f"[QueuePersist] 跳过歌单子任务 {task_id}：缺少或损坏批任务父记录快照"
                    )
                    summary["skipped"] += 1
                    continue
            try:
                download_func = qp.build_download_func(kind, payload, task_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[QueuePersist] 重建任务失败 {task_id} ({kind}): {exc}")
                download_func = None
            if download_func is None:
                logger.warning(f"[QueuePersist] 跳过不可恢复的任务 {task_id}（kind={kind}）")
                summary["skipped"] += 1
                continue

            try:
                created_at = float(rec.get("created_at") or 0.0) or now
                updated_at = float(rec.get("updated_at") or 0.0) or now
                progress = float(rec.get("progress") or 0.0)
                file_size = int(rec.get("file_size") or 0)
                downloaded_size = int(rec.get("downloaded_size") or 0)
                retry_count = max(0, int(rec.get("retry_count") or 0))
                next_retry_at = max(0.0, float(rec.get("next_retry_at") or 0.0))
            except (TypeError, ValueError):
                summary["skipped"] += 1
                continue
            last_error_kind = str(rec.get("last_error_kind") or "")

            task = DownloadTask(
                task_id=task_id,
                url=str(rec.get("url") or ""),
                platform=str(rec.get("platform") or ""),
                title=str(rec.get("title") or ""),
                status=saved_status,
                progress=progress,
                filename=str(rec.get("filename") or ""),
                error=str(rec.get("error") or ""),
                file_size=file_size,
                downloaded_size=downloaded_size,
                download_func=download_func,
                lane=str(rec.get("lane") or ""),
                task_kind=kind,
                payload=payload,
                retry_count=retry_count,
                next_retry_at=next_retry_at,
                last_error_kind=last_error_kind,
                created_at=created_at,
                updated_at=updated_at,
            )

            if saved_status == TaskStatus.FAILED:
                task.status = TaskStatus.FAILED
                summary["failed"] += 1
                # 上次退出时还在等待自动重试：恢复定时器（已到期则立即补下）
                if (task.next_retry_at > 0 and task.retry_count > 0
                        and task.retry_count <= AUTO_RETRY_MAX
                        and not task.payload.get("batch_tid")):
                    delay = max(0.0, task.next_retry_at - now)
                    self._arm_auto_retry(task, delay)
            elif saved_status == TaskStatus.PAUSED:
                task.status = TaskStatus.PAUSED
                self._paused_tasks.add(task_id)
                summary["paused"] += 1
            else:
                # pending / downloading（或文件里残留的未知非终态）
                if resume_interrupted:
                    task.status = TaskStatus.PENDING
                    self.queue.put_nowait((task, download_func))
                    summary["requeued"] += 1
                else:
                    task.status = TaskStatus.PAUSED
                    self._paused_tasks.add(task_id)
                    summary["paused"] += 1

            if task.lane:
                lane_size = payload.get("lane_size")
                try:
                    lane_size_int = int(lane_size) if lane_size is not None else None
                except (TypeError, ValueError):
                    lane_size_int = None
                if lane_size_int is not None and lane_size_int > 0:
                    self.ensure_lane(task.lane, lane_size_int)
                else:
                    self.ensure_lane(task.lane)

            self.active_tasks[task_id] = task
            restored_status_map[task_id] = task.status.value
            seen_ids.add(task_id)
            summary["restored"] += 1

        if summary["restored"]:
            try:
                qp._restore_downloads_snapshot(data.get("downloads"), restored_status_map)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[QueuePersist] 恢复界面任务状态失败: {exc}")
        self.restored_count = summary["restored"]
        # 把规范化后的状态写回（例如上次 downloading 已转为 pending/paused）。
        # 若整份文件一条都恢复不了且原文件非空（例如版本不匹配），先保留旧文件不覆盖。
        if summary["restored"] or not records:
            self._persist(force=True)
        return summary

    async def add_task(self, task_id: str, url: str, platform: str,
                       title: str, download_func: Callable,
                       lane: str = "", lane_size: int | None = None,
                       task_kind: str = "", payload: dict | None = None,
                       persist: bool = True) -> DownloadTask:
        """
        添加下载任务到队列

        Args:
            task_id: 任务ID
            url: 下载URL
            platform: 平台名称
            title: 视频标题
            download_func: 下载函数，接收 DownloadTask 参数
            lane: 独立并发额度名（歌单批量用）；空串走全局额度
            lane_size: 该 lane 的并发数，仅首次创建时生效
            task_kind: 可恢复任务类型（如 music / video / video_batch /
                       playlist_song / subscription_video），留空则不持久化
            payload: 重建下载函数所需的 JSON 可序列化参数
            persist: 是否立即落盘。大歌单逐首入队时传 False、循环结束后
                     统一 persist 一次，避免每加一首就全量重写状态文件
                     （O(n²) 卡死事件循环）。

        Returns:
            DownloadTask 对象
        """
        if lane:
            self.ensure_lane(lane, lane_size)
        now = time.time()
        task = DownloadTask(
            task_id=task_id,
            url=url,
            platform=platform,
            title=title,
            status=TaskStatus.PENDING,
            download_func=download_func,  # 保存下载函数引用
            lane=lane,
            task_kind=task_kind,
            payload=dict(payload or {}),
            created_at=now,
            updated_at=now,
        )
        self.active_tasks[task_id] = task
        await self.queue.put((task, download_func))
        if persist:
            self._persist(force=True)
        return task
    
    async def start(self):
        """启动队列处理"""
        self._running = True
        # 启动定时清理任务
        asyncio.create_task(self._cleanup_loop())
        while self._running:
            task, download_func = await self.queue.get()
            if task is None:
                # stop() 放的停止哨兵
                self.queue.task_done()
                break
            # 不能在循环里 await 额度：某批 lane 占满时会卡住整个派发
            # 循环，排在后面的其他任务（视频、别的批）即使额度空闲也起
            # 不来 —— 队首阻塞会直接废掉"按批独立额度、互不影响"的设计。
            # 取额度交给每个任务自己的协程，循环只负责派发。
            asyncio.create_task(self._process_task(task, download_func))

    async def stop(self):
        """停止队列派发（放哨兵叫醒阻塞在 queue.get() 上的循环）。

        只停派发，不影响已在跑的任务；下次 start() 可重新启动。
        """
        self._running = False
        self._cancel_all_auto_retry_timers()
        await self.queue.put((None, None))

    # ---------------- 失败任务自动补下（2026-12-27） ----------------

    def _cancel_auto_retry_timer(self, task_id: str) -> None:
        """取消某任务已安排的自动重试定时器（不修改任务字段）。"""
        handle = self._auto_retry_tasks.pop(task_id, None)
        if handle is not None and not handle.done():
            handle.cancel()

    def _cancel_all_auto_retry_timers(self) -> None:
        for tid in list(self._auto_retry_tasks.keys()):
            self._cancel_auto_retry_timer(tid)

    @staticmethod
    def _is_pending_auto_retry(task: DownloadTask) -> bool:
        return (
            task.status == TaskStatus.FAILED
            and task.next_retry_at > 0
            and bool(task.download_func)
            and not getattr(task, "_external", False)
        )

    def _arm_auto_retry(self, task: DownloadTask, delay: float) -> bool:
        """为已标记 next_retry_at 的任务挂一个延迟重试定时器。"""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            logger.warning(
                f"[AutoRetry] 无运行中的事件循环，任务 {task.task_id} 暂不挂定时器"
            )
            return False
        self._cancel_auto_retry_timer(task.task_id)
        generation = task.retry_count
        handle = loop.create_task(
            self._auto_retry_waiter(task.task_id, generation, max(0.0, delay))
        )
        self._auto_retry_tasks[task.task_id] = handle
        return True

    async def _auto_retry_waiter(self, task_id: str, generation: int,
                                 delay: float) -> None:
        current = asyncio.current_task()
        try:
            if delay > 0:
                await asyncio.sleep(delay)
            await self._execute_auto_retry(task_id, generation)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[AutoRetry] 任务 {task_id} 自动重试调度异常: {e}")
        finally:
            if self._auto_retry_tasks.get(task_id) is current:
                self._auto_retry_tasks.pop(task_id, None)

    def _schedule_auto_retry(self, task: DownloadTask,
                             kind: str | None = None) -> bool:
        """失败后判断是否安排自动重试；返回是否已安排。"""
        if kind is None:
            kind = classify_download_error(task.error)
        task.last_error_kind = kind
        task.next_retry_at = 0.0
        if getattr(task, "_external", False) or not task.download_func:
            return False
        if task.status != TaskStatus.FAILED:
            return False
        if task.task_id in self._paused_tasks or task.task_id in self._cancelled_tasks:
            return False
        if kind not in RETRYABLE_ERROR_KINDS:
            logger.debug(
                f"[AutoRetry] 任务 {task.task_id} 错误类型 {kind} 不在白名单，不自动重试"
            )
            return False
        if task.retry_count >= AUTO_RETRY_MAX:
            logger.info(
                f"[AutoRetry] 任务 {task.task_id} 已达自动重试上限 "
                f"{AUTO_RETRY_MAX} 次，保留失败状态等待手动重试"
            )
            return False
        delay = compute_auto_retry_delay(task.retry_count)
        task.retry_count += 1
        task.next_retry_at = time.time() + delay
        task.updated_at = time.time()
        self._arm_auto_retry(task, delay)
        logger.info(
            f"[AutoRetry] 任务 {task.task_id} 临时失败（{kind}），"
            f"第 {task.retry_count}/{AUTO_RETRY_MAX} 次自动重试将在 "
            f"{delay:.1f}s 后执行"
        )
        return True

    async def _execute_auto_retry(self, task_id: str, generation: int) -> bool:
        """定时器到点：确认任务仍待自动重试后重新入队。"""
        task = self.active_tasks.get(task_id)
        if task is None:
            return False
        if task.status != TaskStatus.FAILED:
            return False
        if task.retry_count != generation or task.next_retry_at <= 0:
            return False
        if task_id in self._cancelled_tasks or task_id in self._paused_tasks:
            task.next_retry_at = 0.0
            self._persist(force=True)
            return False
        if not task.download_func:
            task.next_retry_at = 0.0
            return False
        task.next_retry_at = 0.0
        task.status = TaskStatus.PENDING
        task.error = ""
        task.updated_at = time.time()
        # 注意：不清 progress / downloaded_size，重试续传时进度不回退
        await self.queue.put((task, task.download_func))
        self._persist(force=True)
        logger.info(
            f"[AutoRetry] 任务 {task_id} 开始第 {generation}/{AUTO_RETRY_MAX} 次自动重试"
        )
        return True

    def _on_task_failed(self, task: DownloadTask) -> None:
        """任务进入 FAILED 后的统一收口：分类并安排自动重试。"""
        kind = classify_download_error(task.error)
        task.last_error_kind = kind
        payload = task.payload if isinstance(task.payload, dict) else {}
        if payload.get("batch_tid") and "idx" in payload:
            # 歌单批量子任务由 routes/playlist.py 在批次收尾处统一自动补下，
            # 队列层不重复安排（否则会绕过批计数/横幅造成重复下载）。
            task.next_retry_at = 0.0
            return
        self._schedule_auto_retry(task, kind=kind)
    
    async def _cleanup_loop(self):
        """定时清理循环"""
        while self._running:
            await asyncio.sleep(self.cleanup_interval)
            self.cleanup_completed()
            # 调用注册的回调函数
            for callback in self._cleanup_callbacks:
                try:
                    callback()
                except Exception as e:
                    logger.warning(f"[Cleanup] 回调执行失败: {e}")
    
    async def _process_task(self, task: DownloadTask, download_func: Callable):
        """处理下载任务"""
        # 2026-10-20 审查 P0-C.2：标记任务正在执行，防止 resume_task 重复入队
        task._inflight = True
        task.updated_at = time.time()
        # 取并发额度（全局或按批 lane）。只在这里取，_process_task 直接
        # 被调用的路径（测试/手动，_running 为 False）不取也不归还，
        # 避免额度只涨不跌。
        if self._running:
            limiter = self._limiter_for(task)
            await limiter.acquire()
            # 记下取额度用的具体对象：set_max_concurrent 会换掉全局
            # Semaphore，归还时必须还回同一个，否则旧对象额度只涨、
            # 新对象被饿死。
            task._limiter = limiter
        try:
            # 取消一个仍在队列里排队（pending）的任务时，cancel_task 只把它
            # 加进 _cancelled_tasks，没法从 asyncio.Queue 里移除。这里在真正
            # 执行下载前再检查一次，避免取消后仍跑完十几秒的浏览器解析/下载。
            if task.task_id in self._cancelled_tasks:
                task.status = TaskStatus.CANCELLED
                task.updated_at = time.time()
                self._cancelled_tasks.discard(task.task_id)
                self._persist(force=True)
                return
            task.status = TaskStatus.DOWNLOADING
            task.updated_at = time.time()
            self._persist(force=True)
            result = await download_func(task)
            
            # 检查 download_func 是否已设置失败状态
            if task.status == TaskStatus.FAILED:
                # download_func 已标记失败，不再覆盖
                pass
            elif task.status == TaskStatus.PAUSED:
                # 条目边界暂停：download_func 正常 return 但标记了暂停，
                # 不能被下面的 else 覆盖成 COMPLETED（resume 会重跑）
                pass
            elif task.task_id in self._cancelled_tasks:
                task.status = TaskStatus.CANCELLED
                self._cancelled_tasks.discard(task.task_id)
            else:
                task.status = TaskStatus.COMPLETED
                task.progress = 1.0
        except CancelException:
            task.status = TaskStatus.CANCELLED
            self._cancelled_tasks.discard(task.task_id)
        except PauseException:
            task.status = TaskStatus.PAUSED
        except Exception as e:
            if task.task_id in self._paused_tasks:
                task.status = TaskStatus.PAUSED
            elif task.task_id in self._cancelled_tasks:
                task.status = TaskStatus.CANCELLED
                self._cancelled_tasks.discard(task.task_id)
            else:
                task.status = TaskStatus.FAILED
                task.error = str(e)
        finally:
            # 2026-10-20 审查 P0-C.2：清除在飞标记
            task._inflight = False
            task.updated_at = time.time()
            if task.status == TaskStatus.FAILED:
                try:
                    self._on_task_failed(task)
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[AutoRetry] 失败收口异常: {e}")
            elif task.status == TaskStatus.COMPLETED:
                task.retry_count = 0
                task.next_retry_at = 0.0
                task.last_error_kind = ""
            # 终态立即落盘（完成/取消的任务会被 _persist 过滤掉，相当于从待恢复
            # 列表移除；失败/暂停任务保留供重启后重试/恢复）。
            self._persist(force=True)
            # 只归还 start() 实际取到的那个额度对象。直接调用
            # _process_task 的路径（测试/手动）没有取额度，不能归还，
            # 否则 Semaphore 只涨不跌、并发上限形同虚设。
            limiter = task._limiter
            if limiter is not None:
                task._limiter = None
                limiter.release()
            self.queue.task_done()
    
    def pause_task(self, task_id: str):
        """暂停任务；同时取消已安排的自动重试（暂停后不再自动执行）"""
        self._paused_tasks.add(task_id)
        self._cancel_auto_retry_timer(task_id)
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            task.status = TaskStatus.PAUSED
            task.next_retry_at = 0.0
            task.updated_at = time.time()
        self._persist(force=True)
    
    def resume_task(self, task_id: str):
        """恢复任务

        2026-10-20 审查 P0-C.2：早先 resume 无条件重入队，但 asyncio.Queue
        无法移除已入队的项 —— 若旧 _process_task 协程还在跑（pause 后
        download_func 没及时响应 PauseException，或信号量还没释放），新入队的
        任务会和旧协程并发写同一文件，交错写坏产物。
        现在：只有当任务确实不在 _process_task 手里（既没在飞也没在等额度）
        才入队；否则只清暂停标记，让在飞协程自己从 pause 循环里醒来。
        """
        self._paused_tasks.discard(task_id)
        if task_id not in self.active_tasks:
            return

        task = self.active_tasks[task_id]
        task.status = TaskStatus.PENDING
        task.error = ""
        task.next_retry_at = 0.0
        self._cancel_auto_retry_timer(task_id)
        task.updated_at = time.time()

        # 外部执行的任务（agent 链路）：它自己的协程还在跑，队列里没有
        # download_func 可重新入队；把状态翻回「下载中」就好 —— 下载链的
        # 暂停检查点看到 is_paused 变 False 会自己继续。
        if getattr(task, "_external", False):
            task.status = TaskStatus.DOWNLOADING
            task.updated_at = time.time()
            return

        # 歌单/账号批量子任务从暂停恢复时，把父批次状态从 paused 拉回 downloading，
        # 否则批进度接口会一直停在 paused（尤其是关闭了启动自动恢复后手动点恢复）。
        payload = getattr(task, "payload", None)
        parent_id = payload.get("batch_tid") if isinstance(payload, dict) else None
        if parent_id:
            try:
                from .routes._state import _downloads
                parent = _downloads.get(parent_id)
                if isinstance(parent, dict) and parent.get("status") == "paused":
                    parent["status"] = "downloading"
                    parent.pop("finished_at", None)
            except Exception:
                pass

        # 关键守卫：如果任务正在 _process_task 里跑（status=DOWNLOADING 或
        # 已经取到额度在等信号量），不能再入队一份，否则两个协程写同一文件
        if getattr(task, "_inflight", False):
            logger.info(f"[Resume] 任务 {task_id} 仍在执行中，仅清暂停标记")
            self._persist(force=True)
            return

        # 重新添加到队列
        if task.download_func:
            asyncio.create_task(self.queue.put((task, task.download_func)))
        self._persist(force=True)
    
    def cancel_task(self, task_id: str):
        """取消任务；已安排的自动重试一并取消，不再执行"""
        self._cancelled_tasks.add(task_id)
        self._paused_tasks.discard(task_id)
        self._cancel_auto_retry_timer(task_id)
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            task.status = TaskStatus.CANCELLED
            task.next_retry_at = 0.0
            task.updated_at = time.time()
        self._persist(force=True)
    
    async def retry_task(self, task_id: str):
        """手动重试失败的任务：清空自动重试计数，重新获得自动重试额度"""
        if task_id not in self.active_tasks:
            return False
        
        task = self.active_tasks[task_id]
        if task.status != TaskStatus.FAILED:
            return False
        
        # 重置任务状态（P3-2 进度保留）：
        # downloader 断点续传看的是目标文件已有字节数（Range），重试是
        # 接着下 —— 这里把 progress/downloaded_size 清零只会让进度条在
        # 重试瞬间倒退，明明在续传却显示从头开始。error 必须清，
        # 否则旧报错会挂在已恢复的任务上。
        self._cancel_auto_retry_timer(task_id)
        task.status = TaskStatus.PENDING
        task.error = ""
        # 手动重试 = 用户主动兜底：清空自动重试计数与待重试时间，重新获得额度
        task.retry_count = 0
        task.next_retry_at = 0.0
        task.last_error_kind = ""
        task.updated_at = time.time()
        
        # 清除取消和暂停状态
        self._cancelled_tasks.discard(task_id)
        self._paused_tasks.discard(task_id)
        
        # 重新添加到队列
        if task.download_func:
            await self.queue.put((task, task.download_func))
            self._persist(force=True)
            return True
        self._persist(force=True)
        return False
    
    def is_paused(self, task_id: str) -> bool:
        """检查任务是否暂停"""
        return task_id in self._paused_tasks
    
    def is_cancelled(self, task_id: str) -> bool:
        """检查任务是否取消"""
        return task_id in self._cancelled_tasks
    
    def update_progress(self, task_id: str, progress: float, 
                       downloaded_size: int = 0, file_size: int = 0):
        """更新任务进度"""
        if task_id in self.active_tasks:
            task = self.active_tasks[task_id]
            task.progress = progress
            if downloaded_size > 0:
                task.downloaded_size = downloaded_size
            if file_size > 0:
                task.file_size = file_size
            task.updated_at = time.time()
            self._persist(force=False)
    
    def set_filename(self, task_id: str, filename: str):
        """设置任务文件名"""
        if task_id in self.active_tasks:
            self.active_tasks[task_id].filename = filename
            self.active_tasks[task_id].updated_at = time.time()
            self._persist(force=False)
    
    def get_queue_status(self) -> dict:
        """获取队列状态"""
        downloading = sum(1 for t in self.active_tasks.values() 
                         if t.status == TaskStatus.DOWNLOADING)
        pending = sum(1 for t in self.active_tasks.values() 
                     if t.status == TaskStatus.PENDING)
        completed = sum(1 for t in self.active_tasks.values() 
                       if t.status == TaskStatus.COMPLETED)
        failed = sum(1 for t in self.active_tasks.values() 
                    if t.status == TaskStatus.FAILED)
        paused = sum(1 for t in self.active_tasks.values() 
                    if t.status == TaskStatus.PAUSED)
        
        return {
            "downloading": downloading,
            "pending": pending,
            "completed": completed,
            "failed": failed,
            "paused": paused,
            "max_concurrent": self.max_concurrent,
            "lane_sizes": dict(self._lane_sizes),
            "restored_count": self.restored_count,
            "tasks": [
                {
                    "task_id": t.task_id,
                    "title": t.title,
                    "platform": t.platform,
                    "status": t.status.value,
                    "progress": t.progress,
                    "filename": t.filename,
                    "file_size": t.file_size,
                    "downloaded_size": t.downloaded_size,
                    "error": t.error,
                    "lane": t.lane,
                    # 自动补下状态（增量字段，手动入口兼容）
                    "retry_count": int(getattr(t, "retry_count", 0) or 0),
                    "next_retry_at": float(getattr(t, "next_retry_at", 0.0) or 0.0),
                    "last_error_kind": str(getattr(t, "last_error_kind", "") or ""),
                    "max_auto_retries": AUTO_RETRY_MAX,
                    # 外部执行（agent/插件链路）：前端据此不给失败行「重试」
                    # 按钮 —— 本队列没有它的 download_func，点了也只会报错。
                    "external": bool(getattr(t, "_external", False)),
                }
                for t in self.active_tasks.values()
            ]
        }
    
    def cleanup_completed(self) -> list[str]:
        """清理已完成的任务，返回被清理的 task_id 列表。

        仍待自动重试的 FAILED 任务不能被提前删掉（否则定时器到点找不到人）。
        取消/暂停/普通失败/完成照常清理。
        """
        completed_ids = [
            task_id for task_id, task in self.active_tasks.items()
            if (
                task.status in (TaskStatus.COMPLETED, TaskStatus.CANCELLED)
                or (task.status == TaskStatus.FAILED
                    and not self._is_pending_auto_retry(task))
            )
        ]
        for task_id in completed_ids:
            self._cancel_auto_retry_timer(task_id)
            del self.active_tasks[task_id]
            self._paused_tasks.discard(task_id)
            self._cancelled_tasks.discard(task_id)
        
        if completed_ids:
            logger.info(f"[Cleanup] 清理了 {len(completed_ids)} 个已完成任务")
            self._persist(force=True)
        
        return completed_ids

    def dismiss_task(self, task_id: str) -> bool:
        """手动把任务移出队列（前端点已完成项后调用），返回是否真的移除了

        与 cleanup_completed 同一套清理：除了 active_tasks，还要把暂停/取消
        集合里的残留一起丢掉，否则同 id 复用时旧状态会串到新任务上。
        """
        existed = task_id in self.active_tasks
        self._cancel_auto_retry_timer(task_id)
        self.active_tasks.pop(task_id, None)
        self._paused_tasks.discard(task_id)
        self._cancelled_tasks.discard(task_id)
        if existed:
            self._persist(force=True)
        return existed

    # ---------------- 外部执行的任务（agent 链路） ----------------
    #
    # 背景（新问题 1，2026-12-05 真机）：浏览器插件走 /api/agent/download，
    # 由 agent_service 自己 await 下载链，从来不经过 add_task()。于是：
    #   - active_tasks 里没有它 → /api/queue/status 看不到 → 软件「进行中」
    #     列表整段时间空白，要等文件落盘后才在「已完成」里冒出来；
    #   - download_queue.update_progress() 是 no-op（找不到 task_id）；
    #   - 桌面端点暂停/取消也找不到人接。
    # 这里只做「登记 + 收尾」：执行仍由 agent 自己的协程负责，不进本队列的
    # _process_task，因此不占并发额度、不会被重复入队；但登记之后
    # update_progress / set_filename / is_paused / is_cancelled 全都按
    # task_id 命中它 —— 下载链里的进度回调和暂停取消检查点本来就是按
    # task_id 查的，一行都不用改。

    def register_external_task(self, task_id: str, url: str = "",
                               platform: str = "", title: str = "") -> DownloadTask:
        """登记一个外部协程正在执行的下载任务（让状态页可见、可控制）。"""
        now = time.time()
        task = DownloadTask(
            task_id=task_id,
            url=url,
            platform=platform,
            title=title,
            status=TaskStatus.DOWNLOADING,
            download_func=None,   # 外部执行：本队列不负责重试/恢复
            lane="",
            created_at=now,
            updated_at=now,
        )
        # 标记「由外部协程执行」：resume_task 不能把它当普通任务重新入队，
        # 前端也不该给失败行一个点了没反应的重试按钮。
        task._external = True
        self.active_tasks[task_id] = task
        return task

    def set_title(self, task_id: str, title: str):
        """更新任务标题（解析出真实标题后回填，避免列表显示占位串）。"""
        if task_id in self.active_tasks and title:
            self.active_tasks[task_id].title = title
            self.active_tasks[task_id].updated_at = time.time()
            self._persist(force=False)

    def finish_external_task(self, task_id: str, status: TaskStatus,
                             filename: str = "", error: str = ""):
        """外部任务收尾：落终态，交给 cleanup_completed 正常清理。

        外部任务没有本队列的 download_func，桌面端失败行不提供「重试」
        （前端据 task.external 只留「删除记录」），所以这里不接下载函数。
        """
        task = self.active_tasks.get(task_id)
        if task is None:
            return
        task.status = status
        if filename:
            task.filename = filename
        if error:
            task.error = error
        if status == TaskStatus.COMPLETED:
            task.progress = 1.0
        task.updated_at = time.time()
        self._paused_tasks.discard(task_id)
        self._cancelled_tasks.discard(task_id)


# 全局实例
download_queue = DownloadQueue(max_concurrent=3)
