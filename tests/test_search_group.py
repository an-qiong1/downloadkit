"""第三批：搜索结果跨平台合并去重（2026-10-19）

原先 `search_all` 用 `(title.lower(), artist.lower())` 精确匹配去重，
所以「稻香」与「稻香 」（全角空格）、「周杰伦」与「周杰伦/Jay Chou」
都算不同条目；同一首歌在几个平台各出现一次，用户看到一串长得差不多的卡片。

合并的**红线**：绝不能把「同名不同版本」并成一条 ——
稻香 / 稻香 (Live) / 稻香 (伴奏) 是三首不同的东西，硬合并会让用户下错歌。
时长是兜底判据：标题歌手都相同但时长差 >8 秒，基本可确定不是同一录音。
"""

import re
from pathlib import Path

from downloadkit.platforms.base import SongInfo
from downloadkit.search_group import (
    DURATION_TOLERANCE_SEC,
    artist_set,
    group_songs,
    has_version_marker,
    normalize_text,
    primary_artist,
    same_recording,
)

ROOT = Path(__file__).resolve().parent.parent
# 搜索 API 已拆到 downloadkit/routes/music.py
SERVER = (ROOT / "downloadkit" / "routes" / "music.py").read_text(encoding="utf-8")
SEARCHER = (ROOT / "downloadkit" / "searcher.py").read_text(encoding="utf-8")
MUSIC_JS = (ROOT / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
CSS = (ROOT / "downloadkit" / "static" / "css" / "main.css").read_text(encoding="utf-8")


def _song(title, artist, duration=200, platform="netease", song_id="1"):
    return SongInfo(title=title, artist=artist, duration=duration,
                    platform=platform, song_id=song_id)


# ---------------- 归一化 ----------------

def test_normalize_handles_fullwidth_and_spaces():
    assert normalize_text("稻　香") == normalize_text("稻香") == "稻香"
    assert normalize_text("  晴天  ") == "晴天"
    # 全角字母 → 半角
    assert normalize_text("Ｈｅｌｌｏ") == "hello"


def test_normalize_strips_only_safe_noise():
    """能剥的：feat. / 影视剧后缀 / 音质标记；不能剥的：Live / 伴奏"""
    assert normalize_text("晴天 feat. 某人") == normalize_text("晴天")
    assert normalize_text("晴天 (电视剧《XX》片尾曲)") == normalize_text("晴天")
    assert normalize_text("晴天 (高音质)") == normalize_text("晴天")

    # Live 不能被剥掉 —— 剥了就会和录音室版合并
    assert normalize_text("晴天 (Live)") != normalize_text("晴天")
    assert normalize_text("晴天 (伴奏)") != normalize_text("晴天")


def test_version_marker_detection():
    for marked in ("晴天 (Live)", "晴天 现场版", "晴天 (伴奏)",
                   "晴天 (Remix)", "晴天 (DJ版)", "晴天 (女声版)"):
        assert has_version_marker(marked), f"{marked} 应判为另一个版本"
    for plain in ("晴天", "晴天 (电视剧片尾曲)", "晴天 feat. 某人"):
        assert not has_version_marker(plain), f"{plain} 不该判为另一个版本"


def test_artist_helpers():
    assert primary_artist("周杰伦/Jay Chou") == "周杰伦"
    assert primary_artist("周杰伦、方文山") == "周杰伦"
    assert "周杰伦" in artist_set("周杰伦/Jay Chou")
    # normalize_text 会去掉所有空白，所以是 "jaychou" 而非 "jay chou"
    assert "jaychou" in artist_set("周杰伦/Jay Chou")


# ---------------- 同一录音判定 ----------------

def test_same_recording_merges_cross_platform_variants():
    a = _song("稻香", "周杰伦", 223, "netease")
    b = _song("稻香", "周杰伦/Jay Chou", 225, "qqmusic")
    assert same_recording(a, b), "同一首歌的多歌手写法应合并"

    c = _song("稻　香", "周杰伦", 223, "kugou")
    assert same_recording(a, c), "全角空格差异应合并"


def test_same_recording_rejects_different_versions():
    """这是合并功能的红线：不同版本绝不能并"""
    studio = _song("稻香", "周杰伦", 223)
    live = _song("稻香 (Live)", "周杰伦", 240)
    inst = _song("稻香 (伴奏)", "周杰伦", 223)
    assert not same_recording(studio, live), "Live 被错并进录音室版"
    assert not same_recording(studio, inst), "伴奏被错并进人声版"


def test_same_recording_rejects_duration_mismatch():
    """标题歌手都一样但时长差太多 → 不同录音（现场/剪辑/加速版）"""
    a = _song("晴天", "周杰伦", 269)
    b = _song("晴天", "周杰伦", 210)
    assert not same_recording(a, b)


def test_duration_tolerance_is_small_but_not_zero():
    """容差要能吸收平台间 1-3 秒差异，又不能大到把不同版本并进来"""
    assert 3 <= DURATION_TOLERANCE_SEC <= 10, DURATION_TOLERANCE_SEC
    a = _song("晴天", "周杰伦", 269)
    b = _song("晴天", "周杰伦", 271)
    assert same_recording(a, b)


def test_same_recording_handles_missing_artist_or_duration():
    """平台偶尔不返回歌手/时长，不能因此拒绝合并"""
    a = _song("稻香", "周杰伦", 223)
    b = _song("稻香", "", 223)
    assert same_recording(a, b)
    c = _song("稻香", "周杰伦", 0)
    assert same_recording(a, c)


# ---------------- 分组 ----------------

def test_group_songs_merges_and_preserves_order():
    songs = [
        _song("晴天", "周杰伦", 269, "netease", "n1"),
        _song("稻香", "周杰伦", 223, "netease", "n2"),
        _song("晴天", "周杰伦/Jay Chou", 270, "qqmusic", "q1"),
        _song("稻香 (Live)", "周杰伦", 240, "qqmusic", "q2"),
    ]
    groups = group_songs(songs)
    assert len(groups) == 3, [g.primary.title for g in groups]
    # 首条位置决定组的位置：晴天在前、稻香在后、Live 单独一组
    assert [g.primary.title for g in groups] == ["晴天", "稻香", "稻香 (Live)"]
    assert len(groups[0].songs) == 2, "跨平台同曲没合并"
    assert groups[0].platforms == ["netease", "qqmusic"]
    assert len(groups[2].songs) == 1, "Live 被错误合并"


def test_group_does_not_chain_merge():
    """A≈B、B≈C 但 A≉C 时不能全并成一组（只与组代表比较）"""
    a = _song("歌", "甲", 200, "p1")
    b = _song("歌", "甲", 205, "p2")   # 与 a 差 5s，可合并
    c = _song("歌", "甲", 212, "p3")   # 与 b 差 7s（可合并），与 a 差 12s（不可）
    groups = group_songs([a, b, c])
    # a 与 c 相差 12s > 容差 8s，c 不应并进 a 的组
    assert all(len(g.songs) <= 2 for g in groups), \
        [len(g.songs) for g in groups]


def test_group_as_dict_exposes_all_sources():
    a = _song("晴天", "周杰伦", 269, "netease", "n1")
    b = _song("晴天", "周杰伦", 270, "qqmusic", "q1")
    d = group_songs([a, b])[0].as_dict()
    # 首条字段保持原样（老前端还能用）
    assert d["title"] == "晴天"
    assert d["platform"] == "netease"
    assert d["song_id"] == "n1"
    # 新增：全部来源
    assert len(d["sources"]) == 2
    assert d["platforms"] == ["netease", "qqmusic"]


# ---------------- 接线 ----------------

def test_search_api_returns_groups():
    assert "search_grouped" in SERVER, "API 没走分组"
    body = SERVER.split("async def api_search")[1].split("@router.")[0]
    assert "as_dict()" in body
    assert "group_count" in body, "没返回合并后数量，排查「怎么少了几条」没依据"


def test_search_api_count_limits_final_result():
    """count 必须约束**最终返回条数**，不能变成「每平台条数」

    2026-10-20 e2e 实测抓到的回归：合并改造后 limit 直接透传给
    search_grouped（= 每平台各搜 limit 条），count=1 时 3 个平台
    凑出 2 组返回 —— 老调用方约定的是「最多 count 条」。
    修法：分组之后按 count 截断。
    """
    body = SERVER.split("async def api_search")[1].split("@router.")[0]
    assert "groups[:limit]" in body, \
        "没在分组后按 count 截断，最终条数会超出调用方预期"


def test_search_all_shape_unchanged_for_cli():
    """search_all 仍返回扁平 SongInfo 列表 —— CLI 与老调用方依赖它"""
    assert "async def search_all" in SEARCHER
    body = SEARCHER.split("async def search_all")[1].split("async def ")[0]
    # 注释里也会提到 group_songs（解释「为什么这里不合并」），剥掉注释再断言
    code = re.sub(r"#[^\n]*", "", body)
    assert "return all_songs" in code
    assert "group_songs(" not in code, "search_all 不该真的做分组（会改变返回类型）"


def test_frontend_shows_multi_platform_hint():
    # 2026-12-21：类名 song-plats 改为 song-plat（平台胶囊，语义更准），断言同步
    assert "song-plat" in MUSIC_JS, "前端没展示平台来源"
    assert "src-btn" in MUSIC_JS, "多源时没有「N 源」入口"
    assert ".song-plat" in CSS and ".src-btn" in CSS, "缺对应样式"


def test_src_badge_counts_platforms_not_raw_source_rows():
    """真机回归：周杰伦《晴天》组里是两条 QQ音乐 来源，卡片却写「2 源」，
    弹窗还写「在 2 个平台都有」并列出两条一模一样的 QQ音乐。
    入口和文案必须按去重后的平台数；单平台重复条目不显示换源入口。
    """
    assert "sources.length + ' 个平台都有" not in MUSIC_JS
    assert "var srcBtn = platList.length > 1" in MUSIC_JS
    assert "+ platList.length + ' 源</button>'" in MUSIC_JS


def test_source_picker_is_interactive_and_downloads_chosen_platform():
    """真机回归：旧「换源」只是 uiConfirm 文本弹窗，写着「点选其它源立即用它下载」，
    实际只有一个取消/默认源按钮，用户根本无法选其它平台。
    新实现必须真的为每个平台建可点选项，并用所选来源的 platform/song_id 发起下载。
    """
    body = MUSIC_JS.split("function showSourcePicker(song)")[1].split("function fmtDuration")[0]
    assert "uiConfirm(" not in body, "换源不能再退化成纯文字确认框"
    assert "seenPlatform[src.platform]" in body, "同一平台的重复条目要去重"
    assert "if (choices.length <= 1) return;" in body
    assert "opt.className = 'source-option'" in body
    assert "opt.dataset.platform = src.platform" in body
    assert "opt.dataset.songId = src.song_id" in body
    assert "opt.addEventListener('click', function() { close(src); })" in body
    assert "handleDownload(btn, picked)" in body
    # 下载请求真的使用选中来源，而不是仍写死卡片首条平台/song_id
    assert "platform: source ? source.platform : btn.dataset.platform" in MUSIC_JS
    assert "song_id: source ? source.song_id : id" in MUSIC_JS
    assert ".source-option" in CSS and ".source-picker-list" in CSS


def test_source_picker_has_keyboard_and_backdrop_close():
    body = MUSIC_JS.split("function showSourcePicker(song)")[1].split("function fmtDuration")[0]
    assert "e.key === 'Escape'" in body
    assert "e.key === 'Tab'" in body
    assert "e.target === mask" in body
    assert "document.removeEventListener('keydown', onKey, true)" in body
