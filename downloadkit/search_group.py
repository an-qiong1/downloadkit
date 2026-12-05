"""搜索结果归一化 + 跨平台合并

为什么需要：
    `search_all` 原先用 `(title.lower(), artist.lower())` 精确匹配去重，
    于是「稻香」和「稻香 」（全角空格）、「周杰伦」和「周杰伦/Jay Chou」、
    「晴天」和「晴天 (Live)」的处理全凭字面。同一首歌在不同平台的写法
    差异很大，用户看到的是「一首歌出现好几条，还都长得差不多」。

设计原则（宁可少合并，不要错合并）：
    · 合并的是「同一个录音」：标题与歌手归一化后相同，且时长接近。
    · 绝不能把「同名不同版本」并成一条 —— 稻香 / 稻香 (Live) /
      稻香 (伴奏) 是三首不同的东西，硬合并会让用户下错歌。
    · 时长是关键的兜底判据：标题歌手都相同但时长差 >8 秒，
      基本可以确定不是同一个录音（例如原版 4:30 vs 现场版 3:10）。

只做「展示层合并」，不合并数据结构：
    每个分组保留全部平台条目（`sources`），前端默认显示首条，
    展开可看到其余来源。这样「合并」只影响观感，不影响任何下载路径。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable

from .platforms.base import SongInfo

# ── 可以被安全剥离的版本标记 ────────────────────────────────────────
# 只列「同一个录音的另一种写法」，不列 Live/伴奏/Remix 这类真正的不同版本。
# 例如 "晴天 (电视剧片尾曲)" 与 "晴天" 是同一个录音，可以合并；
# 但 "晴天 (Live)" 不是。
# 2026-10-20 修复 P1-16：feat/ft 正则加词边界 \b，避免 "Soft Rain" 被误匹配
_NOISE_PATTERNS = [
    r"\b(?:feat\.?|ft\.?|featuring)\s+[^)\]]*[)\]]?",  # feat. XXX（加 \b 词边界）
    r"\b(?:prod\.?|produced\s+by)\s+[^)\]]*[)\]]?",
    r"[（(]\s*(?:电视剧|电影|动画|动漫|网剧|广播剧)[^）)]*[)）]",  # 影视剧片头尾曲
    r"[（(]\s*(?:片头曲|片尾曲|主题曲|插曲|推广曲|宣传曲)[^）)]*[)）]",
    r"[（(]\s*(?:高音质|无损|HQ|SQ|320K|flac)[^）)]*[)）]",
    r"[（(]\s*(?:原唱|翻唱)[^）)]*[)）]",   # 「原唱: XXX」这种副标题
    r"[（(]\s*(?:完整版|剪辑版|片段)[^）)]*[)）]",
]

# 明确表示「这是另一个版本」的标记 —— 命中任一就不合并
_VERSION_MARKERS = re.compile(
    r"(live|演唱会|现场|伴奏|instrumental|karaoke|remix|混音|dj|加速|慢速|"
    r"翻自|cover|女声|男声|钢琴|吉他|纯音乐|八音盒|童声|抖音版|片段)",
    re.IGNORECASE,
)

# 歌手字段里常见的分隔符（多歌手）
_ARTIST_SEPS = re.compile(r"[/、,，&＆;；|]")

_WS = re.compile(r"\s+")


def _nfkc(s: str) -> str:
    """全角转半角、统一兼容字符（"　"→" "、"Ａ"→"A"）。"""
    return unicodedata.normalize("NFKC", s or "")


def normalize_text(s: str) -> str:
    """标题/歌手归一化：全角转半角 → 去噪声后缀 → 去标点空白 → 小写。

    不做词干化、不翻译，只消除「写法差异」。
    """
    t = _nfkc(s).strip()
    for pat in _NOISE_PATTERNS:
        t = re.sub(pat, "", t, flags=re.IGNORECASE)
    # 去括号与常见标点，保留中英文数字
    t = re.sub(r"[()\[\]{}（）【】《》<>\"'`~!@#$%^&*_+=|\\/:;,.?\-—–…·]", "", t)
    t = _WS.sub("", t)
    return t.lower()


def has_version_marker(s: str) -> bool:
    """标题里是否带「另一个版本」的标记（Live / 伴奏 / Remix ...）。"""
    return bool(_VERSION_MARKERS.search(_nfkc(s)))


def primary_artist(artist: str) -> str:
    """多歌手里取第一个（"周杰伦/Jay Chou" → "周杰伦"）。"""
    parts = [p.strip() for p in _ARTIST_SEPS.split(_nfkc(artist)) if p.strip()]
    return parts[0] if parts else ""


def artist_set(artist: str) -> set:
    """把歌手拆成归一化集合，用于「交集非空即算同一批人」的判断。"""
    return {
        normalize_text(p)
        for p in _ARTIST_SEPS.split(_nfkc(artist))
        if normalize_text(p)
    }


# 时长容差（秒）：同一个录音在不同平台可能差 1-3 秒（片头静音、编码差异）。
# 超过这个值就当作不同录音 —— 宁可多出一条，也不要把现场版并进录音室版。
DURATION_TOLERANCE_SEC = 8


def same_recording(a: SongInfo, b: SongInfo) -> bool:
    """判断两条搜索结果是不是「同一个录音」。"""
    ta, tb = normalize_text(a.title), normalize_text(b.title)
    if not ta or ta != tb:
        return False

    # 版本标记必须一致：都没有，或都有（都是 Live 且标题其余部分相同）
    if has_version_marker(a.title) != has_version_marker(b.title):
        return False

    # 歌手：任一方为空时不做否定判断（有些源不返回歌手）；
    # 都有则要求归一化集合有交集（"周杰伦/Jay Chou" vs "周杰伦" 算同一人）
    aa, ab = artist_set(a.artist), artist_set(b.artist)
    if aa and ab and not (aa & ab):
        return False

    # 时长：两边都有值且差太多 → 不同录音
    if a.duration > 0 and b.duration > 0:
        if abs(a.duration - b.duration) > DURATION_TOLERANCE_SEC:
            return False

    return True


@dataclass
class SongGroup:
    """一组「同一个录音」的搜索结果。"""
    songs: list[SongInfo] = field(default_factory=list)

    @property
    def primary(self) -> SongInfo:
        return self.songs[0]

    @property
    def platforms(self) -> list[str]:
        seen: list[str] = []
        for s in self.songs:
            if s.platform and s.platform not in seen:
                seen.append(s.platform)
        return seen

    def as_dict(self) -> dict:
        p = self.primary
        return {
            "title": p.title,
            "artist": p.artist,
            "album": p.album,
            "duration": p.duration,
            "platform": p.platform,
            "song_id": p.song_id,
            # 全部分源：前端可展示「网易云 / QQ音乐」多标签并让用户换源
            "sources": [
                {
                    "platform": s.platform,
                    "song_id": s.song_id,
                    "album": s.album,
                    "duration": s.duration,
                }
                for s in self.songs
            ],
            "platforms": self.platforms,
        }


def group_songs(songs: Iterable[SongInfo]) -> list[SongGroup]:
    """把搜索结果按「同一个录音」分组。

    保持输入顺序：每个分组的位置由它第一条出现的位置决定 ——
    输入的上游已经按匹配度排好序了，这里不能再乱。

    性能（第五轮待办3）：旧实现对每条都跟所有已有组比 same_recording，
    limit=100 时约 45 万次比较（O(n²)）。注意 same_recording 的第一条判据
    就是「标题归一化后相等」，所以不同标题之间必然不合并 —— 先按归一化
    标题分桶，只在桶内比较，把跨标题的 O(n²) 比较降为 0。

    语义完全等价：跨桶的 same_recording 恒为 False，分桶不丢合并。
    保序：同一标题可能分成多个组（歌手不同/时长差大），最终按每组代表
    的原始输入索引排序，等价于旧实现的追加顺序。
    """
    # 按归一化标题分桶，桶内保留 (原始索引, song)
    buckets: dict[str, list[tuple[int, SongInfo]]] = {}
    for idx, song in enumerate(songs):
        key = normalize_text(song.title)
        buckets.setdefault(key, []).append((idx, song))

    # 每桶内沿用旧逻辑（只跟组代表比，防链式合并），记录组的代表索引
    grouped: list[tuple[int, SongGroup]] = []
    for bucket in buckets.values():
        local: list[tuple[int, SongGroup]] = []
        for idx, song in bucket:
            placed = False
            for _, g in local:
                if same_recording(g.primary, song):
                    g.songs.append(song)
                    placed = True
                    break
            if not placed:
                local.append((idx, SongGroup(songs=[song])))
        grouped.extend(local)

    # 按每组代表在输入中的位置排序 → 保序
    grouped.sort(key=lambda item: item[0])
    return [g for _, g in grouped]
