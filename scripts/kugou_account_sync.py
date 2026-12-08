#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""酷狗账号 → 本地曲库 差集同步器（登录之后直接同步歌单）。

用途：在 DLK 里扫码登录酷狗之后，不用复制任何歌单链接，直接把你账号里的
「我的收藏 / 自建歌单」同步进曲库：跳过已有的，只下缺的。

与网易云那套的区别：网易云登录态存在 MDA 的 DPAPI 里，必须起 MDA python 子进程；
**酷狗是 DLK 自研的官方接口**（login-user.kugou.com 出码拿 token），token 存在
~/.downloadkit/cookies/kugou.json，所以本脚本直接 import 后端模块，不用子进程。

前提：DLK 里酷狗已扫码登录（设置 → 账号登录 → 酷狗「扫码登录」）。

原理（与 netease_account_sync.py 同口径，复用它的归一化键）：
  1. 后端拉你账号的歌单列表（展开曲目）
  2. 读 C:\\Users\\AQ\\Music\\_meta\\manifest\\pc_latest.jsonl 当"曲库已有"索引
  3. 歌名+歌手归一化做差集
  4. 默认 dry-run 只列清单；加 --download 才真正下载缺失的歌

用法（在 downloadkit 仓库根目录跑）：
  # 0. 曲库最近动过的话先更新索引
  python "C:\\Users\\AQ\\Music\\_meta\\tools\\make_manifest.py"

  # 1. 只看账号里有哪些歌单
  python scripts/kugou_account_sync.py --list

  # 2. 同步收藏/喜欢的歌单，先看差集（不下载）
  python scripts/kugou_account_sync.py --liked

  # 3. 确认后真下缺的
  python scripts/kugou_account_sync.py --liked --download

  # 4. 按名字/序号选具体歌单（可多选，逗号分隔）
  python scripts/kugou_account_sync.py --pick 自建,睡前
  python scripts/kugou_account_sync.py --pick 0,2 --download

  # 5. 全部歌单一次同步
  python scripts/kugou_account_sync.py --all --download

其它参数：
  --index <路径>   曲库索引 jsonl（默认 pc_latest.jsonl）
  --out <路径>     下载输出目录（默认 C:\\Users\\AQ\\Downloads\\DownloadKit\\music 暂存夹）
  --loose          只按歌名比对（覆盖更全，可能误杀同名不同曲）
  --json <路径>    把拉到的账号歌单原始数据存一份，方便排查
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

DEFAULT_INDEX = Path(r"C:\Users\AQ\Music\_meta\manifest\pc_latest.jsonl")
DEFAULT_OUT = Path(r"C:\Users\AQ\Downloads\DownloadKit\music")

# 复用网易云那套差集口径，避免两个脚本判重规则漂移
from netease_account_sync import load_library, norm, pick_playlists  # noqa: E402
from netease_account_sync import song_key  # noqa: E402


def print_listing(payload: dict) -> None:
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    out.write(f"酷狗账号（uid={payload.get('userid','')}）  共 {payload.get('total',0)} 个歌单\n\n")
    out.write("序号  歌单名                            曲目  标记\n")
    for i, p in enumerate(payload.get("playlists") or []):
        mark = []
        if p.get("liked"):
            mark.append("收藏")
        if p.get("subscribed"):
            mark.append("订阅")
        if p.get("error"):
            mark.append(f"展开失败({p['error'][:30]})")
        out.write(f"{i:>3}   {p.get('name',''):<30} {p.get('track_count',0):>5}  {' '.join(mark)}\n")
    out.flush()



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

async def main() -> None:
    ap = argparse.ArgumentParser(description="酷狗账号 → 本地曲库 差集同步（登录后可直接同步歌单）")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true", help="只列账号里的歌单")
    g.add_argument("--liked", action="store_true", help="同步收藏/喜欢的歌单")
    g.add_argument("--all", action="store_true", help="同步账号里全部歌单")
    g.add_argument("--pick", type=str, default="", help="按名字或序号选歌单，逗号分隔")
    ap.add_argument("--index", type=Path, default=DEFAULT_INDEX, help="曲库索引 jsonl")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="下载输出目录")
    ap.add_argument("--download", action="store_true", help="真正下载缺的歌（默认只列清单）")
    ap.add_argument("--loose", action="store_true", help="只按歌名比对（可能误杀同名不同曲）")
    ap.add_argument("--list-out", type=Path, default=None, help="把缺歌清单写到文件")
    ap.add_argument("--json", type=Path, default=None, help="把账号歌单原始 JSON 存一份")
    args = ap.parse_args()

    from downloadkit.kugou_login import fetch_account_playlists, is_logged_in

    if not is_logged_in():
        print("[X] 酷狗还没登录：打开 DLK → 设置 → 账号登录 → 酷狗「扫码登录」，"
              "用酷狗音乐 App 扫一次即可。")
        return

    print("[1/4] 读取酷狗账号歌单……")
    payload = await fetch_account_playlists(with_tracks=not args.list)
    if not payload.get("success"):
        print(f"[X] {payload.get('error','读取失败')}")
        return
    if args.json:
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"      原始数据已存: {args.json}")

    if args.list:
        print_listing(payload)
        return

    selected = pick_playlists(
        payload,
        "liked" if args.liked else ("all" if getattr(args, "all") else "pick"),
        args.pick,
    )
    total_in = 0
    for p in selected:
        if p.get("error"):
            print(f"      注意：《{p['name']}》曲目展开失败（{p['error'][:60]}），已跳过")
            continue
        total_in += len(p.get("songs") or [])
    print(f"      选中 {len(selected)} 个歌单，共 {total_in} 首（去重前）")

    print(f"[2/4] 读曲库索引: {args.index}")
    lib = load_library(args.index, args.loose)
    staged = load_staged(args.out if hasattr(args, "out") else DEFAULT_OUT, args.loose)
    lib |= staged
    print(f"      曲库已有 {len(lib)} 首（其中暂存夹新下 {len(staged)} 首，归一化键）")

    print("[3/4] 算差集……")
    from downloadkit.platforms.base import SongInfo
    missing: list[SongInfo] = []
    seen: set = set()
    skipped = 0
    for p in selected:
        for s in p.get("songs") or []:
            k = song_key(s.get("title", ""), s.get("artist", ""), args.loose)
            if not k:
                continue
            if k in lib or k in seen:
                skipped += 1
                continue
            seen.add(k)
            missing.append(SongInfo(
                title=s.get("title", ""), artist=s.get("artist", ""),
                album=s.get("album", ""),
                duration=int(s.get("duration_ms") or 0) // 1000,
                platform="kugou", song_id=str(s.get("id", "")),
            ))
    names = "、".join(p.get("name", "") for p in selected)
    print(f"      已有 {skipped} 首跳过，缺 {len(missing)} 首需下载")

    lines = [f"酷狗歌单《{names}》缺歌清单（共 {len(missing)} 首）", ""]
    for i, s in enumerate(missing, 1):
        lines.append(f"{i}. {s.title} - {s.artist}")
    report = "\n".join(lines)
    print("\n" + report)

    if args.list_out:
        args.list_out.write_text(report, encoding="utf-8")
        print(f"\n清单已写入: {args.list_out}")

    if not missing:
        print("\n曲库已齐全，无需下载。")
        return
    if not args.download:
        print("\n[dry-run] 未下载。确认后加 --download 只下这些缺的歌。")
        return

    from downloadkit.downloader import download_song
    print(f"\n[4/4] 开始下载 {len(missing)} 首 → {args.out}")
    ok = fail = 0
    for i, s in enumerate(missing, 1):
        print(f"  [{i}/{len(missing)}] {s.title} - {s.artist}")
        try:
            result = await download_song(s, output_dir=str(args.out))
        except Exception as e:  # noqa: BLE001
            print(f"      失败: {type(e).__name__}: {e}")
            result = None
        if result:
            ok += 1
        else:
            fail += 1
    print(f"\n完成: 成功 {ok} 首，失败 {fail} 首")


if __name__ == "__main__":
    asyncio.run(main())
