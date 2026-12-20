"""抖音浏览器后端：共享浏览器实例/熔断、页面内解析与浏览器下载。"""
import asyncio
import time
from pathlib import Path
from typing import List, Optional

from ..logger import get_logger

logger = get_logger("douyin")

from . import _state
from .models import ContentType, DouyinContent, MediaItem, MotionPhotoPair
from .download_base import (
    _align_ext,
    _existing_target,
    _resolve_out_dir,
    build_download_base,
)

def _get_browser_lock():
    """惰性创建 asyncio.Lock（避免 import 时绑定事件循环）"""
    if _state._browser_lock is None:
        _state._browser_lock = asyncio.Lock()
    return _state._browser_lock


async def get_browser():
    """
    获取全局共享的 DouyinBrowser 实例

    Chromium 启动约 1~2 秒，重复启动会拖慢每次解析，
    因此全局复用同一个实例，由 server 启动/关闭时统一管理生命周期。
    """

    if _state._browser_instance is not None:
        return _state._browser_instance

    async with _get_browser_lock():
        if _state._browser_instance is None:
            from ..douyin_browser import DouyinBrowser
            _state._browser_instance = DouyinBrowser(headless=True)
            await _state._browser_instance.start()
            logger.info("[Fetch] 抖音浏览器后端已启动")
    return _state._browser_instance


async def close_browser():
    """关闭全局浏览器实例（程序退出时调用）"""

    if _state._browser_instance is None:
        return

    try:
        await _state._browser_instance.close()
        logger.info("[Fetch] 抖音浏览器后端已关闭")
    except Exception as e:
        logger.warning(f"[Fetch] 关闭浏览器失败: {e}")
    finally:
        _state._browser_instance = None
        # 2026-10-20 审查 P1-3：关闭浏览器时重置熔断状态
        # 否则下次启动时 _state._browser_disabled=True 会永久禁用浏览器后端
        _state._browser_disabled = False
        _state._browser_fail_count = 0
        _state._browser_disabled_at = 0.0
        _state._browser_probe_inflight = False
        logger.info("[Fetch] 浏览器熔断状态已重置")


async def _fetch_content_browser(input_text: str) -> Optional[DouyinContent]:
    """
    用浏览器后端解析抖音视频

    与旧后端的区别：
      · 旧后端返回 video_url，由 download_content 用 httpx 下载
      · 浏览器后端的流地址带签名且有时效，httpx 直连会拿到 351 字节的
        HTML 错误页，必须由浏览器在页面上下文中下载

    因此这里只填充元数据，把下载交给 _browser_download_pending，
    由 download_content 识别后走浏览器下载分支。

    支持视频 / 图文 / 轮播 / 实况照片：
      - 拿到 aweme_id 后先用最终 URL 判定类型；
      - /note/ 或 /slides/ 走 resolve_note（DOM 轮播逐项取图/取实况视频）；
      - 其余走 resolve_stream。
      原因：resolve_stream 硬编码导航到 /video/{id}，对图文作品会错误
      解析成不相关的视频，所以图文必须分流。
      类型判不出来时（短链被限流、只给了裸 aweme_id），resolve_note 内部
      会用落地页再兜一次底，被重定向回 /video/ 就改走视频解析。

    Args:
        input_text: 抖音链接或分享文案

    Returns:
        DouyinContent；失败返回 None（交给调用方走兜底）
    """
    from ..douyin_browser import parse_video_url, resolve_short_url
    import re as _re

    from . import get_browser as _get_browser
    browser = await _get_browser()

    # 先解析出 aweme_id（内部会处理短链跳转）
    aweme_id = await parse_video_url(input_text, browser=browser)
    if not aweme_id:
        logger.info("[Fetch:browser] 未能解析出作品 ID")
        return None

    # 获取最终 URL 以判断内容类型
    m = _re.search(r"https?://[^\s]*douyin\.com/[^\s]*", input_text)
    final_url = None
    if m:
        final_url = await resolve_short_url(m.group(0), browser=browser)

    is_note = bool(final_url and (_re.search(r'/note/', final_url) or
                                   _re.search(r'/slides/', final_url)))

    # resolve_short_url 只对 v.douyin.com 生效，且被限流时会原样返回短链
    # （见其 docstring：约 1 分钟只放行 1~2 次）。这时 final_url 不含
    # /note/，is_note 恒为 False —— 图文作品会被当成视频走 resolve_stream。
    # 下面 resolve_note 会再用落地页兜一次底，这里先把不确定的状态记出来。
    if m and not is_note:
        _re_short = _re.search(r"^https?://v\.douyin\.com/", final_url or "")
        if _re_short or not final_url:
            logger.info(
                f"[Fetch:browser] 无法从 URL 确认内容类型"
                f"({'短链未解析' if _re_short else '无 douyin.com URL'})"
                f"，先按视频处理，图文会被 resolve_note 落地页兜底"
            )

    if is_note:
        logger.info(f"[Fetch:browser] 图文/轮播类型，走 resolve_note (final={final_url[:60]})")
        note_data = await browser.resolve_note(aweme_id)

        # 落地页被重定向回 /video/{id} —— 说明这条其实是视频，
        # 改走视频解析，不要当图文处理
        if note_data.get("type_mismatch"):
            logger.info(f"[Fetch:browser] {aweme_id} 实际是视频，改走 resolve_stream")
        else:
            content = DouyinContent(
                item_id=aweme_id,
                content_type=ContentType.ANIMATED if note_data["motion_pairs"] else ContentType.IMAGE,
                title=note_data["title"] or f"douyin_{aweme_id}",
                author=note_data["author"] or "",
                video_url_watermark="",
                file_ext="jpg",
                backend="browser",
                author_sec_uid=note_data.get("author_sec_uid", ""),
                publish_date=note_data.get("publish_date", ""),
            )
            for img_url in note_data.get("images", []):
                content.images.append(MediaItem(url=img_url, type="image", file_ext="jpg"))
            for pair in note_data.get("motion_pairs", []):
                content.motion_photo_pairs.append(MotionPhotoPair(
                    image=MediaItem(url=pair["img"], type="image", file_ext="jpg"),
                    video=MediaItem(url=pair["video"], type="video", file_ext="mp4"),
                ))
            logger.info(
                f"[Fetch:browser] 图文解析成功 {aweme_id} "
                f"图片={len(content.images)} 实况对={len(content.motion_photo_pairs)}"
            )

            # swiper 没加载出来 / 选择器失效 / 被风控时会拿到空结果，
            # 这时候报「成功」会把失败信号吞掉。返回 None 交给旧后端兜底。
            if not content.images and not content.motion_photo_pairs:
                logger.warning(
                    f"[Fetch:browser] 图文解析出 0 张图 0 对实况 "
                    f"(aweme_id={aweme_id} final={final_url})，视为失败走兜底"
                )
                return None

            return content

    # 单作品链接常以 /video/{id} 形态给出，而作品本身可能是图文/实况：
    # resolve_stream 在视频页抓不到流（"未捕获到视频流"）。
    # 这时回退按图文/实况解析（resolve_note 内部自带落地页类型纠正：
    # 若是视频会被重定向回 /video/ 并返回 type_mismatch）。
    try:
        item = await browser.resolve_stream(aweme_id)
    except Exception as _stream_err:
        logger.warning(
            f"[Fetch:browser] resolve_stream 失败({_stream_err})，"
            f"回退按图文/实况解析"
        )
        try:
            note_data = await browser.resolve_note(aweme_id)
        except Exception as _note_err:
            raise RuntimeError(
                f"视频与图文解析均失败: {_stream_err} / {_note_err}"
            ) from _stream_err
        if note_data.get("type_mismatch"):
            # 落地页其实是视频：按视频解析才是本分，附带原始错误
            raise RuntimeError(
                f"未捕获到视频流 ({_stream_err})"
            ) from _stream_err

        content = DouyinContent(
            item_id=aweme_id,
            content_type=(ContentType.ANIMATED if note_data["motion_pairs"]
                          else ContentType.IMAGE),
            title=note_data["title"] or f"douyin_{aweme_id}",
            author=note_data["author"] or "",
            video_url_watermark="",
            file_ext="jpg",
            backend="browser",
            author_sec_uid=note_data.get("author_sec_uid", ""),
            publish_date=note_data.get("publish_date", ""),
        )
        for img_url in note_data.get("images", []):
            content.images.append(
                MediaItem(url=img_url, type="image", file_ext="jpg"))
        for pair in note_data.get("motion_pairs", []):
            content.motion_photo_pairs.append(MotionPhotoPair(
                image=MediaItem(url=pair["img"], type="image", file_ext="jpg"),
                video=MediaItem(url=pair["video"], type="video", file_ext="mp4"),
            ))
        logger.info(
            f"[Fetch:browser] 图文解析成功(兜底) {aweme_id} "
            f"图片={len(content.images)} 实况对={len(content.motion_photo_pairs)}"
        )
        if not content.images and not content.motion_photo_pairs:
            logger.warning(
                f"[Fetch:browser] 兜底图文解析 0 图 0 实况，视为失败"
            )
            raise RuntimeError(
                f"未捕获到视频流 ({_stream_err})"
            ) from _stream_err
        return content

    content = DouyinContent(
        item_id=item.aweme_id,
        content_type=ContentType.VIDEO,
        title=item.title or f"douyin_{item.aweme_id}",
        author=item.author or "",
        cover=item.cover or "",
        video_url=item.stream_url,
        file_ext="mp4",
        backend="browser",
        author_sec_uid=item.author_sec_uid or "",
        stream_size=item.size,
        publish_date=item.publish_date or "",
    )

    logger.info(
        f"[Fetch:browser] 解析成功 {aweme_id} "
        f"{item.size:,} bytes | {item.title[:40]} | 作者={item.author or '-'}"
    )
    return content


def _is_browser_backend(content: DouyinContent) -> bool:
    """判断该内容是否由浏览器后端解析（需走浏览器下载）"""
    return getattr(content, "backend", "legacy") == "browser"


async def _browser_download_pending(
    content: DouyinContent,
    output_dir: Path,
    task_id: str = None,
    progress_callback=None,
    rename_strategy: str | None = None,
) -> List[Path]:
    """
    浏览器后端下载

    命名规则（P4-2，2026-09-27）：`标题 2026-09-27.mp4`；
    拿不到发布日期回落 `douyin_<item_id>.mp4`。
    """
    from . import get_browser as _get_browser
    browser = await _get_browser()

    video_dir = _resolve_out_dir('videos', output_dir)
    filename = build_download_base(content)
    target = video_dir / f"{filename}.mp4"

    # 已存在且未指定覆盖时，直接跳过。
    # 旧命名 douyin_<item_id>.mp4 也算已存在 —— 切新命名后不许重下出第二份
    if rename_strategy != "overwrite":
        existing = _existing_target([
            target,
            video_dir / f"douyin_{content.item_id}.mp4",
        ])
        if existing:
            logger.info(f"[Download:browser] 已存在，跳过: {existing.name}")
            if progress_callback:
                progress_callback(1.0)
            if task_id:
                from ..download_queue import download_queue
                download_queue.update_progress(task_id, 1.0)
            content.file_path = str(existing)
            return [existing]

    logger.info(f"[Download:browser] 开始下载 {content.item_id}")

    def _on_progress(done: int, total: int):
        # 抖音流常不给 Content-Range，total 会是 0。以前这里直接 return，
        # 前端拿不到任何进度 → 一直显示 0% / 速度 --。现在即使总长未知，
        # 也把「已下载字节」报上去：progress 保持 0（交给前端显示体积），
        # 但 downloaded_size 有了，前端就能显示「已下 XX MB」+ 速度。
        ratio = min(done / total, 1.0) if total > 0 else 0.0
        if progress_callback:
            progress_callback(ratio)
        if task_id:
            from ..download_queue import download_queue
            download_queue.update_progress(task_id, ratio, done, total)

    # 注意：流地址有短时效签名（约 5~15 秒），不能跨请求复用。
    # 因此这里不再传入 content.video_url，而是让 download() 内部
    # 现解析现用——这是"签名过期自动换 URL 续传"逻辑的前提。
    path = await browser.download(
        content.item_id,
        video_dir,
        filename=filename,
        progress_callback=_on_progress,
        task_id=task_id,
    )

    content.file_path = str(path)
    logger.info(f"[Download:browser] 完成: {path.name}")
    return [path]


async def _browser_download_image(
    browser,
    img: "object",
    filepath: Path,
    task_id: str = None,
    rename_strategy: str | None = None,
) -> Path:
    """浏览器页面内下载一张图片（douyinpic CDN 拒绝 httpx 直连）。

    2026-12-03 实测：httpx 直连 douyinpic 图片 URL 一律 ConnectError
    （连接层拒绝，errno=None）；同一 URL 在浏览器页面内 fetch 100% 成功。
    因此浏览器后端解析出的图片（backend=browser）必须走页面内下载。

    Args:
        browser: DouyinBrowser 实例
        img: 图片对象（含 .url, .type）
        filepath: 目标路径（扩展名下载后按魔数对齐）
        task_id: 批量任务 id（暂停/取消检查）
        rename_strategy: 用于已存在跳过语义（与 httpx 分支一致）

    Returns:
        下载完成的 Path（可能已 _align_ext）
    """
    from ..utils import check_download_status
    from ..download_queue import download_queue

    if img.url is None:
        raise ValueError("图片没有下载地址")

    # 与 httpx 分支一致的已存在跳过：命中则直接返回现有文件
    if rename_strategy != "overwrite":
        existing = _existing_target([filepath])
        if existing:
            logger.info(f"[Download] 已存在，跳过: {existing.name}")
            return existing

    check_download_status(task_id)
    # 暂停/取消排队期间不发请求
    while task_id and download_queue.is_paused(task_id):
        await asyncio.sleep(0.3)
        if task_id and download_queue.is_cancelled(task_id):
            from ..exceptions import CancelException
            raise CancelException(f"抖音浏览器图片下载已取消: {task_id}")

    logger.info(f"[Download:browser] 下载图片: {filepath.name}")
    target = await browser.download_picture(
        img.url,
        filepath.parent,
        filename=filepath.stem,
        task_id=task_id,
    )
    target = _align_ext(target)
    return target
