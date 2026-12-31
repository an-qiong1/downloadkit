"""曲库差集口径（单一来源）。

判据是 `歌名+歌手归一化`。按 2026-12-31 定下的口径：
  - 「已有」默认只扫描**本项目设置里的音乐下载目录**
    （跟随总下载目录 / 音乐下载目录 / MUSIC_DL_DIR，见
    utils.resolve_download_subdir("music")，只解析不建目录）；
  - 不再写死任何个人电脑路径（旧版 C:\\Users\\AQ\\... 已移除）；
  - 如确有独立曲库快照，可选在配置 general.library_index 填 jsonl 路径
    （字段 tag_title / tag_artist），默认留空不启用。

原先这套口径写死在 scripts/playlist_library_sync.py 与
scripts/netease_account_sync.py 里（后者 import 前者）。现在界面
（「我的歌单 → 账号歌单」勾选下载）也要用同一套判据，若再抄一份，
两处规则迟早漂移 —— 而漂移的后果是「以为缺、其实有」重复下整批歌，
或反过来漏下。所以抽到这里当唯一实现，脚本与后端接口共用。

**只读**：本模块绝不改动曲库，只读目录里的音频标签与可选索引。
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

_AUDIO_EXT = (".mp3", ".flac", ".m4a", ".wav", ".ogg", ".aac")


def norm(text: str) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    return " ".join(s.split())


def artist_key(text: str) -> frozenset[str]:
    """歌手切词：兼容「A / B」「A、B」「A,B」「A&B」与多值分隔。"""
    parts = []
    for chunk in unicodedata.normalize("NFKC", str(text or "")).lower().split("/"):
        for piece in chunk.replace("&", "/").replace("、", "/").replace(",", "/") \
                          .replace("，", "/").replace(";", "/").replace("；", "/") \
                          .replace("|", "/").split("/"):
            p = " ".join(piece.split())
            if p:
                parts.append(p)
    return frozenset(parts)


def song_key(title: str, artist: str, loose: bool = False):
    """差集键。loose=True 时只按歌名（覆盖更全，可能误杀同名不同曲）。"""
    t = norm(title)
    if not t:
        return None
    return t if loose else (t, artist_key(artist))


def default_staged_dir() -> Path:
    """本项目当前配置的音乐下载目录（只读解析，不存在也不会创建）。"""
    try:
        from downloadkit.utils import resolve_download_subdir
        return resolve_download_subdir("music")
    except Exception:  # noqa: BLE001
        return Path.cwd() / "downloads" / "music"


def configured_index_path() -> Path | None:
    """可选的外部曲库快照路径（配置 general.library_index），未配置返回 None。"""
    try:
        from downloadkit.utils import load_config
        general = load_config().get("general", {}) or {}
        raw = str(general.get("library_index") or "").strip()
        if not raw:
            return None
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = (Path.cwd() / p).resolve()
        return p
    except Exception:  # noqa: BLE001
        return None


def load_library(index_path: Path | str | None = None, loose: bool = False,
                 missing_ok: bool = False) -> set:
    """读曲库快照（jsonl）当「已有」索引。

    index_path 为 None 时读配置里的 library_index；仍未配置则视为无索引
    （missing_ok=True 时返回空集合）。
    """
    keys: set = set()
    if index_path is None:
        index_path = configured_index_path()
    if index_path is None:
        if missing_ok:
            return keys
        raise FileNotFoundError("未配置曲库索引（可在配置 general.library_index 填写）")
    index_path = Path(index_path)
    if not index_path.exists():
        if missing_ok:
            return keys
        raise FileNotFoundError(
            f"曲库索引不存在: {index_path}\n请检查配置 general.library_index")
    with index_path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            k = song_key(row.get("tag_title", ""), row.get("tag_artist", ""), loose)
            if k:
                keys.add(k)
    return keys


def load_staged(out_dir: Path | str | None = None, loose: bool = False) -> set:
    """把音乐下载目录里已有的音频也算作「已有」，避免同一首每轮重复下。

    out_dir 为 None 时用当前设置的音乐下载目录。目录不存在/读标签失败：
    整体返回已收集的部分，单文件失败只跳过。
    """
    keys: set = set()
    if out_dir is None:
        out_dir = default_staged_dir()
    if not out_dir or not Path(out_dir).exists():
        return keys
    try:
        from mutagen import File as _MFile
    except Exception:  # noqa: BLE001
        return keys
    for p in sorted(Path(out_dir).rglob("*")):
        if not p.is_file() or p.suffix.lower() not in _AUDIO_EXT:
            continue
        try:
            af = _MFile(str(p))
        except Exception:  # noqa: BLE001
            continue
        if af is None or af.tags is None:
            continue
        try:
            title = str(af.tags.get("TIT2", af.tags.get("©nam", "")) or "").strip()
            artist = str(af.tags.get("TPE1", af.tags.get("©ART", "")) or "").strip()
        except Exception:  # noqa: BLE001
            continue
        k = song_key(title, artist, loose)
        if not k:
            # 没打标签的文件退而用文件名首段（DLK 产物名是「歌名 - 歌手.mp3」）
            k = song_key(p.stem.split(" - ")[0], "", loose)
        if k:
            keys.add(k)
    return keys


def known_keys(index_path: Path | str | None = None,
               staged_dir: Path | str | None = None,
               loose: bool = False, missing_ok: bool = False) -> set:
    """音乐下载目录 +（可选）外部曲库快照合并后的「已有」键集合。"""
    keys: set = set()
    if index_path is None:
        index_path = configured_index_path()
    if index_path is not None:
        keys |= load_library(index_path, loose, missing_ok=missing_ok)
    keys |= load_staged(staged_dir, loose)
    return keys
