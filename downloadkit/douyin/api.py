"""抖音解析/下载对外 API：fetch_content、download_content 及一站式入口。"""
import asyncio
import time
from pathlib import Path
from typing import List, Optional

import httpx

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
from .browser_backend import (
    _browser_download_image,
    _browser_download_pending,
    _fetch_content_browser,
    _is_browser_backend,
)
from .official_parser import _parser, parse_url
from ..utils import download_file

async def fetch_content(input_text: str) -> DouyinContent:
    """
    解析抖音链接，返回内容信息

    解析优先级（2026-09-26 调整）：
    1. 浏览器后端（douyin_browser）—— 当前唯一可靠路径
    2. 旧官方页面解析 —— 保留兜底
    3. 第三方 API —— 保留兜底
    """

    url = parse_url(input_text)
    if not url:
        raise ValueError("未找到抖音链接")

    content = None

    # 1. 浏览器后端（首选）
    # 熔断后不再常态调用，但每隔 _state._BROWSER_HALF_OPEN_INTERVAL 秒放一次
    # 半开探测请求：成功即清除熔断恢复；失败则重新熔断并刷新计时起点。
    now_mono = time.monotonic()
    browser_probe = (
        _state._browser_disabled
        and not _state._browser_probe_inflight
        and _state._browser_disabled_at > 0
        and now_mono - _state._browser_disabled_at >= _state._BROWSER_HALF_OPEN_INTERVAL
    )
    if browser_probe:
        _state._browser_probe_inflight = True  # 事件循环单线程，此处无 await，标记是原子的

    use_browser = (not _state._browser_disabled) or browser_probe
    if use_browser:
        try:
            content = await _fetch_content_browser(input_text)
            # 半开探测必须拿到真实内容才算成功：浏览器后端有多处以 return None
            # 表示软失败（如未解析出 aweme_id / 图文 0 图），无异常≠恢复。
            if browser_probe and content is None:
                raise RuntimeError("浏览器后端未产出内容（软失败）")
            _state._browser_fail_count = 0  # 成功即清零
            if browser_probe:
                # 半开探测成功 → 恢复浏览器后端
                _state._browser_disabled = False
                _state._browser_disabled_at = 0.0
                logger.info("[Fetch:browser] 半开探测成功，浏览器后端已恢复")
        except Exception as e:
            logger.warning(f"[Fetch:browser] 解析失败: {type(e).__name__}: {e}")
            _state._browser_fail_count += 1
            if browser_probe:
                # 探测失败 → 重新熔断并从当前时刻重新计时
                _state._browser_disabled = True
                _state._browser_disabled_at = time.monotonic()
                _state._browser_fail_count = _state._BROWSER_FAIL_THRESHOLD
                logger.warning(
                    f"[Fetch:browser] 半开探测失败，继续熔断 "
                    f"{_state._BROWSER_HALF_OPEN_INTERVAL // 60} 分钟"
                )
            elif _state._browser_fail_count >= _state._BROWSER_FAIL_THRESHOLD:
                _state._browser_disabled = True
                _state._browser_disabled_at = time.monotonic()
                logger.warning(
                    f"[Fetch:browser] 连续失败 {_state._browser_fail_count} 次已熔断，"
                    f"后续每 {_state._BROWSER_HALF_OPEN_INTERVAL // 60} 分钟放一次探测请求；"
                    "多半是缺 Edge/Chromium 内核或登录态失效。"
                )
            content = None
        finally:
            if browser_probe:
                _state._browser_probe_inflight = False
    else:
        logger.info("[Fetch:browser] 已熔断，跳过浏览器后端")

    # 2. 兜底：旧官方解析
    if not content:
        content = await _parser.parse(url)

    # 3. 兜底：第三方 API
    if not content or (not content.video_url and not content.images):
        try:
            from ..douyin_third_party import parse_with_third_party
            content = await parse_with_third_party(url)
        except Exception as e:
            logger.info(f"[Fetch] 第三方解析失败: {e}")

    if not content:
        raise ValueError("解析失败")

    if not content.video_url and not content.images:
        raise ValueError("未找到视频或图片地址")

    # 保存调试信息
    _state._last_parse_result = {
        "url": url[:200],
        "backend": "browser" if _is_browser_backend(content) else "legacy",
        "content_type": str(content.content_type.value) if content.content_type else "?",
        "video_url": str(content.video_url)[:200] if content.video_url else None,
        "video_url_watermark": str(content.video_url_watermark)[:200] if content.video_url_watermark else None,
        "title": str(content.title)[:100] if content.title else None,
        "author": str(content.author)[:100] if content.author else None,
        "cover": str(content.cover)[:200] if content.cover else None,
        "image_count": len(content.images) if content.images else 0,
        "has_motion_photos": bool(content.motion_photo_pairs),
    }
    logger.info(
        f"[Fetch] 解析结果: backend={_state._last_parse_result['backend']}, "
        f"type={_state._last_parse_result['content_type']}, "
        f"video_url={str(_state._last_parse_result['video_url'])[:100]}"
    )

    return content


def _find_existing_other_type(content, base: str, output_dir) -> List[Path]:
    """跨分类判重：同一作品已在别的分类目录落过盘就返回已有文件。

    解析类型会漂移（实况被当视频、图文被当视频解析），各分类分支只查
    自己目录就会把同一作品在不同目录各存一份。这里按统一 base（标题+日期）
    和旧命名 douyin_<id> 交叉查其它分类，命中就不重复下载。
    """
    aid = content.item_id
    vd = _resolve_out_dir('videos', output_dir)
    ad = _resolve_out_dir('animated', output_dir)
    idd = _resolve_out_dir('images', output_dir)

    def _hit(d: Path, names) -> List[Path]:
        for n in names:
            p = d / n
            if p.is_file():
                return [p]
        return []

    if content.content_type == ContentType.VIDEO:
        # 已按实况/图文下过 → 不再下成视频（实况小视频误判的防线）
        hit = _hit(ad, [f"{base}_motion_1.jpg", f"douyin_{aid}_motion_1.jpg"])
        if hit:
            return hit
        for ext in ('webp', 'jpg', 'jpeg', 'png'):
            hit = _hit(idd, [f"{base}_1.{ext}", f"douyin_{aid}_1.{ext}"])
            if hit:
                return hit
    elif content.content_type == ContentType.IMAGE:
        # 已按实况下过 → 不再下静态图副本；已按视频下过 → 不再下图文
        hit = _hit(ad, [f"{base}_motion_1.jpg", f"douyin_{aid}_motion_1.jpg"])
        if hit:
            return hit
        hit = _hit(vd, [f"{base}.mp4", f"douyin_{aid}.mp4"])
        if hit:
            return hit
    return []


async def download_content(
    content: DouyinContent,
    output_dir: str | Path | None = None,
    merge_motion_photo: bool | None = None,
    apple_live_photo: bool = False,
    task_id: str = None,
    progress_callback=None,
    rename_strategy: str | None = None
) -> List[Path]:
    """
    下载内容
    
    Args:
        content: 抖音内容对象
        output_dir: 输出根目录（可选）。
            None → 用设置里的分类子目录（videos/images/animated），与历史行为一致；
            指定 → 产物落在 output_dir/{videos,images,animated}/。
            注：本参数曾被静默忽略（docstring 标「已废弃」但各分支一律用
            get_download_subdir），导致 CLI 的 -o 形同虚设；2026-10-14 起真正生效。
        merge_motion_photo: 是否自动合并实况照片为Motion Photo格式（None时从配置读取）
        apple_live_photo: 是否同时生成Apple Live Photo格式（适用于iPhone）
        task_id: 任务ID（用于暂停/取消检测）
        progress_callback: 进度回调函数
        rename_strategy: 文件重名策略 (skip/overwrite/rename)，None则从配置读取
    """
    from ..exceptions import PauseException, CancelException

    # 从配置读取默认值
    if merge_motion_photo is None:
        from ..utils import load_config
        cfg = load_config()
        merge_motion_photo = cfg.get('general', {}).get('motion_photo_default', True)

    # 重名策略也在这里定死：下面各分支的「已存在跳过（含旧命名文件）」
    # 预检要用真实生效值，不能一路传 None（None 意味着各处自己猜）
    if rename_strategy is None:
        from ..utils import load_config
        cfg = load_config()
        rename_strategy = cfg.get('general', {}).get('rename_strategy', 'skip')
    
    # 统一成 Path；None 保留 None（表示「用配置的分类目录」）
    output_dir = Path(output_dir) if output_dir is not None else None

    # 跨分类判重：同作品已在别的分类落过盘就复用，不再多存一份
    if rename_strategy != "overwrite":
        existing_other = _find_existing_other_type(
            content, build_download_base(content), output_dir)
        if existing_other:
            logger.info(
                f"[Download] 同作品已在其他分类存在，跳过本次下载: "
                f"{existing_other[0].name}"
            )
            content.file_path = str(existing_other[0])
            return existing_other

    downloaded = []

    # 浏览器后端：流地址带签名，必须由浏览器在页面上下文中下载，
    # 用 httpx 直连只会拿到 351 字节的 HTML 错误页。
    is_browser = _is_browser_backend(content)
    if is_browser:
        # 视频走浏览器下载
        if content.content_type == ContentType.VIDEO:
            return await _browser_download_pending(
                content,
                output_dir,
                task_id=task_id,
                progress_callback=progress_callback,
                rename_strategy=rename_strategy,
            )
        # 图片/实况：douyinpic 图片 CDN 拒绝 httpx 直连
        # （2026-12-03 实测 ConnectError，errno=None；浏览器页面内
        #  fetch 100% HTTP 200），必须在页面上下文下载。
        # 注意：不 return，走到下面各分支时按需走浏览器下载。
        logger.info("[Download:browser] 图片/实况类型，走浏览器页面内下载")
        from . import get_browser as _get_browser
        browser = await _get_browser()

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
    }
    
    async with httpx.AsyncClient(timeout=120, follow_redirects=True, headers=headers, trust_env=False) as client:
        
        if content.content_type == ContentType.VIDEO:
            # 视频下载
            download_url = content.video_url or content.video_url_watermark
            if not download_url:
                raise ValueError("无可用视频下载地址")
            
            if not content.video_url and content.video_url_watermark:
                logger.warning(" [!]  无法获取无水印视频，将下载带水印版本")
            
            video_dir = _resolve_out_dir('videos', output_dir)
            base = build_download_base(content)
            filepath = video_dir / f"{base}.{content.file_ext}"

            # 已存在（含旧命名 douyin_<id>.<ext>）且未指定覆盖 → 跳过，
            # 旧命名文件不许被下成第二份
            existing = None
            if rename_strategy != "overwrite":
                existing = _existing_target([
                    filepath,
                    video_dir / f"douyin_{content.item_id}.{content.file_ext}",
                ])
            if existing:
                logger.info(f"[Download] 已存在，跳过: {existing.name}")
                downloaded.append(existing)
                content.file_path = str(existing)
            else:
                logger.info(f"[Download] 开始下载视频: {filepath.name}")
                await download_file(client, download_url, filepath, task_id, progress_callback, rename_strategy=rename_strategy)
                downloaded.append(filepath)
                content.file_path = str(filepath)
                logger.info(f"[Download] 下载完成: {filepath}")
        
        elif content.content_type == ContentType.ANIMATED and merge_motion_photo:
            # 实况照片：逐对下载并合并为 Motion Photo
            from ..motion_photo import create_motion_photo
            
            animated_dir = _resolve_out_dir('animated', output_dir)
            
            pairs = content.motion_photo_pairs
            if not pairs:
                # 兜底：从 images 列表重建配对（兼容旧逻辑）
                current_img = None
                for item in content.images:
                    if item.type == "image":
                        current_img = item
                    elif item.type == "video" and current_img:
                        pairs.append(MotionPhotoPair(image=current_img, video=item))
                        current_img = None
            
            total = len(pairs)
            logger.info(f"[Download] 检测到 {total} 对实况照片，将逐个合并为 Motion Photo")
            base = build_download_base(content)
            
            for i, pair in enumerate(pairs):
                # 检查是否暂停/取消
                from ..utils import check_download_status
                check_download_status(task_id)
                
                pair_label = f"{i+1}/{total}"
                img_path = animated_dir / f"{base}_photo_{i+1}.jpg"
                vid_path = animated_dir / f"{base}_photo_{i+1}.mp4"
                output_file = animated_dir / f"{base}_motion_{i+1}.jpg"
                
                # 跳过已下载的motion文件（旧命名 douyin_<id>_motion_N 也算已存在）
                hit = _existing_target([
                    output_file,
                    animated_dir / f"douyin_{content.item_id}_motion_{i+1}.jpg",
                ])
                if hit:
                    logger.info(f"[Download] [{pair_label}] 已存在，跳过: {hit.name}")
                    downloaded.append(hit)
                    continue
                
                # 下载图片（douyinpic：浏览器后端必须页面内下载）
                logger.info(f"[Download] [{pair_label}] 下载图片...")
                if is_browser:
                    img_path = await _browser_download_image(
                        browser, pair.image, img_path, task_id, rename_strategy)
                else:
                    await download_file(client, pair.image.url, img_path, task_id, rename_strategy=rename_strategy)
                
                # 检查是否需要 WebP -> JPEG 转换
                with open(img_path, 'rb') as f:
                    header = f.read(4)
                if header[:4] == b'RIFF':
                    logger.info(f"[Download] [{pair_label}] WebP -> JPEG 转换...")
                    try:
                        from PIL import Image
                        img = Image.open(img_path)
                        img.convert('RGB').save(img_path, 'JPEG')
                    except Exception as e:
                        logger.info(f"[Download] [{pair_label}] 转换失败: {e}")
                
                # 实况小视频：douyinvod 域名 httpx 直连可通（已实测），保持旧路径
                logger.info(f"[Download] [{pair_label}] 下载视频...")
                await download_file(client, pair.video.url, vid_path, task_id, rename_strategy=rename_strategy)
                
                # 合并为 Motion Photo
                output_file = animated_dir / f"{base}_motion_{i+1}.jpg"
                try:
                    create_motion_photo(img_path, vid_path, output_file)
                    img_path.unlink(missing_ok=True)
                    vid_path.unlink(missing_ok=True)
                    downloaded.append(output_file)
                    if i == 0:
                        content.file_path = str(output_file)
                    logger.info(f"[Download] [{pair_label}] [OK] 已合并: {output_file.name}")
                    
                    # 更新进度
                    if progress_callback:
                        progress_callback((i + 1) / total)
                    if task_id:
                        from ..download_queue import download_queue
                        download_queue.update_progress(task_id, (i + 1) / total)
                    
                    # 如果启用了 Apple Live Photo 转换
                    if apple_live_photo:
                        try:
                            from ..motion_photo import create_apple_live_photo_from_motion_photo
                            apple_output_dir = output_dir / 'apple_live_photo'
                            jpeg_path, mov_path = create_apple_live_photo_from_motion_photo(
                                output_file, 
                                output_dir=apple_output_dir
                            )
                            downloaded.append(jpeg_path)
                            downloaded.append(mov_path)
                            logger.info(f"[Download] [{pair_label}] [OK] Apple Live Photo 已生成")
                        except Exception as e:
                            logger.info(f"[Download] [{pair_label}] Apple Live Photo 转换失败: {e}")
                    
                except Exception as e:
                    logger.info(f"[Download] [{pair_label}] 合并失败: {e}，保留原始文件")
                    downloaded.extend([img_path, vid_path])
        else:
            # 普通图文下载
            images_dir = _resolve_out_dir('images', output_dir)
            base = build_download_base(content)
            for idx, img in enumerate(content.images):
                # 检查是否暂停/取消
                from ..utils import check_download_status
                check_download_status(task_id)
                
                filepath = images_dir / f"{base}_{idx+1}.{img.file_ext}"
                
                # 已存在（含旧命名 douyin_<id>_N）且未指定覆盖 → 跳过
                if rename_strategy != "overwrite":
                    existing = _existing_target([
                        filepath,
                        images_dir / f"douyin_{content.item_id}_{idx+1}.{img.file_ext}",
                    ])
                    if existing:
                        logger.info(f"[Download] 已存在，跳过: {existing.name}")
                        downloaded.append(existing)
                        continue
                
                logger.info(f"[Download] 下载 {img.type} {idx+1}/{len(content.images)}: {filepath.name}")
                if is_browser:
                    filepath = await _browser_download_image(
                        browser, img, filepath, task_id, rename_strategy)
                else:
                    await download_file(client, img.url, filepath, task_id, rename_strategy=rename_strategy)
                # file_ext 是解析时写死的，实际可能是 WEBP —— 落盘后按魔数对齐
                filepath = _align_ext(filepath)
                downloaded.append(filepath)
                
                # 更新进度
                if progress_callback:
                    progress_callback((idx + 1) / len(content.images))
                if task_id:
                    from ..download_queue import download_queue
                    download_queue.update_progress(task_id, (idx + 1) / len(content.images))
    
    return downloaded

async def fetch(input_text: str, output_dir: str | Path | None = None, merge_motion_photo: bool = True, apple_live_photo: bool = False) -> DouyinContent:
    """一站式解析下载（output_dir=None 表示落分类目录 videos/images/animated）"""
    content = await fetch_content(input_text)
    await download_content(content, output_dir, merge_motion_photo, apple_live_photo)
    return content


async def fetch_video_info(item_id: str) -> DouyinContent:
    url = f"https://www.douyin.com/video/{item_id}"
    return await fetch_content(url)


async def download_video(content: DouyinContent, output_dir: str | Path | None = None) -> Path:
    files = await download_content(content, output_dir)
    return files[0] if files else None
