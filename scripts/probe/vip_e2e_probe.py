"""端到端验证：真实登录态下 VIP 直链是否真的走通并拿到真 320k。

只下一首、写临时目录、ffprobe 验码率，用完即删。不碰曲库、不联网下载多首。
用法：python scripts/probe/vip_e2e_probe.py
判据：产物真实码率 = 320000（非 128k 插值）即 VIP 路径打通。
"""
import asyncio
import logging
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from downloadkit import downloader  # noqa: E402
from downloadkit.downloader import download_song  # noqa: E402
from downloadkit.platforms.base import SongInfo  # noqa: E402

# 一首网易云上「曲库里没有、且需 VIP 才拿得到 320k」的测试曲
SONG = SongInfo(title="若把你", artist="Kirsty刘瑾睿", album="辞九门回忆",
                platform="netease", song_id="865632948", duration=189)


async def main() -> int:
    logged = downloader._ensure_vip_probe()
    print("登录态探测:", logged, "| VIP 开关:", downloader.vip_enabled())
    if not logged:
        print("!! 判为未登录，VIP 路径不会触发 —— 先确认网易云已扫码登录")
        return 2

    out = Path(tempfile.mkdtemp(prefix="dlk_vip_e2e_"))
    try:
        result = await download_song(SONG, output_dir=str(out))
        if not result or not Path(result).exists():
            print("!! 下载失败，目录内容:", [p.name for p in out.iterdir()])
            return 1
        p = Path(result)
        print(f"产物: {p.name}  {p.stat().st_size / 1024 / 1024:.2f} MB")
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration,bit_rate:stream=codec_name,bit_rate",
             "-of", "default=noprint_wrappers=1", str(p)],
            capture_output=True, text=True)
        print("--- ffprobe ---\n" + (probe.stdout.strip() or probe.stderr.strip()[-300:]))
        bitrate_ok = "320000" in probe.stdout or "3201" in probe.stdout
        print("真 320k:", "PASS" if bitrate_ok else "FAIL（可能回退到第三方 128k）")
        return 0 if bitrate_ok else 1
    finally:
        shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    sys.exit(asyncio.run(main()))
