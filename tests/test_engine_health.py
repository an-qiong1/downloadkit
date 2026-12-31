"""引擎可用性回归（2026-10-19 全量实测后固化）

实测结论（联网探针，非猜测）：

| 引擎 | 结果 |
|------|------|
| netease 搜索   | ✅ 可用（0.2-0.9s） |
| qqmusic 搜索   | ❌ 旧端点 `c.y.qq.com/soso/...` 已废弃（HTTP 500 + HTML）→ **已改新端点** |
| kuwo    搜索   | ✅ 可用 → **已加入搜索层** |
| kugou   搜索   | ❌ SSL 证书校验失败 → 未加入搜索层 |
| itzo.cn 下载   | ❌ 域名解析失败（站点下线）→ **已从下载链移除** |
| migu    下载   | ❌ 搜索接口返回 HTML（源失效）→ **已从下载链移除** |
| gequbao 下载   | ✅ 实测返回真 MP3（3.5MB） |
| kuwo    下载   | ✅ 实测返回真 MP3（3MB） |
| kugou   下载   | ✅ 实测返回真 MP3（3.1MB） |
| soda    下载   | ✅ 实测返回 audio/mp4（1.2MB，后续转 mp3） |
| yt-dlp         | ✅ 可用（YouTube / B站 均通过） |

这些是**联网事实**，没法用单测稳定复现（源随时可能变），所以这里
只钉「代码结构与我们当时的决策一致」，避免有人把失效源又加回去、
或者把修好的 qqmusic 端点改回废弃的那条。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOWNLOADER = (ROOT / "downloadkit" / "downloader.py").read_text(encoding="utf-8")
PLATFORMS_INIT = (ROOT / "downloadkit" / "platforms" / "__init__.py").read_text(encoding="utf-8")
QQMUSIC = (ROOT / "downloadkit" / "platforms" / "qqmusic.py").read_text(encoding="utf-8")
MATCHING = (ROOT / "downloadkit" / "platforms" / "matching.py").read_text(encoding="utf-8")
KUWO = (ROOT / "downloadkit" / "platforms" / "kuwo.py").read_text(encoding="utf-8")


# ---------------- 已移除的失效源 ----------------

def test_itzo_removed_from_chain():
    """itzo.cn 域名已下线，不该还在下载链里白等 DNS 超时"""
    code = re.sub(r"#[^\n]*", "", DOWNLOADER)
    # 注释里允许保留历史说明，只查真实调用
    assert "itzo_search(" not in code, "itzo 又在下载链里被调用了"
    assert "from .platforms.itzo import" not in code, "还在 import 已下线的 itzo"


def test_migu_wired_into_chain():
    """2026-12-31：migu 换新接口（search_all.do + listen-url 带 App 头）后复活，
    必须真的接回下载链，且排在 kugou 之后、soda 之前。"""
    code = re.sub(r"#[^\n]*", "", DOWNLOADER)
    assert "from .platforms.migu import search_and_get_url as migu_search" in code
    body = DOWNLOADER.split("async def _run_download_chain")[1].split(
        "async def _stream_download")[0]
    assert 'await _try("migu", lambda: migu_search(' in body, "migu 没接进下载链"
    assert body.find("migu_search(") > body.find("kugou_search("), \
        "migu 应排在 kugou 之后"
    assert body.find("migu_search(") < body.find("[soda]"), "migu 应排在 soda 之前"


def test_gequke_wired_into_chain():
    """2026-12-31：歌曲客（gequke）作为歌曲宝同级备源接入，紧跟 gequbao 之后。"""
    code = re.sub(r"#[^\n]*", "", DOWNLOADER)
    assert "from .platforms.gequke import search_and_get_url as gequke_search" in code
    body = DOWNLOADER.split("async def _run_download_chain")[1].split(
        "async def _stream_download")[0]
    assert 'await _try("gequke", lambda: gequke_search(' in body, "gequke 没接进下载链"
    assert body.find("gequke_search(") > body.find("gequbao_search("), \
        "gequke 应排在 gequbao 之后"
    assert body.find("gequke_search(") < body.find("kuwo_search("), \
        "gequke 应排在 kuwo 之前"


def test_remaining_sources_are_all_wired():
    """保留的第三方源都要在链里真实调用

    2026-10-24：soda 的调用形态变了 —— 汽水需要整曲时长与试听区间做
    试听判定（直链是分段试听），所以走的是 search_and_get_info /
    _get_audio_info，而不是简单的 search_and_get_url。断言相应放宽。
    2026-12-31：migu 复活、gequke 新增，加入必查名单。
    """
    for name in ("gequbao", "gequke", "kuwo", "kugou", "migu"):
        assert f'{name}_search(' in DOWNLOADER, f"{name} 没接进下载链"
    assert "soda_search_info(" in DOWNLOADER or "soda_get_info_by_id(" in DOWNLOADER, \
        "soda 没接进下载链"
    # 汽水的直链是分段试听，下载链必须拿到整曲时长做判定基准
    assert "preview_start" in DOWNLOADER or "preview_end" in DOWNLOADER, \
        "汽水的试听区间信号没被下载链用上"


def test_ytdlp_is_last_resort():
    """yt-dlp 必须留在最后兜底（它是唯一能处理视频向链接的）"""
    assert "_download_via_ytdlp" in DOWNLOADER
    body = DOWNLOADER.split("async def _run_download_chain")[1].split(
        "async def _stream_download")[0]
    idx = {n: body.find(f"{n}_search(") for n in ("gequbao", "gequke", "kuwo", "kugou", "migu", "soda")}
    yt = body.find("_download_via_ytdlp")
    assert all(i < yt for i in idx.values() if i >= 0), \
        "yt-dlp 不在最后，会抢在其它源之前跑（它最慢）"


# ---------------- 搜索层名单 ----------------

def test_search_platforms_are_the_working_ones():
    assert "NeteasePlatform()" in PLATFORMS_INIT
    assert "QQMusicPlatform()" in PLATFORMS_INIT
    assert "KuwoPlatform()" in PLATFORMS_INIT, "酷我（实测可用）没加入搜索层"


def test_kugou_not_in_search_layer():
    """kugou 搜索接口 SSL 证书校验失败 —— 确认它没被误加进搜索层

    注意：kugou 的**下载**是好的（实测拿到真 MP3），只是搜索不行。
    所以这条只约束搜索层名单。
    """
    assert "KugouPlatform" not in PLATFORMS_INIT, \
        "kugou 搜索不可用（SSL 校验失败），不该进搜索层"


def test_detect_platform_is_defensive():
    """detect_platform 要能容忍平台抛异常（新加的酷我会对歌单 URL 抛 ValueError）"""
    body = PLATFORMS_INIT.split("def detect_platform")[1]
    assert "try:" in body and "except" in body, \
        "detect_platform 没有容错，酷我遇到歌单链接会直接抛"


# ---------------- QQ 音乐端点 ----------------

def test_qqmusic_uses_new_endpoint_not_dead_one():
    """旧端点 client_search_cp 已返回 HTTP 500 + HTML，必须走 musicu.fcg"""
    assert "_SEARCH_URL_V2" in QQMUSIC
    assert "u.y.qq.com/cgi-bin/musicu.fcg" in QQMUSIC

    # search() 里真正发出的请求必须打新端点。docstring 里会提到旧端点
    # （解释「为什么换掉」），所以先剥注释/文档串再断言。
    body = QQMUSIC.split("async def search")[1].split("async def ")[0]
    code = re.sub(r'""".*?"""', "", body, flags=re.S)
    code = re.sub(r"#[^\n]*", "", code)
    assert "_SEARCH_URL_V2" in code, "search() 没打新端点"
    assert "client_search_cp" not in code, "search() 又用回废弃端点"


def test_qqmusic_respects_num_per_page_floor():
    """num_per_page < 20 时接口返回空列表（看着像没搜到），必须兜住"""
    body = QQMUSIC.split("async def search")[1].split("async def ")[0]
    assert re.search(r'max\(\s*20', body), \
        "没把 num_per_page 抬到 20，传小 limit 会静默返回 0 条"
    assert "songs[:limit]" in body, "没按调用方 limit 截断"


# ---------------- 酷我文本清洗 ----------------

def test_kuwo_cleans_html_entities():
    """酷我返回 &nbsp; / &apos; / \\u0026，不清会显示成乱码且影响归一化

    2026-10-24：清洗实现在 platforms/matching.py（匹配原语统一到一处），
    kuwo 通过别名调用。断言改到实际实现所在的文件上。
    """
    assert "_clean_text" in KUWO
    assert "html.unescape" in MATCHING
    body = MATCHING.split("def clean_text")[1].split("\ndef ")[0]
    assert "u0026" in body, "没处理 \\u0026 转义"
    assert "\\u00a0" in body, "没处理 nbsp 解码后的 U+00A0"


def test_kuwo_search_songs_exists():
    """酷我要能被搜索层用，必须有返回 SongInfo 列表的函数"""
    assert "async def search_songs" in KUWO
    body = KUWO.split("async def search_songs")[1].split("async def ")[0]
    assert "SongInfo(" in body
    assert "_clean_text" in body, "搜索结果没清洗文本"
