"""探针：skill 的 QQ provider 能否拿到 320k 直链（用 qqmusic 库签名）。

背景：2026-10-24 我实测 u.y.qq.com 的 vkey 全部返回 10006/500003，
而 skill 用 qqmusic 库的 Android 平台签名 + get_cdn_dispatch 拿直链。
这个方案能否匿名用？需要登录吗？
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, r"C:\Users\AQ\.codex\skills\music-download")

import httpx


async def main():
    print("############ A. qqmusic 库是否可用 ############")
    try:
        from qqmusic import Client, SongFileType, Platform, SongFileInfo
        print("  qqmusic 库导入成功")
    except Exception as e:
        print(f"  导入失败: {type(e).__name__}: {e}")
        return

    print("\n############ B. 匿名客户端能否搜到歌 + 拿直链 ############")
    try:
        async with Client(credential=None, platform=Platform.ANDROID,
                          rate=1, capacity=1) as client:
            client._session.trust_env = False
            res = await client.search.search("晴天 周杰伦")
            rows = res.data.body.song.list
            print(f"  搜索到 {len(rows)} 条")
            for r in rows[:6]:
                print(f"    {r.title!r} | {[s.name for s in (r.singer or [])]} "
                      f"mid={r.mid} interval={r.interval}")

            if not rows:
                print("  匿名搜索无结果")
                return

            # 取一条标题为晴天的
            target = None
            for r in rows:
                if r.title == "晴天":
                    target = r
                    break
            target = target or rows[0]
            print(f"\n  选定: {target.title!r} mid={target.mid}")

            detail = await client.song.get_detail(target.mid)
            print(f"  detail ok, media_mid={detail.track.file.media_mid if detail.track.file else None}")

            for ft, name in [(SongFileType.MP3_320, "mp3_320"),
                             (SongFileType.MP3_128, "mp3_128"),
                             (SongFileType.FLAC, "flac")]:
                try:
                    resp = await client.song.get_song_urls([
                        SongFileInfo(mid=detail.track.mid, file_type=ft,
                                     song_type=detail.track.type,
                                     media_mid=detail.track.file.media_mid
                                     if detail.track.file else None)
                    ])
                    row = resp.data[0]
                    print(f"  {name}: result={row.result} purl={str(row.purl)[:50]}")
                    if row.result == 0 and row.purl:
                        dispatch = await client.song.get_cdn_dispatch()
                        bases = [b for b in dispatch.sip if b.startswith("https://")]
                        if not bases:
                            bases = [b for b in dispatch.sip if b.startswith("http://")]
                        url = (row.purl if row.purl.startswith("http")
                               else bases[0].rstrip("/") + "/" + row.purl.lstrip("/"))
                        print(f"    直链: {url[:120]}")
                        async with httpx.AsyncClient(timeout=40, follow_redirects=True,
                                                     trust_env=False) as c:
                            rr = await c.get(url, headers={
                                "User-Agent": "Mozilla/5.0",
                                "Referer": "https://y.qq.com/"})
                            body = rr.content
                            print(f"    下载: HTTP {rr.status_code} "
                                  f"ct={rr.headers.get('content-type')} "
                                  f"bytes={len(body)} ({len(body)/1024/1024:.2f}MB) "
                                  f"magic={body[:4].hex()}")
                except Exception as e:
                    print(f"  {name}: ERR {type(e).__name__}: {str(e)[:110]}")
    except Exception as e:
        import traceback
        print(f"  ERR {type(e).__name__}: {e}")
        traceback.print_exc()


if __name__ == "__main__":
    asyncio.run(main())
