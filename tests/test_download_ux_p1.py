"""第一批下载体验优化（2026-10-19）

三件事，都是「数据/逻辑已经在，但没被正确用起来」的类型：

1. **搜索排序反了** —— `search_all` 把平台优先级当第一关键字，
   匹配度成了平台内的次级排序。搜「稻香」时 QQ 音乐里匹配度 0 的
   结果排在网易云完美匹配前面，只因为 qqmusic 的编号是 0。

2. **音乐下载进度条恒为 0** —— `_stream_download` 把 `progress=0.0`
   写死，前端 `task.progress * 100` 算宽度 → 空条，ETA 永远 `--`。
   视频走 yt-dlp 有真实进度，对比之下特别像 bug。

3. **歌单批任务看不到哪首失败** —— 后端 `songs` 里每首都有终态，
   前端只读总数，368 首跑完只知道「失败 5」不知道是哪 5 首。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEARCHER = (ROOT / "downloadkit" / "searcher.py").read_text(encoding="utf-8")
DOWNLOADER = (ROOT / "downloadkit" / "downloader.py").read_text(encoding="utf-8")
MUSIC_JS = (ROOT / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
QUEUE_JS = (ROOT / "downloadkit" / "static" / "js" / "queue.js").read_text(encoding="utf-8")
CSS = (ROOT / "downloadkit" / "static" / "css" / "main.css").read_text(encoding="utf-8")


# ---------------- 1. 搜索排序 ----------------

def test_match_score_is_primary_sort_key():
    """匹配度必须是第一排序键，平台优先级降为次级

    断言的是 sort key 元组里 `-_match_score` 出现在 `PLATFORM_PRIORITY` 之前。
    注意 sort( 之后要连括号一起截，否则会在 lambda 里的第一个 ")" 处截断。
    """
    body = SEARCHER.split("all_songs.sort(")[1]
    body = body[:body.find("\n\n")] if "\n\n" in body else body
    score_pos = body.find("_match_score")
    plat_pos = body.find("PLATFORM_PRIORITY")
    assert score_pos != -1, "排序里没有匹配度"
    assert plat_pos != -1, "排序里没有平台优先级"
    assert score_pos < plat_pos, (
        "平台优先级仍排在匹配度前面 —— 搜「稻香」时 QQ 音乐里无关结果"
        "会跑到网易云完美匹配前面"
    )


def test_match_score_ranks_exact_match_highest():
    """匹配度函数的语义没被改坏：完全等于 > 包含 > 歌手命中 > 部分命中"""
    from downloadkit.searcher import _match_score

    exact = _match_score("稻香", "稻香", "周杰伦")
    contains = _match_score("稻香", "稻香 (Live)", "周杰伦")
    artist = _match_score("周杰伦", "稻香", "周杰伦")
    none = _match_score("稻香", "晴天", "周杰伦")
    assert exact > contains > 0
    assert artist > 0
    assert none == 0
    assert exact >= 100


# ---------------- 2. 音乐下载进度条 ----------------

def test_stream_download_computes_real_progress():
    """_stream_download 必须按 content-length 算百分比，不能再写死 0.0"""
    body = DOWNLOADER.split("async def _stream_download")[1].split("\nasync def ")[0]
    code = re.sub(r"#[^\n]*", "", body)

    assert "content-length" in code.lower(), "没读 Content-Length，无法算百分比"
    assert "progress=0.0" not in code, "progress 还是写死的 0.0"
    assert "update_progress" in code

    # 必须同时传 file_size，否则前端 ETA 仍算不出来。
    # 截取范围不能按 ")" 切（progress=min(pct, 0.999) 里就有括号），
    # 按 update_progress( 之后的整段到下一行调用结束。
    call = code.split("download_queue.update_progress(")[1].split("\n")[0:6]
    joined = "\n".join(call)
    assert "file_size" in joined, "没传 file_size，ETA 永远是 --"
    assert "total_bytes" in joined, "file_size 不是按 content-length 算的总量"


def test_progress_keeps_room_for_completed_state():
    """进度封顶要小于 1.0，否则下载中就已经显示 100%"""
    body = DOWNLOADER.split("async def _stream_download")[1].split("\nasync def ")[0]
    assert re.search(r"min\(\s*pct\s*,\s*0\.99", body), \
        "进度没有封顶在 1.0 以下，下载中就会显示 100%"


def test_queue_ui_handles_unknown_total_size():
    """总大小未知时不显示 0%，改成显示已下载体积 + 呼吸条"""
    assert "unknownSize" in QUEUE_JS, "前端没处理「总大小未知」"
    assert "pulseBar" in QUEUE_JS, "未知大小时没有流动占位条"
    assert "@keyframes pulseBar" in CSS, "main.css 缺 pulseBar 动画"


# ---------------- 3. 歌单每首状态 ----------------

def test_playlist_rows_carry_index_for_state_writeback():
    """预览行必须带 data-idx，否则无法把后端 songs{idx} 映射回行"""
    assert 'data-idx="' in MUSIC_JS, "歌单行没有 data-idx"
    assert "pl-song-state" in MUSIC_JS, "歌单行没有状态点"


def test_batch_download_no_longer_hides_preview():
    """批下载期间不能关掉预览 —— 关了就看不到每首状态"""
    body = MUSIC_JS.split("function downloadPlaylistBatch")[1].split("\n  function ")[0]
    # 只禁止关「歌单预览」本身；#pl-batch-progress 在失败分支里该关还是要关
    assert "preview.classList.remove('show')" not in body, \
        "downloadPlaylistBatch 还在关预览，每首状态没地方显示"
    assert "preview.classList.add('show')" in body, "没把预览保持打开"
    assert "resetPlaylistStates()" in body, "开始前没重置状态"


def test_poll_applies_per_song_states():
    """每轮轮询都要把 songs 的终态刷到预览行"""
    body = MUSIC_JS.split("function pollBatchProgress")[1].split("\n  function ")[0]
    assert "applySongStates(info)" in body, "轮询没回写每首状态"


def test_song_state_mapping_covers_all_backend_statuses():
    """后端会给出的终态都要有中文文案，否则状态点 title 是英文"""
    mapping = MUSIC_JS.split("var PL_STATE_TEXT = {")[1].split("}")[0]
    for state in ("pending", "downloading", "completed", "failed",
                  "cancelled", "paused"):
        assert f"{state}:" in mapping, f"状态 {state} 没有文案"


def test_failed_rows_are_visually_marked():
    """失败行要有独立样式，而不是只靠一个 7px 圆点"""
    for cls in (".pl-song-state", ".pl-song-failed", ".pl-song-done"):
        assert cls in CSS, f"main.css 缺 {cls}"
    assert re.search(r'\.pl-song-state\[data-state="failed"\]', CSS), \
        "失败状态点没有颜色规则"
