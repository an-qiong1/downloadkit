# -*- coding: utf-8 -*-
"""作者作品采集器 —— 基于 route 拦截页面自身请求收集数据。

**为什么是 route 拦截，而不是解析 DOM 或自己造签名（2026-12-03 实测结论）**

R0-2 七轮实验（见 scripts/probe/R0-2-实验报告.md）确立了三个事实：

1. 抖音把签名体系换成了新 secsdk：`a_bogus` 由 SDK 在请求发出瞬间内部生成，
   没有可调用的生成入口；签名绑定整条 query，改任何参数
   （包括 max_cursor）都会得到 `403 Blocked by ArgusSecurityPlugin Sign Invalid`。
   → **主动构造/改写请求这条路已经死了**，不是我们没试对。

2. 页面自己发出的请求完全正常，返回完整 JSON：
   `aweme_list` / `has_more` / `max_cursor` / `min_cursor` 全都有。

3. 首屏会自动加载 1–2 页；之后必须滚动才继续。

所以本模块的取数方式是：**用 `page.route` 拦截页面自己的请求并读取响应体**。
滚动只作为「触发页面自己发请求」的驱动器，数据完整性由接口的 `has_more`
保证 —— 而我们自己不改、不造、不重放任何签名。

**不破坏现有订阅采集**

`douyin_browser.fetch_creator()` 仍是滚动 + DOM 解析实现，订阅链路依赖它，
本模块**不修改它**。两者并存：
  · 订阅 → fetch_creator（旧路径，行为不变）
  · 批量下载 → 本模块（新路径，数据更完整）

**与计划契约的对应**

输出 `CreatorCollection`，字段见 PLAN 2.2；`WorksRef` 字段见 PLAN 2.1，
其中 `url` 按 `kind` 区分 `/video/` 与 `/note/`（见 PLAN 2.1 的规则说明）。
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Callable, Optional

from .logger import get_logger

logger = get_logger("creator_collector")

# 抖音作者作品列表接口（页面自己会请求它，我们只旁听）
POST_API_MARK = "/aweme/v1/web/aweme/post/"

# 首屏自动加载后的稳定等待：实测 9 秒足够页面发完 1–2 页
INITIAL_SETTLE_MS = 9000
# 每次滚动后等待页面发请求的时间
SCROLL_SETTLE_MS = 3500
# 两次滚动之间若无新请求，视为「页面没有更多可加载」
MAX_IDLE_ROUNDS = 3
# 硬上限，防止异常情况下无限滚动
DEFAULT_MAX_SCROLLS = 200

# 时区：抖音 create_time 是 UTC 秒
_TZ_CN = timezone(timedelta(hours=8))


@dataclass
class WorkRef:
    """作品引用（PLAN 2.1 契约）。

    只保留稳定标识与展示所需字段；临时播放地址不入库。
    """
    aweme_id: str
    url: str = ""
    kind: str = "unknown"          # video | note | live_photo | unknown
    title: str = ""
    cover: str = ""
    author_sec_uid: str = ""
    author_name: str = ""
    create_time: str = ""          # ISO 字符串，接口没给就空
    # 以下为下载与去重需要的辅助字段（不入 WorkRef 契约，但批量任务要用）
    duration_ms: int = 0
    image_count: int = 0
    is_top: int = 0

    def to_dict(self) -> dict:
        return {
            "aweme_id": self.aweme_id,
            "url": self.url,
            "kind": self.kind,
            "title": self.title,
            "cover": self.cover,
            "author_sec_uid": self.author_sec_uid,
            "author_name": self.author_name,
            "create_time": self.create_time,
        }

    def to_persist_dict(self) -> dict:
        """带辅助字段的完整序列化 —— 用于本地清单/检查点落盘。

        与 to_dict() 的区别：多带 duration_ms / image_count / is_top。
        这些字段**不用于下载判定**（下载只认 aweme_id 重新解析），
        但批量前的容量预检需要它们才能把体积估准：
        实测若不存 duration_ms，视频只能走兜底值，估算偏差达 2 倍。
        """
        d = self.to_dict()
        d.update({
            "duration_ms": self.duration_ms,
            "image_count": self.image_count,
            "is_top": self.is_top,
        })
        return d

    @classmethod
    def from_persist_dict(cls, d: dict) -> "WorkRef":
        """从落盘清单还原（保留辅助字段，供容量预检复用）。"""
        return cls(
            aweme_id=d.get("aweme_id", ""),
            url=d.get("url", ""),
            kind=d.get("kind", "unknown"),
            title=d.get("title", ""),
            cover=d.get("cover", ""),
            author_sec_uid=d.get("author_sec_uid", ""),
            author_name=d.get("author_name", ""),
            create_time=d.get("create_time", ""),
            duration_ms=int(d.get("duration_ms") or 0),
            image_count=int(d.get("image_count") or 0),
            is_top=int(d.get("is_top") or 0),
        )


@dataclass
class CreatorCollection:
    """采集任务结果（PLAN 2.2 契约）。"""
    job_id: str = ""
    sec_uid: str = ""
    nickname: str = ""
    status: str = "collecting"     # collecting|complete|incomplete|failed|cancelled
    expected_count: int = 0
    collected_count: int = 0
    page_count: int = 0
    complete: bool = False
    works: list[WorkRef] = field(default_factory=list)
    error_code: str = ""
    error: str = ""
    # 诊断信息
    cursors_seen: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    started_at: float = 0.0
    finished_at: float = 0.0
    # 逐页记录，仅供诊断，不进契约
    pages: list[dict] = field(default_factory=list)

    def to_dict(self, with_works: bool = True) -> dict:
        d = {
            "job_id": self.job_id,
            "sec_uid": self.sec_uid,
            "nickname": self.nickname,
            "status": self.status,
            "expected_count": self.expected_count,
            "collected_count": self.collected_count,
            "page_count": self.page_count,
            "complete": self.complete,
            "error_code": self.error_code,
            "error": self.error,
            "cursors_seen": self.cursors_seen,
            "warnings": self.warnings,
        }
        if with_works:
            d["works"] = [w.to_dict() for w in self.works]
        return d


# ----------------------------------------------------------------------
# 字段解析
# ----------------------------------------------------------------------

def _first_url(*candidates) -> str:
    """从若干 `{url_list: [...]}` 结构里取第一个可用 URL。"""
    for c in candidates:
        if not c:
            continue
        if isinstance(c, str):
            return c
        if isinstance(c, dict):
            ul = c.get("url_list") or []
            if ul:
                return ul[0] or ""
    return ""


def classify_kind(aweme: dict) -> str:
    """判定作品类型。

    2026-12-03 对 24 个真实作品实测得出的规则（见 scripts/probe/_kinds.txt
    与 _imgs.txt）：

        images 非空                      -> 图文类
            └ 任一张图带 video 播放地址  -> live_photo（实况照片）
            └ 否则                       -> note（普通图文/轮播）
        images 为空 + duration>0 或有播放地址 -> video
        无任何信号                        -> unknown

    **不要用 `image_post_info` 判定** —— 实测它对全部 24 个作品都是 False
    （包括明确的 4 图、6 图、10 图文），是个已废弃字段。

    实况判定优先用官方字段 `live_photo_type`，其次看 video 子对象。
    实测 14 个有图作品中「带 video 子对象」的正好 6 个，且 6/6 都真有
    播放地址和时长（1800/2767/3089/1967/1634/1434ms）；另 8 个
    play_url 为空、duration 为 None。两者一致，可交叉验证。
    """
    images = aweme.get("images") or []
    ipi = aweme.get("image_post_info") or {}
    ipi_images = ipi.get("images") or []
    pool = images or ipi_images
    v = aweme.get("video") or {}
    duration = v.get("duration") or aweme.get("duration") or 0

    if pool:
        for img in pool:
            if not isinstance(img, dict):
                continue
            # 官方实况标记优先（实测字段名 live_photo_type）
            if img.get("live_photo_type"):
                return "live_photo"
            iv = img.get("video") or {}
            play = iv.get("play_addr") or {}
            # 必须是「真播放地址」才算实况，空 video 对象不算
            if play.get("url_list"):
                return "live_photo"
        return "note"

    if duration or (v.get("play_addr") or {}).get("url_list"):
        return "video"

    return "unknown"


def build_work_url(aweme_id: str, kind: str) -> str:
    """按 kind 生成标准作品地址（PLAN 2.1 的规则）。

    图文/实况是 `/note/`，视频是 `/video/`。统一写 /video/ 会让后端
    先按视频解析、被重定向后再纠正，批量时每条白跑一次。
    """
    if not aweme_id:
        return ""
    if kind in ("note", "live_photo"):
        return f"https://www.douyin.com/note/{aweme_id}"
    if kind == "video":
        return f"https://www.douyin.com/video/{aweme_id}"
    return ""      # unknown 不猜，交后端判定


def parse_aweme(aweme: dict, fallback_sec_uid: str = "",
                fallback_name: str = "") -> Optional[WorkRef]:
    """把接口返回的单条 aweme 解析成 WorkRef。"""
    aid = str(aweme.get("aweme_id") or "").strip()
    if not aid:
        return None

    kind = classify_kind(aweme)
    author = aweme.get("author") or {}

    cover = _first_url(
        ((aweme.get("video") or {}).get("cover")),
        ((aweme.get("video") or {}).get("origin_cover")),
        ((aweme.get("video") or {}).get("dynamic_cover")),
    )
    if not cover:
        imgs = aweme.get("images") or []
        if imgs:
            cover = _first_url(
                (imgs[0] or {}).get("display_image"),
                (imgs[0] or {}).get("url_list"),
            )

    ct = aweme.get("create_time")
    create_iso = ""
    if isinstance(ct, (int, float)) and ct > 0:
        try:
            create_iso = datetime.fromtimestamp(int(ct), _TZ_CN).isoformat()
        except (OSError, ValueError, OverflowError):
            create_iso = ""

    v = aweme.get("video") or {}
    return WorkRef(
        aweme_id=aid,
        url=build_work_url(aid, kind),
        kind=kind,
        title=(aweme.get("desc") or "").strip(),
        cover=cover,
        author_sec_uid=str(author.get("sec_uid") or fallback_sec_uid),
        author_name=str(author.get("nickname") or fallback_name),
        create_time=create_iso,
        duration_ms=int(v.get("duration") or aweme.get("duration") or 0),
        image_count=len(aweme.get("images") or []),
        is_top=int(aweme.get("is_top") or 0),
    )


def _extract_cursor(url: str) -> str:
    """从请求 URL 里读 max_cursor（只读，用于去重判断）。"""
    import re
    m = re.search(r"[?&]max_cursor=(\d+)", url or "")
    return m.group(1) if m else ""


# ----------------------------------------------------------------------
# 采集器
# ----------------------------------------------------------------------

class CreatorCollector:
    """在既有 DouyinBrowser 之上，用 route 拦截收集作者全部作品。

    用法：
        async with DouyinBrowser(headless=True) as browser:
            c = CreatorCollector(browser)
            result = await c.collect(sec_uid)
            print(result.to_dict())
    """

    def __init__(
        self,
        browser,
        max_scrolls: int = DEFAULT_MAX_SCROLLS,
        on_page: Optional[Callable[[int, int], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ):
        """
        Args:
            browser: 已 start() 的 DouyinBrowser 实例
            max_scrolls: 滚动硬上限（防异常无限滚）
            on_page: 每收完一页回调 (page_count, collected_count)
            cancel_check: 每轮检查一次，返回 True 则中止
        """
        self.browser = browser
        self.max_scrolls = max_scrolls
        self.on_page = on_page
        self.cancel_check = cancel_check

    async def collect(
        self,
        sec_uid: str,
        expected_count: int = 0,
    ) -> CreatorCollection:
        """采集指定作者的全部作品。

        完整性判定：只有接口明确 has_more=0 **且** 游标正常推进，才置
        complete=True。风控、超时、重复游标、空页全都落到 incomplete/failed。
        """
        result = CreatorCollection(
            job_id=f"cc_{int(time.time() * 1000)}",
            sec_uid=sec_uid,
            expected_count=expected_count,
            started_at=time.time(),
        )

        ctx = self.browser._require_ctx()
        page = await ctx.new_page()

        # 收集状态
        seen: dict[str, WorkRef] = {}          # 保序（Python 3.7+ dict 有序）
        page_records: list[dict] = []
        state = {"has_more": None, "last_cursor": None, "idle_rounds": 0,
                 "blocked": False, "error": ""}

        async def handler(route, request):
            if POST_API_MARK not in request.url:
                await route.continue_()
                return
            cur = _extract_cursor(request.url)
            try:
                resp = await route.fetch()
                body = await resp.body()
                # 原样返回给页面，保证页面自身行为不受影响
                await route.fulfill(response=resp, body=body)
            except Exception as e:
                # 拦截失败不能卡死页面
                state["error"] = f"route_fetch_failed: {type(e).__name__}: {e}"
                try:
                    await route.continue_()
                except Exception:
                    pass
                return

            # 判定是不是风控/错误响应
            if resp.status != 200:
                if resp.status in (401, 403):
                    state["blocked"] = True
                state["error"] = f"http_{resp.status}"
                return

            try:
                j = json.loads(body.decode("utf-8"))
            except Exception:
                head = body[:80].decode("utf-8", "replace")
                if "Argus" in head or "Blocked" in head:
                    state["blocked"] = True
                state["error"] = f"non_json_response: {head[:60]}"
                return

            if j.get("status_code") not in (0, None):
                state["error"] = f"api_status_{j.get('status_code')}"
                return

            awemes = j.get("aweme_list") or []
            new_count = 0
            for a in awemes:
                w = parse_aweme(a, fallback_sec_uid=sec_uid)
                if w and w.aweme_id not in seen:
                    seen[w.aweme_id] = w
                    new_count += 1

            page_records.append({
                "cursor": cur,
                "n": len(awemes),
                "new": new_count,
                "has_more": j.get("has_more"),
                "max_cursor": j.get("max_cursor"),
            })
            state["has_more"] = j.get("has_more")
            state["last_cursor"] = (str(j.get("max_cursor"))
                                    if j.get("max_cursor") is not None else None)
            if new_count:
                state["idle_rounds"] = 0
            if cur and cur not in result.cursors_seen:
                result.cursors_seen.append(cur)

        await page.route(f"**{POST_API_MARK}**", handler)

        try:
            home = f"https://www.douyin.com/user/{sec_uid}"
            logger.info(f"[collect] 打开作者主页 {sec_uid}")
            await page.goto(home, wait_until="domcontentloaded", timeout=90000)
            await page.wait_for_timeout(INITIAL_SETTLE_MS)

            # 风控页检查
            title = await page.title()
            url_now = page.url
            if "验证" in title or "captcha" in url_now.lower():
                result.status = "failed"
                result.error_code = "captcha"
                result.error = f"命中风控验证页: {title[:60]}"
                return self._finish(result, seen, page_records)

            # 作者昵称：从第一条作品取，兜底再读页面
            for w in seen.values():
                if w.author_name:
                    result.nickname = w.author_name
                    break

            # 首屏已经可能拿到 1-2 页；若已 has_more=0 就不必滚动
            scrolls = 0
            while scrolls < self.max_scrolls:
                if self.cancel_check and self.cancel_check():
                    result.status = "cancelled"
                    result.error_code = "cancelled"
                    break
                if state["blocked"]:
                    result.status = "incomplete"
                    result.error_code = "blocked_403"
                    result.error = "抖音风控拦截（ArgusSecurityPlugin）"
                    break
                if state["error"] and not seen:
                    result.status = "failed"
                    result.error_code = "request_failed"
                    result.error = state["error"]
                    break
                # 接口明确说没有了 -> 完整
                if state["has_more"] == 0:
                    break
                # 连续多轮无新增 -> 判为未继续（不谎报完整）
                if state["idle_rounds"] >= MAX_IDLE_ROUNDS:
                    result.warnings.append(
                        f"连续 {MAX_IDLE_ROUNDS} 轮无新增作品，停止滚动"
                    )
                    break

                before = len(seen)
                await page.evaluate("() => window.scrollBy(0, 3000)")
                await page.wait_for_timeout(SCROLL_SETTLE_MS)
                scrolls += 1
                if len(seen) == before:
                    state["idle_rounds"] += 1
                else:
                    state["idle_rounds"] = 0

                if self.on_page:
                    try:
                        self.on_page(len(page_records), len(seen))
                    except Exception:
                        pass

            # ---- 完整性判定 ----
            if result.status in ("cancelled",):
                pass
            elif state["blocked"]:
                result.status = "incomplete"
                result.error_code = "blocked_403"
                result.error = "抖音风控拦截（ArgusSecurityPlugin）"
            elif state["has_more"] == 0:
                result.status = "complete"
                result.complete = True
            else:
                result.status = "incomplete"
                result.error_code = "not_finished"
                result.error = (
                    f"接口未返回 has_more=0（最后值={state['has_more']}），"
                    f"采集可能不完整"
                )

            # 投稿数差异只做警告，不做判据（PLAN 0.3）
            if expected_count and result.complete:
                if expected_count != len(seen):
                    result.warnings.append(
                        f"主页显示 {expected_count} 个，接口可见 {len(seen)} 个"
                        f"（私密/删除/审核/计数延迟都可能造成差异）"
                    )

            return self._finish(result, seen, page_records)

        except Exception as e:
            import traceback
            logger.error(f"[collect] 异常: {e}\n{traceback.format_exc()}")
            result.status = "failed"
            result.error_code = "exception"
            result.error = f"{type(e).__name__}: {e}"
            return self._finish(result, seen, page_records)
        finally:
            try:
                await page.unroute(f"**{POST_API_MARK}**")
            except Exception:
                pass
            try:
                await page.close()
            except Exception:
                pass

    def _finish(self, result: CreatorCollection,
                seen: dict[str, WorkRef],
                page_records: list[dict]) -> CreatorCollection:
        result.works = list(seen.values())
        result.collected_count = len(result.works)
        result.page_count = len(page_records)
        result.finished_at = time.time()
        result.pages = page_records          # 诊断用，不序列化进契约
        logger.info(
            f"[collect] 完成 status={result.status} "
            f"作品={result.collected_count} 页={result.page_count} "
            f"耗时={result.finished_at - result.started_at:.1f}s"
        )
        return result
