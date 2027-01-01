# -*- coding: utf-8 -*-
"""重复文件只读扫描（优化建议 7 → 待办 1.4）。

只报告、不删除：本模块只 stat 并读取文件内容算哈希，没有任何写/删操作；
配套路由 GET /api/files/duplicates 也只返回报告。

判定分三层，尽量少读盘：
1. 大小：大小唯一的文件不可能逐字节相同，直接跳过不算哈希；
2. 快速指纹：同大小的文件取「首 256KB + 尾 256KB + 文件大小」做 sha256，
   先把只是大小碰巧一样的文件过滤掉（大视频不用整文件读）；
3. 完整 sha256：仅对快速指纹相同的候选做全量哈希，确认逐字节一致。

另外把「文件名相同但内容不同」的文件单独归组列出（常见于不同平台/音质
的同一首歌，或作者目录下的重名文件），只提示人工核对，不计入可释放空间。
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path

# 与文件页 _scan_files_sync 的 media_exts 保持一致
MEDIA_EXTS = {'.mp3', '.m4a', '.flac', '.wav', '.ogg', '.webm', '.mp4',
              '.jpg', '.jpeg', '.png', '.gif', '.webp'}

QUICK_BYTES = 256 * 1024
_CHUNK = 1024 * 1024


def _iter_media_entries(download_dir: Path):
    """递归列出下载目录下的媒体文件（跳过 . / _ 开头的目录与文件）。

    返回 [{path(相对路径, / 分隔), abs, name, size, time}]；stat 失败的文件跳过。
    """
    entries = []
    if not download_dir.exists():
        return entries
    for dirpath, dirnames, filenames in os.walk(download_dir, followlinks=False):
        # 原地裁剪子目录：隐藏目录与内部目录不看（与文件页口径一致）
        dirnames[:] = sorted(
            d for d in dirnames if not d.startswith(('.', '_'))
        )
        for name in sorted(filenames):
            if name.startswith(('.', '_')):
                continue
            if Path(name).suffix.lower() not in MEDIA_EXTS:
                continue
            abs_path = Path(dirpath) / name
            try:
                st = abs_path.stat()
            except OSError:
                continue
            if not abs_path.is_file():
                continue
            try:
                rel = abs_path.relative_to(download_dir).as_posix()
            except ValueError:
                continue
            entries.append({
                'path': rel,
                'abs': str(abs_path),
                'name': name,
                'size': st.st_size,
                'time': st.st_mtime,
            })
    return entries


def _quick_hash(abs_path: str, size: int, quick_bytes: int) -> str:
    h = hashlib.sha256()
    h.update(str(size).encode('ascii'))
    with open(abs_path, 'rb') as f:
        h.update(f.read(quick_bytes))
        if size > quick_bytes:
            f.seek(max(0, size - quick_bytes))
            h.update(f.read(quick_bytes))
    return h.hexdigest()


def _full_hash(abs_path: str) -> str:
    h = hashlib.sha256()
    with open(abs_path, 'rb') as f:
        while True:
            chunk = f.read(_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _public(entry: dict) -> dict:
    return {'path': entry['path'], 'name': entry['name'],
            'size': entry['size'], 'time': entry['time']}


def scan_duplicates(download_dir, *, quick_bytes: int = QUICK_BYTES) -> dict:
    """扫描下载目录里的重复文件，返回报告（不改动任何文件）。"""
    t0 = time.monotonic()
    download_dir = Path(download_dir)
    entries = _iter_media_entries(download_dir)

    # 1) 按大小分组，大小唯一的直接排除
    by_size: dict[int, list[dict]] = {}
    for e in entries:
        by_size.setdefault(e['size'], []).append(e)

    full_hashed = 0
    exact_map: dict[tuple[int, str], list[dict]] = {}
    for size, group in by_size.items():
        if len(group) < 2:
            continue
        # 2) 快速指纹过滤
        by_quick: dict[str, list[dict]] = {}
        for e in group:
            try:
                q = _quick_hash(e['abs'], size, quick_bytes)
            except OSError:
                continue
            e['_identity'] = 'quick:' + q
            by_quick.setdefault(q, []).append(e)
        # 3) 快速指纹命中才做全量 sha256
        for cands in by_quick.values():
            if len(cands) < 2:
                continue
            for e in cands:
                try:
                    fh = _full_hash(e['abs'])
                except OSError:
                    continue
                full_hashed += 1
                e['_identity'] = 'full:' + fh
                exact_map.setdefault((size, fh), []).append(e)

    # 唯一大小 / 唯一快速指纹的文件没算过全量哈希，用自己的分组身份兜底
    for e in entries:
        e.setdefault('_identity', f'size:{e["size"]}')

    exact_groups = []
    for (size, fh), group in exact_map.items():
        if len(group) < 2:
            continue
        # 最早的当「建议保留」，其余是多余的副本
        group.sort(key=lambda x: (x['time'], x['path']))
        exact_groups.append({
            'size': size,
            'hash': fh,
            'count': len(group),
            'reclaimable': size * (len(group) - 1),
            'files': [_public(x) for x in group],
        })
    exact_groups.sort(key=lambda g: (-g['reclaimable'], g['files'][0]['path']))

    # 同名但内容不同（按文件名小写归组；全部内容相同的组已被上面覆盖，不算）
    by_name: dict[str, list[dict]] = {}
    for e in entries:
        by_name.setdefault(e['name'].lower(), []).append(e)
    same_name_groups = []
    for _key, group in by_name.items():
        if len(group) < 2:
            continue
        identities = {e['_identity'] for e in group}
        if len(identities) < 2:
            continue
        group.sort(key=lambda x: (x['time'], x['path']))
        same_name_groups.append({
            'name': group[0]['name'],
            'count': len(group),
            'files': [_public(x) for x in group],
        })
    same_name_groups.sort(key=lambda g: (-g['count'], g['name']))

    summary = {
        'duplicate_groups': len(exact_groups),
        'duplicate_files': sum(g['count'] - 1 for g in exact_groups),
        'reclaimable_bytes': sum(g['reclaimable'] for g in exact_groups),
        'same_name_groups': len(same_name_groups),
    }
    return {
        'scanned': len(entries),
        'full_hashed': full_hashed,
        'elapsed_ms': int((time.monotonic() - t0) * 1000),
        'exact_groups': exact_groups,
        'same_name_groups': same_name_groups,
        'summary': summary,
    }
