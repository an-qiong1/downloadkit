# -*- coding: utf-8 -*-
"""把批量编排接到真实的抖音下载链。

`batch_runner` 的 `download_one` 是注入的，本模块提供真实实现：
    WorkRef -> fetch_content(douyin.py) -> download_content -> 产物路径

**作者子目录（PLAN R3-3 要求「默认输出到 videos/<作者昵称>/」）**

现有落盘是扁平的 `videos/` 直下（`_resolve_out_dir` 用
`get_download_subdir(category)`）。改成按作者分目录时有两个坑：

1. **旧文件还在扁平目录** -> 会被当成没下过而重下。
   这个由 `batch_download.legacy_lookup()` 在 plan 阶段解决，本模块不重复处理。

2. **作者昵称可能非法或重名** -> 直接拿昵称当目录名会出问题：
   Windows 非法字符 `\\/:*?"<>|`、纯空格、超长、两个不同作者同名。
   本节用 `safe_author_dir()` 统一处理：清洗 + 空回落 + 长度封顶。

**目录规则**（`output_dir` 传什么就落什么，不传走现有配置）
    output_dir 指定  -> output_dir/{videos,images,animated}（沿用 douyin.py 语义）
    作者子目录       -> 在 output_dir 下面多一层 <作者名>/

即：作者批量时传 `output_dir = <下载根>/<作者名>`，
download_content 再按分类建子目录，最终是
`<下载根>/<作者名>/videos/xxx.mp4` —— 分类目录仍在前，
不会把视频和图文混在一层。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from .creator_collector import WorkRef
from .logger import get_logger
from .utils import get_download_dir, sanitize_filename

logger = get_logger("batch_adapter")

# 作者目录名长度上限。Windows 路径 260 上限，
# 还要留出 <分类>/<文件名>+扩展名 的余量。
MAX_AUTHOR_DIR_LEN = 60

# 同名作者加序号后缀
_DEDUP_SUFFIX_RE = re.compile(r"^(.*?)(?:_(\d+))?$")


def safe_author_dir(nickname: str, aweme_author_sec_uid: str = "") -> str:
    """把作者昵称变成安全的目录名。

    Args:
        nickname: 作者昵称
        aweme_author_sec_uid: 作者 sec_uid（昵称清洗后为空时用它兜底）

    Returns:
        安全目录名，永不为空

    处理：
      · 非法字符 `\\/:*?"<>|` -> `_`（sanitize_filename 已做）
      · 纯空格/空/全是非法字符 -> 用 sec_uid 前 12 位兜底，再不行用 "unknown"
      · 超长 -> 截断到 60 字
      · 首尾空格与点去掉（Windows 目录名不能以 . 或空格结尾）
    """
    raw = (nickname or "").strip()
    name = sanitize_filename(raw) if raw else "unknown"

    # sanitize_filename 对空/全非法返回 "unknown"
    if not name or name == "unknown":
        if aweme_author_sec_uid:
            name = f"author_{aweme_author_sec_uid[:12]}"
        else:
            name = "unknown_author"

    # Windows 上目录名不能以点或空格结尾
    name = name.strip().rstrip(".")
    if not name:
        name = "unknown_author"

    if len(name) > MAX_AUTHOR_DIR_LEN:
        name = name[:MAX_AUTHOR_DIR_LEN].rstrip()

    return name or "unknown_author"


def resolve_author_dir(base_dir: str | Path, nickname: str,
                       sec_uid: str = "") -> Path:
    """算出某作者的输出根目录（不创建）。

    重名时**不自动加序号** —— 因为「同名不同作者」在抖音很少见，
    而自动加序号会让第二次批量落到不同目录、导致重复下载。
    改为：目录已存在就不动它；判断是否同一作者靠索引里的 author_sec_uid，
    不靠目录名。
    """
    return Path(base_dir) / safe_author_dir(nickname, sec_uid)


def resolve_author_root(nickname: str, sec_uid: str = "") -> Path:
    """算这个作者的作品该落哪个根目录（下载根下的作者目录）。

    统一归档口径：所有抖音作品都落
    ``<下载根>/<作者目录>/{videos,images,animated}/``。
    目录名清洗完全复用 safe_author_dir()（非法字符 / 空回落 / 60 字封顶 /
    尾部点空格），不另写一套。拿不到昵称时回落 ``author_<sec_uid前12>``；
    昵称与 sec_uid 都为空才退到 ``unknown_author``。

    ⚠ 这是「纯按昵称」的底层函数，作者改名会算出新目录。**有历史作品的
    作者请用 resolve_author_root_smart()**，它会按 sec_uid 认领旧目录。
    """
    return resolve_author_dir(get_download_dir(), nickname, sec_uid)


# 分类子目录名——不算作者目录，认领时要跳过
_CATEGORY_DIRS = {"videos", "images", "animated", "music", "未分类"}


def find_claimed_author_dir(sec_uid: str, base_dir: Optional[str | Path] = None) -> str:
    """按 sec_uid 从作品索引里找出该作者**已经在用的**作者目录名。

    用途：作者改名后仍落回原目录，不新建文件夹、不造成「同一作者两个目录」。
    目录名存在作品索引 aweme_index.paths 里（下载根下的第一层）。
    认不到（新作者 / 索引里还是扁平布局）返回空串。

    base_dir 可覆盖下载根（测试/注入场景用），默认取配置里的下载根。
    只依赖 work_index 的只读查询，不改任何状态。
    """
    if not sec_uid:
        return ""
    try:
        from .work_index import get_work_index
        wi = get_work_index()
        with wi._connect() as conn:
            rows = conn.execute(
                "SELECT paths FROM aweme_index WHERE author_sec_uid=? AND status IN ('done','downloading','missing')",
                (sec_uid,),
            ).fetchall()
    except Exception as exc:  # 索引异常不能阻断下载
        logger.warning(f"认领作者目录失败（sec_uid={sec_uid[:12]}）：{exc}")
        return ""

    root = Path(base_dir or get_download_dir()).resolve()
    for row in rows:
        for raw in (row["paths"] or "").split("\n"):
            raw = raw.strip()
            if not raw:
                continue
            try:
                rel = Path(raw).resolve().relative_to(root)
            except (ValueError, OSError):
                continue
            # rel 形如 <作者>/videos/x.mp4 或 videos/x.mp4（扁平旧布局）
            parts = rel.parts
            if len(parts) >= 2 and parts[0] not in _CATEGORY_DIRS:
                return parts[0]
    return ""


def resolve_author_root_smart(sec_uid: str, nickname: str = "",
                              base_dir: Optional[str | Path] = None) -> Path:
    """作者目录解析（推荐入口）：先按 sec_uid 认领旧目录，认不到才按昵称算。

    这样作者改名（如「王真乐」改叫「阿延」）后，新作品仍落已有的
    ``<下载根>/<旧目录名>/``，不会新建「阿延/」造成同一作者两个目录分裂。
    base_dir 可覆盖下载根（测试/注入场景），默认取配置里的下载根。
    """
    base = Path(base_dir) if base_dir is not None else Path(get_download_dir())
    claimed = find_claimed_author_dir(sec_uid, base)
    if claimed:
        return base / claimed
    return resolve_author_dir(base, nickname, sec_uid)


def make_download_one(
    out_root: Optional[str | Path] = None,
    *,
    merge_motion_photo: Optional[bool] = None,
    apple_live_photo: bool = False,
    rename_strategy: Optional[str] = None,
    fetch_content_fn=None,
    download_content_fn=None,
):
    """构造可注入 `BatchRunner.run()` 的 download_one。

    Args:
        out_root: 产物根目录。None -> 用配置里的分类目录（保持现有行为）。
                  作者批量时传 `<下载根>/<作者名>`。
        merge_motion_photo / apple_live_photo / rename_strategy: 透传给下载链
        fetch_content_fn / download_content_fn: 便于测试注入替身

    返回:
        async (work, task_id) -> list[Path]
    """
    # 延迟 import，避免模块级循环依赖与 playwright 未装时 import 失败
    def _fetch():
        if fetch_content_fn is not None:
            return fetch_content_fn
        from .douyin import fetch_content
        return fetch_content

    def _download():
        if download_content_fn is not None:
            return download_content_fn
        from .douyin import download_content
        return download_content

    async def download_one(work: WorkRef, task_id: str) -> list[Path]:
        url = work.url or f"https://www.douyin.com/video/{work.aweme_id}"
        fetch = _fetch()
        dl = _download()

        # 按 aweme_id 重新解析（临时地址会过期，不能用缓存的）
        content = await fetch(url)
        paths = await dl(
            content,
            out_root,
            merge_motion_photo=merge_motion_photo,
            apple_live_photo=apple_live_photo,
            task_id=task_id,
            rename_strategy=rename_strategy,
        )
        return [Path(p) for p in (paths or [])]

    return download_one
