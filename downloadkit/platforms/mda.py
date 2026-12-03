"""音乐下载助手 MDA 适配层 —— 通过子进程调用外部下载器。

**为什么这样接（2026-10-24 调研结论）**

MDA（音乐下载助手）自带一套 DownloadKit 缺的能力：

1. **平台官方直链**。MDA 用 pyncm（网易云）/ qqmusic 库（QQ）做签名，
   走 `music.126.net` / `ws.stream.qqmusic.qq.com` 这些**平台自己的 CDN**；
   DownloadKit 现有的四个源走的是第三方聚合站（歌曲宝等），
   托管在 `kw-er.kuwo.cn` / `tx.kugou.com` / `douyinvod.com`。
   两者的本质差别：
     - 官方直链 → 带 `album_id` / `track_no`，**录音版本是确定的**
     - 第三方站 → 只能靠标题/歌手猜，**同名歌里随便挑一个**
   这正是「下到了别的版本」的真正来源。

2. **版本核对**。MDA 的 `match` 命令用「标题 + 歌手 + 专辑 + 版本标记 +
   时长」五要素判定，并区分 `metadata_match` / `needs_confirmation` /
   `different_recording`。

3. **从解码后的音频判定音质**，不信 URL 后缀或平台声称。

**接入方式：子进程调用，不改 MDA 一个字节**

- MDA 是 GPL-3.0。子进程调用 = 独立程序 = 不产生传染。
- MDA 自己升级不影响 DownloadKit。
- MDA 没装 / 没登录 → 优雅降级回现有四源，不能让整个软件不可用。

**登录态共享**

MDA 的凭据用 Windows DPAPI 加密存在
`%LOCALAPPDATA%\\MusicDownloadAssistant\\state\\credentials.dpapi`，
同用户可读。DownloadKit 通过 `MUSIC_ASSISTANT_STATE_DIR` /
`MUSIC_ASSISTANT_ROOT` 环境变量定位它的运行环境。
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .base import BasePlatform, SongInfo, PlaylistInfo

logger = logging.getLogger(__name__)

# MDA 的默认安装根目录（Windows）
_DEFAULT_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") \
    / "MusicDownloadAssistant"

# 整个子进程调用的墙钟上限（秒）。MDA 自身对每个来源有独立预算，
# 这里再兜一层，防止它卡死拖住下载链的源级超时。
_MDA_CALL_TIMEOUT = 60
# 搜索/歌词这类只读调用的预算，比下载短
_MDA_READ_TIMEOUT = 40


@dataclass
class MDAResult:
    """一次 MDA 调用的结果。"""
    ok: bool
    data: dict
    error: str = ""
    error_code: str = ""


class MDAError(RuntimeError):
    """MDA 调用失败。"""


def _find_root() -> Path | None:
    """定位 MDA 安装根目录。"""
    env = os.environ.get("MUSIC_ASSISTANT_ROOT")
    candidates = [Path(env)] if env else []
    candidates.append(_DEFAULT_ROOT)
    for root in candidates:
        try:
            if root.is_dir():
                return root
        except OSError:
            continue
    return None


def _find_python(root: Path) -> Path | None:
    """定位 MDA 的 venv Python（它带 pyncm / qqmusic / mutagen / pyav）。"""
    env = os.environ.get("MUSIC_ASSISTANT_PYTHON")
    if env and Path(env).is_file():
        return Path(env)
    venvs = root / "venvs"
    if venvs.is_dir():
        versions = sorted(
            (d for d in venvs.iterdir() if d.is_dir()),
            key=lambda d: _version_key(d.name), reverse=True)
        for v in versions:
            for rel in (("Scripts", "python.exe"), ("bin", "python")):
                cand = v.joinpath(*rel)
                if cand.is_file():
                    return cand
    return None


def _version_key(name: str) -> tuple:
    parts = []
    for chunk in name.replace("-", ".").split("."):
        parts.append(int(chunk) if chunk.isdigit() else 0)
    return tuple(parts)


def _find_run(root: Path) -> Path | None:
    """定位 MDA 的 run.py 入口。"""
    env = os.environ.get("MUSIC_ASSISTANT_RUN")
    if env and Path(env).is_file():
        return Path(env)
    releases = root / "releases"
    if releases.is_dir():
        versions = sorted(
            (d for d in releases.iterdir() if d.is_dir()),
            key=lambda d: _version_key(d.name), reverse=True)
        for v in versions:
            cand = v / "run.py"
            if cand.is_file():
                return cand
    return None


class MDARuntime:
    """MDA 运行时探测结果（缓存，避免每次调用都探盘）。"""

    _cached: "MDARuntime | None" = None

    def __init__(self, root: Path | None, python: Path | None, run: Path | None):
        self.root = root
        self.python = python
        self.run = run

    @property
    def available(self) -> bool:
        return bool(self.root and self.python and self.run)

    @classmethod
    def detect(cls) -> "MDARuntime":
        if cls._cached is not None:
            return cls._cached
        root = _find_root()
        python = _find_python(root) if root else None
        run = _find_run(root) if root else None
        cls._cached = cls(root, python, run)
        if cls._cached.available:
            logger.info(f"[mda] 已发现 MDA 运行时: {run}")
        else:
            logger.info(
                "[mda] 未发现 MDA 运行时（未安装或路径变更），"
                "音乐下载将只使用内置源")
        return cls._cached


def _parse_json(text: str) -> dict:
    """从 stdout 里抠出 JSON。

    MDA 正常情况下 stdout 是纯 JSON，但理论上可能有前后噪声
    （警告、库输出）。这里防御性地从第一个 { 或 [ 开始尝试解析。
    """
    text = text.strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return json.loads(text[i:])
            except json.JSONDecodeError:
                continue
    return {}


def call_mda(args: list[str], timeout: int = _MDA_READ_TIMEOUT) -> dict:
    """调用 MDA 的 run.py，返回解析后的 JSON。

    Raises:
        MDAError: MDA 未安装、调用失败或返回非 JSON。
    """
    rt = MDARuntime.detect()
    if not rt.available:
        raise MDAError("MDA 未安装或未找到运行时")
    env = dict(os.environ)
    # MDA 自己的子进程（咪咕 resolver 等）需要能 import music_assistant
    env["PYTHONPATH"] = str(rt.run.parent) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            [str(rt.python), str(rt.run), *args],
            capture_output=True, timeout=timeout, env=env, cwd=str(rt.run.parent))
    except subprocess.TimeoutExpired:
        raise MDAError(f"MDA 调用超过 {timeout}s") from None
    except OSError as e:
        raise MDAError(f"无法启动 MDA: {type(e).__name__}: {e}") from e
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    data = _parse_json(out)
    if not data:
        tail = (err or out)[-300:].strip()
        raise MDAError(f"MDA 未返回 JSON (rc={proc.returncode}): {tail}")
    if proc.returncode != 0 and "error" in data and not data.get("success"):
        # MDA 用非零退出码表示业务失败，JSON 里带 error/error_code
        logger.debug(f"[mda] rc={proc.returncode} err={err[-200:]}")
    return data


class MDAPlatform(BasePlatform):
    """音乐下载助手（官方直链 + 版本核对 + 歌词封面）。"""

    name = "mda"
    display_name = "音乐下载助手"

    async def search(self, keyword: str, limit: int = 20) -> list[SongInfo]:
        """跨平台搜索（网易云/QQ/酷我/酷狗/咪咕）。"""
        data = await asyncio_to_thread(
            call_mda, ["search", keyword, "--kind", "song",
                       "--provider", "all", "--anonymous"],
            _MDA_READ_TIMEOUT)
        out: list[SongInfo] = []
        for row in data.get("results") or []:
            out.append(SongInfo(
                title=row.get("title") or "",
                artist=row.get("artist") or "",
                album=row.get("album") or "",
                duration=int(row.get("duration_ms") or 0) // 1000,
                platform=row.get("provider") or self.name,
                song_id=str(row.get("id") or ""),
            ))
        return out[:limit]

    async def get_song_url(self, song: SongInfo) -> str | None:
        """按平台 + song_id 取官方直链。

        返回的是已下载到临时目录的文件路径 —— MDA 的 download 命令会
        自行完成下载、完整解码校验、md5 校验与音质判定，返回一个**已验证
        的本地文件**，比只要 URL 可靠得多。
        """
        provider = song.platform if song.platform != self.name else "netease"
        data = await asyncio_to_thread(
            call_mda,
            ["download", song.song_id, "--provider", provider, "--kind", "song",
             "--quality", "best", "--anonymous", "--yes"],
            _MDA_CALL_TIMEOUT)
        if not data.get("success"):
            logger.info(f"[mda] 下载未成功: {data.get('error')} "
                        f"({data.get('error_code')})")
            return None
        path = data.get("path")
        if not path:
            tracks = data.get("tracks") or []
            for t in tracks:
                if t.get("status") == "downloaded" and t.get("path"):
                    path = t["path"]
                    break
        if not path:
            return None
        return str(path)

    async def get_playlist(self, playlist_id: str) -> PlaylistInfo:
        """歌单解析（走 MDA 的 album/playlist 命令）。"""
        provider, kind, pid = _split_target(playlist_id)
        data = await asyncio_to_thread(
            call_mda,
            [kind, pid, "--provider", provider, "--kind", kind, "--anonymous"],
            _MDA_READ_TIMEOUT)
        tracks = data.get("collection") or data.get("tracks") or []
        songs = []
        for t in tracks:
            songs.append(SongInfo(
                title=t.get("title") or "",
                artist=t.get("artist") or "",
                album=t.get("album") or "",
                duration=int(t.get("duration_ms") or 0) // 1000,
                platform=t.get("provider") or provider,
                song_id=str(t.get("id") or ""),
            ))
        meta = data.get("collection") or {}
        return PlaylistInfo(
            name=meta.get("title") or "",
            platform=provider,
            song_count=len(songs),
            songs=songs,
        )

    async def get_lyrics(self, song_id: str) -> tuple[str, str] | None:
        """取歌词（原文 + 翻译）。

        需有真实文件系统：MDA 的 `lyrics` 命令把歌词**写到指定 .lrc 文件**
        （返回的 JSON 里只有文件路径，没有内联文本）。读回后若是网易云的
        JSON-LRC（每行 `{"t":ms,"c":[{"tx":...}]}`）就转成标准 LRC，
        否则当然就是纯文本。翻译走 `--all-variants` 拿 `.translated.lrc`。
        """
        provider, _, pid = _split_target(song_id)
        out_base = Path(os.environ.get("TEMP", "/tmp")) / f"dk_mda_lrc_{pid}_{os.getpid()}"
        try:
            try:
                data = await asyncio_to_thread(
                    call_mda,
                    ["lyrics", pid, "--provider", provider, "--all-variants",
                     "--output", str(out_base)],
                    _MDA_READ_TIMEOUT)
            except MDAError:
                return None
            files = data.get("files") or []
            # 原文 lrc：文件名无额外后缀
            original = ""
            translation = ""
            for f in files:
                p = Path(f)
                if p.suffix == ".lrc" and p.stem == out_base.stem:
                    original = _read_lrc_file(p)
                elif p.name.endswith(".translated.lrc"):
                    translation = _read_lrc_file(p)
            if not original:
                return None
            return (original, translation)
        finally:
            # 清理临时歌词文件
            for f in [out_base.with_suffix(".lrc"),
                      out_base.with_suffix(".translated.lrc"),
                      out_base.with_suffix(".romanized.lrc")]:
                try:
                    f.unlink(missing_ok=True)
                except Exception:  # noqa: BLE001 - 清理失败不影响主流程
                    pass

    @staticmethod
    def match_url(url: str) -> bool:
        return bool("music.163.com" in url or "y.qq.com" in url)

    @staticmethod
    def extract_playlist_id(url: str) -> str:
        raise ValueError("MDA 歌单解析需要平台 + ID 组合")


def _split_target(value: str) -> tuple[str, str, str]:
    """把 'netease:123' 拆成 (provider, kind, id)。"""
    parts = value.split(":", 1)
    if len(parts) == 2:
        provider, pid = parts
        kind = "playlist" if provider in ("playlist",) else "song"
        return provider, kind, pid
    return "netease", "song", value


async def asyncio_to_thread(func, *args, **kwargs):
    """把阻塞调用丢到线程池（子进程调用是阻塞的）。"""
    import asyncio
    return await asyncio.to_thread(func, *args, **kwargs)


def _read_lrc_file(path: Path) -> str:
    """读回 MDA 写的歌词文件，网易云 JSON-LRC 转标准 LRC。

    网易云的 lrc 字段是「每行一条带时间戳的 JSON」：
        {"t":1000,"c":[{"tx":"作词"}]}
    直接塞进 ID3 的 USLT 是垃圾。把它转成标准 LRC 行：
        [00:01.00]作词
    如果文件不是这种格式（消息歌已是纯文本），原样返回。
    """
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    if not text.strip():
        return ""
    first = text.lstrip()[:1]
    if first != "{":
        return text  # 纯文本 LRC，直接用
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        # 网易云歌词 JSON 无 `c` 的可能是 meta/multiline 行，跳过
        chunks = obj.get("c")
        if not isinstance(chunks, list):
            continue
        words = "".join(str(c.get("tx") or "") for c in chunks if isinstance(c, dict))
        t_ms = int(obj.get("t") or 0)
        lines.append(_fmt_lrc_ts(t_ms) + words)
    return "\n".join(lines)


def _fmt_lrc_ts(ms: int) -> str:
    """毫秒 → LRC 时间戳 [mm:ss.cc]（cc=厘秒）。"""
    s_total = ms / 1000.0
    whole = int(s_total)
    mm, ss = divmod(whole, 60)
    cc = int(round((s_total - whole) * 100))
    if cc >= 100:  # 0.999 → 进位到 1 秒
        cc = 0
        ss += 1
        mm, ss = divmod(ss, 60)
    return f"[{mm:02d}:{ss:02d}.{cc:02d}]"
