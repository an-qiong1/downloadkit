"""M2 下载管理页增强：增量渲染 + 状态筛选 + 失败原因 + 批量取消。

守五条：
  1. 增量渲染：queue.js 不再每轮整表 innerHTML 重建，而是按 task_id 缓存
     DOM 节点引用（_queueRows），只改变化的字段 —— 进度条动画/速度/焦点
     不再被 2s 轮询重置。
  2. 状态筛选：全部/进行中/已暂停/失败/已完成五档，taskMatchesFilter 分流。
  3. 失败原因：失败任务显示一句人话（readableError 去掉异常类型前缀）。
  4. 批量取消：前端调 /api/queue/cancel-active，后端只取消还活着的实体。
  5. 既有回归不破：轮询条件、完成行点击、失败计数、未知大小呼吸条的
     关键字符串都还在。
"""

from pathlib import Path

import pytest

import server
from downloadkit.download_queue import DownloadQueue, DownloadTask, TaskStatus

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
QUEUE_JS = (STATIC / "js" / "queue.js").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")


# ---------------- 1. 增量渲染 ----------------

def test_incremental_render_caches_dom_nodes():
    """必须按 task_id 缓存行节点，而不是每轮 innerHTML 重建"""
    assert "_queueRows" in QUEUE_JS, "没有按 task_id 缓存 DOM 节点"
    assert "document.createDocumentFragment()" in QUEUE_JS, "没用 DocumentFragment 批量挂载"
    # 旧实现是整表重建；新实现里 refreshQueue 主路径不应再有 listEl.innerHTML = html
    assert "listEl.innerHTML = html" not in QUEUE_JS, "仍在整表 innerHTML 重建"
    assert "buildQueueRow(" in QUEUE_JS and "updateQueueRow(" in QUEUE_JS, \
        "没有拆出增量建行/更新行两步"


def test_row_update_keeps_progress_animation():
    """进度条宽度只在变化时改 cssText，不重建节点 → CSS transition 生效"""
    assert "row.sig.barStyle" in QUEUE_JS, "进度条没有按签名去重更新"
    assert "pulseBar" in QUEUE_JS, "未知大小呼吸条丢了"


# ---------------- 2. 状态筛选 ----------------

def test_filter_buttons_in_html():
    for f in ("all", "active", "paused", "failed", "completed"):
        assert f'data-filter="{f}"' in HTML, f"筛选栏缺 {f} 档"
    assert 'id="queue-filters"' in HTML


def test_task_matches_filter_logic():
    """筛选分流覆盖五档，active = downloading + pending"""
    assert "function taskMatchesFilter" in QUEUE_JS
    assert "_queueFilter === 'active'" in QUEUE_JS
    assert "task.status === 'downloading' || task.status === 'pending'" in QUEUE_JS


# ---------------- 3. 失败原因 ----------------

def test_failed_task_shows_readable_error():
    assert "function readableError" in QUEUE_JS, "失败原因没有人话化"
    assert "queue-item-error" in QUEUE_JS and "queue-item-error" in CSS
    # readableError 必须剥掉异常类型前缀
    assert "Error|Exception" in QUEUE_JS, "没剥掉英文异常类型前缀"


# ---------------- 4. 批量取消 API ----------------

@pytest.mark.asyncio
async def test_cancel_active_only_cancels_live_tasks(monkeypatch):
    q = DownloadQueue(max_concurrent=1)
    d = {}
    monkeypatch.setattr(server, "download_queue", q)
    monkeypatch.setattr(server, "_downloads", d)

    def mk(tid, status):
        t = DownloadTask(task_id=tid, url="u", platform="p", title=tid,
                         status=status, download_func=None)
        q.active_tasks[tid] = t
        d[tid] = {"status": status.value}
        return t

    downloading = mk("a", TaskStatus.DOWNLOADING)
    pending = mk("b", TaskStatus.PENDING)
    paused = mk("c", TaskStatus.PAUSED)
    completed = mk("d", TaskStatus.COMPLETED)

    r = await server.api_cancel_active()

    assert r["cancelled"] == 3, "下载中/等待/暂停三类都要取消"
    for t in (downloading, pending, paused):
        assert t.status == TaskStatus.CANCELLED
        assert d[t.task_id]["status"] == "cancelled"
    assert completed.status == TaskStatus.COMPLETED, "已完成任务不许被取消"


def test_frontend_calls_cancel_active():
    assert "/api/queue/cancel-active" in QUEUE_JS
    assert 'id="queue-cancel-active"' in HTML


# ---------------- 5. 既有回归不破 ----------------

def test_existing_polling_and_open_still_wired():
    assert "state.activeTab === 'downloads' && state.downloadView === 'queue'" in QUEUE_JS
    assert "queue-item-done" in QUEUE_JS, "完成行点击打开的样式类丢了"
    assert "openCompletedTask" in QUEUE_JS
    assert "queue-failed-stat" in QUEUE_JS, "失败计数回填丢了"
    assert "uiConfirm(" in QUEUE_JS, "取消确认丢了"


def test_filter_css_has_touch_target():
    """M2 遵循 MD3：触控区 >= 40px"""
    assert ".queue-filter" in CSS
    assert "min-height: 40px" in CSS
