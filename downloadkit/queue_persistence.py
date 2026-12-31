# -*- coding: utf-8 -*-
"""下载队列持久化：状态文件读写、任务快照与重启恢复任务工厂。

M1 说明（见 archive/2026-12/下一步开发计划-2026-12-20.md）：
- 只持久化「可重建」的队列任务（task_kind + payload）；外部协程登记的
  agent/插件任务没有可重建的下载函数，不落盘。
- routes._state._downloads 是各路由轮的进度/界面状态表。重启后要让既有
  状态轮询、重试按钮、歌单批量收尾继续工作，所以把未完成任务相关的条目
  一并快照，恢复时写回 _downloads。
- 状态文件放 ~/.downloadkit/queue_state.json，原子替换写入。
"""
from __future__ import annotations

import copy
import json
import logging
import os
import threading
import time
from dataclasses import asdict, fields, is_dataclass
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
MAX_PERSISTED_TASKS = 5000
PERSISTED_STATUSES = ("pending", "downloading", "paused", "failed")

_FILE_LOCK = threading.Lock()


def default_state_path() -> Path:
    return Path.home() / ".downloadkit" / "queue_state.json"


def song_to_payload(song) -> dict:
    """把 SongInfo 压成可 JSON 序列化的纯字典（恢复时重建 SongInfo）。"""
    return {
        "title": getattr(song, "title", "") or "",
        "artist": getattr(song, "artist", "") or "",
        "album": getattr(song, "album", "") or "",
        "duration": int(getattr(song, "duration", 0) or 0),
        "platform": getattr(song, "platform", "") or "",
        "song_id": str(getattr(song, "song_id", "") or ""),
        "cover": getattr(song, "cover", "") or "",
    }


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if is_dataclass(value) and not isinstance(value, type):
        return _json_safe(asdict(value))
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, Path):
        return str(value)
    return str(value)


def task_to_record(task) -> dict:
    status = getattr(task, "status", None)
    status_value = status.value if hasattr(status, "value") else str(status)
    payload = getattr(task, "payload", None)
    return {
        "task_id": str(getattr(task, "task_id", "") or ""),
        "url": str(getattr(task, "url", "") or ""),
        "platform": str(getattr(task, "platform", "") or ""),
        "title": str(getattr(task, "title", "") or ""),
        "status": status_value,
        "progress": float(getattr(task, "progress", 0.0) or 0.0),
        "filename": str(getattr(task, "filename", "") or ""),
        "error": str(getattr(task, "error", "") or ""),
        "file_size": int(getattr(task, "file_size", 0) or 0),
        "downloaded_size": int(getattr(task, "downloaded_size", 0) or 0),
        "lane": str(getattr(task, "lane", "") or ""),
        "task_kind": str(getattr(task, "task_kind", "") or ""),
        "payload": _json_safe(payload if isinstance(payload, dict) else {}),
        # 失败任务自动补下状态（重启后仍能继续待执行的自动重试）
        "retry_count": int(getattr(task, "retry_count", 0) or 0),
        "next_retry_at": float(getattr(task, "next_retry_at", 0.0) or 0.0),
        "last_error_kind": str(getattr(task, "last_error_kind", "") or ""),
        "created_at": float(getattr(task, "created_at", 0.0) or 0.0),
        "updated_at": float(getattr(task, "updated_at", 0.0) or 0.0),
    }


def _backup_corrupt_state(path: Path) -> None:
    try:
        path.replace(path.with_suffix(path.suffix + ".corrupt"))
    except OSError:
        pass


def load_state_file(path: Path) -> dict | None:
    """读取队列状态文件；不存在返回 None，损坏时备份 .corrupt 并降级为空。"""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as exc:
        # 写坏的字节序列不是 OSError（UnicodeDecodeError 继承 ValueError），
        # 不单独接住会从 restore_state 冒出去，导致启动恢复整段失败。
        logger.warning("[QueuePersist] 队列状态文件编码损坏，已忽略并备份: %s (%s)", path, exc)
        _backup_corrupt_state(path)
        return None
    except OSError as exc:
        logger.warning("[QueuePersist] 读取队列状态失败 %s: %s", path, exc)
        return None
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        logger.warning("[QueuePersist] 队列状态文件损坏，已忽略并备份: %s (%s)", path, exc)
        _backup_corrupt_state(path)
        return None
    if not isinstance(data, dict):
        logger.warning("[QueuePersist] 队列状态格式无效（非对象），忽略: %s", path)
        return None
    return data


def save_state_file(path: Path, payload: dict) -> bool:
    """原子写状态文件；失败返回 False 并保留旧文件。"""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        tmp.write_text(text + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return True
    except Exception as exc:  # noqa: BLE001 - 持久化失败不能影响下载
        logger.warning("[QueuePersist] 写入队列状态失败 %s: %s", path, exc)
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return False


def _build_downloads_snapshot(records: list[dict]) -> dict:
    try:
        from downloadkit.routes._state import _downloads
    except Exception:
        return {}
    needed: list[str] = []
    for rec in records:
        tid = rec.get("task_id")
        if tid:
            needed.append(str(tid))
        payload = rec.get("payload") or {}
        parent = payload.get("batch_tid")
        if parent:
            needed.append(str(parent))
    snapshot: dict[str, dict] = {}
    for tid in dict.fromkeys(needed):
        info = _downloads.get(tid)
        if isinstance(info, dict):
            snapshot[tid] = _json_safe(info)
    return snapshot


def build_persist_payload(records: list[dict], now: float | None = None) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": time.time() if now is None else now,
        "tasks": records,
        "downloads": _build_downloads_snapshot(records),
    }


def _restore_downloads_snapshot(snapshot: Any, task_status_map: dict[str, str]) -> None:
    if not isinstance(snapshot, dict) or not snapshot:
        return
    try:
        from downloadkit.routes._state import _downloads
        from downloadkit.platforms.base import SongInfo
    except Exception as exc:  # noqa: BLE001
        logger.warning("[QueuePersist] 恢复界面任务状态失败（导入）: %s", exc)
        return
    song_fields = {f.name for f in fields(SongInfo)}
    now = time.time()
    for raw_tid, raw in snapshot.items():
        if not isinstance(raw, dict):
            continue
        tid = str(raw_tid)
        info = copy.deepcopy(raw)
        # JSON 对象键会变成字符串：歌单批量的 songs 以 int 下标为键，必须转回 int，
        # 否则恢复后的子任务写回 int 键会产生重复条目，_finalize_batch 永远等不齐。
        songs = info.get("songs")
        if isinstance(songs, dict):
            normalized: dict = {}
            for key, value in songs.items():
                try:
                    normalized[int(key)] = value
                except (TypeError, ValueError):
                    normalized[key] = value
            info["songs"] = normalized
        songs_list = info.get("_songs")
        if isinstance(songs_list, list):
            restored_songs = []
            for item in songs_list:
                if isinstance(item, dict):
                    try:
                        restored_songs.append(
                            SongInfo(**{k: item[k] for k in song_fields if k in item})
                        )
                    except Exception:
                        restored_songs.append(item)
                else:
                    restored_songs.append(item)
            info["_songs"] = restored_songs
        info["_updated_at"] = now
        _downloads[tid] = info

    status_to_dl = {
        "pending": "downloading",
        "downloading": "downloading",
        "paused": "paused",
        "failed": "failed",
    }
    for tid, qstatus in task_status_map.items():
        info = _downloads.get(tid)
        if not isinstance(info, dict):
            continue
        if qstatus in status_to_dl and info.get("status") not in ("done", "completed", "cancelled"):
            info["status"] = status_to_dl[qstatus]
        if qstatus in ("pending", "downloading"):
            info.pop("error", None)

    # 歌单/账号批量父记录：状态由恢复后的子任务状态重算
    for tid in snapshot.keys():
        parent_id = str(tid)
        info = _downloads.get(parent_id)
        if not isinstance(info, dict) or info.get("type") != "playlist_batch":
            continue
        child_prefix = f"{parent_id}_s"
        child_states = [st for cid, st in task_status_map.items() if cid.startswith(child_prefix)]
        if not child_states:
            continue
        if any(st in ("pending", "downloading") for st in child_states):
            info["status"] = "downloading"
        elif any(st == "paused" for st in child_states):
            info["status"] = "paused"
        info.pop("finished_at", None)


def build_download_func(task_kind: str, payload: dict, task_id: str) -> Callable | None:
    """按 task_kind + payload 重建下载函数；未知类型返回 None。"""
    payload = payload if isinstance(payload, dict) else {}
    if task_kind == "music":
        from downloadkit.platforms.base import SongInfo
        from downloadkit.routes.music import _make_music_download_func

        song_data = payload.get("song")
        if not isinstance(song_data, dict):
            return None
        song_fields = {f.name for f in fields(SongInfo)}
        song = SongInfo(**{k: song_data[k] for k in song_fields if k in song_data})
        return _make_music_download_func(task_id, song)

    if task_kind == "video":
        from downloadkit.routes.video import VideoDownloadRequest, _make_video_download_func

        req_data = payload.get("req")
        if not isinstance(req_data, dict):
            return None
        return _make_video_download_func(task_id, VideoDownloadRequest(**req_data))

    if task_kind == "video_batch":
        from downloadkit.routes.video import (
            BatchDownloadRequest,
            BatchItem,
            _make_batch_video_download_func,
        )

        req_data = payload.get("req")
        items_data = payload.get("items")
        if not isinstance(req_data, dict):
            return None
        req = BatchDownloadRequest(**req_data)
        items = [BatchItem(**d) for d in (items_data or []) if isinstance(d, dict)]
        return _make_batch_video_download_func(task_id, req, items)

    if task_kind == "playlist_song":
        from downloadkit.platforms.base import SongInfo
        from downloadkit.routes.playlist import _make_batch_download_func

        song_data = payload.get("song")
        if not isinstance(song_data, dict):
            return None
        batch_tid = str(payload.get("batch_tid") or "")
        idx = payload.get("idx")
        if not batch_tid or isinstance(idx, bool) or not isinstance(idx, int):
            return None
        song_fields = {f.name for f in fields(SongInfo)}
        song = SongInfo(**{k: song_data[k] for k in song_fields if k in song_data})
        return _make_batch_download_func(song, idx, batch_tid)

    if task_kind == "subscription_video":
        from downloadkit.subscription_service import _make_subscription_download_func

        aweme_id = str(payload.get("aweme_id") or "")
        sec_uid = str(payload.get("sec_uid") or "")
        nickname = str(payload.get("nickname") or "")
        if not aweme_id:
            return None
        # 入队 payload 里保存了 platform（douyin/bilibili/youtube/x）；重建时必须带上，
        # 否则非抖音订阅会落回默认的抖音抓取/链接分支。
        platform = str(payload.get("platform") or "douyin")
        kind = str(payload.get("kind") or "")
        return _make_subscription_download_func(
            aweme_id, sec_uid, nickname, platform=platform, kind=kind)

    return None
