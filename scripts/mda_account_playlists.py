"""读取网易云账号歌单与红心歌单 —— 供 MDA 子进程在 MDA 自己的 venv 里执行。

由 DLK 后端 downloadkit/netease_account.py 用子进程调用（MDA 的 python 跑本
文件），两者通过 stdout 的单行 JSON 通信，与 scripts/mda_login.py 同一套约定。

为什么单独一个脚本：登录态（MUSIC_U）存在 MDA 的 DPAPI bundle 里，只有 MDA 的
venv 能解；而 DLK 的 .venv 故意不装 pyncm。所以「读你账号里有哪些歌单」也必须
走 MDA python 子进程，DLK 只 orchestrate。

注意：本脚本**只读**。不调用任何写操作（不建歌单、不收藏、不动你账号的数据）。
输出里的 uid 属于账号标识，只用于拼公开歌单链接，不落日志。

用法：
    python scripts/mda_account_playlists.py            # 列歌单（含红心）
    python scripts/mda_account_playlists.py --tracks   # 同时展开每个歌单的曲目
    python scripts/mda_account_playlists.py --playlist <id> --tracks
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _iso(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).astimezone().isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def run(tracks: bool, one_playlist: str = "") -> int:
    import pyncm
    from pyncm.apis import login, playlist as pl_api, track as tr_api, user as us_api
    from music_assistant.credentials import load_bundle

    music_u = load_bundle().get("MUSIC_U", "")
    if not music_u:
        emit({"success": False, "error_code": "not_logged_in",
              "error": "网易云未登录（没有 MUSIC_U）。先在设置 → 账号登录扫码。"})
        return 1

    session = pyncm.Session()
    session.trust_env = False
    session.cookies.set("MUSIC_U", music_u, domain=".music.163.com")

    try:
        try:
            status = login.GetCurrentLoginStatus(session=session)
        except Exception as e:  # noqa: BLE001
            emit({"success": False, "error_code": "status_failed",
                  "error": f"登录态校验失败: {type(e).__name__}: {e}"})
            return 1

        profile = status.get("profile") or {}
        uid = profile.get("userId") or (status.get("account") or {}).get("id")
        if not uid:
            emit({"success": False, "error_code": "expired",
                  "error": "登录态已失效（拿不到用户信息）。重新扫码登录即可。"})
            return 1

        # 指定单个歌单时只展开它
        if one_playlist:
            ids = [one_playlist]
            playlists_meta = []
        else:
            data = us_api.GetUserPlaylists(uid, limit=1000, session=session)
            playlists_meta = data.get("playlist") or []
            ids = []

        result = []
        for pl in playlists_meta:
            entry = {
                "id": str(pl.get("id", "")),
                "name": pl.get("name", ""),
                "track_count": int(pl.get("trackCount") or 0),
                "creator": (pl.get("creator") or {}).get("nickname", ""),
                "created": _iso(pl.get("createTime")),
                "booklet": pl.get("bookletCode", "") or "",
                "subscribed": bool(pl.get("subscribed")),
                "liked": False,
            }
            ids.append(entry["id"])
            result.append(entry)

        if tracks:
            for pid in ids:
                try:
                    info = pl_api.GetPlaylistInfo(pid, session=session)
                    meta = info.get("playlist") or {}
                    raw_ids = [str(t.get("id")) for t in (meta.get("trackIds") or []) if t.get("id")]
                    songs = []
                    for off in range(0, len(raw_ids), 1000):
                        chunk = [int(x) for x in raw_ids[off:off + 1000]]
                        detail = tr_api.GetTrackDetail(chunk, session=session)
                        for row in detail.get("songs") or []:
                            album = row.get("al") or row.get("album") or {}
                            songs.append({
                                "id": str(row.get("id", "")),
                                "title": row.get("name", ""),
                                "artist": " / ".join(
                                    a.get("name", "") for a in
                                    (row.get("ar") or row.get("artists") or []) if a.get("name")),
                                "album": album.get("name", ""),
                                "duration_ms": int(row.get("dt") or row.get("duration") or 0),
                            })
                    meta_out = {"id": pid, "name": meta.get("name", ""),
                                "track_count": int(meta.get("trackCount") or len(songs))}
                    for item in result:
                        if item["id"] == pid:
                            item["songs"] = songs
                            item["name"] = item["name"] or meta_out["name"]
                            break
                    else:
                        meta_out["songs"] = songs
                        result.append(meta_out)
                except Exception as e:  # noqa: BLE001
                    for item in result:
                        if item["id"] == pid:
                            item["error"] = f"{type(e).__name__}: {e}"
                    emit({"success": False, "stage": "playlist_warn", "id": pid,
                          "error": f"{type(e).__name__}: {e}"})

        # 标记「我喜欢的音乐」（红心）：网易云返回的名字带用户昵称前缀
        # （实测「安琼Al喜欢的音乐」），按子串判定而不是全等。
        for item in result:
            if "喜欢的音乐" in (item.get("name") or ""):
                item["liked"] = True

        emit({"success": True, "provider": "netease",
              "nickname": profile.get("nickname", ""),
              "vip_type": (status.get("vipType") or (profile.get("vipType") or 0)),
              "fetched_at": datetime.now(timezone.utc).astimezone().isoformat(),
              "playlists": result, "total": len(result)})
        return 0
    except Exception as e:  # noqa: BLE001
        emit({"success": False, "error_code": "unexpected",
              "error": f"{type(e).__name__}: {e}"})
        return 1
    finally:
        try:
            session.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--tracks", action="store_true", help="展开每个歌单的曲目")
    ap.add_argument("--playlist", type=str, default="", help="只取指定歌单 ID")
    args = ap.parse_args()
    sys.exit(run(tracks=args.tracks, one_playlist=args.playlist))
