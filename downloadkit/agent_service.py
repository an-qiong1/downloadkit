# -*- coding: utf-8 -*-
"""R4 统一任务接口的业务编排（agent 路由专用，不 import server）。

职责（HANDOFF-R4 4.1~4.3）：
  1. 识别 input（抖音分享文案/链接/歌单…）→ kind
  2. 按 kind 选链路：单作品 / 作者批量 / 音乐 / 歌单
  3. 起后台任务 → 返回 task_id；底层不重写任何下载逻辑
  4. 保存任务注册表：批量任务必须存 BatchRunner 实例，
     否则 cancel/pause 从 API 调不到（HANDOFF 九.3）

设计约束：
  - 业务逻辑全部在本模块，server.py 只挂 3 个薄路由
  - 单作品链路复用 video_service.parse_url/download_parsed
  - 作者批量复用 CreatorCollector -> plan_batch -> BatchRunner
  - 大批量结果写 JSONL/CSV（write_manifest），接口只回汇总+失败明细+清单路径

任务状态持久化（PLAN R2-2 / HANDOFF 4.3-2）：
  注册表元数据落盘 <data>/agent_tasks.json。runner 等进程内对象不落盘，
  服务重启后该任务标 status=lost（可查历史，不能假报在跑）。
"""
from __future__ import annotations

import asyncio
import uuid
import json
import os
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable, Optional

from .batch_adapter import make_download_one, resolve_author_root_smart
from .exceptions import CancelException, PauseException
from .logger import get_logger

logger = get_logger("agent_service")

# 允许的 kind（请求里的 kind 字段）；auto 表示自动识别
KINDS = {"auto", "douyin_work", "douyin_creator", "music", "playlist",
         "generic_url", "unsupported"}

# 支持后端处理的 kind（unsupported 只用于识别结果的显式拒绝）
SUPPORTED_KINDS = KINDS - {"auto", "unsupported"}


def _data_dir() -> Path:
    """任务注册表落盘目录：~/.downloadkit/agent/（与 work_index 默认库同级）"""
    d = Path.home() / ".downloadkit" / "agent"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ----------------------------------------------------------------------
# 任务注册表
# ----------------------------------------------------------------------

@dataclass
class AgentTaskRecord:
    """单个任务在注册表里的元数据（可 JSON 落盘）。"""
    task_id: str = ""
    kind: str = ""                 # douyin_work / douyin_creator / ...
    status: str = "queued"         # queued|running|paused|done|failed|cancelled|lost
    progress: float = 0.0          # 0~1（批量按已处理占比粗估）
    input: str = ""
    title: str = ""
    summary: str = ""              # format_summary 一行（批量）
    paths: list = field(default_factory=list)
    errors: list = field(default_factory=list)     # 失败明细 [{aweme_id,title,error}]
    manifest: str = ""             # 清单路径（JSONL/CSV）
    output_dirs: list = field(default_factory=list)
    created_at: float = 0.0
    finished_at: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "AgentTaskRecord":
        return cls(**{k: v for k, v in d.items() if k in
                      AgentTaskRecord.__dataclass_fields__})


class AgentTaskRegistry:
    """任务注册表：保存任务信息 + 进程内 runner 引用。

    线程安全：单线程 asyncio 事件循环内访问（FastAPI 路由 + 任务协程同一
    循环），但保险起见对共享 dict 的操作保持简单原子赋值。
    """

    def __init__(self, persist_path: Optional[Path] = None):
        self._tasks: dict[str, AgentTaskRecord] = {}
        # 进程内对象（不可落盘）：task_id -> BatchRunner | asyncio.Task
        self._runners: dict[str, Any] = {}
        if persist_path is None:
            persist_path = _data_dir() / "agent_tasks.json"
        self._persist_path = Path(persist_path)
        self._load()

    # ---- 持久化 ----

    def _load(self) -> None:
        try:
            if self._persist_path.exists():
                raw = json.loads(
                    self._persist_path.read_text(encoding="utf-8"))
                for tid, d in (raw.get("tasks") or {}).items():
                    rec = AgentTaskRecord.from_dict(d)
                    # 重启后进程内对象已丢：未完成的任务（含 paused）置 lost。
                    # paused 尤其要置 lost —— 否则 UI 显示「已暂停」，点继续却
                    # 因为 runner 已丢返回 lost，用户点了没反应。
                    if rec.status in ("queued", "running", "paused"):
                        rec.status = "lost"
                        rec.summary = (rec.summary or "") + "；服务重启，状态丢失"
                    self._tasks[tid] = rec
        except Exception as e:
            logger.warning(f"[agent] 加载任务注册表失败: {e}")

    def _save(self) -> None:
        try:
            tmp = self._persist_path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps({"tasks": {
                    k: v.to_dict() for k, v in self._tasks.items()}},
                    ensure_ascii=False, indent=2),
                encoding="utf-8", newline="\n")
            tmp.replace(self._persist_path)
        except Exception as e:
            logger.warning(f"[agent] 保存任务注册表失败: {e}")

    # ---- 读写 ----

    def add(self, rec: AgentTaskRecord) -> None:
        rec.created_at = rec.created_at or time.time()
        self._tasks[rec.task_id] = rec
        self._save()

    def get(self, task_id: str) -> Optional[AgentTaskRecord]:
        return self._tasks.get(task_id)

    def update(self, task_id: str, **kw) -> None:
        rec = self._tasks.get(task_id)
        if rec is None:
            return
        for k, v in kw.items():
            setattr(rec, k, v)
        self._save()

    def finish(self, task_id: str, status: str, **kw) -> None:
        rec = self._tasks.get(task_id)
        if rec is None:
            return
        rec.status = status
        rec.finished_at = time.time()
        for k, v in kw.items():
            setattr(rec, k, v)
        self._save()

    # runner 引用（进程内，不落盘）
    def set_runner(self, task_id: str, runner) -> None:
        self._runners[task_id] = runner

    def get_runner(self, task_id: str):
        return self._runners.get(task_id)

    def drop_runner(self, task_id: str) -> None:
        self._runners.pop(task_id, None)

    def cancel(self, task_id: str) -> str:
        """取消任务。返回新状态描述（对不存在任务抛 KeyError 由路由处理）。"""
        rec = self._tasks.get(task_id)
        if rec is None:
            raise KeyError(task_id)
        if rec.status in ("done", "failed", "cancelled", "lost"):
            return rec.status

        runner = self._runners.get(task_id)
        canceller = self._runners.get(task_id + ":task")
        if runner is not None and hasattr(runner, "cancel"):
            runner.cancel()          # 批量：BatchRunner.cancel()
            return "cancelling"
        if canceller is not None:    # 单作品/音乐：取消 asyncio.Task
            canceller.cancel()
            return "cancelling"
        # 无 runner 可调：排队还没起线程，直接标 cancelled
        rec.status = "cancelled"
        rec.finished_at = time.time()
        self._save()
        return "cancelled"

    def pause(self, task_id: str) -> str:
        """暂停任务。只对批量（BatchRunner）生效；返回新状态。

        单作品任务没有注册 download_queue（video_service 不经过队列），
        暂停信号传下去没人接，点了也是假的 —— 明确拒绝，不假装成功。
        终态任务、已暂停任务不重复操作。
        """
        rec = self._tasks.get(task_id)
        if rec is None:
            raise KeyError(task_id)
        if rec.status in ("done", "failed", "cancelled", "lost", "paused"):
            return rec.status

        runner = self._runners.get(task_id)
        if runner is not None and hasattr(runner, "pause"):
            runner.pause()           # 批量：BatchRunner.pause()
            rec.status = "paused"
            self._save()
            return "paused"
        # 没有 BatchRunner = 单作品/未实现类型：不支持暂停
        return "unsupported"

    def resume(self, task_id: str) -> str:
        """恢复被暂停的任务。只对批量生效；返回新状态。"""
        rec = self._tasks.get(task_id)
        if rec is None:
            raise KeyError(task_id)
        if rec.status != "paused":
            return rec.status

        runner = self._runners.get(task_id)
        if runner is not None and hasattr(runner, "resume"):
            runner.resume()          # 批量：BatchRunner.resume()
            rec.status = "running"
            self._save()
            return "running"
        # 暂停态却没有 runner（如重启后）：状态显示恢复，但无法真续跑
        return "lost"


# ----------------------------------------------------------------------
# 输入识别
# ----------------------------------------------------------------------

async def _identify_kind(
    input_text: str,
    requested: str,
    parse_video_url_fn=None,
    parse_creator_url_fn=None,
) -> tuple[str, dict]:
    """识别输入属于哪种任务。

    显式 kind 优先（跳过识别）；auto 时按「作品 ID → 主页 ID → 平台 URL
    → 文本」顺序判断。识别返回 (kind, meta)；meta 里含识别出的
    aweme_id / sec_uid / platform 等，供链路直接用。

    识别都用 douyin_browser 的现成解析函数（HANDOFF 4.3-4）：
      parse_video_url 吃整段分享文案，parse_creator_url 处理短链。
    """
    if requested != "auto":
        if requested not in KINDS:
            raise ValueError(f"不支持的 kind: {requested}")
        # 显式 kind：仍解析 input 提取 ID 供链路用（meta），但不判断类型
        from .douyin_browser import (
            parse_creator_url as _pcu,
            parse_video_url as _pvu,
        )
        parse_video_url_fn = parse_video_url_fn or _pvu
        parse_creator_url_fn = parse_creator_url_fn or _pcu
        meta = {"kind": requested}
        text = input_text or ""
        aweme_id = await parse_video_url_fn(text)
        if aweme_id:
            meta["aweme_id"] = aweme_id
        sec_uid = await parse_creator_url_fn(text)
        if sec_uid:
            meta["sec_uid"] = sec_uid
        return requested, meta

    from .douyin_browser import (
        parse_creator_url as _pcu,
        parse_video_url as _pvu,
    )
    parse_video_url_fn = parse_video_url_fn or _pvu
    parse_creator_url_fn = parse_creator_url_fn or _pcu

    text = (input_text or "").strip()
    if not text:
        raise ValueError("input 为空")

    # 1) 抖音作品（分享文案/作品链接/短链）
    aweme_id = await parse_video_url_fn(text)
    if aweme_id:
        return "douyin_work", {"kind": "douyin_work", "aweme_id": aweme_id}

    # 2) 抖音作者主页（长链/短链）
    sec_uid = await parse_creator_url_fn(text)
    if sec_uid:
        return "douyin_creator", {"kind": "douyin_creator", "sec_uid": sec_uid}

    # 3) 其它平台 URL（音乐/歌单/通用网页由 vedio 链或音乐链判断）
    from .video_service import detect_platform
    platform = detect_platform(text)
    if platform:
        if platform == "douyin":
            # 有 douyin 域名但 ID 提取失败：交给链路抛明确错误
            return "douyin_work", {"kind": "douyin_work", "error":
                                   "未能从输入提取作品 ID，请贴完整分享文案",
                                   "platform": platform}
        return "generic_url", {"kind": "generic_url", "platform": platform}

    # 4) 歌曲名/歌单名（文本）
    return "music", {"kind": "music"}


# ----------------------------------------------------------------------
# 任务执行（后台）
# ----------------------------------------------------------------------

def _public_result(rec: AgentTaskRecord) -> dict:
    """接口返回的任务视图（不塞全部路径，HANDOFF 4.3-5）。"""
    return {
        "task_id": rec.task_id,
        "kind": rec.kind,
        "status": rec.status,
        "progress": rec.progress,
        "input": rec.input,
        "title": rec.title,
        "summary": rec.summary,
        "errors": rec.errors,                    # 失败明细（限 50 条）
        "manifest": rec.manifest,
        "output_dirs": rec.output_dirs,
        "paths": rec.paths[:200],                # 单作品才用；批量只给汇总
    }


async def _run_douyin_work(
    registry: AgentTaskRegistry,
    rec: AgentTaskRecord,
    meta: dict,
    options: dict,
    *,
    inject: Optional[dict] = None,
) -> None:
    """单作品链路：video_service.parse_url -> download_parsed。"""
    inject = inject or {}
    parse_url = inject.get("parse_url_fn")
    download_parsed = inject.get("download_parsed_fn")
    if parse_url is None:
        from .video_service import parse_url
    if download_parsed is None:
        from .video_service import download_parsed

    aweme_id = meta.get("aweme_id") or ""
    if not aweme_id:
        rec.errors = [{"error": "未能从输入提取作品 ID，请贴完整分享文案"}]
        registry.finish(rec.task_id, "failed")
        return
    # aweme_id -> 标准作品 URL（未知 kind 交给后端判定）
    from .creator_collector import build_work_url
    url = build_work_url(aweme_id, meta.get("kind", "")) \
        or f"https://www.douyin.com/video/{aweme_id}"

    rec.status = "running"
    registry.update(rec.task_id, status="running")

    # 登记进下载队列（新问题 1，2026-12-05 真机）：插件发起的单作品下载
    # 由本协程自己 await 下载链，不经过 download_queue.add_task()，所以
    # 软件「进行中」列表整段时间看不到它，要等文件落盘才在「已完成」冒出。
    # 登记后：/api/queue/status 能看到、进度回调能命中、桌面端点暂停/取消
    # 也能被下载链里的检查点接住（都按 task_id 查）。
    from .download_queue import download_queue, TaskStatus
    download_queue.register_external_task(
        rec.task_id, url=url, platform="douyin",
        title=meta.get("aweme_id") or "抖音作品")

    def _finish(status: TaskStatus, error: str = "", filename: str = "") -> None:
        download_queue.finish_external_task(
            rec.task_id, status, filename=filename, error=error)

    try:
        info = await parse_url(url, referer="", title_hint="")
        rec.title = info.get("title") or aweme_id or ""
        download_queue.set_title(rec.task_id, rec.title)
        # 暂停/恢复：视频分块循环自己等；图文链在图片边界抛 PauseException，
        # 这里等恢复后重跑（已下文件会跳过，不会重复下载）。
        while True:
            try:
                files = await download_parsed(
                    info,
                    task_id=rec.task_id,
                    rename_strategy=options.get("rename_strategy"),
                    merge_motion_photo=options.get("merge_motion_photo"),
                    apple_live_photo=bool(options.get("apple_live_photo", False)),
                )
                break
            except PauseException:
                download_queue.pause_task(rec.task_id)
                while download_queue.is_paused(rec.task_id):
                    await asyncio.sleep(0.3)
                if download_queue.is_cancelled(rec.task_id):
                    raise CancelException("任务已取消")
        # 桌面端点「取消」时若正好在解析阶段（还没进分块循环），下载链
        # 可能整段跑完都不抛异常 —— 这里补一刀，别让 UI 上已取消的任务
        # 最后又翻回「已完成」。
        if download_queue.is_cancelled(rec.task_id):
            raise CancelException("任务已取消")
        rec.paths = [str(p) for p in (files or [])]
        rec.progress = 1.0
        if rec.paths:
            _finish(TaskStatus.COMPLETED,
                    filename=Path(rec.paths[0]).name)
            registry.finish(rec.task_id, "done")
        else:
            rec.errors = [{"aweme_id": aweme_id, "error":
                           "下载完成但未返回任何产物路径"}]
            _finish(TaskStatus.FAILED, error="下载完成但未返回任何产物路径")
            registry.finish(rec.task_id, "failed", progress=1.0)
    except asyncio.CancelledError:
        rec.summary = "任务已取消"
        _finish(TaskStatus.CANCELLED)
        registry.finish(rec.task_id, "cancelled")
        raise
    except CancelException:
        rec.summary = "任务已取消"
        _finish(TaskStatus.CANCELLED)
        registry.finish(rec.task_id, "cancelled")
    except Exception as e:
        rec.errors = [{"aweme_id": aweme_id,
                       "error": f"{type(e).__name__}: {e}"}]
        _finish(TaskStatus.FAILED, error=f"{type(e).__name__}: {e}")
        registry.finish(rec.task_id, "failed", progress=0.0)


async def _run_douyin_creator(
    registry: AgentTaskRegistry,
    rec: AgentTaskRecord,
    meta: dict,
    options: dict,
    *,
    collector_factory=None,
    make_download_one_fn=None,
    index_factory=None,
    inject: Optional[dict] = None,
) -> None:
    """作者批量链路：采集 -> plan_batch -> BatchRunner.run。

    runner 实例必须存进注册表（HANDOFF 九.3），cancel 才有真效果。
    去重必须共享全局默认索引（无参 WorkIndex = ~/.downloadkit/work_index.db），
    否则重复提交同一作者会全量重下。
    取消必须传给 BatchRunner 模块级 download_queue：下载链内的
    check_download_status(task_id) 查的是它，不传则「正在下载的」这个
    子任务不会停，取消就是假的。
    """
    from .batch_adapter import make_download_one as _mdo
    from .batch_runner import BatchRunner, RunOptions
    from .batch_download import plan_batch
    from .creator_collector import CreatorCollector
    from .download_queue import download_queue, TaskStatus
    from .utils import get_download_dir
    from .work_index import WorkIndex

    inject = inject or {}
    sec_uid = meta.get("sec_uid")
    rec.status = "running"
    registry.update(rec.task_id, status="running")

    # 登记进下载队列（新问题 1，2026-12-05 真机）：作者批量同样由本协程
    # 自己 await BatchRunner，不经过 download_queue.add_task()，不登记的话
    # 软件「进行中」整段时间空白。批量只有一个批次 id，子任务共用一个
    # 进度（按已完成/总数算），避免列表里刷出几十行。
    download_queue.register_external_task(
        rec.task_id, url=f"https://www.douyin.com/user/{sec_uid}",
        platform="douyin", title=sec_uid or "作者主页批量")

    def _finish_queue() -> None:
        _map = {"done": TaskStatus.COMPLETED,
                "cancelled": TaskStatus.CANCELLED}
        download_queue.finish_external_task(
            rec.task_id, _map.get(rec.status, TaskStatus.FAILED),
            error=(rec.errors[0].get("error", "") if rec.errors else ""))

    # 全局默认索引（无参 = ~/.downloadkit/work_index.db）。重复提交同一
    # 作者时，done/downloading/pending 都会被 plan_batch 跳过（去重）。
    # 测试用 index_factory 注入临时库，避免污染真实索引。
    index_factory = index_factory or inject.get("index_factory")
    index = index_factory() if index_factory is not None else WorkIndex()

    # 任务级取消：采集阶段轮询检查
    cancelled = {"flag": False}

    def _cancel_hook() -> bool:
        return cancelled["flag"]

    runner = None
    try:
        # 采集（route 拦截）。默认用共享的 get_browser() 单例，避免与服务
        # 预热、其它任务争抢同一 profile 且不把共享实例 close 掉。
        # 测试可用 collector_factory 注入替身（返回带 collect() 的对象）。
        collector_factory = collector_factory or inject.get("collector_factory")
        if collector_factory is not None:
            collector = collector_factory()
        else:
            from .douyin import get_browser
            browser = await get_browser()
            collector = CreatorCollector(browser, cancel_check=_cancel_hook)
        coll = await collector.collect(sec_uid, expected_count=0)

        if coll.status != "complete" or not coll.works:
            reason = coll.error_code or coll.error or coll.status
            rec.errors = [{"error": f"采集未完成: {reason}"}]
            registry.finish(rec.task_id, "failed")
            return

        rec.title = coll.nickname or sec_uid
        download_queue.set_title(rec.task_id, rec.title)

        # 落盘根：默认真实下载目录；测试注入 download_dir 避开真实磁盘
        download_root = Path(inject.get("download_dir")
                             or get_download_dir())

        # 旧目录认领 + 全局去重（target_dir 只用于容量预检）
        legacy = [download_root / x for x in ("videos", "images", "animated")]
        plan = plan_batch(coll, index, download_root,
                          legacy_dirs=legacy,
                          skip_existing=bool(options.get("skip_existing",
                                                         True)))
        if not plan.ok:
            if not plan.to_download:
                # 全部已下载/已认领：重复提交同一作者是正常去重，
                # 算成功完成而非失败（HANDOFF 4.4「重复发去重」）。
                rec.progress = 1.0
                rec.summary = (f"共 {plan.skipped_existing} 个已下载、"
                               f"{plan.adopted_legacy} 个旧文件已认领，"
                               "无需再次下载")
                registry.finish(rec.task_id, "done")
                return
            reason = plan.blocked_reason or "容量不足或需确认"
            if plan.warnings:
                reason += "；" + "; ".join(plan.warnings[:3])
            rec.errors = [{"error": reason}]
            registry.finish(rec.task_id, "failed")
            return

        # 作者主页批量（按作者维度）仍落作者目录：按 sec_uid 认领旧目录（改名不新建），
        # 认不到才用昵称；只有「资源解析」的单个/多条直链接走分类文件夹。
        out_root = resolve_author_root_smart(sec_uid, plan.nickname, base_dir=download_root)
        out_root.mkdir(parents=True, exist_ok=True)

        make_download_one_fn = (make_download_one_fn
                                or inject.get("make_download_one_fn"))
        download_one = (make_download_one_fn or _mdo)(
            out_root=out_root,
            merge_motion_photo=options.get("merge_motion_photo"),
            apple_live_photo=bool(options.get("apple_live_photo", False)),
            rename_strategy=options.get("rename_strategy"),
        )

        # 批次进度回填：子任务逐个下完就累加，软件「进行中」的进度条才动
        # （BatchRunner 自己没有进度回调，包一层最省事）。
        _total_items = max(len(plan.to_download), 1)
        _done_items = {"n": 0}
        _inner_download_one = download_one

        async def download_one(work, task_id):  # noqa: F811
            try:
                return await _inner_download_one(work, task_id)
            finally:
                _done_items["n"] += 1
                download_queue.update_progress(
                    rec.task_id,
                    min(_done_items["n"] / _total_items, 1.0))

        runner = BatchRunner(index, queue=download_queue)  # 同索引，取消可转发
        registry.set_runner(rec.task_id, runner)

        opts = RunOptions(
            batch_id=rec.task_id,
            item_interval=1.2,
            item_timeout=300,
            write_manifest_file=True,
            manifest_fmt="jsonl",
            source="agent",
        )
        result = await runner.run(plan, download_one, opts)

        registry.drop_runner(rec.task_id)
        rec.progress = 1.0
        rec.summary = (f"共 {result.total} 个：成功 {result.succeeded}、"
                       f"跳过 {result.skipped}、失败 {result.failed}")
        rec.output_dirs = [str(p) for p in result.output_dirs[:10]]
        rec.manifest = str(result.manifest_path) if result.manifest_path else ""
        # 失败明细
        rec.errors = [{"aweme_id": it.aweme_id, "title": it.title,
                       "error": it.error}
                      for it in result.items
                      if it.status == "failed"][:50]
        final_status = (result.status if result.status in
                        ("done", "failed", "cancelled")
                        else "done")
        registry.finish(rec.task_id, final_status)
    except asyncio.CancelledError:
        registry.drop_runner(rec.task_id)
        rec.summary = "任务已取消"
        registry.finish(rec.task_id, "cancelled")
        raise
    except Exception as e:
        registry.drop_runner(rec.task_id)
        if not rec.errors:
            rec.errors = [{"error": f"{type(e).__name__}: {e}"}]
        registry.finish(rec.task_id, "failed")
        if runner is not None:
            try:
                runner.cancel()
            except Exception:
                pass
    finally:
        # 无论从哪条路出去，队列里那一行都要落终态 —— 否则软件「进行中」
        # 会永远挂一条 0% 的僵尸任务（外部任务没人替它收尾）。
        _finish_queue()


# ----------------------------------------------------------------------
# 对外入口
# ----------------------------------------------------------------------

class AgentService:
    """agent 接口的编排服务（server.py 路由直接调用）。"""

    def __init__(self, registry: Optional[AgentTaskRegistry] = None,
                 inject: Optional[dict] = None):
        self.registry = registry or AgentTaskRegistry()
        # 测试注入替身（生产为 None，走真实链路）：
        #   parse_url_fn / download_parsed_fn   （单作品）
        #   collector_factory / make_download_one_fn / index_factory （批量）
        #   download_dir: Path                  （批量落盘根，默认 get_download_dir）
        self._inject = dict(inject or {})

    async def submit(
        self,
        input_text: str,
        kind: str = "auto",
        options: Optional[dict] = None,
    ) -> dict:
        """提交一个任务，立即返回 task_id（后台执行）。

        Args:
            input_text: 链接或分享文案
            kind: auto / douyin_work / douyin_creator / ...
            options: {skip_existing, rename_strategy, ...}

        Returns:
            {"task_id": ..., "kind": ..., "status": "queued"}
        """
        options = dict(options or {})
        meta = {}
        try:
            kind, meta = await _identify_kind(input_text, kind)
        except ValueError as e:
            # 识别失败不算任务创建成功
            return {"error": str(e), "task_id": "", "kind": "", "status": "failed"}

        if kind not in SUPPORTED_KINDS:
            return {"error": f"暂不支持的类型: {kind}", "task_id": "",
                    "kind": kind, "status": "failed"}

        task_id = f"agent_{kind}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"
        rec = AgentTaskRecord(
            task_id=task_id,
            kind=kind,
            status="queued",
            input=input_text[:500],
            created_at=time.time(),
        )
        self.registry.add(rec)

        if kind == "douyin_work":
            task = asyncio.create_task(
                _run_douyin_work(self.registry, rec, meta, options,
                                 inject=self._inject))
        elif kind == "douyin_creator":
            task = asyncio.create_task(
                _run_douyin_creator(self.registry, rec, meta, options,
                                    inject=self._inject))
        else:
            # music / playlist / generic_url：本版先明确返回"未实现"，
            # 不假装成功（HANDOFF 4.4：不能假报成功）
            rec.errors = [{"error": "该类型尚未接入（R4 首版只做抖音作品/作者）"}]
            self.registry.finish(task_id, "failed")

        # 记录 asyncio.Task 引用（单作品/音乐取消用）
        if kind in ("douyin_work", "douyin_creator"):
            self.registry.set_runner(task_id + ":task", task)
            task.add_done_callback(lambda _t, tid=task_id:
                                   self.registry.drop_runner(tid + ":task"))
        return {"task_id": task_id, "kind": kind, "status": "queued"}

    async def status(self, task_id: str) -> dict:
        """任务状态与结果（HANDOFF 4.3-5：只回汇总+失败明细+清单路径）。"""
        rec = self.registry.get(task_id)
        if rec is None:
            raise KeyError(task_id)
        return _public_result(rec)

    async def cancel(self, task_id: str) -> dict:
        """取消任务。"""
        try:
            new_status = self.registry.cancel(task_id)
        except KeyError:
            raise KeyError(task_id)
        rec = self.registry.get(task_id)
        return {
            "task_id": task_id,
            "status": new_status,
            "final_status": rec.status if rec else new_status,
            "message": ("已被取消" if new_status == "cancelling"
                        else f"任务状态: {new_status}"),
        }

    async def pause(self, task_id: str) -> dict:
        """暂停任务（仅批量）。"""
        try:
            new_status = self.registry.pause(task_id)
        except KeyError:
            raise KeyError(task_id)
        return {
            "task_id": task_id,
            "status": new_status,
            "message": ({
                "paused": "已暂停，当前作品下完即停",
                "unsupported": "单作品任务暂不支持暂停（仅批量任务可用）",
            }.get(new_status, f"任务状态: {new_status}")),
        }

    async def resume(self, task_id: str) -> dict:
        """恢复被暂停的任务（仅批量）。"""
        try:
            new_status = self.registry.resume(task_id)
        except KeyError:
            raise KeyError(task_id)
        return {
            "task_id": task_id,
            "status": new_status,
            "message": ("已恢复下载" if new_status == "running"
                        else f"任务状态: {new_status}"),
        }


# 全局单例（server 路由 import 用）
agent_service = AgentService()
