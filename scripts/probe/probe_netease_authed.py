"""探针：登录后网易云官方直链实测 —— 码率、版本标识、封面歌词。

这是决定 DownloadKit 接入方式的关键验证：
  1. 登录后能否拿到直链
  2. 实际码率是多少（真 320k? 还是 128k?）
  3. 能否拿到 album_id / track_no（确定的录音版本标识）
  4. 歌词与封面
"""
import asyncio
import subprocess
import sys
import tempfile
from pathlib import Path

SKILL_ROOT = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0")
sys.path.insert(0, str(SKILL_ROOT))

SONGS = [("186016", "晴天", "周杰伦"), ("185809", "青花瓷", "周杰伦"),
         ("185908", "稻香", "周杰伦"), ("347208", "起风了", "买辣椒也用券")]


async def main():
    from music_assistant.providers.netease import NeteaseProvider
    from music_assistant.models import Track, AssistantError

    p = NeteaseProvider(use_credentials=True)
    print("=== auth_status ===")
    print(" ", p.auth_status())

    for sid, title, artist in SONGS:
        print(f"\n=== {title} / {artist} (id={sid}) ===")
        try:
            track = p.song(sid)
            print(f"  track: title={track.title!r} artist={track.artist!r} "
                  f"album={track.album!r} album_id={track.album_id!r} "
                  f"disc={track.disc} track_no={track.track} dur={track.duration_ms}ms")
        except Exception as e:
            print(f"  song() ERR {type(e).__name__}: {e}")
            continue

        for q in ("best", "mp3"):
            try:
                s = p.stream(track, q)
                print(f"  quality={q:<6} -> actual={s.actual_quality:<10} "
                      f"br={s.bitrate} size={s.size} trial={s.trial} "
                      f"md5={s.md5[:12] if s.md5 else '-'}")
                if s.url:
                    print(f"      url host: {s.url.split('/')[2]}")
                    # 实测码率
                    import httpx
                    tmp = Path(tempfile.gettempdir()) / f"mda_{sid}.bin"
                    async with httpx.AsyncClient(timeout=90, follow_redirects=True,
                                                 trust_env=False) as c:
                        r = await c.get(s.url, headers={"User-Agent": "Mozilla/5.0"})
                        tmp.write_bytes(r.content)
                    pr = subprocess.run(
                        ["ffprobe", "-v", "error", "-show_entries",
                         "format=duration,bit_rate:stream=codec_name,bit_rate,sample_rate",
                         "-of", "json", str(tmp)], capture_output=True, text=True)
                    import json
                    d = json.loads(pr.stdout or "{}")
                    st = (d.get("streams") or [{}])[0]
                    fm = d.get("format") or {}
                    kbps = int(st.get("bit_rate") or 0) // 1000
                    print(f"      实测: {st.get('codec_name')} {kbps}kbps "
                          f"{st.get('sample_rate')}Hz dur={float(fm.get('duration') or 0):.1f}s "
                          f"size={tmp.stat().st_size}")
                    tmp.unlink(missing_ok=True)
            except AssistantError as e:
                print(f"  quality={q:<6} -> ERR[{e.code}] {e}")
            except Exception as e:
                print(f"  quality={q:<6} -> EXC {type(e).__name__}: {str(e)[:90]}")


if __name__ == "__main__":
    asyncio.run(main())
