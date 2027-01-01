"""已有歌曲文件的元数据补全（封面、歌词、标签，以及同名 .lrc）。

下载时 `downloader.download_song` 已会自动补全，这里给「已经下好的歌」
提供同一套补全能力：文件页选中后一键匹配，或扫描下载目录里缺封面/
歌词/外挂歌词的 MP3 批量处理。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from pathlib import Path

from mutagen.mp3 import MP3

from .platforms.base import SongInfo
from .enricher import enrich_metadata
from .tagger import write_tags, write_lrc_file

logger = logging.getLogger(__name__)

# 并发处理文件数：每个文件会打 1~3 个网络接口，3 路足够且不压垮平台
_CONCURRENCY = 3
# 单文件补全墙钟上限（秒）：含 MDA 子进程兜底，留足余量
_FILE_TIMEOUT = 75
# 补全任务保留上限与过期时间，防止长期运行内存无限增长
_JOBS_MAX = 20
_JOB_TTL_SEC = 3600
_JOBS: dict[str, dict] = {}


def read_embedded_lyrics(filepath: Path) -> str:
    """读出 MP3 里已嵌入的 USLT 歌词（没有返回空串）。"""
    try:
        tags = MP3(str(filepath)).tags
        if tags is not None:
            for frame in tags.getall("USLT"):
                text = str(getattr(frame, "text", "") or "").strip()
                if text:
                    return text
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[meta-fill] 读取内嵌歌词失败 {filepath.name}: {e}")
    return ""


def song_from_file(filepath: Path) -> SongInfo:
    """从 MP3 标签读取歌名/歌手/专辑；标签缺失时退回「歌名 - 歌手」文件名。"""
    title = artist = album = lyrics = ""
    duration = 0
    try:
        audio = MP3(str(filepath))
        if audio.info is not None:
            duration = int(getattr(audio.info, "length", 0) or 0)
        tags = audio.tags
        if tags is not None:
            title = str(tags.get("TIT2", "") or "").strip()
            artist = str(tags.get("TPE1", "") or "").strip()
            album = str(tags.get("TALB", "") or "").strip()
            for frame in tags.getall("USLT"):
                lyrics = str(getattr(frame, "text", "") or "").strip()
                if lyrics:
                    break
    except Exception as e:  # noqa: BLE001 - 损坏/无标签文件走文件名兜底
        logger.debug(f"[meta-fill] 读取标签失败 {filepath.name}: {e}")

    if not title:
        stem = filepath.stem.strip()
        if " - " in stem:
            title, artist = stem.split(" - ", 1)
        else:
            title = stem
    return SongInfo(
        title=title.strip(),
        artist=artist.strip(),
        album=album.strip(),
        duration=duration,
        platform="",
        lyrics=lyrics,
    )


def audio_tag_state(filepath: Path) -> dict:
    """检查文件当前的封面/内嵌歌词/外挂歌词状态。"""
    state = {"cover": False, "lyrics": False, "lrc": filepath.with_suffix(".lrc").exists()}
    try:
        tags = MP3(str(filepath)).tags
        if tags is not None:
            state["cover"] = bool(tags.getall("APIC"))
            state["lyrics"] = bool(tags.getall("USLT"))
    except Exception as e:  # noqa: BLE001
        logger.debug(f"[meta-fill] 检查标签失败 {filepath.name}: {e}")
    return state


def needs_metadata(filepath: Path) -> bool:
    """缺封面 / 缺内嵌歌词 / 缺同名 .lrc 任一成立即需要补全。"""
    state = audio_tag_state(filepath)
    return not (state["cover"] and state["lyrics"] and state["lrc"])


def find_audio_files(download_dir: Path, scope: str = "missing") -> list[Path]:
    """扫描下载目录下的 MP3；scope='missing' 只返回缺元数据的，'all' 全部。"""
    root = Path(download_dir)
    if not root.exists():
        return []
    files: list[Path] = []
    try:
        candidates = sorted(root.rglob("*.mp3"))
    except OSError:
        return []
    for p in candidates:
        try:
            rel_parts = p.relative_to(root).parts
        except ValueError:
            continue
        # 跳过隐藏目录（.tmp / .workbuddy / _归档 之类不碰）
        if any(part.startswith(".") for part in rel_parts):
            continue
        if not p.is_file():
            continue
        if scope != "all" and not needs_metadata(p):
            continue
        files.append(p)
    return files


async def fill_file_metadata(filepath: Path) -> dict:
    """给单个 MP3 补全元数据并写回标签 + 同名 .lrc。

    Returns:
        {"ok": bool, "matched": bool, "title", "artist", "album",
         "cover", "lyrics", "lrc", "error"?}
    """
    filepath = Path(filepath)
    if not filepath.exists():
        return {"ok": False, "matched": False, "error": "文件不存在"}
    if filepath.suffix.lower() != ".mp3":
        return {"ok": False, "matched": False, "error": "仅支持 MP3 文件"}

    song = await asyncio.to_thread(song_from_file, filepath)
    if not song.title:
        return {"ok": False, "matched": False, "error": "无法识别歌名"}

    state = await asyncio.to_thread(audio_tag_state, filepath)
    # 快速路径：封面+内嵌歌词都齐，只缺同名 .lrc → 本地直接抽出来写，
    # 不联网（老曲库批量补 .lrc 时快几个数量级）。
    if state["cover"] and state["lyrics"] and not state["lrc"]:
        ok = await asyncio.to_thread(write_lrc_file, filepath, song.lyrics)
        if ok:
            return {
                "ok": True, "matched": True,
                "title": song.title, "artist": song.artist,
                "album": song.album or "",
                "cover": True, "lyrics": True, "lrc": True,
            }
        return {"ok": False, "matched": False, "error": "写入 .lrc 失败"}

    try:
        enriched = await asyncio.wait_for(enrich_metadata(song), timeout=_FILE_TIMEOUT)
    except asyncio.TimeoutError:
        return {"ok": False, "matched": False, "error": "元数据匹配超时"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "matched": False, "error": f"匹配失败: {type(e).__name__}: {e}"}

    ok = await asyncio.to_thread(write_tags, filepath, enriched)
    if not ok:
        return {"ok": False, "matched": False, "error": "写入标签失败"}

    state = await asyncio.to_thread(audio_tag_state, filepath)
    return {
        "ok": True,
        "matched": bool(state["cover"] or state["lyrics"] or state["lrc"]),
        "title": enriched.title,
        "artist": enriched.artist,
        "album": enriched.album or "",
        "cover": state["cover"],
        "lyrics": state["lyrics"],
        "lrc": state["lrc"],
    }


def _prune_jobs() -> None:
    now = time.time()
    dead = [
        k for k, v in _JOBS.items()
        if v.get("status") != "running"
        and now - v.get("updated_at", v.get("created_at", now)) > _JOB_TTL_SEC
    ]
    for k in dead:
        _JOBS.pop(k, None)
    if len(_JOBS) > _JOBS_MAX:
        finished = [k for k, v in _JOBS.items() if v.get("status") != "running"]
        finished.sort(key=lambda k: _JOBS[k].get("updated_at", 0))
        for k in finished[: max(0, len(_JOBS) - _JOBS_MAX)]:
            _JOBS.pop(k, None)


def start_fill_job(paths: list[Path]) -> dict:
    """创建后台补全任务，返回任务状态字典（含 id/total）。"""
    job_id = uuid.uuid4().hex[:12]
    now = time.time()
    job = {
        "id": job_id,
        "status": "running" if paths else "done",
        "total": len(paths),
        "done": 0,
        "success": 0,
        "matched": 0,
        "failed": 0,
        "current": "",
        "errors": [],
        "created_at": now,
        "updated_at": now,
    }
    _JOBS[job_id] = job
    _prune_jobs()
    if paths:
        # 延迟导入，避免 routes 包与业务模块循环依赖
        from .routes._state import _track_task
        _track_task(_run_fill_job(job, paths), name=f"meta-fill-{job_id}")
    return job


async def _run_fill_job(job: dict, paths: list[Path]) -> None:
    sem = asyncio.Semaphore(_CONCURRENCY)

    async def _one(p: Path):
        async with sem:
            job["current"] = p.name
            try:
                res = await fill_file_metadata(p)
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "matched": False,
                       "error": f"{type(e).__name__}: {e}"}
            job["done"] += 1
            if res.get("ok"):
                job["success"] += 1
                if res.get("matched"):
                    job["matched"] += 1
            else:
                job["failed"] += 1
                if len(job["errors"]) < 20:
                    job["errors"].append({
                        "file": p.name,
                        "error": res.get("error") or "补全失败",
                    })
            job["updated_at"] = time.time()

    try:
        await asyncio.gather(*(_one(p) for p in paths))
    finally:
        job["status"] = "done"
        job["current"] = ""
        job["updated_at"] = time.time()


def get_fill_job(job_id: str) -> dict | None:
    job = _JOBS.get(job_id)
    if not job:
        return None
    # 返回浅拷贝，避免调用方序列化时与后台写入竞态
    out = dict(job)
    out["errors"] = list(job.get("errors") or [])
    return out
