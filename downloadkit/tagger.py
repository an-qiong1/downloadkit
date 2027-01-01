"""ID3 标签写入器 -- 下载完成后将元数据写入 MP3 文件。

2026-12-31：
  - 封面体积上限 5MB → 12MB，并对网易云封面自动加缩放参数（原图 7MB
    会被旧上限整段丢弃，是「下载完没有封面」的直接原因之一）；
  - 写标签前清掉旧的 APIC/USLT，重复补全不会堆叠多张封面/多份歌词；
  - 歌词同时写一份同名 `.lrc` 文件（音乐播放器 / 歌词匹配工具通用）。
"""

import logging
from pathlib import Path
import httpx

from mutagen.mp3 import MP3
from mutagen.id3 import ID3, TIT2, TPE1, TALB, TDRC, TRCK, TCON, APIC, USLT
from mutagen import MutagenError

from .platforms.base import SongInfo

logger = logging.getLogger(__name__)

_COVER_TIMEOUT = 15  # seconds
_MAX_COVER_BYTES = 12 * 1024 * 1024  # 12MB safety limit（网易云原图可达 7MB）


def write_tags(filepath: Path, song: SongInfo) -> bool:
    """将 SongInfo 中的元数据写入 MP3 文件的 ID3 标签，并生成同名 .lrc。

    写入的帧:
      - TIT2  标题
      - TPE1  艺术家
      - TALB  专辑
      - TDRC  年份
      - TRCK  音轨号
      - APIC  封面图片（内嵌 front cover）
      - USLT  歌词原文 + 翻译（内嵌）

    另外在 MP3 同目录写一份 `<歌名>.lrc`（有歌词时），方便只认外挂
    歌词文件的播放器/车机直接识别。

    Args:
        filepath: MP3 文件路径
        song:    已补全元数据的 SongInfo

    Returns:
        True 表示标签写入成功（部分失败也算成功），
        False 表示完全写不了（文件不存在/不是 MP3）。
    """
    if not filepath or not filepath.exists():
        logger.warning(f"[tagger] 文件不存在，跳过打标签: {filepath}")
        return False

    if filepath.suffix.lower() not in (".mp3",):
        logger.info(f"[tagger] 非 MP3 文件，跳过打标签: {filepath.suffix}")
        return False

    try:
        # 加载或创建 ID3 标签
        # 注意：无 ID3 头的裸 MP3，MP3(path, ID3=ID3) 不会抛异常，而是 tags=None；
        # 必须显式 add_tags()，否则写帧时 tags.add 会 AttributeError（6 首漏打标签的根因）。
        try:
            audio = MP3(filepath, ID3=ID3)
        except Exception:
            audio = MP3(filepath)
        if audio.tags is None:
            audio.add_tags()

        _write_text_frames(audio, song)
        _write_cover(audio, song.cover)
        _write_lyrics(audio, song)

        audio.save()
        _write_lrc_sidecar(filepath, song)
        logger.info(f"[tagger] 标签写入完成: {filepath.name}")
        return True

    except MutagenError as e:
        logger.warning(f"[tagger] Mutagen 写入失败: {e}")
        return False
    except Exception as e:
        logger.warning(f"[tagger] 打标签异常: {e}")
        return False


def _write_text_frames(audio: MP3, song: SongInfo):
    """写入文本类 ID3 帧。"""
    tags = audio.tags

    if song.title:
        tags.add(TIT2(encoding=3, text=song.title))
    if song.artist:
        tags.add(TPE1(encoding=3, text=song.artist))
    if song.album:
        tags.add(TALB(encoding=3, text=song.album))
    if song.year:
        tags.add(TDRC(encoding=3, text=str(song.year)))
    if song.track_number:
        tags.add(TRCK(encoding=3, text=str(song.track_number)))
    if song.genre:
        tags.add(TCON(encoding=3, text=song.genre))


def _prepare_cover_url(url: str) -> str:
    """网易云封面加缩放参数，避免 7MB 原图；其它源原样返回。"""
    if not url or "music.126.net" not in url or "param=" in url:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}param=600y600"


def _looks_like_image(data: bytes) -> bool:
    """按魔数确认下载到的是图片（防止把 200 的 HTML 错误页塞进 APIC）。"""
    if not data:
        return False
    if data[:3] == b"\xff\xd8\xff":          # JPEG
        return True
    if data[:8] == b"\x89PNG\r\n\x1a\n":      # PNG
        return True
    if data[:6] in (b"GIF87a", b"GIF89a"):    # GIF
        return True
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":  # WebP
        return True
    return False


def _write_cover(audio: MP3, cover_url: str) -> bool:
    """从 URL 下载封面图并写入 APIC 帧。成功返回 True。"""
    if not cover_url:
        return False
    cover_url = _prepare_cover_url(cover_url)

    try:
        resp = httpx.get(cover_url, timeout=_COVER_TIMEOUT, follow_redirects=True,
                         headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            logger.debug(f"[tagger] 封面下载失败: HTTP {resp.status_code}")
            return False

        data = resp.content
        if not data or len(data) > _MAX_COVER_BYTES:
            logger.warning(
                f"[tagger] 封面数据无效或过大: {len(data) if data else 0} bytes "
                f"(上限 {_MAX_COVER_BYTES})")
            return False
        if not _looks_like_image(data):
            logger.warning(f"[tagger] 封面返回的不是图片: {cover_url[:80]}")
            return False

        # 有了新封面才清旧 APIC，避免补全失败时把原有封面删掉
        try:
            audio.tags.delall("APIC")
        except Exception:
            pass
        # 根据 URL 后缀或 content-type 判断 mime
        mime = _guess_image_mime(cover_url, resp.headers.get("content-type", ""))
        audio.tags.add(
            APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data)
        )
        logger.debug(f"[tagger] 封面已写入 ({len(data)} bytes, {mime})")
        return True
    except Exception as e:
        logger.debug(f"[tagger] 封面写入失败: {e}")
        return False


def _write_lyrics(audio: MP3, song: SongInfo):
    """写入歌词 USLT 帧（原文 + 翻译）。"""
    has_original = bool(song.lyrics)
    has_trans = bool(song.lyrics_trans)

    if not has_original and not has_trans:
        return

    # 重打标签前先清掉旧歌词帧，避免同一首歌堆多份 USLT
    try:
        audio.tags.delall("USLT")
    except Exception:
        pass

    if has_original:
        audio.tags.add(
            USLT(encoding=3, lang="chi", desc="", text=song.lyrics)
        )

    if has_trans and song.lyrics_trans != song.lyrics:
        audio.tags.add(
            USLT(encoding=3, lang="eng", desc="translation", text=song.lyrics_trans)
        )

    logger.debug(f"[tagger] 歌词已写入 (原文={has_original}, 翻译={has_trans})")


def write_lrc_file(filepath: Path, lyrics: str) -> bool:
    """在 MP3 同目录写同名 .lrc 文件（外挂歌词，播放器/车机通用）。"""
    text = (lyrics or "").strip()
    if not text:
        return False
    lrc_path = Path(filepath).with_suffix(".lrc")
    try:
        if not text.endswith("\n"):
            text += "\n"
        lrc_path.write_text(text, encoding="utf-8")
        logger.debug(f"[tagger] 外挂歌词已写入: {lrc_path.name}")
        return True
    except OSError as e:
        logger.warning(f"[tagger] 外挂歌词写入失败: {e}")
        return False


def _write_lrc_sidecar(filepath: Path, song: SongInfo) -> bool:
    """在 MP3 同目录写同名 .lrc 文件（外挂歌词，播放器/车机通用）。"""
    return write_lrc_file(filepath, song.lyrics)


def _guess_image_mime(url: str, content_type: str) -> str:
    """根据 URL 或 Content-Type 猜测图片 MIME。"""
    ct = content_type.lower()
    if "png" in ct:
        return "image/png"
    if "webp" in ct:
        return "image/webp"
    if "gif" in ct:
        return "image/gif"

    url_lower = url.lower()
    if url_lower.endswith(".png"):
        return "image/png"
    if url_lower.endswith(".webp"):
        return "image/webp"
    if url_lower.endswith(".gif"):
        return "image/gif"

    return "image/jpeg"  # default
