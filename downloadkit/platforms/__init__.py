from .base import BasePlatform
from .netease import NeteasePlatform
from .qqmusic import QQMusicPlatform
from .kuwo_platform import KuwoPlatform
from .soda_platform import SodaPlatform

# 搜索层的数据源。
#
# 2026-10-19 实测各平台可用性后确定的名单：
#   · netease  搜索可用（稳定）            —— 保留
#   · qqmusic  搜索刚修好（旧端点已废弃）   —— 保留，见 qqmusic.search 的 docstring
#   · kuwo     搜索可用 + 直链可用          —— 新增（此前只在下载链里用）
#   · kugou    搜索接口 SSL 证书校验失败    —— 暂不加入
# 2026-10-24 实测后新增：
#   · soda     搜索可用但**不返回原唱**（80 条 0 原唱，全是翻唱/衍生版）。
#              作为搜索源价值有限，但**歌单路径**极有价值：歌单接口直接
#              给 track_id，能完全绕开"用歌名+歌手去搜→匹配到翻唱"这个
#              根因。列入 PLATFORMS 后，汽水歌单的每首歌都会带上
#              track_id，下载链据此直取直链。
PLATFORMS: list[BasePlatform] = [
    NeteasePlatform(),
    QQMusicPlatform(),
    KuwoPlatform(),
    SodaPlatform(),
]
PLATFORM_MAP: dict[str, BasePlatform] = {p.name: p for p in PLATFORMS}


def detect_platform(url: str) -> BasePlatform | None:
    for p in PLATFORMS:
        try:
            if p.match_url(url):
                return p
        except Exception:
            continue
    return None

