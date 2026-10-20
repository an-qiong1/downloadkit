from .base import BasePlatform
from .netease import NeteasePlatform
from .qqmusic import QQMusicPlatform
from .kuwo_platform import KuwoPlatform

# 搜索层的数据源。
#
# 2026-10-19 实测各平台可用性后确定的名单：
#   · netease  搜索可用（稳定）            —— 保留
#   · qqmusic  搜索刚修好（旧端点已废弃）   —— 保留，见 qqmusic.search 的 docstring
#   · kuwo     搜索可用 + 直链可用          —— 新增（此前只在下载链里用）
#   · kugou    搜索接口 SSL 证书校验失败    —— 暂不加入
PLATFORMS: list[BasePlatform] = [
    NeteasePlatform(),
    QQMusicPlatform(),
    KuwoPlatform(),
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

