# -*- coding: utf-8 -*-
"""作者批量下载的编排层。

把已经做好的三个基础件串起来：
    CreatorCollector（采集） → WorkIndex（去重） → capacity_check（容量预检）
    → download_queue（真正下载）

**本模块只做编排，不重复实现任何一件事。**

**关于输出目录变更的风险（PLAN R3-3 已提示，这里重点处理）**

原计划要求「默认输出到 `videos/<作者昵称>/`」，但现有落盘是**扁平**的
`videos/` 直下（`_resolve_out_dir`）。一旦改成按作者分目录：

  · 用户盘上已有的文件还在 `videos/` 平铺着
  · 新索引 `work_index` 里没有它们的记录（索引是这版才引入的）
  · 于是 `filter_new` 会把它们全判成「没下过」
  · 结果：**整批重下一遍**，体积翻倍

所以本模块提供 `legacy_lookup()`：入队前对「索引里没有」的作品，
去旧的扁平目录里按文件名找一遍（新命名 `标题 日期.ext` 与旧命名
`douyin_<id>` 都试）。找到就记进索引并跳过，不重下。

这与 `douyin.py` 的 `_existing_target()` 是同一套兜底思路，
但方向相反：那边是「落盘前防重下」，这边是「入队前补登记」。
两者都保留，互不冲突。

**并发与退避**

批量下载用独立 lane（`download_queue` 支持），默认并发 2 ——
抖音对短时间大量请求敏感，宁可慢也不要触发风控。
单个失败不阻断其余：每个作品独立入队、独立记状态。
"""
from __future__ import annotations

import csv
import json
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from .capacity_check import CapacityCheck, check_capacity
from .creator_collector import CreatorCollection, WorkRef
from .logger import get_logger
from .utils import sanitize_filename
from .work_index import ST_DONE, WorkIndex

logger = get_logger("batch_download")

# 批量任务的默认并发。抖音对密集请求敏感，保守取 2。
DEFAULT_BATCH_LANE_SIZE = 2

# 单批上限保护：避免用户一次误点把几千个作品全塞进队列
DEFAULT_MAX_ITEMS = 2000


# ----------------------------------------------------------------------
# 文件名推断（与 douyin.py 的 build_download_base 保持一致）
# ----------------------------------------------------------------------

def expected_basename(work: WorkRef) -> str:
    """按现有命名规则算出作品的文件名主干（不含扩展名）。

    必须与 `douyin.py:build_download_base()` 完全一致，否则旧文件找不到。
    那边用的是 `DouyinContent.title` / `.publish_date` / `.item_id`，
    这里对应 `WorkRef.title` / `create_time` / `aweme_id`。

    规则（2026-09-27 用户拍板）：
        有标题有日期 → `标题 2026-09-27`（标题封顶 120 字）
        缺日期或标题非法 → `douyin_<aweme_id>`（不硬造）
    """
    base = sanitize_filename((work.title or "").strip())
    date = _publish_date(work.create_time)
    if not date or base == "unknown":
        return f"douyin_{work.aweme_id}"
    if len(base) > 120:
        base = base[:120].rstrip()
    return f"{base} {date}"


def _publish_date(create_time: str) -> str:
    """从 ISO 时间串取 YYYY-MM-DD。取不到返回空串。"""
    if not create_time:
        return ""
    s = str(create_time).strip()
    # 已是 YYYY-MM-DD 开头就直接取
    if len(s) >= 10 and s[4] == "-" and s[7] == "-":
        return s[:10]
    try:
        return datetime.fromisoformat(s).strftime("%Y-%m-%d")
    except (ValueError, TypeError):
        return ""


# 落盘时可能出现的媒体扩展名（与 douyin.py 的 _KNOWN_MEDIA_EXT 对齐）
_MEDIA_EXTS = {".mp4", ".mov", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif"}


def legacy_lookup(work: WorkRef, legacy_dirs: list[Path],
                  ) -> Optional[Path]:
    """在旧的扁平目录里找这个作品已有的文件。

    这是「改变目录布局」不出事故的关键：找不到就会重下一遍。

    Args:
        work: 作品引用
        legacy_dirs: 要搜索的旧目录（通常是 videos/images/animated 的平铺位置）

    Returns:
        找到的路径，找不到返回 None
    """
    stems = [expected_basename(work), f"douyin_{work.aweme_id}"]
    # 同 stem 的其它扩展名也要试（_align_ext 会修正 .jpg -> .webp）
    for d in legacy_dirs:
        if not d or not d.is_dir():
            continue
        for stem in stems:
            exact = list(d.glob(stem + ".*"))
            for p in exact:
                if p.is_file() and p.suffix.lower() in _MEDIA_EXTS:
                    return p
            # 实况/图文是多文件（stem_1.jpg / stem_motion_1.jpg），
            # 命中任一即认为这个作品下过
            prefix = list(d.glob(stem + "_*"))
            for p in prefix:
                if p.is_file() and p.suffix.lower() in _MEDIA_EXTS:
                    return p
    return None


# ----------------------------------------------------------------------
# 批次计划
# ----------------------------------------------------------------------

@dataclass
class BatchPlan:
    """一批待下载的计划（预演结果，还没真正入队）。"""
    sec_uid: str = ""
    nickname: str = ""
    works_total: int = 0
    to_download: list[WorkRef] = field(default_factory=list)
    skipped_existing: int = 0
    adopted_legacy: int = 0        # 从旧目录认领回来的（不重下）
    capacity: Optional[CapacityCheck] = None
    warnings: list[str] = field(default_factory=list)
    blocked_reason: str = ""

    @property
    def ok(self) -> bool:
        """能否直接入队（不需要用户确认）。"""
        if self.blocked_reason:
            return False
        if self.capacity is not None and self.capacity.needs_confirmation:
            return False
        return True

    def to_dict(self) -> dict:
        return {
            "sec_uid": self.sec_uid,
            "nickname": self.nickname,
            "works_total": self.works_total,
            "to_download": len(self.to_download),
            "skipped_existing": self.skipped_existing,
            "adopted_legacy": self.adopted_legacy,
            "ok": self.ok,
            "blocked_reason": self.blocked_reason,
            "warnings": self.warnings,
            "capacity": self.capacity.to_dict() if self.capacity else None,
        }


def plan_batch(
    collection: CreatorCollection,
    index: WorkIndex,
    target_dir: str | Path,
    *,
    legacy_dirs: Optional[list[Path]] = None,
    skip_existing: bool = True,
    limit: Optional[int] = None,
    since: Optional[str] = None,
    max_items: int = DEFAULT_MAX_ITEMS,
    free_bytes_fn: Optional[Callable[[str], int]] = None,
    adopter: Optional[Callable[[str, list[str]], None]] = None,
) -> BatchPlan:
    """根据采集结果算出一批要下载什么。

    流程：
      1. 去重：索引里 done 的跳过
      2. 旧目录认领：索引里没有的，去扁平旧目录找，找到就登记并跳过
      3. 裁剪：limit（只下最近 N 个）/ since（YYYY-MM-DD 之后）
      4. 容量预检
      5. 上限保护

    Args:
        collection: CreatorCollector 的采集结果
        index: 全局去重索引
        target_dir: 落盘目录（用于查剩余空间）
        legacy_dirs: 旧扁平目录列表，用于认领已有文件
        skip_existing: 是否跳过已下载（默认 True）
        limit: 只下最近的 N 个（按发布时间降序）
        since: 只下这个日期（含）之后的
        max_items: 单批硬上限
        free_bytes_fn: 注入的剩余空间查询（测试用）
        adopter: 认领回调 (aweme_id, [paths])，用于把旧文件登记进索引

    Returns:
        BatchPlan
    """
    plan = BatchPlan(
        sec_uid=collection.sec_uid,
        nickname=collection.nickname,
        works_total=len(collection.works),
    )

    if not collection.works:
        plan.blocked_reason = "采集结果为空，没有可下载的作品"
        return plan

    # 采集不完整时不默认允许批量（避免「以为下了全部，其实只有一部分」）
    if not collection.complete:
        plan.warnings.append(
            f"采集未完成（status={collection.status}），"
            f"本批只能下载已识别的 {len(collection.works)} 个"
        )

    works = list(collection.works)

    # ---- 1. 去重 ----
    if skip_existing:
        # 已完成的跳过；正在下载/已占位的也跳过（那是并发抢同一任务）
        m = index.get_many([w.aweme_id for w in works])
        remain: list[WorkRef] = []
        for w in works:
            rec = m.get(w.aweme_id)
            if rec is None:
                remain.append(w)
                continue
            if rec.status == ST_DONE:
                plan.skipped_existing += 1
                continue
            if rec.status in ("downloading", "pending"):
                # 别人正在做，不重复入队
                plan.skipped_existing += 1
                continue
            remain.append(w)
        works = remain
    else:
        # 用户明确要求「重新下载」：已完成(done)的也要进来。
        # 但仍在下载中(downloading)/已占位(pending)的不能重复入队 ——
        # 那不是「重新下载」，那是并发抢同一个任务。
        # 所以这里不能用 filter_new（它会把 done 也挡掉）。
        m = index.get_many([w.aweme_id for w in works])
        busy = {"downloading", "pending"}
        works = [w for w in works
                 if (m.get(w.aweme_id) is None
                     or m[w.aweme_id].status not in busy)]

    # ---- 2. 旧目录认领 ----
    if legacy_dirs:
        adopted: list[WorkRef] = []
        for w in works:
            hit = legacy_lookup(w, legacy_dirs)
            if hit is not None:
                plan.adopted_legacy += 1
                if adopter:
                    try:
                        adopter(w.aweme_id, [str(hit)])
                    except Exception as e:
                        logger.warning(f"[plan] 认领登记失败 {w.aweme_id}: {e}")
                continue
            adopted.append(w)
        works = adopted

    # ---- 3. 裁剪 ----
    works = _order_desc(works)
    if since:
        works = [w for w in works if _date_of(w) >= since]
    if limit is not None and limit >= 0:
        works = works[:limit]

    # ---- 4. 上限保护 ----
    if len(works) > max_items:
        plan.warnings.append(
            f"待下载 {len(works)} 个，超过单批上限 {max_items}，已截断"
        )
        works = works[:max_items]

    plan.to_download = works

    if not works:
        plan.blocked_reason = (
            f"没有需要下载的作品"
            f"（已跳过 {plan.skipped_existing} 个已下载、"
            f"认领 {plan.adopted_legacy} 个旧文件）"
        )
        return plan

    # ---- 5. 容量预检 ----
    plan.capacity = check_capacity(works, target_dir,
                                   free_bytes_fn=free_bytes_fn)
    if plan.capacity.needs_confirmation:
        plan.blocked_reason = plan.capacity.reason
    return plan


def _order_desc(works: list[WorkRef]) -> list[WorkRef]:
    return sorted(works, key=lambda w: w.create_time or "", reverse=True)


def _date_of(w: WorkRef) -> str:
    return _publish_date(w.create_time)


# ----------------------------------------------------------------------
# 批次执行结果（PLAN 2.3 契约）
# ----------------------------------------------------------------------

@dataclass
class BatchItem:
    aweme_id: str
    kind: str = ""
    title: str = ""
    status: str = "pending"        # pending|downloading|done|skipped|failed|cancelled
    paths: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict:
        return {
            "aweme_id": self.aweme_id,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "paths": list(self.paths),
            "error": self.error,
        }


@dataclass
class BatchResult:
    """统一任务结果，字段对齐 PLAN 2.3。"""
    task_id: str = ""
    kind: str = "douyin_creator"
    status: str = "running"        # running|done|partial|failed|cancelled
    total: int = 0
    succeeded: int = 0
    skipped: int = 0
    failed: int = 0
    needs_confirmation: int = 0
    paths: list[str] = field(default_factory=list)
    output_dirs: list[str] = field(default_factory=list)
    manifest_path: str = ""
    items: list[BatchItem] = field(default_factory=list)
    error: str = ""

    def to_dict(self, with_items: bool = True) -> dict:
        d = {
            "task_id": self.task_id,
            "kind": self.kind,
            "status": self.status,
            "total": self.total,
            "succeeded": self.succeeded,
            "skipped": self.skipped,
            "failed": self.failed,
            "needs_confirmation": self.needs_confirmation,
            "paths": self.paths,
            "output_dirs": self.output_dirs,
            "manifest_path": self.manifest_path,
            "error": self.error,
        }
        if with_items:
            d["items"] = [i.to_dict() for i in self.items]
        return d

    def reconcile(self) -> bool:
        """校验 total 能由各终态数量对上。

        PLAN 2.3 要求「total 必须能由各终态数量对账」。
        这里返回是否对得上，供测试与验收使用。
        """
        return (self.succeeded + self.skipped + self.failed
                + self.needs_confirmation) == self.total


# ----------------------------------------------------------------------
# 清单落盘
# ----------------------------------------------------------------------

def write_manifest(result: BatchResult, out_dir: str | Path,
                   fmt: str = "jsonl") -> str:
    """把逐项结果写成清单文件，返回路径。

    PLAN 2.3：大批量结果写 JSONL/CSV，AI 只拿汇总与失败明细，
    不把几千条路径塞进一条消息。
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    if fmt == "csv":
        path = out / f"_batch_{ts}.csv"
        with path.open("w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            w.writerow(["aweme_id", "kind", "title", "status", "paths", "error"])
            for it in result.items:
                w.writerow([it.aweme_id, it.kind, it.title, it.status,
                            "|".join(it.paths), it.error])
    else:
        path = out / f"_batch_{ts}.jsonl"
        with path.open("w", encoding="utf-8", newline="\n") as f:
            for it in result.items:
                f.write(json.dumps(it.to_dict(), ensure_ascii=False) + "\n")
    return str(path)
