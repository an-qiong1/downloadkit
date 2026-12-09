"""服务端共享内存状态（从 server.py 抽出，供各路由模块共同 import）。

注意：这些是可变全局对象（同一实例），server 与各路由模块 import 的是同一份，
不可在别处重新赋值，否则各模块看到的就不再同一份状态。
"""
import asyncio
import time


# ── 后台任务登记表（第三轮审查 P0）─────────────────────────────────
# 所有 fire-and-forget 的 create_task 都经 _track_task 登记，shutdown 时
# 统一 cancel + await，避免关服务时协程被强杀、留下半截 .part / 孤儿子进程。
_BACKGROUND_TASKS: set = set()


def _track_task(coro, name: str = ""):
    task = asyncio.create_task(coro, name=name)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


# _downloads 只保留最近 500 条、终态超过 1 小时的条目（防长时间运行无限膨胀）
_DOWNLOADS_MAX = 500
_DOWNLOADS_TTL_SEC = 3600
_DOWNLOADS_TERMINAL = {"done", "failed", "cancelled", "error", "completed"}


def _prune_downloads():
    """只清理终态任务；进行中/排队中的任务绝不淘汰（防 KeyError 打断收尾）。"""
    now = time.time()
    # 终态且超过 TTL → 删
    dead = [
        k for k, v in _downloads.items()
        if (v.get("status") in _DOWNLOADS_TERMINAL
            and now - v.get("_updated_at", v.get("created_at", now)) > _DOWNLOADS_TTL_SEC)
    ]
    for k in dead:
        _downloads.pop(k, None)
    # 超过上限时，只在终态里按时间淘汰最旧的（绝不碰活跃任务）
    if len(_downloads) > _DOWNLOADS_MAX:
        terminal = [k for k, v in _downloads.items() if v.get("status") in _DOWNLOADS_TERMINAL]
        terminal.sort(key=lambda k: _downloads[k].get("_updated_at", _downloads[k].get("created_at", 0)))
        excess = len(_downloads) - _DOWNLOADS_MAX
        for k in terminal[:excess]:
            _downloads.pop(k, None)

# Track download status
_downloads: dict[str, dict] = {}
_files_lock = asyncio.Lock()
