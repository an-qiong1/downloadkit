"""第二批下载体验优化（2026-10-19）

两件事：

1. **补下失败项** —— 批任务跑完 368 首、失败 5 首时，没有这个入口
   就只能整批重来：`rename_strategy=skip` 虽然会跳过已存在的文件，
   但每首都要重新走一遍解析链（8 个源逐个试），实际是白跑几分钟。

2. **整首下载总预算** —— 8 个源串行、每源超时 8-15s，死歌最坏要
   60-100 秒才判失败；368 首里若有 20 首死的，就是多等 20-30 分钟。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# 歌单批处理域已从 server.py 拆到 routes/playlist.py，源码断言改读新模块
SERVER = (ROOT / "downloadkit" / "routes" / "playlist.py").read_text(encoding="utf-8")
DOWNLOADER = (ROOT / "downloader.py" if False else ROOT / "downloadkit" / "downloader.py").read_text(encoding="utf-8")
EXC = (ROOT / "downloadkit" / "exceptions.py").read_text(encoding="utf-8")
MUSIC_JS = (ROOT / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
UTILS_JS = (ROOT / "downloadkit" / "static" / "js" / "utils.js").read_text(encoding="utf-8")
HTML = (ROOT / "downloadkit" / "static" / "index.html").read_text(encoding="utf-8")
CSS = (ROOT / "downloadkit" / "static" / "css" / "main.css").read_text(encoding="utf-8")


# ---------------- 1. 补下失败项 ----------------

def test_retry_failed_endpoint_exists():
    assert '/api/playlist/batch/{task_id}/retry-failed' in SERVER


def test_batch_keeps_song_snapshot_for_retry():
    """批任务必须留原曲目，补下时不用重新解析歌单"""
    # 从函数定义处切（前面 _finalize_batch 的 docstring 里也提到了这个函数名）
    body = SERVER.split("@router.post(\"/api/playlist/batch-download\")")[1].split(
        "@router.get(\"/api/playlist/batch/{task_id}\")")[0]
    assert '"_songs"' in body, "批任务没留曲目快照，补下只能重新解析"


def test_snapshot_is_not_leaked_to_frontend():
    """_songs 是 SongInfo 对象列表，不能直接 JSON 序列化给前端"""
    body = SERVER.split("async def api_playlist_batch_status")[1].split(
        "async def ")[0]
    assert 'startswith("_")' in body, \
        "status 端点没过滤下划线开头的内部字段，_songs 会让 JSON 序列化失败"


def test_retry_only_requeues_failed():
    """只重跑 status=failed 的，已完成的绝不重下"""
    body = SERVER.split("async def api_playlist_batch_retry_failed")[1].split(
        "@router.")[0]
    assert '== "failed"' in body, "没按 failed 筛选"
    assert "songs_state.pop" in body, \
        "没清旧终态 —— _finalize_batch 会以为它们早完事了"
    assert 'info["failed"] = 0' in body, "failed 计数没回退"


def test_retry_reacquires_lane_and_resets_status():
    body = SERVER.split("async def api_playlist_batch_retry_failed")[1].split(
        "@router.")[0]
    assert "ensure_lane" in body, "没重新申请 lane（上一轮收尾已 release）"
    assert '"downloading"' in body, "批状态没回到 downloading"
    assert 'pop("finished_at"' in body, "finished_at 没清，前端会以为已完成"


def test_old_batch_without_snapshot_fails_loudly():
    """老任务没 _songs 要明确报错，不能静默什么都不做"""
    body = SERVER.split("async def api_playlist_batch_retry_failed")[1].split(
        "@router.")[0]
    assert "409" in body, "缺 409 明确拒绝"
    assert "没有保留曲目信息" in body


# ---------------- 前端 ----------------

def test_retry_button_in_markup():
    for _id in ("pl-batch-retry", "pl-batch-retry-btn", "pl-batch-retry-text"):
        assert f'id="{_id}"' in HTML, f"#{_id} 不在 index.html"
    assert ".pl-batch-retry" in CSS, "main.css 缺 .pl-batch-retry"


def test_retry_button_only_shows_when_failures_exist():
    """批结束且 failed>0 才显示；全成功要藏起来"""
    assert "function showRetryFailed" in MUSIC_JS
    assert "function hideRetryFailed" in MUSIC_JS
    body = MUSIC_JS.split("function pollBatchProgress")[1].split("\n  function ")[0]
    assert "if (failed > 0) showRetryFailed(failed)" in body or \
           "if (failed > 0) showRetryFailed" in body, "有失败时没显示补下按钮"
    assert "hideRetryFailed()" in body, "全成功时没隐藏"


def test_last_batch_survives_batch_completion():
    """batchTask 结束时置 null，补下按钮那时才出现 —— 必须有 lastBatch 兜底"""
    assert "lastBatch" in UTILS_JS, "state 里没有 lastBatch"
    assert "state.lastBatch =" in MUSIC_JS, "批结束时没记住 lastBatch"
    body = MUSIC_JS.split("function retryFailed")[1].split("\n  function ")[0]
    assert "state.batchTask || state.lastBatch" in body, \
        "retryFailed 取不到 task_id（batchTask 已置 null）"


def test_retry_resets_failed_row_states():
    """补下前要把失败行重置成「等待」，否则状态点还是红的"""
    body = MUSIC_JS.split("function retryFailed")[1].split("\n  function ")[0]
    assert "pl-song-failed" in body, "没重置失败行样式"
    assert "setSongState(row, 'pending'" in body, "没把状态点改回 pending"


# ---------------- 2. 整首下载总预算 ----------------

def test_total_budget_constant_exists():
    assert "DOWNLOAD_TOTAL_BUDGET_SEC" in DOWNLOADER
    m = re.search(r"DOWNLOAD_TOTAL_BUDGET_SEC\s*=\s*(\d+)", DOWNLOADER)
    assert m, "预算常量没有数值"
    assert 30 <= int(m.group(1)) <= 300, f"预算 {m.group(1)}s 不合理"


def test_download_song_wraps_chain_with_timeout():
    body = DOWNLOADER.split("async def download_song")[1].split(
        "\n# P0-2 试听片段拦截")[0]
    assert "asyncio.wait_for" in body, "没套总闸"
    assert "timeout=DOWNLOAD_TOTAL_BUDGET_SEC" in body
    assert "asyncio.TimeoutError" in body, "没处理超时"


def test_timeout_is_not_confused_with_user_cancel():
    """wait_for 抛的是 CancelledError，不能当成用户的 CancelException 往上抛

    混淆的后果：整个队列以为任务被用户取消，批量下载会提前终止。
    """
    body = DOWNLOADER.split("async def download_song")[1].split(
        "\n# P0-2 试听片段拦截")[0]
    # 超时分支必须 return None（判失败），而不是 raise
    timeout_block = body.split("except asyncio.TimeoutError:")[1].split("except ")[0]
    assert "return None" in timeout_block, \
        "超时没有 return None，会被当成异常抛给上层"
    assert "raise" not in timeout_block, "超时分支不该 raise"

    # CancelledError 单独处理
    assert "except asyncio.CancelledError:" in body, \
        "没单独处理 CancelledError，会与用户取消混为一谈"


def test_budget_exceeded_logged_for_diagnosis():
    """超时要留日志，否则排查「这首为什么没下下来」无从下手"""
    body = DOWNLOADER.split("async def download_song")[1].split(
        "\n# P0-2 试听片段拦截")[0]
    timeout_block = body.split("except asyncio.TimeoutError:")[1].split("except ")[0]
    assert "logger.warning" in timeout_block, "超时没打日志"
    assert "song.title" in timeout_block or "song" in timeout_block, \
        "日志里没有歌名，定位不到是哪首"
