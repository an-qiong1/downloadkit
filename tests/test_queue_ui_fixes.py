"""队列 UI 修复回归（体验反馈三件事）：

  1. 操作按钮曾显示成两个空心圆 —— lucide.createIcons 被误传 {nodes}
     （该 API 只认 {icons}），且动态行在片段未挂载时扫不到。修复：
     去掉 nodes 参数 + 挂载后统一 createIcons。
  2. 标题曾只显示「douyin - https://...」URL 占位 —— 真实名在 filename。
     修复：完成态优先 filename 去扩展名，下载中用 URL 末段兜底。
  3. 进度曾只有 0%/100% —— 总大小未知或还没收到首帧时别显示假 0%，
     有字节显示「已下 XX」，无字节显示「准备中」；抖音 total<=0 时
     后端也要报 downloaded_size 而非直接 return。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
QUEUE = (STATIC / "js" / "queue.js").read_text(encoding="utf-8")
from tests._pkg_src import package_source
from downloadkit import douyin as _douyin_pkg
DOUYIN = package_source(_douyin_pkg)


def test_lucide_createicons_no_nodes_param():
    """createIcons 不能传 nodes（该参数不被支持，图标变空心圆）；
    挂载后必须重新渲染，且 PF1 起一律收窄到 root 容器（不许全文档裸调）"""
    assert "lucide.createIcons({ nodes:" not in QUEUE, "仍在传无效的 nodes 参数"
    assert "lucide.createIcons()" not in QUEUE, "还有全文档裸调 createIcons（PF1 回归）"
    # 挂载后再渲染一次（片段未挂载时扫不到动态插入的 <i>）
    assert "listEl.appendChild(frag)" in QUEUE
    after = QUEUE.split("listEl.appendChild(frag)")[1].split("\n")[0:8]
    assert any("createIcons({ root: listEl })" in line for line in after), \
        "挂载后没有重新渲染图标，按钮会是空心圆"


def test_status_icon_rebuilds_inner_html():
    """换状态图标要重建 <i>（旧 <i> 被 svg 替换后引用失效）"""
    assert "row.icon.innerHTML = '<i data-lucide=" in QUEUE


def test_title_prefers_filename_then_url_segment():
    """标题不用 URL 占位，优先 filename 去扩展名"""
    body = QUEUE.split("// 标题：视频任务 title 常是")[1].split("if (row.sig.title")[0]
    assert "task.filename" in body, "没有用 filename"
    assert "replace(/\\.[^.]+$/, '')" in body, "filename 没去扩展名"
    assert "new URL(" in body and "pathname.split" in body, "没有用 URL 末段兜底"


def test_progress_no_fake_zero():
    """总大小未知/无首帧时不显示 0%，改显示体积或准备中"""
    assert "解析链接中" in QUEUE, "完全没数据时没有友好文案"
    assert "已下 '" in QUEUE and "fmtSize(task.downloaded_size)" in QUEUE
    assert "unknownSize = !isDone && (task.progress === 0 || !task.file_size)" in QUEUE


def test_douyin_reports_size_when_total_unknown():
    """抖音 total<=0 时也要上报已下字节，不再直接 return"""
    body = DOUYIN.split("def _on_progress(done: int, total: int):")[1].split("\n\n")[0]
    assert "if total <= 0:" not in body or "return" not in body.split("if total <= 0:")[1][:30], \
        "total<=0 时仍直接 return，前端永远 0%"
    assert "update_progress(task_id, ratio, done, total)" in body
