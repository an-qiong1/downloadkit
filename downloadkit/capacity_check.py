# -*- coding: utf-8 -*-
"""批量下载的容量预检。

**为什么必须做（PLAN R3-3 标为「本期最关键新增项」）**

「一次点击下载作者全部作品」是个破坏性很大的动作：
800 个作品 × 50MB ≈ 40GB，实况照片与 4K 还会翻倍。原计划全文没有任何
体积上限或剩余空间检查 —— 用户点一下，磁盘被写满、系统开始报错。

所以本模块提供**入队前的容量预检**：
  1. 用已采集到的作品清单估算总体积
  2. 与目标盘剩余空间比对
  3. 超额时返回 `needs_confirmation`，并给出可裁剪的选项
  4. 给出「最近 N 个 / 时间区间 / 跳过已下载」等裁剪方案

**估算策略（重要：估不准也要给出有用的数字）**

抖音接口不提供文件大小，只能估：
  · 有 `duration_ms` 的视频：按时长 × 每秒钟量
  · 图文/实况：按图片张数 × 每张体积
  · 两样都没有：用兜底均值

实测校准值来自本机已下载文件（见 `calibrate()`）。估算偏保守（宁可估大
不可估小），因为「估小了结果写满盘」比「估大了让用户多确认一次」糟得多。

**设计约束**

- 纯函数式核心 + 可注入的磁盘查询，便于单测（不碰真实磁盘）
- 不依赖网络、不依赖浏览器
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

# ----------------------------------------------------------------------
# 体积估算参数（2026-12-03 按本机真实下载文件用 ffprobe/stat 校准）
#
# 实测依据（~/Downloads/DownloadKit）：
#   videos : 2 个样本，17.8s/2.20MB=127KB/s、15.7s/1.67MB=109KB/s
#   images : 38 个文件共 11.5MB，均值 0.30 MB，最大 1.19 MB
#   animated(实况): 13 个文件共 12.3MB，均值 0.95 MB，最大 2.00 MB
#   music  : 1 个文件 3.65 MB
#
# 教训：初版凭感觉写 350KB/s / 400KB/图 / 3MB/实况，全部高估 2~3 倍。
# 高估会让用户在空间足够时也被要求确认，是很烦的体验；但低估更危险
# （写满盘）。所以下面的值是「实测值 × 上浮系数」，取实测偏高的一档。
# ----------------------------------------------------------------------

# 视频：实测 109–127 KB/s。取 150 KB/s（比实测最高再高 18%）覆盖 1080p。
DEFAULT_VIDEO_BYTES_PER_SEC = 150 * 1024

# 图文单图：实测均值 0.30MB，最大 1.19MB。取 0.45MB 覆盖大多数。
DEFAULT_IMAGE_BYTES = 460 * 1024

# 实况照片：实测均值 0.95MB/张（含短视频）。取 1.5MB 留余量。
DEFAULT_LIVE_PHOTO_BYTES = 1500 * 1024

# 完全没信息时的兜底：按普通短视频（15s × 150KB/s ≈ 2.2MB）再上浮
DEFAULT_FALLBACK_BYTES = 4 * 1024 * 1024

# 安全余量：估算值再乘这个系数，宁可略高
SAFETY_FACTOR = 1.15

# 系统安全余量：下载完必须还能剩这么多空间，否则系统/临时文件会出问题。
#
# 但不能用固定 2GB —— 实测发现这对小批量太苛刻：剩余 1GB、只需 60MB
# 的下载也被拒绝，理由却是「低于 2GB 安全线」，用户会莫名其妙。
# 改为自适应：取「固定下限」与「剩余空间的 10%」中的较小者，再夹在
# [200MB, 2GB] 区间内。
#   剩余 1GB   -> 保留 200MB  （可下 800MB）
#   剩余 10GB  -> 保留 1GB    （可下 9GB）
#   剩余 100GB -> 保留 2GB    （可下 98GB）
MIN_FREE_RESERVE = 2 * 1024 * 1024 * 1024          # 上限
MIN_FREE_RESERVE_FLOOR = 200 * 1024 * 1024         # 下限
RESERVE_RATIO = 0.10                               # 占剩余空间比例


def adaptive_reserve(free_bytes: int,
                     cap: int = MIN_FREE_RESERVE,
                     floor: int = MIN_FREE_RESERVE_FLOOR,
                     ratio: float = RESERVE_RATIO) -> int:
    """按剩余空间大小算出该保留多少余量。"""
    if free_bytes <= 0:
        return 0
    return max(floor, min(cap, int(free_bytes * ratio)))


@dataclass
class SizeEstimate:
    """体积估算结果。"""
    total_bytes: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)
    count_by_kind: dict[str, int] = field(default_factory=dict)
    estimated_items: int = 0
    used_fallback: int = 0         # 有多少项是纯兜底估的

    @property
    def total_gb(self) -> float:
        return self.total_bytes / (1024 ** 3)


@dataclass
class CapacityCheck:
    """容量预检结果（直接喂给 API 层返回）。"""
    ok: bool = False
    needs_confirmation: bool = False
    reason: str = ""
    estimate: SizeEstimate = field(default_factory=SizeEstimate)
    free_bytes: int = 0
    target_path: str = ""
    reserve_bytes: int = 0         # 实际保留的系统余量（自适应算出或显式传入）
    # 建议的可调项
    suggestions: list[dict] = field(default_factory=list)

    @property
    def free_gb(self) -> float:
        return self.free_bytes / (1024 ** 3)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "needs_confirmation": self.needs_confirmation,
            "reason": self.reason,
            "estimated_items": self.estimate.estimated_items,
            "estimated_bytes": self.estimate.total_bytes,
            "estimated_gb": round(self.estimate.total_gb, 2),
            "free_bytes": self.free_bytes,
            "free_gb": round(self.free_gb, 2),
            "reserve_bytes": self.reserve_bytes,
            "target_path": self.target_path,
            "by_kind": self.estimate.by_kind,
            "count_by_kind": self.estimate.count_by_kind,
            "used_fallback": self.estimate.used_fallback,
            "suggestions": self.suggestions,
        }


def estimate_bytes_for_work(
    work,
    video_bytes_per_sec: int = DEFAULT_VIDEO_BYTES_PER_SEC,
    image_bytes: int = DEFAULT_IMAGE_BYTES,
    live_photo_bytes: int = DEFAULT_LIVE_PHOTO_BYTES,
    fallback_bytes: int = DEFAULT_FALLBACK_BYTES,
) -> tuple[int, bool]:
    """估算单个作品的体积。

    Returns:
        (估算字节数, 是否用了兜底)

    判定顺序（与 creator_collector.classify_kind 的类型体系对应）：
      live_photo -> 固定值（表情 1 图 + 1 短视频）
      note       -> 图片张数 × 单图体积（张数缺失按 1 张）
      video      -> 时长 × 每秒量（时长缺失走兜底）
      unknown    -> 兜底
    """
    kind = getattr(work, "kind", "unknown")
    duration_ms = int(getattr(work, "duration_ms", 0) or 0)
    image_count = int(getattr(work, "image_count", 0) or 0)

    if kind == "live_photo":
        # 实况可能多图，按 1 张图 + 1 段短视频起算，多出的图另计
        extra = max(0, image_count - 1) * image_bytes
        return live_photo_bytes + extra, False

    if kind == "note":
        n = image_count if image_count > 0 else 1
        return n * image_bytes, False

    if kind == "video":
        if duration_ms > 0:
            seconds = duration_ms / 1000.0
            return int(seconds * video_bytes_per_sec), False
        return fallback_bytes, True

    return fallback_bytes, True


def estimate_total(
    works: list,
    safety_factor: float = SAFETY_FACTOR,
    **kwargs,
) -> SizeEstimate:
    """估算一批作品的总体积。"""
    est = SizeEstimate()
    total = 0
    for w in works:
        b, fallback = estimate_bytes_for_work(w, **kwargs)
        total += b
        kind = getattr(w, "kind", "unknown")
        est.by_kind[kind] = est.by_kind.get(kind, 0) + b
        est.count_by_kind[kind] = est.count_by_kind.get(kind, 0) + 1
        if fallback:
            est.used_fallback += 1

    est.total_bytes = int(total * safety_factor)
    est.estimated_items = len(works)
    return est


def check_capacity(
    works: list,
    target_dir: str | Path,
    free_bytes_fn: Optional[Callable[[str], int]] = None,
    min_reserve: Optional[int] = None,
    **estimate_kwargs,
) -> CapacityCheck:
    """容量预检。

    Args:
        works: 待下载作品列表（WorkRef 或任何有 kind/duration_ms/image_count 的对象）
        target_dir: 落盘目录
        free_bytes_fn: 注入用的剩余空间查询（默认 shutil.disk_usage）。
                       单测时传替身，避免依赖真实磁盘。
        min_reserve: 保留的系统余量。**传 None 时按剩余空间自适应**
                     （见 adaptive_reserve），显式传数字则强制用该值。

    Returns:
        CapacityCheck。`ok=False` 时**不要入队**。
    """
    result = CapacityCheck(target_path=str(target_dir))
    result.estimate = estimate_total(works, **estimate_kwargs)

    # 查剩余空间
    if free_bytes_fn is None:
        free_bytes_fn = _default_free_bytes
    try:
        free = int(free_bytes_fn(str(target_dir)))
    except Exception as e:
        # 查不到剩余空间就不放行 —— 宁可让用户手动确认，
        # 也不能在「不知道还有多少空间」的情况下批量写盘。
        result.ok = False
        result.needs_confirmation = True
        result.reason = f"无法读取目标盘剩余空间（{type(e).__name__}），请手动确认"
        return result

    result.free_bytes = free
    if min_reserve is None:
        min_reserve = adaptive_reserve(free)
    result.reserve_bytes = min_reserve
    est_bytes = result.estimate.total_bytes

    # 判定式：下载完之后还要剩不少于 min_reserve，才算安全。
    #   (free - est) >= min_reserve
    # 注意不能写成 (est + min_reserve) <= free —— 两者数学等价，但初版
    # 那样子把「系统余量」当成下载需求的一部分来描述，会让人误以为
    # 下载 60MB 需要 2GB 空间，也会让小批量在大盘上被莫名拒绝。
    remaining_after = free - est_bytes
    if remaining_after >= min_reserve:
        result.ok = True
        result.reason = (
            f"预计 {result.estimate.total_gb:.2f} GB，"
            f"剩余 {result.free_gb:.2f} GB，"
            f"下载后仍余 {remaining_after / 1024 ** 3:.2f} GB，空间充足"
        )
        return result

    # 空间不足 -> 需要确认，并给出可裁剪方案
    result.ok = False
    result.needs_confirmation = True
    shortage = min_reserve - remaining_after
    result.reason = (
        f"预计需 {result.estimate.total_gb:.2f} GB，"
        f"剩余 {result.free_gb:.2f} GB，"
        f"下载后只剩 {remaining_after / 1024 ** 3:.2f} GB，"
        f"低于系统安全余量 {min_reserve / 1024 ** 3:.1f} GB"
        f"（差 {shortage / 1024 ** 3:.2f} GB）"
    )
    result.suggestions = build_suggestions(works, result, free, min_reserve)
    return result


def _default_free_bytes(path: str) -> int:
    """默认的剩余空间查询。"""
    p = Path(path)
    # 目录可能还不存在，往上找到第一个存在的父目录
    while not p.exists() and p != p.parent:
        p = p.parent
    return shutil.disk_usage(str(p)).free


def build_suggestions(
    works: list,
    check: CapacityCheck,
    free: int,
    min_reserve: int,
) -> list[dict]:
    """空间不足时给出可裁剪的方案。

    不只是「全下或不下」两个选项 —— 按 PLAN R3-3 的要求给三档：
      1. 只下最近 N 个（按 create_time 降序）
      2. 按时间区间裁剪
      3. 跳过已下载的
    """
    suggestions: list[dict] = []
    # 可用于下载的字节 = 剩余 - 必须保留的系统余量
    usable = max(0, free - min_reserve)

    # 已按发布时间降序，取能装下的前 N 个
    ordered = _order_by_time_desc(works)
    acc = 0
    fit_n = 0
    for w in ordered:
        b, _ = estimate_bytes_for_work(w)
        if acc + b > usable:
            break
        acc += b
        fit_n += 1

    if fit_n > 0:
        suggestions.append({
            "action": "limit_recent",
            "label": f"只下载最近 {fit_n} 个",
            "limit": fit_n,
            "estimated_gb": round(acc * SAFETY_FACTOR / 1024 ** 3, 2),
            "description": (
                f"按发布时间从新到旧，只下能放进剩余空间的 {fit_n} 个作品"
            ),
        })
    else:
        suggestions.append({
            "action": "limit_recent",
            "label": "剩余空间不足以下载任何一个",
            "limit": 0,
            "description": "请先清理磁盘空间",
        })

    # 时间区间：给出最近一个月/三个月的量
    for days, label in ((30, "最近 30 天"), (90, "最近 90 天")):
        subset = _within_days(ordered, days)
        if not subset:
            continue
        est = estimate_total(subset)
        suggestions.append({
            "action": "date_range",
            "label": label,
            "days": days,
            "count": len(subset),
            "estimated_gb": round(est.total_gb, 2),
            "description": (
                f"{label}共 {len(subset)} 个作品，"
                f"约 {est.total_gb:.2f} GB"
            ),
        })

    suggestions.append({
        "action": "skip_existing",
        "label": "跳过已下载的",
        "description": (
            "默认行为：已在本地的不重复下载，实际需要下载的可能远少于估算"
        ),
    })

    return suggestions


def _order_by_time_desc(works: list) -> list:
    """按 create_time 降序；无时间的排最后（不影响确定性）。"""
    def key(w):
        ct = getattr(w, "create_time", "") or ""
        return ct
    try:
        return sorted(works, key=key, reverse=True)
    except Exception:
        return list(works)


def _within_days(ordered: list, days: int) -> list:
    """筛出最近 N 天内的作品（按 create_time ISO 字符串比较）。"""
    from datetime import datetime, timedelta, timezone

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for w in ordered:
        ct = getattr(w, "create_time", "") or ""
        if not ct:
            continue
        try:
            # create_time 是 ISO 格式（可能带 +08:00）
            dt = datetime.fromisoformat(ct)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt >= cutoff:
                out.append(w)
        except (ValueError, TypeError):
            continue
    return out
