"""匹配原语单元测试 —— platforms/matching.py

2026-10-24 新增。这些判据是四个下载源共用���地基，回归价值很高：
每个用例背后都是一次真实联网实测里踩到的坑。

背景（2026-10-24 联网实测，12 首 × 4 源 = 48 次）：
    loose 匹配 47/48 但下错歌（伴奏 / DJ 版 / 3D 环绕版）
    strict 匹配 15/48 且大量全军覆没
重构后用「分级候选」取代二元 strict/loose，本文件钉死判定规则。
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.platforms.matching import (
    TIER_ARTIST,
    TIER_EXACT,
    TIER_TITLE,
    assess,
    clean_text,
    has_deriv_marker,
    normalize_title,
    pick_best,
    split_title_artist,
    verify_recording,
)


class TestNormalizeTitle:
    """标题归一化。"""

    def test_plain(self):
        assert normalize_title("晴天") == "晴天"

    def test_strips_punctuation_and_space(self):
        assert normalize_title("稻 香") == normalize_title("稻香")

    def test_keeps_version_paren(self):
        """版本括号必须保留 —— 剥掉会让「晴天 (KTV版伴奏)」==「晴天」，
        版本污染就此绕过标题判据（2026-10-24 实测的真实 bug）。"""
        assert normalize_title("晴天 (KTV版伴奏)") != normalize_title("晴天")
        assert "ktv版伴奏" in normalize_title("晴天 (KTV版伴奏)")

    def test_cleans_html_entities(self):
        assert normalize_title("稻香&nbsp;(完整版)") .startswith("稻香")
        assert "nbsp" not in normalize_title("稻香&nbsp;(完整版)")

    def test_unescapes_backslash_u(self):
        assert "周杰伦" in normalize_title("周杰伦\\u0026林俊杰")


class TestDerivMarker:
    """版本/衍生标记识别。"""

    @pytest.mark.parametrize("name", [
        "晴天 (KTV版伴奏)",
        "晴天 (DJ 阿若版)",
        "晴天 (Live)",
        "稻香 (搞笑版)",
        "默 (DJ尼保版)",
        "告白气球 (DJ顾子康、DJ苏可可版)",
        "晴天 (3D环绕版)",
        "稻香 (完整版|DJ Ray版)",
        "晴天 DJ版",
        "稻香 (片段)",
        "七里香 (2024嘉年华世界巡回演唱会福州站)",
        "青花瓷 (Single Version)",
    ])
    def test_detects(self, name):
        assert has_deriv_marker(name) is True, f"未识别出版本标记: {name!r}"

    @pytest.mark.parametrize("name", [
        "晴天", "青花瓷", "稻香", "夜曲",
        "夜曲 (mp3.2)", "因为爱情", "海阔天空",
    ])
    def test_plain_has_no_marker(self, name):
        assert has_deriv_marker(name) is False, f"误报版本标记: {name!r}"

    def test_dj_followed_by_chinese(self):
        """「dj」后直接接中文时 \\b 边界失效，必须仍能识别。

        Python 的 \\w 包含中文，「dj尼」之间没有词边界 —— 用 \\bdj\\b
        会漏判，导致 DJ 版混进结果。
        """
        assert has_deriv_marker("默 (DJ尼保版)") is True
        assert has_deriv_marker("告白气球 (DJ顾子康)") is True


class TestAssess:
    """候选可信度判定。"""

    def test_exact(self):
        tier, _ = assess("晴天", "周杰伦", "晴天", "周杰伦")
        assert tier == TIER_EXACT

    def test_exact_with_artist_alias(self):
        """歌手用「&」/「/」分隔或带空格都算对得上。"""
        assert assess("青花瓷", "周杰伦", "青花瓷", "周杰伦&那英")[0] == TIER_EXACT
        assert assess("夜曲", "周杰伦", "夜曲", "周杰伦_")[0] == TIER_EXACT
        assert assess("因为爱情", "周杰伦/那英", "因为爱情", "周杰伦 / 那英")[0] == TIER_EXACT

    @pytest.mark.parametrize("cand", [
        "晴天 (KTV版伴奏)", "晴天 (DJ 阿若版)", "晴天 (Live)",
        "稻香 (搞笑版)", "晴天 (3D环绕版)",
    ])
    def test_deriv_version_rejected(self, cand):
        """目标没带版本标记、候选带了 → 一票否决。"""
        tier, note = assess("晴天" if "晴天" in cand else "稻香", "周杰伦", cand, "周杰伦")
        assert tier == -1, f"版本污染未被拦截: {cand!r} -> {tier} ({note})"

    def test_artist_mismatch_is_title_tier(self):
        tier, _ = assess("晴天", "周杰伦", "晴天", "金布袋")
        assert tier == TIER_TITLE

    def test_missing_artist_is_not_exact(self):
        """候选没写歌手 → 歌手未知，不能当成完全匹配。"""
        tier, _ = assess("晴天", "周杰伦", "晴天", "")
        assert tier == TIER_TITLE

    def test_target_has_marker_candidate_plain(self):
        """目标自己带版本标记、候选不带 → 降级接受（歌手对得上）。"""
        tier, _ = assess("晴天 (Live)", "周杰伦", "晴天", "周杰伦")
        assert tier == TIER_ARTIST

    def test_target_and_candidate_same_marker(self):
        tier, _ = assess("晴天 (Live)", "周杰伦", "晴天 (Live)", "周杰伦")
        assert tier == TIER_EXACT


class TestSplitTitleArtist:
    """「歌名 - 歌手」/「歌手 - 歌名」双向拆分。"""

    def test_song_artist(self):
        assert split_title_artist("晴天 - 周杰伦") == ("晴天", "周杰伦")

    def test_artist_song(self):
        """酷狗的 FileName 是这个顺序。"""
        assert split_title_artist("周杰伦 - 晴天") == ("周杰伦", "晴天")

    def test_no_separator(self):
        assert split_title_artist("晴天") == ("晴天", "")

    def test_keeps_version_tail(self):
        head, tail = split_title_artist("周杰伦 - 晴天 (Live)")
        assert head == "周杰伦"
        assert "Live" in tail


class TestPickBest:
    """分级择优。"""

    def _cands(self):
        return [
            ("伴奏", "晴天 (KTV版伴奏)", "周杰伦"),
            ("原唱", "晴天", "周杰伦"),
            ("别人", "晴天", "金布袋"),
        ]

    def test_picks_exact_over_others(self):
        best = pick_best("晴天", "周杰伦", self._cands(),
                         allow_tiers=(TIER_EXACT,))
        assert best is not None
        assert best.item == "原唱"

    def test_returns_none_when_no_allowed_tier(self):
        cands = [("伴奏", "晴天 (KTV版伴奏)", "周杰伦")]
        assert pick_best("晴天", "周杰伦", cands, allow_tiers=(TIER_EXACT,)) is None

    def test_tier_ordering(self):
        """完全匹配优先于标题匹配。"""
        cands = [("别人", "晴天", "金布袋"), ("原唱", "晴天", "周杰伦")]
        best = pick_best("晴天", "周杰伦", cands, allow_tiers=(TIER_EXACT, TIER_TITLE))
        assert best.item == "原唱"
        assert best.tier == TIER_EXACT


class TestCleanText:
    def test_empty(self):
        assert clean_text("") == ""
        assert clean_text(None) == ""

    def test_entities(self):
        assert "&nbsp;" not in clean_text("稻香&nbsp;(完整版)")
        assert "完整版" in clean_text("稻香&nbsp;(完整版)")

    def test_backslash_removed(self):
        assert "\\" not in clean_text("周杰伦\\u0026林俊杰")


class TestVerifyRecording:
    """录音版本一致性硬校验（专辑 + 版本标记 + 时长综合判定）。

    背景（2026-10-24 联网实测）：四个源下载时安全区问题在不同版本上 ——
    live/伴奏/翻唱/DJ 版会混进结果。verify_recording 把专辑、版本标记集合、
    时长三者合一，只有当元数据全一致才算 metadata_match（可自动放行），
    证据不足时返回 needs_confirmation（绝不自动替换）。
    """

    def test_identical_recording(self):
        """同一录音的两个跨平台副本（QQ/网易云都返回相同元数据）。"""
        v = verify_recording(
            "晴天", "周杰伦", "叶惠美", 269000,
            "晴天", "周杰伦", "叶惠美", 269000,
        )
        assert v.match is True
        assert v.auto_eligible is True
        assert v.reasons == []

    def test_dj_version_rejected(self):
        """目标无版本标记、候选是 DJ 版 → 不同录音。"""
        v = verify_recording(
            "晴天", "周杰伦", "叶惠美", 269000,
            "晴天 (DJ版)", "DJ阿罗", "", 118047,
        )
        assert v.status == "different_recording"
        assert v.auto_eligible is False

    def test_live_version_rejected(self):
        v = verify_recording(
            "晴天", "周杰伦", "叶惠美", 269000,
            "晴天 (Live)", "周杰伦", "2004无与伦比演唱会", 320000,
        )
        assert v.status == "different_recording"
        assert v.auto_eligible is False

    def test_duration_huge_delta_rejected(self):
        """同标题同歌手但时长差 92s（现场剪辑）→ 不同。"""
        v = verify_recording(
            "海阔天空", "Beyond", "乐与怒", 320000,
            "海阔天空", "Beyond", "乐与怒", 228100,
        )
        assert v.status == "different_recording"
        assert "duration_differs" in v.reasons

    def test_duration_within_tolerance_match(self):
        """同一录音的跨平台时长差几十毫秒 → match。"""
        v = verify_recording(
            "晴天", "周杰伦", "叶惠美", 269000,
            "晴天", "周杰伦", "叶惠美", 269081,
        )
        assert v.match is True
        assert v.duration_delta_ms == 81

    def test_missing_metadata_confirmation(self):
        """候选缺专辑/时长 → 证据不足，不能自动放行。"""
        v = verify_recording(
            "晴天", "周杰伦", "叶惠美", 269000,
            "晴天", "周杰伦", "", 0,
        )
        assert v.status == "needs_confirmation"
        assert v.auto_eligible is False

    def test_album_conflict_not_auto(self):
        """歌手/标题/时长都对但专辑对不上（可能是精选集/再版收录同款录音）
        → 不能自动放行，需要人工确认。"""
        v = verify_recording(
            "晴天", "周杰伦", "叶惠美", 269000,
            "晴天", "周杰伦", "周杰伦精选集", 269000,
        )
        assert v.status == "needs_confirmation"
        assert v.auto_eligible is False
        assert "album_differs_or_missing" in v.reasons

    def test_title_differs_rejected(self):
        v = verify_recording(
            "晴天", "周杰伦", "叶惠美", 269000,
            "晴天伴奏", "周杰伦", "叶惠美", 269000,
        )
        assert v.status == "different_recording"
        assert "title_differs" in v.reasons
