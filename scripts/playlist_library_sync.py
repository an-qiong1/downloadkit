#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""歌单 × 本地曲库 差集同步器。

用途：你收藏/解析出一个歌单后，跳过曲库里已经有的歌，只下载缺的那些。
不依赖软件 UI，命令行直接跑。

原理：
  1. parse_playlist(歌单链接) 解析出歌曲列表（标题+歌手）
  2. 读 C:\\Users\\AQ\\Music\\_meta\\manifest\\pc_latest.jsonl 当"曲库已有"索引
     （这是你现成的快照，2116 首带 tag_title/tag_artist，不用重新扫）
  3. 用「歌名+歌手」归一化做集合差集，算出歌单里缺的歌
  4. 默认 dry-run 只列清单；加 --download 才真正下载缺失的歌

匹配口径（保守，宁可多下不误杀）：
  - 歌名+歌手都要对上才算"已有"
  - 归一化：NFKC + 小写 + 去首尾空白 + 压缩内部空白
  - 歌手按 / & 、 , 等分隔符拆成集合比对（顺序无关）
  - 不做版本后缀剥离：带 (Live)/(Remix)/(DJ版) 的算不同曲 → 会重新下
    （避免把你要的版本当成已有而漏下）

用法（在 downloadkit 仓库根目录跑）：
  # 1. 先更新曲库索引（如果你最近动过曲库）
  python "C:\\Users\\AQ\\Music\\_meta\\tools\\make_manifest.py"

  # 2. 看差集（默认只列，不下载）
  python scripts/playlist_library_sync.py "https://t1.kugou.com/1wRkn2fG8V2"

  # 3. 确认没问题，加 --download 只下缺的
  python scripts/playlist_library_sync.py "https://t1.kugou.com/1wRkn2fG8V2" --download

  # 4. 指定输出到曲库同步子目录（默认下到 Downloads 暂存夹，定稿后再落库）
  python scripts/playlist_library_sync.py "<歌单链接>" --download --out "C:\\Users\\AQ\\Music\\曲库同步\\中文"

  # 5. 把差集清单存文件
  python scripts/playlist_library_sync.py "<歌单链接>" --list-out 缺歌清单.txt

  # 6. 下载某个已收藏的歌单（读收藏库里缓存的曲目，不用重新解析）
  python scripts/playlist_library_sync.py --collection 3

  # 7. 收藏歌单可能更新过：先刷新缓存，再按差集只下缺的
  python scripts/playlist_library_sync.py --collection 3 --refresh --download

输入二选一：位置参数 <歌单链接>  或  --collection <收藏ID>（不能都给）。

其它参数：
  --index <路径>   指定曲库索引 jsonl（默认 pc_latest.jsonl）
  --loose          只按歌名比对（覆盖更全，但可能误杀同名不同曲）
  --refresh        配合 --collection：重新解析链接刷新收藏缓存后再算差集
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
import unicodedata
from pathlib import Path

# stdout 强制 UTF-8（终端 GBK 会显示乱码，但文件/数据本身没问题）
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_INDEX = Path(r"C:\Users\AQ\Music\_meta\manifest\pc_latest.jsonl")
DEFAULT_OUT = Path(r"C:\Users\AQ\Downloads\DownloadKit\music")

# 歌手字符串里常见的分隔符（全角半角都算）
_ARTIST_SEP = "/&、,，;；|\\"


def norm(text: str) -> str:
    """歌名/歌手归一化：NFKC + 小写 + 去空白。"""
    if not text:
        return ""
    s = unicodedata.normalize("NFKC", str(text)).lower()
    return " ".join(s.split())


def artist_key(text: str) -> frozenset[str]:
    """歌手归一化为集合（按分隔符拆开，顺序无关）。"""
    parts = []
    for chunk in unicodedata.normalize("NFKC", str(text or "")).lower().split("/"):
        for piece in chunk.replace("&", "/").replace("、", "/").replace(",", "/") \
                          .replace("，", "/").replace(";", "/").replace("；", "/") \
                          .replace("|", "/").replace("\\", "/").split("/"):
            p = " ".join(piece.split())
            if p:
                parts.append(p)
    return frozenset(parts)


def song_key(title: str, artist: str, loose: bool = False):
    """生成比对键。loose=True 时只按歌名。"""
    t = norm(title)
    if not t:
        return None
    return t if loose else (t, artist_key(artist))


def load_library(index_path: Path, loose: bool = False) -> set:
    """从 pc_latest.jsonl 读曲库，返回归一化后的键集合。"""
    keys: set = set()
    if not index_path.exists():
        raise FileNotFoundError(f"曲库索引不存在: {index_path}\n请先跑 make_manifest.py")
    with index_path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            k = song_key(row.get("tag_title", ""), row.get("tag_artist", ""), loose)
            if k:
                keys.add(k)
    return keys



def load_staged(out_dir: Path, loose: bool = False) -> set:
    """把下载暂存夹里已有的音频也算作"已有"，避免同一首歌每轮重复下载。

    暂存夹为空 / 不存在时返回空集合；单个文件读标签失败只跳过，不影响整体。
    """
    keys: set = set()
    if not out_dir or not out_dir.exists():
        return keys
    try:
        from mutagen import File as _MFile
    except Exception:
        return keys
    for p in sorted(out_dir.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in (".mp3", ".flac", ".m4a"):
            continue
        try:
            af = _MFile(str(p))
        except Exception:
            continue
        if af is None or af.tags is None:
            continue
        try:
            title = str(af.tags.get("TIT2", af.tags.get("©nam", "")) or "").strip()
            artist = str(af.tags.get("TPE1", af.tags.get("©ART", "")) or "").strip()
        except Exception:
            continue
        k = song_key(title, artist, loose)
        if not k:
            k = song_key(p.stem.split(" - ")[0], "", loose)
        if k:
            keys.add(k)
    return keys

def load_collection(collection_id: int):
    """从收藏库读一个已收藏歌单，返回 (name, platform, [(title, artist), ...])。

    收藏库的曲目是当初解析时缓存下来的，直接读、不用联网。
    """
    from downloadkit import collection
    c = collection.get_collection(collection_id)
    if not c:
        raise ValueError(f"收藏 ID {collection_id} 不存在；先跑 `python -m downloadkit.cli collections list` 看有哪些")
    tracks = [(t.get("title", ""), t.get("artist", "")) for t in c.get("tracks", [])]
    return c.get("name") or "收藏歌单", c.get("platform") or "", tracks


async def main() -> None:
    ap = argparse.ArgumentParser(description="歌单 × 本地曲库 差集同步（跳过已有，只下缺的）")
    ap.add_argument("url", nargs="?", default=None, help="歌单链接（与 --collection 二选一）")
    ap.add_argument("--collection", type=int, default=None, help="已收藏歌单的 ID（与位置参数二选一）")
    ap.add_argument("--refresh", action="store_true", help="配合 --collection：先重新解析刷新收藏缓存")
    ap.add_argument("--index", type=Path, default=DEFAULT_INDEX, help="曲库索引 jsonl")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="下载输出目录")
    ap.add_argument("--download", action="store_true", help="真正下载缺的歌（默认只列清单）")
    ap.add_argument("--loose", action="store_true", help="只按歌名比对（可能误杀同名不同曲）")
    ap.add_argument("--list-out", type=Path, default=None, help="把缺歌清单写到文件")
    args = ap.parse_args()

    if bool(args.url) == bool(args.collection):
        ap.error("必须且只能给一个输入：位置参数 <歌单链接>  或  --collection <收藏ID>")

    # 1. 解析歌单：链接直接解析；收藏则读缓存（可选先刷新）
    from downloadkit.playlist import parse_playlist
    from downloadkit.platforms.base import SongInfo

    if args.collection is not None:
        if args.refresh:
            from downloadkit import collection
            print(f"[1/3] 刷新收藏 #{args.collection} ...")
            collection.refresh_collection(args.collection)
        pl_name, pl_platform, tracks = load_collection(args.collection)
        songs = [SongInfo(title=t, artist=a, platform=pl_platform) for t, a in tracks]
        print(f"[1/3] 读收藏《{pl_name}》共 {len(tracks)} 首（{pl_platform}）")
    else:
        print(f"[1/3] 解析歌单: {args.url}")
        pl = await parse_playlist(args.url)
        pl_name, pl_platform = pl.name, pl.platform
        songs = pl.songs
        print(f"[1/3] 歌单《{pl_name}》共 {pl.song_count} 首（{pl_platform}）")

    # 2. 读曲库索引
    print(f"[2/3] 读曲库索引: {args.index}")
    lib = load_library(args.index, args.loose)
    staged = load_staged(args.out if hasattr(args, "out") else DEFAULT_OUT, args.loose)
    lib |= staged
    print(f"      曲库已有 {len(lib)} 首（其中暂存夹新下 {len(staged)} 首，归一化键）")

    # 3. 算差集
    missing = []
    skipped = 0
    for s in songs:
        k = song_key(s.title, s.artist, args.loose)
        if k and k in lib:
            skipped += 1
        else:
            missing.append(s)
    print(f"[3/3] 差集: 已有 {skipped} 首跳过，缺 {len(missing)} 首需下载")

    # 输出缺歌清单
    lines = [f"歌单《{pl_name}》缺歌清单（共 {len(missing)} 首）", ""]
    for i, s in enumerate(missing, 1):
        lines.append(f"{i}. {s.title} - {s.artist}")
    report = "\n".join(lines)
    print("\n" + report)

    if args.list_out:
        args.list_out.write_text(report, encoding="utf-8")
        print(f"\n清单已写入: {args.list_out}")

    if not args.download:
        print("\n[dry-run] 未下载。确认后加 --download 只下这些缺的歌。")
        return

    # 4. 下载缺歌
    from downloadkit.downloader import download_song
    print(f"\n开始下载 {len(missing)} 首 → {args.out}")
    ok = fail = 0
    for i, s in enumerate(missing, 1):
        print(f"  [{i}/{len(missing)}] {s.title} - {s.artist}")
        result = await download_song(s, output_dir=str(args.out))
        if result:
            ok += 1
        else:
            fail += 1
    print(f"\n完成: 成功 {ok} 首，失败 {fail} 首")


if __name__ == "__main__":
    asyncio.run(main())
