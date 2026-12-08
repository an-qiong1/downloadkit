"""曲库差集口径（单一来源）。

主人 2026-12-06 定的规矩：下载歌单一律「跳过曲库已有、只下缺的」，判据是
`歌名+歌手归一化`，已有索引读 `C:\\Users\\AQ\\Music\\_meta\\manifest\\pc_latest.jsonl`，
另外暂存夹里已下过的音频也算「已有」（防同一首每轮重下）。

原先这套口径写死在 scripts/playlist_library_sync.py 与
scripts/netease_account_sync.py 里（后者 import 前者）。现在界面
（「我的歌单 → 账号歌单」勾选下载）也要用同一套判据，若再抄一份，
两处规则迟早漂移 —— 而漂移的后果是「以为缺、其实有」重复下整批歌，
或反过来漏下。所以抽到这里当唯一实现，脚本与后端接口共用。

**只读**：本模块绝不改动曲库，只读索引与暂存夹的标签。
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

DEFAULT_INDEX = Path(r"C:\Users\AQ\Music\_meta\manifest\pc_latest.jsonl")
DEFAULT_STAGED = Path(r"C:\Users\AQ\Downloads\DownloadKit\music")
_AUDIO_EXT = (".mp3", ".flac", ".m4a")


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


def load_library(index_path: Path = DEFAULT_INDEX, loose: bool = False,
                 missing_ok: bool = False) -> set:
    """读曲库快照（jsonl）当「已有」索引。

    missing_ok=True 时索引缺失返回空集合（界面场景：没建过快照也不该整页报错）；
    默认 False 保持脚本原有的「先跑 make_manifest.py」硬提示语义。
    """
    keys: set = set()
    if not index_path or not Path(index_path).exists():
        if missing_ok:
            return keys
        raise FileNotFoundError(
            f"曲库索引不存在: {index_path}\n请先跑 make_manifest.py")
    with Path(index_path).open(encoding="utf-8") as f:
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


def load_staged(out_dir: Path = DEFAULT_STAGED, loose: bool = False) -> set:
    """把下载暂存夹里已有的音频也算作「已有」，避免同一首每轮重复下。

    目录不存在/读标签失败：整体返回已收集的部分，单文件失败只跳过。
    """
    keys: set = set()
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


def known_keys(index_path: Path = DEFAULT_INDEX, staged_dir: Path = DEFAULT_STAGED,
               loose: bool = False, missing_ok: bool = False) -> set:
    """曲库 + 暂存夹合并后的「已有」键集合。"""
    keys = load_library(index_path, loose, missing_ok=missing_ok)
    keys |= load_staged(staged_dir, loose)
    return keys
