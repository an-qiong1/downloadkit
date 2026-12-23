"""探针：第三方源给的 128kbps 是什么？是真歌还是平台的降级转码？

对比：同一首歌在「第三方源」与「网易云官方(需登录)」的码率差异。
无登录时无法直连网易云，但可以用公开信息推断：
  - 128kbps / 44.1kHz 是网易云免费用户的**试听音质**
  - 320kbps 是需要 VIP 或单首购买
若第三方源给的都是 128k，说明它们拿到的也是**试音频质**。
"""
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx

from downloadkit.platforms import gequbao, kugou, soda
from downloadkit.utils import resolve_ffprobe

CASES = [("默", "那英"), ("浮夸", "陈奕迅"), ("海阔天空", "Beyond"),
         ("晴天", "周杰伦"), ("稻香", "周杰伦")]


async def probe(name, mod, title, artist):
    try:
        u = await mod.search_and_get_url(title, artist)
    except Exception:
        return None
    if not u:
        return None
    tmp = Path(tempfile.gettempdir()) / f"q_{abs(hash((name,title))) % 10**8}.bin"
    try:
        async with httpx.AsyncClient(timeout=60, follow_redirects=True,
                                     trust_env=False) as c:
            r = await c.get(u, headers={"User-Agent": "Mozilla/5.0"})
            tmp.write_bytes(r.content)
        pr = subprocess.run(
            [resolve_ffprobe(), "-v", "error", "-show_entries",
             "format=duration,bit_rate:stream=codec_name,bit_rate,sample_rate,channels",
             "-of", "json", str(tmp)], capture_output=True, text=True)
        import json
        d = json.loads(pr.stdout or "{}")
        st = (d.get("streams") or [{}])[0]
        fm = d.get("format") or {}
        return {
            "codec": st.get("codec_name"),
            "bitrate": int(st.get("bit_rate") or 0),
            "sr": st.get("sample_rate"),
            "ch": st.get("channels"),
            "dur": float(fm.get("duration") or 0),
            "size": tmp.stat().st_size,
        }
    finally:
        tmp.unlink(missing_ok=True)


async def main():
    print(f"{'源':<9} {'歌':<18} {'codec':<6} {'kbps':>5} {'Hz':>6} {'ch':>3} {'时长':>7}")
    print("-" * 66)
    rows = []
    for title, artist in CASES:
        for name, mod in [("gequbao", gequbao), ("kugou", kugou), ("soda", soda)]:
            info = await probe(name, mod, title, artist)
            if not info:
                continue
            kbps = info["bitrate"] // 1000 if info["bitrate"] else 0
            print(f"{name:<9} {(title+'/'+artist):<18} {str(info['codec']):<6} "
                  f"{kbps:>5} {str(info['sr']):>6} {str(info['ch']):>3} {info['dur']:>7.1f}")
            rows.append(kbps)
    print("-" * 66)
    if rows:
        print(f"样本 {len(rows)} 个，码率集合: {sorted(set(rows))}")
        print("128k = 平台免费/试听音质；320k = 需 VIP 或单首购买")


if __name__ == "__main__":
    asyncio.run(main())
