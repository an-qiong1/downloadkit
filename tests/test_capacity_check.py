# -*- coding: utf-8 -*-
"""capacity_check 测试 —— 全部用注入的磁盘替身，不碰真实磁盘。

重点覆盖「必须做对否则会写满盘」的判定逻辑，以及几个实测踩过的坑：
  · 固定 2GB 余量对小批量太苛刻（曾把剩余 1GB/需 60MB 的请求拒掉）
  · 查不到剩余空间时必须拒绝，不能默认放行
"""
from __future__ import annotations

import pytest

from downloadkit.capacity_check import (
    MIN_FREE_RESERVE,
    MIN_FREE_RESERVE_FLOOR,
    SizeEstimate,
    adaptive_reserve,
    build_suggestions,
    check_capacity,
    estimate_bytes_for_work,
    estimate_total,
)
from downloadkit.creator_collector import WorkRef

GB = 1024 ** 3
MB = 1024 ** 2


def mk(kind="video", duration_ms=0, image_count=0, create_time=""):
    return WorkRef(aweme_id="x", kind=kind, duration_ms=duration_ms,
                   image_count=image_count, create_time=create_time)


# ----------------------------------------------------------------------
# adaptive_reserve：实测踩坑的直接回归测试
# ----------------------------------------------------------------------

def test_adaptive_reserve_small_disk_not_overly_strict():
    """剩余 1GB 时不能保留 2GB（那等于永远拒绝）"""
    r = adaptive_reserve(1 * GB)
    assert r == MIN_FREE_RESERVE_FLOOR      # 200MB
    assert r < 1 * GB


def test_adaptive_reserve_medium_disk_uses_ratio():
    """剩余 10GB -> 保留 1GB（10%）"""
    assert adaptive_reserve(10 * GB) == int(10 * GB * 0.10)


def test_adaptive_reserve_large_disk_capped():
    """剩余 100GB -> 被 2GB 上限截住"""
    assert adaptive_reserve(100 * GB) == MIN_FREE_RESERVE


def test_adaptive_reserve_zero():
    assert adaptive_reserve(0) == 0
    assert adaptive_reserve(-1) == 0


# ----------------------------------------------------------------------
# 单作品估算
# ----------------------------------------------------------------------

def test_estimate_video_by_duration():
    """视频按时长 × 每秒量"""
    w = mk("video", duration_ms=10000)      # 10 秒
    b, fb = estimate_bytes_for_work(w, video_bytes_per_sec=100 * 1024)
    assert b == 10 * 100 * 1024
    assert fb is False


def test_estimate_video_without_duration_uses_fallback():
    w = mk("video", duration_ms=0)
    b, fb = estimate_bytes_for_work(w, fallback_bytes=5 * MB)
    assert b == 5 * MB
    assert fb is True       # 标记为兜底，便于统计估算可信度


def test_estimate_note_by_image_count():
    w = mk("note", image_count=4)
    b, fb = estimate_bytes_for_work(w, image_bytes=500 * 1024)
    assert b == 4 * 500 * 1024
    assert fb is False


def test_estimate_note_missing_count_defaults_one():
    """张数缺失按 1 张，不能估 0"""
    w = mk("note", image_count=0)
    b, fb = estimate_bytes_for_work(w, image_bytes=500 * 1024)
    assert b == 500 * 1024
    assert fb is False


def test_estimate_live_photo():
    w = mk("live_photo", image_count=1)
    b, fb = estimate_bytes_for_work(w, live_photo_bytes=2 * MB)
    assert b == 2 * MB
    assert fb is False


def test_estimate_live_photo_extra_images():
    """多图实况，多出的图另计"""
    w = mk("live_photo", image_count=3)
    b, _ = estimate_bytes_for_work(w, live_photo_bytes=2 * MB, image_bytes=MB)
    assert b == 2 * MB + 2 * MB


def test_estimate_unknown_uses_fallback():
    w = mk("unknown")
    b, fb = estimate_bytes_for_work(w, fallback_bytes=7 * MB)
    assert b == 7 * MB
    assert fb is True


# ----------------------------------------------------------------------
# 批量估算
# ----------------------------------------------------------------------

def test_estimate_total_applies_safety_factor():
    works = [mk("video", duration_ms=10000)]
    est = estimate_total([mk("video", duration_ms=10000)],
                         safety_factor=2.0, video_bytes_per_sec=1000)
    assert est.total_bytes == 10000 * 1000 // 1000 * 2


def test_estimate_total_counts_by_kind():
    works = [mk("video", duration_ms=1000), mk("note", image_count=1),
             mk("note", image_count=2)]
    est = estimate_total(works)
    assert est.estimated_items == 3
    assert est.count_by_kind["video"] == 1
    assert est.count_by_kind["note"] == 2


def test_estimate_total_counts_fallback():
    works = [mk("video", duration_ms=0), mk("unknown")]
    est = estimate_total(works)
    assert est.used_fallback == 2


# ----------------------------------------------------------------------
# check_capacity：核心判定
# ----------------------------------------------------------------------

def test_capacity_ok_when_plenty_of_space():
    works = [mk("video", duration_ms=10000)]
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 100 * GB)
    assert chk.ok is True
    assert chk.needs_confirmation is False


def test_capacity_rejects_when_disk_full():
    works = [mk("video", duration_ms=100000)]      # 约 15MB
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 10 * MB)
    assert chk.ok is False
    assert chk.needs_confirmation is True
    assert chk.suggestions      # 必须给裁剪方案


def test_capacity_small_download_on_nearly_full_disk_allowed():
    """回归测试：剩余 1GB、需 60MB 应放行。

    初版用固定 2GB 余量，把这种请求判成「不足」，用户会觉得莫名其妙。
    """
    works = [mk("video", duration_ms=10000)]       # ~1.5MB
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 1 * GB)
    assert chk.ok is True, f"应放行，实际 reason={chk.reason}"


def test_capacity_explicit_reserve_overrides_adaptive():
    works = [mk("video", duration_ms=10000)]
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 1 * GB,
                         min_reserve=2 * GB)
    assert chk.ok is False       # 显式要求 2GB 余量 -> 拒绝


def test_capacity_unknown_free_space_rejects():
    """查不到剩余空间必须拒绝，不能默认放行（否则可能写满盘）"""
    def boom(p):
        raise OSError("no such disk")
    chk = check_capacity([mk("video", duration_ms=1000)], "/x",
                         free_bytes_fn=boom)
    assert chk.ok is False
    assert chk.needs_confirmation is True
    assert "无法读取" in chk.reason


def test_capacity_records_reserve():
    chk = check_capacity([mk("video", duration_ms=1000)], "/x",
                         free_bytes_fn=lambda p: 10 * GB)
    assert chk.reserve_bytes == adaptive_reserve(10 * GB)


def test_capacity_to_dict_shape():
    chk = check_capacity([mk("video", duration_ms=1000)], "/x",
                         free_bytes_fn=lambda p: 100 * GB)
    d = chk.to_dict()
    for k in ("ok", "needs_confirmation", "reason", "estimated_items",
              "estimated_bytes", "estimated_gb", "free_bytes", "free_gb",
              "target_path", "by_kind", "count_by_kind", "used_fallback",
              "reserve_bytes", "suggestions"):
        assert k in d, f"缺字段 {k}"


def test_capacity_empty_works():
    """空清单不该崩；估算为 0，空间够就 ok"""
    chk = check_capacity([], "/x", free_bytes_fn=lambda p: 100 * GB)
    assert chk.ok is True
    assert chk.estimate.estimated_items == 0


# ----------------------------------------------------------------------
# 建议方案
# ----------------------------------------------------------------------

def test_suggestions_include_skip_existing():
    works = [mk("video", duration_ms=100000)]
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 1 * MB)
    actions = {s["action"] for s in chk.suggestions}
    assert "skip_existing" in actions


def test_suggestions_limit_recent_count():
    """空间只够一部分时，应算出能装下几个（而不是 0 或全部）"""
    # 每个 10s × 100KB/s = 1000KB ≈ 1MB
    works = [mk("video", duration_ms=10000) for _ in range(100)]
    # 剩余 50MB，自适应余量 = max(200MB, min(2GB, 5MB)) = 200MB > 50MB
    # -> usable 为 0，所以这里显式给一个很小余量，专测「能装下几个」的算术
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 50 * MB,
                         min_reserve=5 * MB)
    lim = [s for s in chk.suggestions if s["action"] == "limit_recent"]
    assert lim
    n = lim[0]["limit"]
    assert 0 < n < 100, f"应算出部分数量，实际 {n}"


def test_suggestions_date_range_present():
    """有 create_time 的作品应给出时间区间建议"""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    works = [
        mk("video", duration_ms=10000,
           create_time=(now - timedelta(days=5)).isoformat()),
        mk("video", duration_ms=10000,
           create_time=(now - timedelta(days=60)).isoformat()),
    ]
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 1 * MB)
    actions = {s["action"] for s in chk.suggestions}
    assert "date_range" in actions
    # 最近 30 天应只覆盖 1 个
    d30 = [s for s in chk.suggestions
           if s["action"] == "date_range" and s.get("days") == 30]
    assert d30 and d30[0]["count"] == 1


def test_suggestions_all_actions_are_known():
    """建议只能是这几种，避免前端拿到不认识的动作"""
    works = [mk("video", duration_ms=10000)]
    chk = check_capacity(works, "/x", free_bytes_fn=lambda p: 1 * MB)
    known = {"limit_recent", "date_range", "skip_existing"}
    assert {s["action"] for s in chk.suggestions} <= known


# ----------------------------------------------------------------------
# 估算准确度（用真实采集数据的分布做回归）
# ----------------------------------------------------------------------

def test_estimate_accuracy_on_real_distribution():
    """真实 24 个作品：估算 / 实测 应落在 0.7~1.5。

    实测基准：视频 127KB/s、图 0.30MB、实况 0.95MB。
    若估算跌破 0.7 说明低估（有写满盘风险），超过 1.5 说明过于保守。
    """
    # 真实采集结果里的 24 个作品（kind + duration_ms + image_count）
    real = [
        ("live_photo", 0, 4), ("note", 0, 1), ("live_photo", 0, 1),
        ("note", 0, 5), ("video", 6267, 0), ("note", 0, 1),
        ("note", 0, 1), ("video", 9800, 0), ("live_photo", 0, 6),
        ("live_photo", 0, 1), ("note", 0, 1), ("video", 9148, 0),
        ("video", 11354, 0), ("live_photo", 0, 10), ("note", 0, 1),
        ("note", 0, 3), ("live_photo", 0, 1), ("video", 8734, 0),
        ("note", 0, 1), ("video", 5214, 0), ("video", 13667, 0),
        ("video", 101673, 0), ("video", 14395, 0), ("video", 38400, 0),
    ]
    works = [mk(k, d, n) for k, d, n in real]
    est = estimate_total(works)

    real_mb = 0.0
    for k, d, n in real:
        if k == "video":
            real_mb += (d / 1000) * 127 / 1024
        elif k == "note":
            real_mb += max(1, n) * 0.30
        else:
            real_mb += 0.95 + max(0, n - 1) * 0.30

    ratio = (est.total_bytes / MB) / real_mb
    assert 0.7 <= ratio <= 1.5, f"估算/实测={ratio:.2f} 超出合理区间"
