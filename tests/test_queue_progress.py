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


@pytest.mark.asyncio
async def test_download_status_returns_live_progress_while_downloading(monkeypatch):
    """真机回归：音乐卡片轮询 /api/download/{id} 只能拿到 0%，直到完成直接跳 100%。

    downloader 每读一块把真实进度写到队列任务；轮询接口必须合并它，
    否则前端拿不到中间百分比。终态仍以 _downloads 为准。
    """
    from downloadkit.routes import music as music_mod

    q = DownloadQueue(max_concurrent=1)
    d = {"t1": {
        "status": "downloading", "progress": 0.0, "downloaded_size": 0,
        "file_size": 0, "filename": "歌.mp3", "url": "songid", "platform": "netease",
    }}
    live = DownloadTask(task_id="t1", url="songid", platform="netease",
                        title="歌", status=TaskStatus.DOWNLOADING)
    live.progress, live.downloaded_size, live.file_size = 0.42, 420, 1000
    q.active_tasks["t1"] = live
    monkeypatch.setattr(music_mod, "download_queue", q)
    monkeypatch.setattr(music_mod, "_downloads", d)

    got = await server.api_download_status("t1")
    assert got["status"] == "downloading"
    assert got["progress"] == pytest.approx(0.42)
    assert got["downloaded_size"] == 420
    assert got["file_size"] == 1000
    assert got["filename"] == "歌.mp3", "合并实时进度不能丢掉初始字段"

    # 完成态由 _download_func 写入后，即使队列任务还在 active_tasks 也以终态为准
    d["t1"].update({"status": "done", "progress": 1.0,
                    "downloaded_size": 1000, "file_size": 1000})
    got = await server.api_download_status("t1")
    assert got["status"] == "done" and got["progress"] == 1.0


def test_music_card_keeps_downloading_state_and_shows_real_progress():
    """下载期间卡片边框不能第一轮轮询就消失；有百分比就显示数字，无总大小才转圈。"""
    js = (ROOT / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
    css = (ROOT / "downloadkit" / "static" / "css" / "main.css").read_text(encoding="utf-8")
    assert "task.progress = Number(info.progress) || 0;" in js
    assert "card.classList.add('downloading')" in js
    assert "btn.classList.add('dl-progress')" in js
    assert "btn.dataset.progress = pct + '%'" in js
    assert 'data-duration="' in js, "没把歌曲时长带给后端，VIP 实时进度无法估算总量"
    assert "duration: (source && source.duration) ? source.duration" in js
    assert ".dl-btn.dl-progress::after" in css
    assert "content: attr(data-progress)" in css
    # 下载完成不是死路：绿勾按钮变成打开所在文件夹的入口（不再重复下载）
    assert "btn.dataset.filename = task.filename || ''" in js
    assert "已下载，点击打开所在文件夹" in js
    assert "openFileDir(btn.dataset.filename)" in js


@pytest.mark.asyncio
async def test_video_status_returns_live_progress_while_downloading(monkeypatch):
    """真机回归：B站视频下载 20 秒，资源页一直「下载中…」，接口进度全程 0。
    视频轮询接口同样合并队列任务的实时进度；终态字段优先。"""
    from downloadkit.routes import video as video_mod

    q = DownloadQueue(max_concurrent=1)
    d = {"v1": {
        "status": "downloading", "progress": 0.0, "downloaded_size": 0,
        "file_size": 0, "files": [], "title": "x", "platform": "bilibili",
    }}
    live = DownloadTask(task_id="v1", url="u", platform="bilibili", title="x",
                        status=TaskStatus.DOWNLOADING)
    live.progress, live.downloaded_size, live.file_size = 0.63, 630, 1000
    q.active_tasks["v1"] = live
    monkeypatch.setattr(video_mod, "download_queue", q)
    monkeypatch.setattr(video_mod, "_downloads", d)

    got = await server.api_video_status("v1")
    assert got["status"] == "downloading"
    assert got["progress"] == pytest.approx(0.63)
    assert got["downloaded_size"] == 630 and got["file_size"] == 1000
    assert got["title"] == "x"

    d["v1"].update({"status": "done", "progress": 1.0, "files": ["v.mp4"]})
    got = await server.api_video_status("v1")
    assert got["status"] == "done" and got["files"] == ["v.mp4"]


def test_resource_button_shows_real_percent_and_clean_bilibili_preview():
    """资源页有进度就显示百分比；B站预览不把内部清晰度 id 当人话，破封面不裸露。"""
    res = (ROOT / "downloadkit" / "static" / "js" / "resource.js").read_text(encoding="utf-8")
    assert "var p = Number(info.progress) || 0;" in res
    assert "btn.innerHTML = iconHtml + '下载中 ' + pct + '%';" in res
    assert "Math.min(99, Math.floor(p * 100))" in res
    assert "biliQuality" in res and "64: '720P', 80: '1080P'" in res
    assert "暂不支持在线预览' + (data.duration ? ' · 时长 ' + data.duration + ' 秒' : '')" in res
    assert "function hideBroken() { if (img.parentNode) img.remove(); }" in res
    assert "img.addEventListener('error', hideBroken)" in res
    # 已下载后按钮变成打开文件夹入口，不再重复下载
    assert "btn.classList.add('is-done');" in res
    assert "openFileDir(btn.dataset.doneFile);" in res
    assert "btn.title = '已下载，点击打开所在文件夹';" in res


def test_bilibili_dash_download_reports_combined_progress_to_queue():
    """真机 B站下载 6 秒期间按钮只有省略号：download_bilibili_video 没把 task_id
    传给 download_file。两轨还要按 0-90%-100% 合并，不能音频轨从 0% 重来。"""
    bili = (ROOT / "downloadkit" / "bilibili.py").read_text(encoding="utf-8")
    utils = (ROOT / "downloadkit" / "utils.py").read_text(encoding="utf-8")
    assert "progress_offset: float = 0.0," in utils and "progress_span: float = 1.0," in utils
    assert "progress_offset + (downloaded_size / total_size) * progress_span" in utils
    assert "task_id=task_id, rename_strategy=rename_strategy,\n                                 progress_offset=0.0, progress_span=0.9)" in bili
    assert "progress_offset=0.9, progress_span=0.1)" in bili
    single = bili.split("else:\n            # 单文件格式", 1)[1].split("return output_path", 1)[0]
    assert "task_id=task_id" in single


def test_playlist_preview_uses_human_platform_label():
    """真机：歌单预览元信息显示「18 首 · netease」，其它页面都写「网易云」。"""
    js = (ROOT / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
    assert "data.song_count + ' 首 · ' + data.platform;" not in js
    assert "(plLabels[data.platform] || data.platform)" in js
    assert "netease: '网易云'" in js


def test_new_playlist_batch_clears_previous_failed_banner():
    """真机：上一批 1 首失败留下红色「可以只补下这几首」横幅；
    再点后台下载并立刻停止，旧失败数/补下按钮仍挂在新批次进度条下面。
    新批次开始必须先把旧横幅收掉；本批失败时仍由终态逻辑重新显示。"""
    js = (ROOT / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
    batch = js.split("function downloadPlaylistBatch(songs, platform)")[1].split("// ========== 歌单每首状态")[0]
    assert "hideRetryFailed();" in batch, "新批次开始时没有收掉上一批失败横幅"
    assert batch.index("hideRetryFailed();") < batch.index("resetPlaylistStates();")
    # 真失败时仍要重新显示横幅
    poll = js.split("function pollBatchProgress(task_id, total)")[1].split("function updateBatchProgress")[0]
    assert "if (failed > 0) {\n            showRetryFailed(failed);" in poll
