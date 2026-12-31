import re
import os
import shutil
import sys
import tomllib
try:
    import tomli_w
except ImportError:
    tomli_w = None
from pathlib import Path

from .logger import get_logger

_log = get_logger("utils")

# ── 配置进程内缓存（第五轮待办4）──────────────────────────────────
# 批量场景里 load_config 被高频调用（proxy/yt-dlp/订阅…每次都读盘），
# 这里按 (mtime_ns, size) 缓存解析结果；文件被外部改动后 mtime/size 变化
# 自动失效。返回给调用方的必须是副本，避免调用方改到缓存污染全局。
_config_cache: dict = {"key": None, "data": None}


def clear_config_cache() -> None:
    """清掉配置缓存（save_config 写盘后、测试隔离时调用）。"""
    _config_cache.update(key=None, data=None)


# Windows：GUI 进程（PyInstaller console=False）启动控制台子程序（yt-dlp / ffmpeg /
# powershell）时，若不显式隐藏，系统会为子进程新开一个可见的命令行窗口 —— 批量
# 下载时表现为"连续弹出黑框"。所有 create_subprocess_exec / Popen 都该带上它。
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


def sanitize_filename(filename: str) -> str:
    # Windows 文件名红线：非法字符 + 控制字符（0x00-0x1f/0x7f）
    sanitized = re.sub(r'[\\/:*?"<>|]', "_", filename or "")
    sanitized = re.sub(r"[\x00-\x1f\x7f]", "", sanitized)  # 控制字符直接删
    sanitized = re.sub(r"\s+", " ", sanitized).strip()
    # Windows 不允许结尾的点/空格
    sanitized = sanitized.rstrip(". ")
    # Windows 保留设备名（CON/PRN/AUX/NUL/COM1-9/LPT1-9，大小写不敏感）
    _stem = sanitized.split(".")[0].upper()
    if _stem in {"CON", "PRN", "AUX", "NUL"} or re.fullmatch(r"(COM[1-9]|LPT[1-9])", _stem):
        sanitized = "_" + sanitized
    return sanitized or "unknown"


def get_download_dir() -> Path:
    config = load_config()
    # 优先级：MUSIC_DL_DIR 环境变量（Docker） > 配置文件 > 内置默认值
    raw = os.environ.get("MUSIC_DL_DIR") or (config.get("general", {}) or {}).get("download_dir") or config.get("download_dir") or "./downloads"
    p = Path(raw).expanduser()
    if not p.is_absolute():
        # 相对路径 → 基于 EXE 所在目录解析（onefile 模式下 __file__ 在临时目录）
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).parent
        else:
            base = Path.cwd()
        p = base / p
    return p.resolve()


def _portable_bin_dir() -> Path | None:
    """便携随包二进制（ffmpeg/ffprobe）所在目录。

    frozen（打包 exe）→ exe 同级目录；源码/测试 → 项目根下的 bin/。
    None 表示无处可找（理论上不会发生，兜底）。
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent / "bin"


def resolve_ffmpeg() -> str | None:
    """找 ffmpeg：随包内置 → 手动指定 → 按需下载缓存 → 系统 PATH。

    完整版把 ffmpeg.exe 与 exe 放一起可离线用；轻量版由 ffmpeg_manager
    按需下载到 %LOCALAPPDATA%/DownloadKit/tools/ffmpeg。找不到返回 None。
    """
    try:
        from .ffmpeg_manager import resolve_tool
        path, _source = resolve_tool("ffmpeg")
        if path:
            return path
    except Exception:
        pass
    d = _portable_bin_dir()
    if d:
        cand = d / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")
        if cand.is_file():
            return str(cand)
    return shutil.which("ffmpeg")


def resolve_ffprobe() -> str | None:
    """找 ffprobe：随包内置 → 手动指定 → 按需下载缓存 → 系统 PATH。"""
    try:
        from .ffmpeg_manager import resolve_tool
        path, _source = resolve_tool("ffprobe")
        if path:
            return path
    except Exception:
        pass
    d = _portable_bin_dir()
    if d:
        cand = d / ("ffprobe.exe" if sys.platform == "win32" else "ffprobe")
        if cand.is_file():
            return str(cand)
    return shutil.which("ffprobe")


def resolve_download_subdir(category: str) -> Path:
    """解析分类子目录路径但不创建目录（只读场景用，如曲库差集扫描）。

    优先级与 get_download_subdir 一致：
    1. MUSIC_DL_DIR 环境变量设了 → get_download_dir() / category
    2. 配置文件有自定义子目录 → 自定义路径
    3. 以上都没有 → get_download_dir() / category
    """
    if os.environ.get("MUSIC_DL_DIR"):
        return get_download_dir() / category

    config = load_config()
    _category_config_map = {
        'music': 'download_dir_music',
        'videos': 'download_dir_video',
        'animated': 'download_dir_animated',
        'images': 'download_dir_images',
    }
    config_field = _category_config_map.get(category)
    custom_dir = ""
    if config_field:
        custom_dir = (config.get("general", {}) or {}).get(config_field, "") or ""
    if custom_dir:
        return Path(custom_dir).expanduser().resolve()
    return get_download_dir() / category


def get_download_subdir(category: str) -> Path:
    """获取分类子目录，不存在则创建。支持配置文件自定义各类别目录。

    路径解析见 resolve_download_subdir；这里只多加一步建目录。
    """
    subdir = resolve_download_subdir(category)
    subdir.mkdir(parents=True, exist_ok=True)
    return subdir


# 会从系统下载目录搬进总文件夹的分类目录名
_LEGACY_CATEGORIES = {
    "music": "download_dir_music",
    "videos": "download_dir_video",
    "animated": "download_dir_animated",
    "images": "download_dir_images",
}


def _move_tree_contents(src, dst) -> dict:
    """把 src 下的所有条目搬到 dst（同名不覆盖，源目录搬空才删）

    Returns:
        {"moved": [名字...], "errors": ["名字: 原因"...], "removed": bool}
    """
    moved, errors = [], []
    dst.mkdir(parents=True, exist_ok=True)

    for item in sorted(src.iterdir(), key=lambda p: p.name):
        target = dst / item.name
        if target.exists():
            # 绝不覆盖：目标已存在就把源改名后搬，宁可多个 (1) 也不能吞文件
            n = 1
            while target.exists():
                target = dst / f"{item.stem} ({n}){item.suffix}"
                n += 1
        try:
            shutil.move(str(item), str(target))
            moved.append(item.name)
        except Exception as e:  # 文件被占用 / 权限不足 —— 留在原地，别中断
            errors.append(f"{item.name}: {e}")

    removed = False
    try:
        if not any(src.iterdir()):
            src.rmdir()
            removed = True
    except Exception as e:
        errors.append(f"删除旧目录 {src}: {e}")

    return {"moved": moved, "errors": errors, "removed": removed}


def migrate_legacy_download_dirs(config: dict | None = None) -> dict:
    """把散落在系统下载目录下的旧分类文件夹搬进 DownloadKit 总文件夹

    2026-09-27 用户反馈：装完直接在 `C:\\Users\\x\\Downloads` 下生成
    music/、videos/、animated/ 三个软件自建目录，很脏。现在默认根目录改成了
    `~/Downloads/DownloadKit`，但老用户目录里已经躺着文件，所以启动时一次性搬。

    一次性、幂等，三条安全红线：
      1. 只动「新路径 == 最新默认值」的分类目录 —— 用户自定义过路径的一律不碰
      2. 同名冲突绝不覆盖：源条目改名 `<name> (1)` 再搬
      3. 单个条目搬失败（被占用/没权限）就留在原地并记录，不中断启动、
         源目录非空就绝不删除

    Docker（设了 MUSIC_DL_DIR）直接跳过：那边的目录由 compose 挂载决定。

    Returns:
        {"skipped": 原因} 或
        {"moved": 总数, "categories": {分类: {...}}, "errors": [...]}
    """
    if os.environ.get("MUSIC_DL_DIR"):
        return {"skipped": "MUSIC_DL_DIR 已设置（Docker 场景不迁移）"}

    cfg = config if config is not None else load_config()
    gen = cfg.get("general", {}) or {}
    root = Path(str(gen.get("download_dir", "") or "")).expanduser()
    if not root.is_absolute():
        return {"skipped": "download_dir 不是绝对路径"}

    default_root = Path.home() / "Downloads" / "DownloadKit"
    categories = dict(_LEGACY_CATEGORIES)
    if root != default_root:
        # 用户自定义了总目录：只有根目录也是默认值时，才认为分类目录是"老默认值"
        return {"skipped": f"download_dir 已自定义为 {root}，跳过迁移"}

    # others 没有独立配置项，永远是 root/others，一并处理
    categories["others"] = ""

    report = {"moved": 0, "categories": {}, "errors": []}

    for cat, cfg_key in categories.items():
        new_dir = root / cat
        # 分类目录被单独自定义过 → 不碰
        if cfg_key and str(gen.get(cfg_key, "") or "").strip():
            cur = Path(str(gen[cfg_key])).expanduser()
            if cur != new_dir:
                report["categories"][cat] = {"skipped": f"已自定义为 {cur}"}
                continue

        legacy = Path.home() / "Downloads" / cat
        try:
            if not legacy.is_dir() or legacy == new_dir:
                continue
            res = _move_tree_contents(legacy, new_dir)
        except Exception as e:
            report["errors"].append(f"{cat}: {e}")
            continue

        report["categories"][cat] = res
        report["moved"] += len(res["moved"])
        report["errors"].extend(f"{cat}/{x}" for x in res["errors"])
        if res["moved"] or res["removed"]:
            _log.info(
                f"下载目录迁移 [{cat}]: 搬了 {len(res['moved'])} 项到 {new_dir}"
                + ("，旧目录已删除" if res["removed"] else "，旧目录保留")
            )

    return report


def get_category_by_extension(filename: str) -> str:
    """根据文件扩展名判断分类"""
    ext = Path(filename).suffix.lower()

    music_exts = {'.mp3', '.m4a', '.flac', '.wav', '.ogg'}
    video_exts = {'.mp4', '.webm', '.avi', '.mkv'}
    image_exts = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
    animated_exts = {'.gif'}

    if ext in music_exts:
        return 'music'
    elif ext in video_exts:
        return 'videos'
    elif ext in image_exts:
        return 'images'
    elif ext in animated_exts:
        return 'animated'
    else:
        return 'others'


DEFAULT_CONFIG: dict = {
    "general": {
        # 默认下载根目录：系统下载目录下的 DownloadKit 总文件夹。
        # 分类目录一律收在总文件夹里 —— 不能直接在 ~/Downloads 下散落
        # music/、videos/ 这些软件自建目录（2026-09-27 用户反馈）。
        # 子目录会在 get_download_subdir() 中按需自动创建
        # 便携模式默认：相对路径 "downloads"，frozen 下按 exe 同级目录解析
        # （见 get_download_dir），解压即用、下载内容落在解压目录里，删文件夹=卸载。
        # 子目录留空 → get_download_subdir 回退到 download_dir/<category>，
        # 跟着主目录走，不在 ~/Downloads 下散落。
        "download_dir": "downloads",
        "download_dir_music": "",
        "download_dir_video": "",
        "download_dir_animated": "",
        "download_dir_images": "",
        # 可选：外部曲库快照（jsonl，字段 tag_title/tag_artist）路径。
        # 留空 = 「只选曲库缺的」只扫描本项目的音乐下载目录，不绑定任何本机路径。
        "library_index": "",
        "max_concurrent": 3,
        # 启动时自动恢复上次未完成的下载队列：
        # True = 自动重新入队继续；False = 恢复成暂停状态，等用户手动点恢复。
        "queue_resume_on_start": True,
        # 启动后延迟后台检查一次新版本（M2 自动更新）；只提示，不自动装。
        "auto_check_update": True,
        # 剪贴板感知（M3）：复制受支持的媒体链接时在软件里轻提示，不自动下载。
        "clipboard_watch": True,
        "log_level": "INFO",
        "language": "zh-CN",
        "history_max_records": 1000,
        "rename_strategy": "skip",
        "motion_photo_default": True,
        # 关闭主窗口时最小化到托盘（= 程序常驻后台，轮询/下载不中断）。
        # 默认关闭：装完就静默常驻会让人以为程序没关掉，
        # 由用户在「设置 → 启动与后台」主动打开。
        # 仅打包成 exe 后生效，源码运行时忽略（见 run.py）。
        "close_to_tray": False,
    },
    "proxy": {
        "enabled": True,
        "global": "",
        "youtube": "",
        "x": "",
        "douyin": "",
        "bilibili": "",
        "xiaohongshu": "",
    },
    "cookie": {
        "douyin_path": "",
        "bilibili_path": "",
        # YouTube / X 需要的 Cookie（Netscape cookies.txt 或 key=value 文本），
        # 用于通过登录/机器人校验（YouTube 机房出口常触发）
        "youtube_path": "",
        "x_path": "",
    },
    "music": {
        # 网易云登录后优先走官方签名直链（VIP 音质：实测真 320k MP3）。
        # 默认开启：登录了就用，没登录这段自动跳过、行为跟以前一样。
        # 关掉则始终走第三方免费源（128k）。
        "vip_enabled": True,
    },
    # 账号歌单里暂时不想看到/下载的歌单（点卡片上的眼睛隐藏，列表顶部可恢复）。
    # 按「平台:歌单ID」记键，避免跨平台同名歌单互相误隐藏。
    "hidden_playlists": {
        "ids": [],
    },
    "subscription": {
        # 订阅自动轮询。默认关闭 —— 装完不该自己在后台跑起来，
        # 由用户在「创作者订阅」页手动打开。
        "enabled": False,
        # 轮询间隔（分钟）。默认 60 分钟，走保守路线：
        # 抖音风控敏感，实测已触发过验证码中间页，宁可慢也别撞。
        # 允许 15~1440，服务端会做上下限裁剪。
        "interval_minutes": 60,
        # 单轮最多下载几个新作品，0 = 不限制
        "max_new_per_check": 3,
        # 间隔抖动百分比：实际等待 = interval ± jitter，
        # 避免每次都踩在整点节律上（固定周期更容易被风控识别）
        "jitter_percent": 20,
    },
}


def _config_path() -> Path:
    return Path.home() / ".downloadkit" / "config.toml"


def _ensure_config_dir():
    """确保配置目录存在"""
    _config_path().parent.mkdir(parents=True, exist_ok=True)


def _normalize_config(raw: dict) -> dict:
    """将旧格式（扁平键）转换为新格式（嵌套结构），缺失字段补默认值"""
    result = {}

    # 已知的顶层 section 名称
    section_names = set(DEFAULT_CONFIG.keys())

    for section, defaults in DEFAULT_CONFIG.items():
        if section in raw and isinstance(raw[section], dict):
            # 新格式：已有完整结构，补缺失字段
            merged = dict(defaults)
            merged.update(raw[section])
            result[section] = merged
        else:
            # 先填默认值
            result[section] = dict(defaults)

    # 处理旧格式扁平键：扫描 raw 中不属于 section 的键，尝试归入对应 section
    flat_key_to_section = {
        "download_dir": "general",
        "max_concurrent": "general",
        "log_level": "general",
        "language": "general",
    }
    for key, section in flat_key_to_section.items():
        if key in raw:
            result.setdefault(section, {})[key] = raw[key]

    return result


def _migrate_config(config: dict) -> dict:
    """自动迁移旧版默认值 → 新版默认值

    背景：DEFAULT_CONFIG 历史上改过几次默认下载目录：
      ./downloads            （2026-05 初版）
      ~/Downloads            （2026-07 改）
      ~/Downloads/DownloadKit（2026-09-27 改，分类目录收进总文件夹）
      downloads              （便携版：相对路径，frozen 下按 exe 同级解析）
    但用户的 config.toml 里已经存了旧值，load_config() 优先读文件值，
    导致新默认值永远不生效。

    迁移规则（只针对"显然是旧默认值"的值，用户手动改过的值不碰）：
    每个 key 一条历史链，命中链上任意一档都直接跳到**最新**默认值
    （一次到位，不用等两次启动才生效）。
    v3（~/Downloads/DownloadKit）故意不在链里：迁到便携默认会让老用户的存量
    下载被孤留在旧位置，所以 v3 用户保持原样，只有更早的默认值才跳。

    返回 (config, did_migrate)；调用方如需落盘可自行 save_config。
    """
    # 历史链：旧默认值们 → 最新默认值（最后一项）
    # v3 默认 ~/Downloads/DownloadKit 故意不进链——把它迁到便携 "downloads" 会让
    # 老用户的存量下载被孤留在旧位置（配置迁移不搬文件）。所以 v3 用户保持原样，
    # 只有更早的 v1/v2（./downloads、~/Downloads）才一次跳到便携默认。
    # 子目录最新默认是空串（回退到 download_dir/<category>），空值不回填、不落盘。
    _MIGRATIONS = {
        "download_dir": [
            "./downloads", "~/Downloads", "downloads",
        ],
        "download_dir_music": [
            "./downloads/music", "~/Downloads/music", "",
        ],
        "download_dir_video": [
            "./downloads/videos", "~/Downloads/videos", "",
        ],
        "download_dir_animated": [
            "./downloads/animated", "~/Downloads/animated", "",
        ],
        "download_dir_images": [
            "./downloads/images", "~/Downloads/images", "",
        ],
    }

    gen = config.get("general", {}) or {}
    did_migrate = False

    for key, chain in _MIGRATIONS.items():
        cur = (gen.get(key, "") or "").strip()
        latest = chain[-1]
        # 空值：最新默认非空才填（子目录最新默认就是空，别触发反复落盘）
        if not cur:
            if latest:
                gen[key] = latest
                did_migrate = True
            continue
        # 链上的历史默认值：一次跳到最新
        if cur in chain and cur != latest:
            gen[key] = latest
            did_migrate = True

    if did_migrate:
        config["general"] = gen

    return config, did_migrate


def load_config() -> dict:
    path = _config_path()

    # ── 进程内缓存（第五轮待办4）────────────────────────────────────────
    # 批量场景高频调用，先按 (mtime_ns, size) 判断是否可直接返回缓存副本。
    # 注意必须 deepcopy 返回，防止调用方改到缓存对象污染后续调用。
    try:
        st = path.stat()
        cache_key = (path, st.st_mtime_ns, st.st_size)
    except OSError:
        cache_key = None
    if cache_key is not None and _config_cache["key"] == cache_key:
        import copy
        return copy.deepcopy(_config_cache["data"])

    if not path.exists():
        return _normalize_config({})

    # ── 2026-10-20 审查 P1-11 补充 ─────────────────────────────────────
    # 早先 load_config 没有 TOMLDecodeError 兜底 —— 文件损坏时直接抛异常，
    # 调用方（server.py 启动、settings 页面加载）拿到 500，用户看到「配置解析
    # 失败」但无法自救。现在捕获解析异常后：
    #   1. 把损坏文件备份为 .corrupt（保留现场供排查）
    #   2. 返回空配置（应用照常启动，用默认值）
    #   3. 记日志提示用户
    try:
        with open(path, "rb") as f:
            raw = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        _log.error(f"配置文件解析失败，备份为 {path}.corrupt: {e}")
        corrupt_backup = path.with_suffix(".corrupt")
        try:
            path.replace(corrupt_backup)
        except OSError:
            pass
        return _normalize_config({})
    except Exception as e:
        _log.error(f"配置文件加载失败: {e}")
        return _normalize_config({})

    config = _normalize_config(raw)

    # 自动迁移旧默认值 → 静默落盘（不打断调用方）
    config, did_migrate = _migrate_config(config)
    if did_migrate:
        try:
            save_config(config)
        except Exception:
            # 落盘失败也无所谓，下次启动还会再尝试
            pass

    # 存缓存（存副本，与返回给调用方的对象隔离）
    if cache_key is not None:
        import copy
        _config_cache.update(key=cache_key, data=copy.deepcopy(config))
    return config


def save_config(config: dict) -> None:
    """保存配置到 config.toml

    Args:
        config: 完整配置字典（general / proxy / cookie 结构）

    ── 2026-10-20 审查 P1-11 修正 ─────────────────────────────────────
    早先直接 open(path, "wb") 写入 —— 崩溃/断电/磁盘满时留下半截文件，
    下次 load_config 解析失败 → 应用无法启动。现在先写到临时文件再原子替换
    （os.replace 在 Windows 上也是原子的），保证要么写成功、要么保留旧版本。
    """
    _ensure_config_dir()
    path = _config_path()

    # 合并现有配置，只覆盖传入的字段
    current = load_config()
    for section, values in config.items():
        if isinstance(values, dict):
            current.setdefault(section, {})
            current[section].update(values)
        else:
            current[section] = values

    # 原子写：先写临时文件，成功后替换
    tmp_path = path.with_suffix(".tmp")
    try:
        if tomli_w:
            with open(tmp_path, "wb") as f:
                tomli_w.dump(current, f)
        else:
            # 降级：手动写入 TOML（仅在 tomli_w 不可用时；正常走上面的 tomli_w.dump）
            def _esc(s):
                # TOML 基本字符串转义：反斜杠、双引号、换行/回车/制表符。
                # 不转义换行会写出跨行字符串，tomllib 解析直接报错→全站 500。
                return (str(s).replace('\\', '\\\\').replace('"', '\\"')
                        .replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t'))

            lines = []
            for section, values in current.items():
                if isinstance(values, dict):
                    lines.append(f"\n[{section}]")
                    for k, v in values.items():
                        if isinstance(v, bool):
                            lines.append(f'{k} = {"true" if v else "false"}')
                        elif isinstance(v, int):
                            lines.append(f"{k} = {v}")
                        else:
                            lines.append(f'{k} = "{_esc(v)}"')
                else:
                    lines.append(f'{section} = "{_esc(values)}"')
            tmp_path.write_text("\n".join(lines).strip(), encoding="utf-8")

        # 原子替换（Windows 上 os.replace 也是原子的）
        os.replace(tmp_path, path)
        # 写盘后清缓存：让后续 load_config 立刻拿到新值（第五轮待办4）
        clear_config_cache()
    except Exception:
        # 写失败时清理临时文件
        tmp_path.unlink(missing_ok=True)
        raise


def check_download_status(task_id: str) -> None:
    """检查下载任务的暂停/取消状态，抛出异常"""
    from .exceptions import PauseException, CancelException
    from .download_queue import download_queue

    if task_id:
        if download_queue.is_paused(task_id):
            raise PauseException("下载已暂停")
        if download_queue.is_cancelled(task_id):
            raise CancelException("下载已取消")


def get_config_value(section: str, key: str, default=None):
    """便捷读取配置项（不存在时返回 default）"""
    return load_config().get(section, {}).get(key, default)


def read_cookie_from_file(path: str) -> str:
    """从文件读取 Cookie，自动识别格式（不会抛异常）

    支持的格式：
    - .json:      {"name1": "value1", "name2": "value2"}
    - .txt 等:    "name1=value1; name2=value2"  (单行 cookie 字符串)
    - Netscape:   "# Netscape HTTP Cookie File" 开头的 tab 分隔格式（yt-dlp 风格）

    Args:
        path: 文件路径，支持 ~ 展开。文件不存在或读取失败返回 ''。

    Returns:
        Cookie 字符串，格式为 "name1=value1; name2=value2"。失败返回 ''。
    """
    import json

    if not path:
        return ""
    p = Path(path).expanduser()
    if not p.exists() or not p.is_file():
        return ""
    try:
        content = p.read_text(encoding="utf-8").strip()
    except Exception:
        try:
            content = p.read_text(encoding="gbk").strip()
        except Exception:
            return ""
    if not content:
        return ""

    suffix = p.suffix.lower()

    # JSON
    if suffix == ".json":
        try:
            data = json.loads(content)
            if isinstance(data, dict):
                pairs = [f"{k}={v}" for k, v in data.items() if v]
                return "; ".join(pairs)
        except Exception:
            return ""
        return ""

    # Netscape / yt-dlp 格式（tab 分隔）
    first_line = content.splitlines()[0] if content.splitlines() else ""
    if "\t" in first_line or content.startswith("# Netscape"):
        pairs = []
        for line in content.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue
            parts = line.split("\t")
            # Netscape 格式: domain flag path secure expiry name value
            if len(parts) >= 7:
                name, value = parts[5], parts[6]
                if name and value:
                    pairs.append(f"{name}={value}")
        if pairs:
            return "; ".join(pairs)

    # 默认：当作纯 cookie 字符串
    return content


def validate_download_dir(path: str, create: bool = True) -> dict:
    """校验下载目录路径

    Args:
        path: 用户输入的路径
        create: 目录不存在时是否创建。**GET 端点（download-dir-info）必须传
            False** —— GET + 无鉴权 + 简单请求可被任意网页用 <img>/跨站表单
            触发（无预检），带副作用就等于给了远程网页一个「任意位置建目录」
            原语（2026-10-20 审查 P1）。显式保存流程（POST /api/settings/update
            之后）才允许创建。

    Returns:
        {
            "ok": bool,            # 是否可用
            "absolute": str,       # 解析后的绝对路径
            "exists": bool,        # 是否已存在
            "writable": bool,      # 是否可写
            "message": str,        # 给用户看的中文提示
        }
    """
    if not path or not path.strip():
        return {"ok": False, "absolute": "", "exists": False, "writable": False, "message": "路径不能为空"}
    p = Path(path.strip()).expanduser()
    if not p.is_absolute():
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).parent
        else:
            base = Path.cwd()
        p = (base / p).resolve()
    else:
        p = p.resolve()

    exists = p.exists()
    writable = False
    if exists:
        if not p.is_dir():
            return {"ok": False, "absolute": str(p), "exists": True, "writable": False, "message": f"路径存在但不是目录：{p}"}
        writable = os.access(p, os.W_OK)
    elif create:
        # 尝试创建（仅显式保存流程；探测端点传 create=False 走 else）
        try:
            p.mkdir(parents=True, exist_ok=True)
            writable = True
            exists = True
        except Exception as e:
            return {"ok": False, "absolute": str(p), "exists": False, "writable": False, "message": f"无法创建目录：{e}"}
    else:
        # 纯探测：不存在的目录不创建、不算失败（父目录可写即视为可用，
        # 保存时自然会建）。父目录取最近一个已存在的祖先判断可写性。
        writable = _parent_writable(p)

    if not writable:
        return {"ok": False, "absolute": str(p), "exists": exists, "writable": False, "message": f"目录不可写：{p}"}

    return {"ok": True, "absolute": str(p), "exists": exists, "writable": True, "message": "OK"}


def _parent_writable(p: Path) -> bool:
    """目录还不存在时，看最近的已存在祖先是否可写。"""
    for anc in p.parents:
        if anc.exists():
            return os.access(anc, os.W_OK)
    return False


async def download_file(
    client,
    url: str,
    filepath: Path,
    task_id: str = None,
    progress_callback=None,
    headers: dict = None,
    rename_strategy: str | None = None,
    progress_offset: float = 0.0,
    progress_span: float = 1.0,
) -> None:
    from .exceptions import PauseException, CancelException
    from .download_queue import download_queue

    if rename_strategy is None:
        cfg = load_config()
        rename_strategy = cfg.get('general', {}).get('rename_strategy', 'skip')

    temp_path = filepath.with_suffix(filepath.suffix + '.tmp')
    downloaded_size = temp_path.stat().st_size if temp_path.exists() else 0

    req_headers = dict(headers) if headers else {}
    if downloaded_size > 0:
        req_headers['Range'] = f'bytes={downloaded_size}-'

    async with client.stream("GET", url, headers=req_headers) as resp:
        resp.raise_for_status()

        content_length = int(resp.headers.get('content-length', 0))

        if resp.status_code == 206:
            total_size = downloaded_size + content_length
            mode = 'ab'
        else:
            total_size = content_length
            downloaded_size = 0
            mode = 'wb'

        # 取消标志先记下、跳出 with 再处理：Windows 不允许删除仍被 open() 占用的
        # 文件，若在 with 块内 unlink 会抛 PermissionError，掩盖真正的
        # CancelException，导致 .tmp 半截文件残留、任务被误记成 failed。
        # 暂停不删文件（保留 .tmp 供续传），仍可在块内直接抛。
        cancelled = False
        with open(temp_path, mode) as f:
            async for chunk in resp.aiter_bytes(chunk_size=8192):
                if task_id:
                    if download_queue.is_paused(task_id):
                        raise PauseException("下载已暂停")
                    if download_queue.is_cancelled(task_id):
                        cancelled = True
                        break

                f.write(chunk)
                downloaded_size += len(chunk)

                if progress_callback and total_size > 0:
                    progress_callback(downloaded_size / total_size)
                if task_id and total_size > 0:
                    # 分轨下载（B站 DASH 先视频后音频）用 offset/span 把各轨映射到整段进度，
                    # 否则第二轨从 0% 重新开始；单文件默认 offset=0、span=1 行为不变。
                    p = progress_offset + (downloaded_size / total_size) * progress_span
                    download_queue.update_progress(task_id, min(1.0, max(0.0, p)),
                                                  downloaded_size, total_size)

        # 此时 with 已关闭文件句柄，删除 .tmp 不会再撞 Windows 文件占用。
        if cancelled:
            temp_path.unlink(missing_ok=True)
            raise CancelException("下载已取消")

    # 处理文件已存在的情况
    if filepath.exists():
        if rename_strategy == "overwrite":
            filepath.unlink(missing_ok=True)
            temp_path.rename(filepath)
        elif rename_strategy == "rename":
            stem = filepath.stem
            ext = filepath.suffix
            counter = 1
            new_path = filepath.parent / f"{stem} ({counter}){ext}"
            while new_path.exists():
                counter += 1
                new_path = filepath.parent / f"{stem} ({counter}){ext}"
            temp_path.rename(new_path)
        else:  # "skip" — 默认行为
            temp_path.unlink(missing_ok=True)
        return
    temp_path.rename(filepath)
