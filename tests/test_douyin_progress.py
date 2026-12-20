"""抖音进度可见性：小文件自适应分块 + 无总长也报已下字节 + 前端密集轮询。

背景：用户实测短视频进度条只有 0%/100%。根因是 1.2MB 视频比默认
2MB 分块还小，整个下载只有 1 次 XHR、1 次进度回调（100%），中途
没有任何可报的进度点。修复：
  1. chunk_size_for：小文件用 256KB，分出多个进度点
  2. douyin._on_progress：total<=0 时也报 downloaded_size（不再 return）
  3. queue.js：有活跃任务时 500ms 轮询（2s 会跳过短视频的中间进度）
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
QUEUE = (STATIC / "js" / "queue.js").read_text(encoding="utf-8")
from tests._pkg_src import package_source
from downloadkit import douyin as _douyin_pkg
DOUYIN = package_source(_douyin_pkg)
BROWSER = (ROOT / "downloadkit" / "douyin_browser" / "_browser.py").read_text(encoding="utf-8")


def test_chunk_size_adaptive():
    from downloadkit.douyin_browser import (
        chunk_size_for, DEFAULT_CHUNK_SIZE, SMALL_FILE_CHUNK_SIZE,
    )
    # 短视频（1.2MB）用小块 → 约 5 个进度点
    assert chunk_size_for(1206268) == SMALL_FILE_CHUNK_SIZE
    assert chunk_size_for(4 * 1024 * 1024) == SMALL_FILE_CHUNK_SIZE
    # 大文件维持默认，不增加请求数（风控）
    assert chunk_size_for(86 * 1024 * 1024) == DEFAULT_CHUNK_SIZE
    assert chunk_size_for(0) == DEFAULT_CHUNK_SIZE


def test_download_once_uses_adaptive_chunk():
    body = BROWSER.split("async def _download_once(")[1].split("async def ")[0]
    assert "chunk_size_for(item.size, self.chunk_size)" in body
    assert "start + chunk_size - 1" in body


def test_douyin_reports_bytes_when_total_unknown():
    body = DOUYIN.split("def _on_progress(done: int, total: int):")[1].split("\n\n")[0]
    # total<=0 时不再提前 return；ratio 兜底 0.0
    seg = body.split("ratio =")[1] if "ratio =" in body else ""
    assert "total > 0 else 0.0" in body or "if total > 0" in body
    assert "update_progress(task_id, ratio, done, total)" in body


def test_frontend_dense_polling_when_active():
    assert "_queueHadActive" in QUEUE
    assert "setInterval(tick, _queueHadActive ? 500 : 2000)" in QUEUE
    assert "return data;  // 供自适应轮询判断是否有活跃任务" in QUEUE


def test_status_text_is_honest():
    # 无数据时显示「解析链接中…」说明在做什么，不是含糊的「准备中」
    assert "解析链接中" in QUEUE
    assert "准备中" not in QUEUE
    assert "task.downloaded_size > 0 ? '已下 '" in QUEUE
