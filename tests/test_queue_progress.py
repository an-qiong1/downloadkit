"""M1 数据地基：下载任务终态保留 url/platform/真实进度。

守三条：
  1. 孤儿任务（不在 active_tasks、只在 _downloads）合并进 /api/queue/status
     时，进度/体积/platform/title 用 _downloads 里存的真实值，不再写死 0、
     也不再瞎猜 platform（音乐一律 music / 视频一律 douyin）。
  2. 音乐/视频 _download_func 写入终态时用 update 保留初始的 url/platform，
     否则失败任务重试拿不到 url（server.py retry 分支读 task_info["url"]）。
  3. 完成态 progress=1.0，失败/取消态保留下载到一半的进度（供续传展示）。
"""

from pathlib import Path

import pytest

import server
from downloadkit.routes import queue as queue_mod
from downloadkit.download_queue import DownloadQueue, DownloadTask, TaskStatus

ROOT = Path(__file__).resolve().parent.parent
# api_download 已拆到 music 模块，api_video_download 已拆到 video 模块：拼接两份源码
SERVER_SRC = ((ROOT / "downloadkit" / "routes" / "music.py").read_text(encoding="utf-8")
              + "\n" + (ROOT / "downloadkit" / "routes" / "video.py").read_text(encoding="utf-8"))


@pytest.fixture
def isolated(monkeypatch):
    q = DownloadQueue(max_concurrent=1)
    d = {}
    monkeypatch.setattr(queue_mod, "download_queue", q)
    monkeypatch.setattr(queue_mod, "_downloads", d)
    return q, d


@pytest.mark.asyncio
async def test_orphan_task_keeps_real_progress_and_platform(isolated):
    """孤儿任务合并进队列状态时，真实进度/体积/platform/title 原样带出"""
    q, d = isolated
    # 不在 q.active_tasks 里 —— 已被 cleanup 清掉的孤儿
    d["video_bilibili_123"] = {
        "status": "done",
        "filename": "某视频.mp4",
        "title": "某真实标题",
        "platform": "bilibili",
        "url": "https://www.bilibili.com/video/BV1xx",
        "progress": 1.0,
        "file_size": 2048,
        "downloaded_size": 2048,
    }

    status = await server.api_queue_status()
    task = next(t for t in status["tasks"] if t["task_id"] == "video_bilibili_123")

    assert task["platform"] == "bilibili", "孤儿任务 platform 被猜成了 douyin"
    assert task["title"] == "某真实标题", "孤儿任务 title 被从文件名重猜了"
    assert task["progress"] == 1.0
    assert task["file_size"] == 2048
    assert task["downloaded_size"] == 2048


@pytest.mark.asyncio
async def test_orphan_failed_task_keeps_url_for_retry(isolated):
    """失败孤儿任务必须留住 url/platform，否则重试分支读不到直接 400"""
    q, d = isolated
    d["video_youtube_456"] = {
        "status": "failed",
        "error": "boom",
        "url": "https://www.youtube.com/watch?v=xxx",
        "platform": "youtube",
        "progress": 0.35,
        "downloaded_size": 350,
        "file_size": 1000,
    }

    status = await server.api_queue_status()
    task = next(t for t in status["tasks"] if t["task_id"] == "video_youtube_456")

    assert task["url"] == "https://www.youtube.com/watch?v=xxx"
    assert task["platform"] == "youtube"
    assert task["progress"] == 0.35, "失败任务下载到一半的进度被抹成 0"
    assert task["downloaded_size"] == 350
    assert task["file_size"] == 1000
    assert task["status"] == "failed"


def test_download_funcs_preserve_url_platform_on_final_state():
    """音乐/视频 _download_func 的终态写回必须保留初始 url/platform。

    整体赋值 `_downloads[task_id] = {"status": ...}` 会把初始写入的
    url/platform 冲掉，失败任务重试时 task_info.get("url") 拿到空串。
    这里用结构断言守住两处 download_func 不再整体覆盖。
    """
    # 按外层路由函数切区间，再取其中第一个 _download_func 到 add_task：
    # 直接全文找第 2 个 "_download_func" 会抓到歌单批量的内层函数，不可靠。
    api_download_start = SERVER_SRC.index("async def api_download(req: DownloadRequest):")
    api_video_start = SERVER_SRC.index("async def api_video_download(req: VideoDownloadRequest):")

    def first_download_func_body(seg_start, seg_end):
        seg = SERVER_SRC[seg_start:seg_end]
        start = seg.index("async def _download_func(task: DownloadTask):")
        end = seg.index("await download_queue.add_task(", start)
        return seg[start:end]

    music_body = first_download_func_body(api_download_start, api_video_start)
    video_body = first_download_func_body(api_video_start, len(SERVER_SRC))

    for name, body in (("音乐", music_body), ("视频", video_body)):
        # 终态写回应为 _downloads[task_id].update(...) 或带 **旧字段展开，
        # 不能再出现裸的整体覆盖 `_downloads[task_id] = {"status":`
        assert "_downloads[task_id].update(" in body, \
            f"{name} download_func 终态没有用 .update 保留 url/platform"
        assert '_downloads[task_id] = {"status"' not in body, \
            f"{name} download_func 仍在整体覆盖 _downloads，会冲掉 url/platform"
