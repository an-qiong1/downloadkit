# -*- coding: utf-8 -*-
"""作者批量下载的入队执行器。

把 `batch_download.plan_batch()` 算出的计划真正跑起来：
    plan -> 逐个 reserve 占位 -> 下载 -> 汇总结果

**统计口径（一次说清，别再绕）**

    total = 本次涉及的全部作品数
          = plan.skipped_existing（索引里已完成的）
          + plan.adopted_legacy（旧目录认领的）
          + len(plan.to_download)（真正要下的）

    plan.to_download 里每个作品最终必然落在且仅落在一种终态：
        done      成功拿到产物
        failed    失败（含超时、异常）
        skipped   被其他并发任务抢先处理了
        cancelled 批次被取消，这个还没开始

    于是恒等式成立：total == succeeded + failed + skipped + cancelled
    （`BatchResult.reconcile()` 校验的就是这个，对不上说明统计有 bug）

**暂停/取消如何传播（本模块最容易做错的地方）**

`download_queue` 的暂停/取消是按 task_id 记在队列内部的：
    pause_task(tid)  -> _paused_tasks.add(tid)
    cancel_task(tid) -> _cancelled_tasks.add(tid)
而下载函数内部靠 `check_download_status(task_id)` 主动查才响应。

批量任务有两层：批次 + 子任务（每个作品一个 task_id）。
用户暂停批次时，必须同时做两件事：
  1. 置批次标志 —— 挡住还没开始的子任务
  2. 把信号转发给**当前正在下的那个子任务**的 task_id
     —— 否则它不知道要停，会一直下完
只做 1 会造成「点了暂停还在下」，只做 2 会造成「下一个又开始了」。

**单个失败不阻断其余**：每个作品独立 try/except，失败只记进 items 与索引。

**退避**：子任务之间留间隔（默认 1.2s），抖音对密集请求敏感。
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Optional

from .batch_download import BatchItem, BatchPlan, BatchResult, write_manifest
from .creator_collector import WorkRef
from .logger import get_logger
from .work_index import ST_DONE, WorkIndex

logger = get_logger("batch_runner")

# 子任务之间的间隔（秒）。抖音对密集请求敏感，实测连发容易触发风控。
DEFAULT_ITEM_INTERVAL = 1.2

# 单个作品的超时（秒）。抖音解析 + 下载大文件实测最长约 2 分钟。
DEFAULT_ITEM_TIMEOUT = 300

# 暂停时轮询批次标志的间隔
PAUSE_POLL_INTERVAL = 0.2


@dataclass
class RunOptions:
    """执行选项。"""
    batch_id: str = ""
    item_interval: float = DEFAULT_ITEM_INTERVAL
    item_timeout: float = DEFAULT_ITEM_TIMEOUT
    out_dir: Optional[str] = None
    write_manifest_file: bool = True
    manifest_fmt: str = "jsonl"
    source: str = "batch"


class BatchRunner:
    """执行一批作品下载。"""

    def __init__(self, index: WorkIndex, queue=None):
        """
        Args:
            index: 全局去重索引
            queue: download_queue 实例。传了就在暂停/取消时把信号转发给
                   队列里正在跑的子任务；为 None 时只做批次级控制
                   （测试与无队列场景）。
        """
        self.index = index
        self.queue = queue
        self._paused = False
        self._cancelled = False
        # 当前正在下载的子任务 task_id，暂停/取消时要转发给它
        self._current_task_id: Optional[str] = None

    # ------------------------------------------------------------------
    # 外部控制（可被 UI / API 随时调用）
    # ------------------------------------------------------------------

    def pause(self) -> None:
        self._paused = True
        self._forward_to_current("pause")

    def resume(self) -> None:
        self._paused = False
        self._forward_to_current("resume")

    def cancel(self) -> None:
        self._cancelled = True
        self._forward_to_current("cancel")

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def is_cancelled(self) -> bool:
        return self._cancelled

    def _forward_to_current(self, action: str) -> None:
        """把暂停/恢复/取消转发给当前正在跑的子任务。

        不转发的话，批次标志只挡得住「还没开始的」，
        正在下的那个会一直下完才停 —— 用户看到的就是「点了没用」。
        """
        tid = self._current_task_id
        if not tid or self.queue is None:
            return
        try:
            if action == "pause":
                self.queue.pause_task(tid)
            elif action == "resume":
                self.queue.resume_task(tid)
            elif action == "cancel":
                self.queue.cancel_task(tid)
            logger.info(f"[batch] 已把 {action} 转发给子任务 {tid}")
        except Exception as e:
            logger.warning(f"[batch] 转发 {action} 失败: {e}")

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------

    async def run(
        self,
        plan: BatchPlan,
        download_one: Callable[[WorkRef, str], Awaitable[list]],
        opts: Optional[RunOptions] = None,
    ) -> BatchResult:
        """执行计划。

        Args:
            plan: plan_batch() 的结果（已含裁剪与容量预检）
            download_one: 真正的下载函数 (work, task_id) -> 产物路径列表。
                          由调用方注入，便于测试与复用现有下载链。
            opts: 执行选项

        Returns:
            BatchResult（字段对齐 PLAN 2.3）
        """
        opts = opts or RunOptions()
        result = BatchResult(
            task_id=opts.batch_id or f"batch_{int(time.time() * 1000)}",
            kind="douyin_creator",
        )
        # total 先算死：全量作品数 = 已跳过 + 已认领 + 待下载
        result.total = (plan.skipped_existing + plan.adopted_legacy
                        + len(plan.to_download))
        result.skipped = plan.skipped_existing + plan.adopted_legacy

        if not plan.to_download:
            result.status = "failed" if plan.blocked_reason else "done"
            result.error = plan.blocked_reason
            self._finalize(result, opts)
            return result

        out_dirs: set[str] = set()

        for work in plan.to_download:
            # ---- 批次级取消：后续全部记 cancelled ----
            if self._cancelled:
                result.items.append(BatchItem(
                    aweme_id=work.aweme_id, kind=work.kind,
                    title=work.title, status="cancelled", error="批次已取消"))
                continue

            # ---- 批次级暂停：等在这里（可被 cancel 打断）----
            while self._paused and not self._cancelled:
                await asyncio.sleep(PAUSE_POLL_INTERVAL)
            if self._cancelled:
                result.items.append(BatchItem(
                    aweme_id=work.aweme_id, kind=work.kind,
                    title=work.title, status="cancelled", error="批次已取消"))
                continue

            item = BatchItem(aweme_id=work.aweme_id, kind=work.kind,
                             title=work.title)
            task_id = f"{result.task_id}_{work.aweme_id}"

            # ---- 原子占位 ----
            acquired, rec = self.index.reserve(
                work.aweme_id, source=opts.source, task_id=task_id,
                kind=work.kind, title=work.title,
                author_sec_uid=work.author_sec_uid,
            )
            if not acquired:
                item.status = "skipped"
                if rec.status == ST_DONE and rec.paths:
                    item.paths = list(rec.paths)
                else:
                    item.error = f"已由其他任务处理（{rec.status}）"
                result.items.append(item)
                continue

            # ---- 真正下载 ----
            self._current_task_id = task_id
            try:
                paths = await asyncio.wait_for(
                    download_one(work, task_id), timeout=opts.item_timeout)
                paths = [str(p) for p in (paths or []) if p]
                item.paths = paths
                if paths:
                    item.status = "done"
                    self.index.mark_done(work.aweme_id, paths, task_id=task_id)
                    result.paths.extend(paths)
                    for p in paths:
                        out_dirs.add(str(Path(p).parent))
                else:
                    # 没拿到产物不能算成功（PLAN 2.3：退出码不能代替业务结果）
                    item.status = "failed"
                    item.error = "下载完成但未返回任何产物路径"
                    self.index.mark_failed(work.aweme_id, item.error,
                                           task_id=task_id)
            except asyncio.TimeoutError:
                item.status = "failed"
                item.error = f"超时（>{opts.item_timeout}s）"
                self.index.mark_failed(work.aweme_id, item.error,
                                       task_id=task_id)
            except asyncio.CancelledError:
                item.status = "cancelled"
                item.error = "任务被取消"
                self.index.release(work.aweme_id)
                self._current_task_id = None
                raise
            except Exception as e:
                item.status = "failed"
                item.error = f"{type(e).__name__}: {e}"
                self.index.mark_failed(work.aweme_id, item.error,
                                       task_id=task_id)
                logger.warning(f"[batch] {work.aweme_id} 失败: {item.error}")
            finally:
                self._current_task_id = None

            result.items.append(item)

            if opts.item_interval > 0:
                await asyncio.sleep(opts.item_interval)

        self._tally(result, out_dirs)
        self._finalize(result, opts)
        return result

    # ------------------------------------------------------------------
    # 汇总（口径见模块 docstring）
    # ------------------------------------------------------------------

    @staticmethod
    def _tally(result: BatchResult, out_dirs: set[str]) -> None:
        """按终态统计。恒等式：total == done+failed+skipped+cancelled。"""
        done = sum(1 for it in result.items if it.status == "done")
        failed = sum(1 for it in result.items if it.status == "failed")
        cancelled = sum(1 for it in result.items if it.status == "cancelled")
        skipped_in_loop = sum(1 for it in result.items if it.status == "skipped")

        result.succeeded = done
        result.failed = failed
        # skipped 有两部分：plan 阶段跳过的 + 循环里被并发抢走的
        result.skipped += skipped_in_loop
        result.output_dirs = sorted(out_dirs)

        if cancelled:
            result.status = "cancelled"
        elif failed and done:
            result.status = "partial"
        elif failed and not done:
            result.status = "failed"
        else:
            result.status = "done"        # 全成功或全跳过

    def _finalize(self, result: BatchResult, opts: RunOptions) -> None:
        """写清单并做对账自检。"""
        if opts.write_manifest_file and result.items:
            target = (opts.out_dir
                      or (result.output_dirs[0] if result.output_dirs else None))
            if target:
                try:
                    result.manifest_path = write_manifest(
                        result, target, opts.manifest_fmt)
                except Exception as e:
                    logger.warning(f"[batch] 写清单失败: {e}")

        # 对账自检：对不上说明统计有 bug，写进 error 不让它静默
        if result.items:
            cancelled = sum(1 for it in result.items if it.status == "cancelled")
            balanced = (result.total
                        == result.succeeded + result.failed
                        + result.skipped + cancelled)
            if not balanced:
                msg = (f"结果对账不平：total={result.total} "
                       f"done={result.succeeded} failed={result.failed} "
                       f"skipped={result.skipped} cancelled={cancelled}")
                logger.error(f"[batch] {msg}")
                result.error = (result.error + "；" if result.error else "") + msg


def format_summary(result: BatchResult) -> str:
    """给 AI/日志用的一行摘要（不塞全部路径）。"""
    return (
        f"共 {result.total} 个：成功 {result.succeeded}、跳过 {result.skipped}、"
        f"失败 {result.failed}"
        + (f"，输出目录 {', '.join(result.output_dirs[:3])}"
           if result.output_dirs else "")
        + (f"，清单 {result.manifest_path}" if result.manifest_path else "")
    )
