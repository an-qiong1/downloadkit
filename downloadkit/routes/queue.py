"""下载队列路由（/api/queue/*）。

从 server.py 拆出：队列状态、暂停/恢复/取消/重试/忽略、批量重试。
共享状态 _downloads 来自 downloadkit.routes._state（与 server 同一实例）。
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from downloadkit.download_queue import download_queue, TaskStatus
from downloadkit.routes._state import _downloads, _prune_downloads
from downloadkit.routes.video import VideoDownloadRequest

router = APIRouter()


@router.get("/api/queue/status")
async def api_queue_status():
    """获取下载队列状态"""
    # 获取download_queue的状态
    queue_status = download_queue.get_queue_status()
    _prune_downloads()

    # 将_downloads中的任务也加入到队列状态中（dict 查表，避免 O(n^2)）
    _existing_ids = {t.get("task_id") for t in queue_status.get("tasks", [])}
    for task_id, info in _downloads.items():
        # 检查是否已经在queue_status中
        if task_id not in _existing_ids:
            # 状态映射（包含暂停和取消状态）
            status_map = {
                "downloading": "downloading",
                "done": "completed",
                "failed": "failed",
                "paused": "paused",
                "cancelled": "cancelled"
            }
            status = status_map.get(info.get("status", ""), "pending")
            
            # M1：孤儿任务（实体已被 cleanup 清掉）的进度/体积/platform/title
            # 优先取 _downloads 里存的真实值 —— 终态写回时已保留这些字段。
            # 旧值一律 0 + 猜 platform 的实现会让队列页显示 0%、速度 --，
            # 还把 bilibili/youtube 的任务全猜成 music/douyin。
            # 同时优先用 active_tasks 里的真实值（任务若仍在队列但不在
            # queue_status.tasks，比如状态刚翻转）。
            live = download_queue.active_tasks.get(task_id)
            task_info = {
                "task_id": task_id,
                "title": info.get("title") or (
                    info.get("filename", "").replace(".mp3", "").replace(".mp4", "")
                ),
                "platform": info.get("platform") or (
                    live.platform if live else
                    ("douyin" if "video_douyin" in task_id else "music")
                ),
                "status": status,
                "progress": (
                    info.get("progress") if info.get("progress") is not None
                    else (live.progress if live else (1.0 if status == "completed" else 0.0))
                ),
                "filename": info.get("filename", ""),
                "file_size": info.get("file_size") or (live.file_size if live else 0),
                "downloaded_size": info.get("downloaded_size") or (
                    live.downloaded_size if live else 0
                ),
                "error": info.get("error", ""),
                "url": info.get("url", ""),
                "retry_count": int(info.get("retry_count") or (live.retry_count if live else 0) or 0),
                "next_retry_at": float(info.get("next_retry_at") or (live.next_retry_at if live else 0.0) or 0.0),
                "last_error_kind": info.get("last_error_kind") or (live.last_error_kind if live else ""),
                "max_auto_retries": 2,
            }
            queue_status["tasks"].append(task_info)
            
            # 更新统计
            if status == "downloading":
                queue_status["downloading"] += 1
            elif status == "completed":
                queue_status["completed"] += 1
            elif status == "failed":
                queue_status["failed"] += 1
            elif status == "paused":
                queue_status["paused"] = queue_status.get("paused", 0) + 1
    
    return queue_status


@router.post("/api/queue/{task_id}/pause")
async def api_pause_download(task_id: str):
    """暂停下载。

    批量任务只置队列标志，_downloads 状态由 download_func 在条目边界落盘：
    这里立即置 paused 会让调用方（轮询到暂停后立刻 resume）与仍在下载的
    旧执行并发，两个 yt-dlp 抢同一目标文件（实测 WinError 32 / Frag 清理失败）。
    非批量任务保持立即置状态（没有条目边界可等）。
    """
    download_queue.pause_task(task_id)
    info = _downloads.get(task_id)
    if info is not None and info.get("type") != "batch":
        info["status"] = "paused"
    return {"status": "paused"}


@router.post("/api/queue/{task_id}/resume")
async def api_resume_download(task_id: str):
    """恢复下载"""
    download_queue.resume_task(task_id)
    # 同时更新 _downloads 状态
    if task_id in _downloads:
        _downloads[task_id]["status"] = "downloading"
    return {"status": "resumed"}


@router.post("/api/queue/{task_id}/cancel")
async def api_cancel_download(task_id: str):
    """取消下载"""
    download_queue.cancel_task(task_id)
    # 同时更新 _downloads 状态
    if task_id in _downloads:
        _downloads[task_id]["status"] = "cancelled"
    return {"status": "cancelled"}


@router.post("/api/queue/{task_id}/retry")
async def api_retry_download(task_id: str):
    """重试失败的下载"""
    # 先尝试通过队列重试
    result = await download_queue.retry_task(task_id)
    if result:
        # 重置 _downloads 状态
        if task_id in _downloads:
            _downloads[task_id]["status"] = "downloading"
            _downloads[task_id].pop("error", None)
        return {"status": "retried"}
    
    # 如果队列中没有，检查 _downloads 中是否有此任务
    if task_id in _downloads:
        task_info = _downloads[task_id]
        if task_info.get("status") == "failed":
            # 重新创建下载任务
            url = task_info.get("url", "")
            platform = task_info.get("platform", "")
            if url and platform:
                # 音乐类孤儿任务存的 url 是 song_id，走视频接口必然再失败
                # （见 api_retry_failed 的说明）——如实返回 400，别制造假成功。
                _MUSIC_PLATFORMS = {"netease", "qqmusic", "migu", "kugou", "qishui", "soda"}
                if platform.lower() in _MUSIC_PLATFORMS:
                    raise HTTPException(
                        400,
                        "这个失败任务已经过期（音乐任务不能从原记录重试），请重新搜索后下载"
                    )
                new_req = VideoDownloadRequest(url=url, platform=platform)
                from server import api_video_download  # 局部 import 避免循环
                result = await api_video_download(new_req)
                return {"status": "retried", "new_task_id": result["task_id"]}
    
    raise HTTPException(400, "无法重试此任务")


@router.post("/api/queue/retry-failed")
async def api_retry_failed():
    """一键重试所有失败任务（P3-2）。

    只重试 download_queue 里还存在的 FAILED 任务（失败后约 5 分钟内，
    超时会被清理循环移出）。_downloads 里的孤儿 failed 卡不在此列：
    视频条目不存原链接无从重发，音乐条目存的 url 是 song_id、走视频
    接口必然立刻再失败 —— 硬发只会批量制造新的失败任务。
    所以把这类如实统计成 orphaned 报给前端，由它向用户说明白。

    Returns:
        {status, retried: 实际重新入队数, orphaned: 过期无法重试的失败卡数}
    """
    retried = 0
    for task_id in list(download_queue.active_tasks.keys()):
        # retry_task 内部只放行 FAILED，其余状态返回 False 自动跳过
        if await download_queue.retry_task(task_id):
            retried += 1
            if task_id in _downloads:
                _downloads[task_id]["status"] = "downloading"
                _downloads[task_id].pop("error", None)

    orphaned = sum(
        1 for task_id, info in _downloads.items()
        if info.get("status") == "failed"
        and task_id not in download_queue.active_tasks
    )
    return {"status": "ok", "retried": retried, "orphaned": orphaned}


@router.post("/api/queue/{task_id}/dismiss")
async def api_dismiss_task(task_id: str):
    """把已结束的任务从「进行中」列表移除（点已完成项打开文件后调用）。

    必须同时清 download_queue.active_tasks 和 _downloads：queue/status 会把
    _downloads 里队列中没有的任务再拼回列表，只删一边等于没删，刷新就复活。
    进行中（pending/downloading/paused）的任务拒绝移除 —— 任务实体还在跑，
    删了列表状态会和真实进度脱钩。
    """
    task = download_queue.active_tasks.get(task_id)
    if task is None and task_id not in _downloads:
        raise HTTPException(404, "任务不存在")
    if task is not None and task.status in (
        TaskStatus.PENDING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED
    ):
        raise HTTPException(409, "任务还在进行中，不能移除")

    download_queue.dismiss_task(task_id)
    _downloads.pop(task_id, None)
    return {"status": "dismissed"}


@router.post("/api/queue/cancel-active")
async def api_cancel_active():
    """一键取消所有进行中/等待中/已暂停的任务（M2 批量操作）。

    只动还活着的实体（pending/downloading/paused），已完成的不用碰。
    复用 cancel_task 的取消集合机制，各下载器会在自己的检查点响应中止，
    不会硬杀线程留下半截文件。返回取消条数给前端提示。
    """
    active_statuses = (TaskStatus.PENDING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED)
    ids = [
        tid for tid, t in download_queue.active_tasks.items()
        if t.status in active_statuses
    ]
    for tid in ids:
        download_queue.cancel_task(tid)
        if tid in _downloads:
            _downloads[tid]["status"] = "cancelled"
    return {"status": "ok", "cancelled": len(ids)}
