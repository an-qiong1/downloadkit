"""音乐搜索结果匹配工具 —— 各下载源共用的校验原语。

**为什么单独成模块（2026-10-24）**

原先这些函数住在 `platforms/kuwo.py` 里，其余三个源（gequbao / kugou /
soda）在函数体内部 `from .kuwo import ...` 借��。问题有三：

1. **依赖方向反了**。一个通用匹配原语住在某个具体平台的模块里，
   读代码的人要翻到 kuwo 才能找到它的语义；kuwo 一旦重构签名，
   三个源一起炸。
2. **每源各写一套 strict 判定**，四份 `_find_xxx_strict` 的判据已经
   开始漂移（kugou 忘了处理「歌手 - 歌名」格式，结果 12/12 全灭）。
3. **没有地方沉淀"降级策略"**。strict 太严会全军覆没，太松会下错歌，
   正确做法是"多级候选 + 按可信度排序"，这个策略应该只有一份。

**核心策略：分级候选，而不是二元 strict/loose**

2026-10-24 实测（12 首 × 4 源 = 48 次）：

    源          loose命中      strict命中      strict损失
    gequbao    11/12         9/12         损失 3
    kuwo       12/12         2/12         损失 10
    kugou      12/12         0/12         损失 12
    soda       12/12         4/12         损失 8
    合计: loose 47/48  strict 15/48  丢失 32 次命中

二选一都不行：strict 全灭，loose 下错歌（kuwo loose 命中「晴天(KTV版伴奏)」
—— 伴奏；kugou loose 命中「周杰伦 - 稻香 (3D环绕版)」—— 环绕版）。

正确做法是**收集所有候选并按可信度分层**，由调用方按顺序尝试：

    等级 0（完全可信）：标题归一后相等 + 无多余版本标记 + 歌手对得上
    等级 1（标题可信）：标题相等 + 无多余版本标记（歌手可能写错/缺失）
    等级 2（歌手可信）：标题相等 + 歌手对得上（允许目标自身带版本标记）
    等级 3（宽松）：标题包含关系

调用方通常取等级 0，若无则降级取等级 1/2，并在日志里记下"降级命中"，
让"下到的可能不是原版"这件事在日志与界面上可见 —— 而不是静默放行。
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

# 版本/衍生标记：结果标题里出现这些而目标没有的，一律不当作同一首。
# （2026-10-24 实测：搜「改变自己 王力宏」前 8 条是串烧/Live/翻唱，
#  搜「默 那英」前几条是钢琴版伴奏/降调版伴奏/DJ版 —— 污染在**标题**里，
#  而酷我返回的 originalsongtype 恒为 0，不能用作原唱标记。）
_DERIV_RE = re.compile(
    r"cover\s*[:：]|翻唱|翻奏|伴奏|纯音乐|纯古琴|钢琴版|古筝版|二胡|口琴|八音盒|"
    r"降调|升调|变速|加速|慢摇|sped\s*up|\d[.,]?\dx\b|dj\s*版|dj版|"
    # 「dj 后面直接接中文」实测很常见（dj尼保版 / dj顾子康、dj苏可可版）。
    # `\bdj\b` 在这里失效 —— Python 的 \w 包含中文字符，「dj尼」之间
    # **没有**词边界，于是 has_deriv_marker('默 (DJ尼保版)') 返回 False，
    # DJ 版就此绕过版本标记检查混进结果。
    # 改用「 dj 前后都不是拉丁字母」来判定，中文/括号/结尾都算边界。
    r"(?<![a-z])dj(?![a-z])|"
    r"remix|mix\b|"
    r"live|现场|演唱会|清唱|铃声|彩铃|片段|preview|试听|mashup|串烧|"
    r"戏腔版|女声版|男声版|甜妹版|说唱版|电音|氛围版|抖音版|"
    r"搞笑版|搞笑|完整版|原版|原唱|抖音热歌|抖音热曲|车载|环绕版|烟嗓版|烟嗓|"
    r"改编|修改|remaster|acoustic|instrumental|karaoke|official|"
    r"吉他弹唱|弹唱|演绎|重现|重制|remix版|加速版|慢速版|"
    r"single\s*version|album\s*version|radio\s*edit|extended|"
    r"伴奏版|人声|纯人声|鼓版|钢琴伴奏|吉他伴奏|"
    # 改编风格后缀（实测：酷狗「改变自己 (欢乐歌谣)」是改编版，
    # 歌手栏写的是「王力宏、金志文、白雪、千金组合」—— 群星合唱版）
    r"歌谣|欢快|快乐|摇滚版|民谣版|爵士版|古典版|电子版|嘻哈|说唱|"
    r"儿童|卡通|广场舞|老年|DJ版|慢摇版|伤感版|深情版|搞笑|影视版|"
    r"游戏版|主播|电台|嗓子|烟嗓|气泡音|御姐|萝莉|少年音|空灵",
    re.I)
_VERSION_PAREN_RE = re.compile(r"[（(【\[]([^（()）【】]*?)[）)】\]]")

# 「歌手 - 歌名」格式（酷狗的 FileName 就是这个格式）。
# 搜索结果里两边顺序不固定，必须同时按两种切法试。
_SPLIT_DASH_RE = re.compile(r"\s+[-–—]\s+|\s+[-–—]\s*")


def clean_text(s: str) -> str:
    """清掉搜索结果里夹带的 HTML 实体与转义反斜杠。

    实测原始值形如 `稻香&nbsp;(完整版|DJ&nbsp;Ray版)`、`周杰伦\\u0026林俊杰`、
    `Don&apos;t`。不清的话搜索卡片上会原样显示这些编码，且会影响
    归一化匹配（`&nbsp;` 让标题看起来多了个空格）。
    """
    if not s:
        return ""
    t = str(s)
    # 字面量 \u0026 这类转义。酷我有时是单层 `\u0026`，有时是双层
    # `\\u0026`（字符串里真的有两个反斜杠），所以两种都换、且反斜杠
    # 版本要先替换，否则单层规则会把双层的吃掉一半留下孤立反斜杠。
    t = t.replace("\\\\u0026", "&").replace("\\u0026", "&")
    t = html.unescape(t)          # &nbsp; &apos; &amp; ...
    t = t.replace("\u00a0", " ")  # nbsp 解码后可能是 U+00A0
    # 剩下的孤立反斜杠（转义残留）去掉，避免 "周杰伦\&林俊杰" 这种
    t = t.replace("\\", "")
    return " ".join(t.split())


def has_deriv_marker(name: str) -> bool:
    """标题是否带衍生版本标记（含括号里的版本尾巴）。"""
    if not name:
        return False
    if _DERIV_RE.search(name):
        return True
    return any(_DERIV_RE.search(g) for g in _VERSION_PAREN_RE.findall(name))


def normalize_title(name: str) -> str:
    """归一化标题用于比对：清 HTML 实体、去版本括号尾巴、去标点空白。

    **注意（2026-10-24）**：这里刻意**不**剥掉版本括号里的内容 ——
    早期版本用正则把「(伴奏)」「(DJ版)」这类尾巴整个删掉，结果
    「晴天 (KTV版伴奏)」被归一化成「晴天」，与真原唱**完全相等**，
    版本污染就此绕过标题判据混了进来（实测酷我搜索「晴天 周杰伦」
    前 4 条全是伴奏/DJ/Live/串烧版，全都能通过标题相等这一关）。

    现在版本信息保留在标题里，由 `has_deriv_marker()` 单独判定，
    两者配合才能既认出「同一首歌的不同写法」，又不放过衍生版本。
    """
    t = clean_text(name)
    for ch in ("\u3000", " ", "\t", "\u00a0"):
        t = t.replace(ch, "")
    return re.sub(r"[\-–—_·\.。，,、！!？?~'\"]+", "", t).lower()


def artist_tokens(a: str) -> list[str]:
    """歌手串拆 token（& / 、 , 空格 都可能做分隔）。"""
    s = clean_text(a).lower()
    return [t.strip() for t in re.split(r"[&/／、,，;；\s]+", s) if t.strip()]


def artist_ok(target: str, found: str) -> bool:
    """歌手校验：任一目标 token 与任一结果 token 互相包含即认。"""
    if not target:
        return True
    tt = artist_tokens(target)
    ft = artist_tokens(found)
    if not tt or not ft:
        return True
    if any(t in f or f in t for t in tt for f in ft):
        return True
    return normalize_title(target) in normalize_title(found)


def _strip_version_tail(normalized: str) -> str:
    """从**已归一化**的标题里去掉版本括号尾巴。

    与 normalize_title 配套使用：normalize_title 保留了版本括号内容，
    这里再剥一次，用来判断"是不是同一个基础歌名 + 多个版本标记"。
    """
    return _VERSION_PAREN_RE.sub("", normalized)


def split_title_artist(text: str) -> tuple[str, str]:
    """把「歌名 - 歌手」或「歌手 - 歌名」拆成 (标题, 歌手)。

    搜索结果的命名字段两种格式都存在（酷狗是「歌手 - 歌名」，
    歌曲宝是「歌名 - 歌手」），拆不出来就返回 ("", "")。
    """
    t = clean_text(text)
    if not t:
        return "", ""
    parts = [p.strip() for p in _SPLIT_DASH_RE.split(t) if p.strip()]
    if len(parts) >= 2:
        # 取前两段；第三段（版本说明）忽略
        return parts[0], parts[1]
    return t, ""


# ── 分级候选 ────────────────────────────────────────────────────

# 候选可信度等级（数字越小越可信）
TIER_EXACT = 0     # 标题相等 + 无多余版本标记 + 歌手对得上
TIER_TITLE = 1     # 标题相等 + 无多余版本标记（歌手写错/缺失）
TIER_ARTIST = 2    # 标题相等 + 歌手对得上（目标自身带版本标记）
TIER_LOOSE = 3     # 标题包含关系

TIER_NAMES = {
    TIER_EXACT: "完全匹配",
    TIER_TITLE: "标题匹配",
    TIER_ARTIST: "歌手匹配",
    TIER_LOOSE: "宽松匹配",
}

# 录音版本标记的**集合**形式（比布尔更精确）。
#
# 2026-10-24 实测教训：只用布尔「有没有版本标记」不够。
# 目标「晴天」(无标记) vs 候选「晴天 (Live)」→ 候选有标记 → 不是同一首。
# 目标「晴天 (Live)」 vs 候选「晴天 (DJ版)」→ 两者都有标记，但**标记不同**
#   → 仍然不是同一首。布尔判断会把后者判成「都带标记，算兼容」而放行。
#
# 所以这里提取具体的标记名集合，逐个比对：
#   目标集合 == 候选集合 → 同一版本
#   目标 ⊂ 候选 或 候选 ⊂ 目标 → 有出入，需要看具体差在哪
#   两者都有但不同 → 不同版本（Live vs DJ）
_VERSION_MARKER_NAMES = {
    "live": r"\blive\b|现场|演唱會|演唱会",
    "remix": r"\bremix\b|混音",
    "remaster": r"\bremaster(?:ed)?\b|重制|重製|再版",
    "instrumental": r"\binstrumental\b|\bkaraoke\b|伴奏|纯音乐|純音樂|纯古琴",
    "cover": r"\bcover\b|翻唱|翻奏",
    "edit": r"\bradio\s*edit\b|\bsingle\s*edit\b|剪辑版|剪輯版|片段",
    "extended": r"\bextended\b|加长版|加長版",
    "rerecorded": r"re[ -]?record(?:ed|ing)?|重录|重錄",
    "speed": r"\bsped\s*up\b|\bslowed\b|加速版|减速版|降调|升调|变速",
    "demo": r"\bdemo\b|小样|小樣",
    "mono": r"\bmono\b|单声道|單聲道",
    "karaoke": r"卡拉ok|ktv",
    "acoustic": r"\bacoustic\b|不插电",
    "remix版": r"remix版|混音版",
}


def version_markers(title: str, album: str = "") -> set[str]:
    """提取标题+专辑里的版本标记名集合。

    返回空集合表示"没有版本标记"（即标准录音室版）。
    """
    import unicodedata
    value = unicodedata.normalize("NFKC", f"{title or ''} {album or ''}").casefold()
    return {name for name, pattern in _VERSION_MARKER_NAMES.items()
            if re.search(pattern, value)}


def album_ok(target_album: str, cand_album: str) -> bool | None:
    """专辑一致性判定。

    返回 True/False；**None 表示无法判定**（任一侧专辑缺失）。
    None 不能当成 False —— 大量第三方源不返回专辑名，
    把「没信息」当成「不一致」会误杀正常候选。
    """
    t = normalize_title(target_album or "")
    c = normalize_title(cand_album or "")
    if not t or not c:
        return None
    return t == c



class Candidate:
    """一个搜索结果候选及其可信度评估。"""

    __slots__ = ("item", "tier", "title", "artist", "note")

    def __init__(self, item, tier: int, title: str, artist: str, note: str = ""):
        self.item = item
        self.tier = tier
        self.title = title
        self.artist = artist
        self.note = note

    @property
    def tier_name(self) -> str:
        return TIER_NAMES.get(self.tier, f"tier{self.tier}")

    def __repr__(self) -> str:
        return f"<Candidate tier={self.tier_name} {self.title!r}/{self.artist!r}>"


def assess(title: str, artist: str,
           cand_title: str, cand_artist: str) -> tuple[int, str]:
    """评估单个候选的可信度，返回 (tier, 说明)。

    tier 越小越可信；TIER_LOOSE 表示"标题包含"，是最后兜底。
    返回 (-1, reason) 表示完全不可用。

    **版本标记是一票否决项**：目标「晴天」遇到候选「晴天 (KTV版伴奏)」
    必须判不可用 —— 这是 2026-10-24 实测里最大的污染源（酷我搜索
    「晴天 周杰伦」前 4 条全是伴奏/DJ/Live/串烧版）。
    """
    want = normalize_title(title)
    got = normalize_title(cand_title)
    if not got:
        return -1, "候选无标题"

    want_deriv = has_deriv_marker(title)
    got_deriv = has_deriv_marker(cand_title)
    artist_match = artist_ok(artist, cand_artist)
    # 候选没写歌手 → 歌手"未知"，不能当成"对得上"。
    # 否则任何标题相同的条目（含别的歌手翻唱）都会被判成完全匹配。
    artist_known = bool(artist_tokens(cand_artist))

    if got == want:
        # 标题逐字归一后相等 —— 说明连版本括号里的字都一样
        if artist_match and artist_known:
            if want_deriv and not got_deriv:
                return TIER_ARTIST, "标题相等+歌手对得上（目标带版本标记）"
            return TIER_EXACT, "标题相等+歌手对得上"
        return TIER_TITLE, "标题相等但歌手不符或未知"

    # 标题不同：先看是不是"候选多带了版本尾巴"这种最常见的污染形态。
    # 例：目标「晴天」vs 候选「晴天 (KTV版伴奏)」—— 剥掉版本括号后
    # 基础歌名相同，但候选是衍生版本 → 直接判不可用。
    base_want = _strip_version_tail(want)
    base_got = _strip_version_tail(got)
    if base_want and base_want == base_got:
        if got_deriv and not want_deriv:
            return -1, "候选带版本标记且目标没有"
        if artist_match:
            return TIER_ARTIST, "基础歌名相同+歌手对得上"
        return TIER_TITLE, "基础歌名相同但歌手不符"

    # 标题包含关系（宽松兜底）
    if want and want in got:
        if artist_match and not got_deriv:
            return TIER_LOOSE, "标题包含+歌手对得上"
        return TIER_LOOSE, "标题包含"

    return -1, "标题不匹配"


def rank_candidates(title: str, artist: str,
                    candidates: list[tuple[object, str, str]]) -> list[Candidate]:
    """给一批 (item, cand_title, cand_artist) 候选按可信度排序。

    同一 tier 内保持原顺序（搜索结果本身按相关性排），跨 tier 稳定排序。
    """
    out: list[Candidate] = []
    for item, ct, ca in candidates:
        tier, note = assess(title, artist, ct, ca)
        if tier < 0:
            continue
        out.append(Candidate(item, tier, ct, ca, note))
    out.sort(key=lambda c: c.tier)
    return out


def pick_best(title: str, artist: str,
              candidates: list[tuple[object, str, str]],
              allow_tiers: tuple[int, ...] = (TIER_EXACT,)) -> Candidate | None:
    """按可信度挑一个最佳候选。

    allow_tiers 默认只接受完全匹配；调用方想降级时显式放宽。
    返回 None 表示没有达到要求的候选。
    """
    ranked = rank_candidates(title, artist, candidates)
    for c in ranked:
        if c.tier in allow_tiers:
            return c
    return None


# ── 录音版本一致性硬校验（2026-10-24）────────────────────────────
#
# 需求「版本一致」最怕下到别的版本（Live/伴奏/翻唱）。标题+歌手单靠
# `assess()` 已经挡住一部分污染，但跨源时还需要把**专辑 + 版本标记集合 +
# 时长**合起来出一个保守判决，语义对齐 MDA 的 `compare_recordings`：
#
#   metadata_match      → 元数据全一致（允许自动放行）
#   needs_confirmation  → 证据不足（时长缺失/专辑缺失），不能自动替换
#   different_recording → 明确不同录音（标题/歌手/版本/时长冲突）
#
# 判据从强到弱：
#   · 标题归一相等 + 歌手对得上 + 无版本冲突 + 专辑一致 + 时长±2s → match
#   · 版本标记集合不同（Live vs DJ）→ 立即不同
#   · 时长差 > 2s（当两侧时长都已知）→ 不同
#   · 专辑能判定且不同 → 不同
#   · 缺失关键信息 → confirmation（绝不能当 match 放行）

# 时长容差（毫秒）：对同一录音的跨平台副本（2026-10-24 实测 QQ/kuwo 版
# 晴天都是 269000ms，完全一致）。不同录音版本（Live/现场）时长天然差异
# 大，所以这只是「同一录音」的判据，不能单独用来排除版本。
_DURATION_MATCH_TOLERANCE_MS = 2000


@dataclass
class RecordingVerdict:
    """一次录音版本一致性判定结果。"""
    status: str            # "metadata_match" | "needs_confirmation" | "different_recording"
    auto_eligible: bool    # metadata_match 才为 True
    reasons: list[str]     # 人类可读的不一致原因
    duration_delta_ms: int | None  # 时长差（毫秒），任一侧缺失时 None

    @property
    def match(self) -> bool:
        return self.status == "metadata_match"

    def __repr__(self) -> str:
        return f"<RecordingVerdict {self.status} reasons={self.reasons}>"


def verify_recording(
    target_title: str, target_artist: str, target_album: str, target_dur_ms: int,
    cand_title: str, cand_artist: str, cand_album: str, cand_dur_ms: int,
) -> RecordingVerdict:
    """判定候选录音是否是目标录音的同一版本（跨平台副本）。

    Args:
        target_*: 目标歌的参考元数据（通常来自歌单/用户输入）
        cand_*:   某个下载来源声称的元数据

    Returns:
        RecordingVerdict。调用方只有 `match` 为 True 才应自动接受；
        `needs_confirmation` 应触发人工确认或回退，不能静默放行。
    """
    reasons: list[str] = []

    title_same = normalize_title(cand_title) == normalize_title(target_title)
    artist_same = artist_ok(target_artist, cand_artist)

    # 版本标记集合：比「有没有标记」更精确。
    # 目标无标记 + 候选有标记 → 不同；目标有标记 + 候选无标记 → 不同；
    # 两者不同标记 → 不同（Live vs DJ）。
    want_markers = version_markers(target_title, target_album)
    got_markers = version_markers(cand_title, cand_album)
    if want_markers != got_markers:
        reasons.append("version_differs")

    # 时长：两侧都已知才比较
    duration_delta = None
    if target_dur_ms > 0 and cand_dur_ms > 0:
        duration_delta = abs(target_dur_ms - cand_dur_ms)
        if duration_delta > _DURATION_MATCH_TOLERANCE_MS:
            reasons.append("duration_differs")
    else:
        reasons.append("duration_missing")

    if not title_same:
        reasons.append("title_differs")
    if not artist_same:
        reasons.append("artist_differs_or_missing")

    # 专辑：album_ok 返回 None 表示任一侧缺失（无法判定，不算冲突）
    album = album_ok(target_album, cand_album)
    if album is False:
        reasons.append("album_differs_or_missing")
    elif album is None:
        reasons.append("album_missing")

    # 明确冲突：标题/歌手/版本/时长 任一项硬冲突 → 不同录音
    if (not title_same or not artist_same
            or want_markers != got_markers
            or (duration_delta is not None and duration_delta > _DURATION_MATCH_TOLERANCE_MS)):
        return RecordingVerdict(
            status="different_recording",
            auto_eligible=False,
            reasons=reasons,
            duration_delta_ms=duration_delta,
        )

    # 证据不足或可能系再版：缺时长 / 缺专辑 / 专辑对不上（可能是再版、
    # 精选集里收的同款录音）→ 不能自动放行。
    if "duration_missing" in reasons or album is not True:
        return RecordingVerdict(
            status="needs_confirmation",
            auto_eligible=False,
            reasons=reasons,
            duration_delta_ms=duration_delta,
        )

    return RecordingVerdict(
        status="metadata_match",
        auto_eligible=True,
        reasons=[],
        duration_delta_ms=duration_delta,
    )
