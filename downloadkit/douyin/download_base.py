"""抖音下载落盘辅助：发布日期格式化、命名主干、已存在探测、扩展名对齐、目录解析。"""
from pathlib import Path
from typing import Optional

from ..logger import get_logger

logger = get_logger("douyin")

from ..utils import sanitize_filename

def _fmt_publish_date(ts) -> str:
    """create_time（unix 秒/毫秒）→ YYYY-MM-DD；拿不到返回空串

    按 UTC+8 换算（抖音显示的发布时刻即北京时间），与页面「发布时间」
    抓到的日期保持一致，不随机器时区漂移。
    """
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    if ts > 10 ** 12:  # 毫秒时间戳
        ts //= 1000
    from datetime import datetime, timedelta, timezone
    try:
        return datetime.fromtimestamp(
            ts, tz=timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


def build_download_base(content: "DouyinContent") -> str:
    """下载文件名主干（不含扩展名）。

    用户拍板格式（2026-09-27）：`标题 2026-09-27.mp4` —— 标题在前、
    发布日期在后；拿不到发布日期就回落旧命名 `douyin_<作品ID>`，不硬造。
    长度封顶 120 字符：Windows 路径 260 上限，目录 + 日期 + 后缀要留余量。
    """
    base = sanitize_filename((content.title or "").strip())
    if not content.publish_date or base == "unknown":
        return f"douyin_{content.item_id}"
    if len(base) > 120:
        base = base[:120].rstrip()
    return f"{base} {content.publish_date}"


def _existing_target(candidates) -> Optional[Path]:
    """按候选名找已存在的文件（新命名在前，旧命名 douyin_<id> 兜底）

    旧文件不算「可下载」：同一作品曾以旧命名落盘的，切换新命名后
    重下不许再下出第二份（订阅增量判定走 aweme_id 水位线，与此无关）。

    另需兜底「扩展名被 `_align_ext` 修正过」的情况：抖音图文的
    ``file_ext`` 常写死 ``jpg``，而实际返回 WEBP，落盘后会改成
    ``.webp``。此时按 ``.jpg`` 找必然落空 → 重下出第二份。
    所以候选名不存在时，再按同名 stem 找一次其它扩展名。
    """
    _KNOWN_MEDIA_EXT = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov", ".heic"}
    for p in candidates:
        if p is None:
            continue
        if p.exists():
            return p
        try:
            hit = next(
                (q for q in p.parent.glob(p.stem + ".*")
                 if q.is_file() and q.suffix.lower() in _KNOWN_MEDIA_EXT
                 and q.suffix.lower() != p.suffix.lower()),
                None,
            )
        except OSError:
            hit = None
        if hit is not None:
            return hit
    return None


def _align_ext(path: Path) -> Path:
    """按文件头魔数修正扩展名，返回（可能已改名的）路径。

    抖音图文的 ``file_ext`` 是解析时写死的 ``jpg``，但接口实际返回的
    经常是 WEBP（2026-10-14 实测 5/5 全是），于是出现「扩展名是 .jpg、
    内容是 WEBP」的名实不符——看图软件靠嗅探能开，按扩展名判断的
    工具会认错。这里落盘后核对魔数，不一致就改成真实扩展名。

    只改名不重编码：不引入有损压缩，也不依赖 Pillow（它只是可选依赖）。
    """
    try:
        with path.open("rb") as f:
            head = f.read(12)
    except OSError:
        return path
    if len(head) < 12:
        return path

    if head[:2] == b"\xff\xd8":
        real = "jpg"
    elif head[:4] == b"\x89PNG":
        real = "png"
    elif head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        real = "webp"
    elif head[4:8] == b"ftyp":
        real = "mp4"
    elif head[:4] == b"\x00\x00\x00\x18" or head[4:8] in (b"moov", b"mdat"):
        real = "mp4"
    else:
        return path

    if path.suffix.lower().lstrip(".") in (real, "jpeg" if real == "jpg" else real):
        return path

    target = path.with_suffix("." + real)
    if target.exists():
        # 已有正确扩展名的同名文件，别覆盖它
        return path
    try:
        path.rename(target)
    except OSError:
        return path
    logger.info(f"[Download] 扩展名对齐魔数: {path.name} -> {target.name}")
    return target


def _resolve_out_dir(category: str, output_dir: Optional[Path] = None) -> Path:
    """解析某类产物的落盘目录。

    历史上 ``download_content(output_dir=...)`` 被静默忽略、一律用配置的
    分类目录，导致调用方（尤其 CLI 的 ``-o``）以为能指定位置却落空。
    现在：

    - ``output_dir`` 未指定（None）→ 走 ``get_download_subdir(category)``，
      即设置里的分类目录，**与历史行为完全一致**（含 `download_dir_video`
      等自定义子目录配置）。
    - ``output_dir`` 指定了 → 用 ``output_dir / category``，显式指定优先。

    :param category: videos / images / animated / music
    """
    if output_dir is None:
        from . import get_download_subdir as _get_download_subdir
        return _get_download_subdir(category)
    d = Path(output_dir) / category
    d.mkdir(parents=True, exist_ok=True)
    return d
