"""CLI 子模块：终端渲染、选集与状态总览（status 等）。

由原 downloadkit/cli.py 拆分而来；跨模块名字经模块对象访问，包级兼容代理见 __init__.py。
"""
from . import _core


def _fmt_duration(sec) -> str:
    """秒数 → h:mm:ss / m:ss（无法解析返回 '-'）。"""
    try:
        sec = int(float(sec))
    except (TypeError, ValueError):
        return "-"
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _public_info(info: dict) -> dict:
    """剥掉 raw（装的是原始对象，不可 JSON 序列化）。"""
    from ..video_service import public_info
    return public_info(info)


def _render_parse(info: dict):
    """显示 parse_url 的结果（非 --json 模式）。"""
    lines = [
        f"[bold]{info.get('title') or '(无标题)'}[/bold]",
        f"[dim]作者:[/dim] {info.get('author') or '-'}    "
        f"[dim]类型:[/dim] {info.get('content_type') or '-'}    "
        f"[dim]时长:[/dim] {_fmt_duration(info.get('duration'))}",
    ]
    if info.get("cover"):
        lines.append(f"[dim]封面:[/dim] {info['cover']}")
    if info.get("suggested_name"):
        lines.append(f"[dim]将保存为:[/dim] [green]{info['suggested_name']}[/green]")
    if info.get("video_url"):
        lines.append(f"[dim]视频地址:[/dim] {str(info['video_url'])[:110]}")
    if info.get("video_urls"):
        lines.append(f"[dim]实况视频:[/dim] {len(info['video_urls'])} 个")
    if info.get("images"):
        lines.append(f"[dim]图片:[/dim] {len(info['images'])} 张")
    if info.get("is_playlist"):
        lines.append(f"[yellow]播放列表:[/yellow] {info.get('entry_count') or '?'} 项"
                     f"（用 -e/--episodes 展开选集）")
    _core.console.print(_core.Panel.fit("\n".join(lines),
                            title=f"{info.get('platform')} 解析结果"))

    formats = info.get("formats")
    if formats:
        table = _core.Table(title="可用格式", show_header=True,
                      header_style="bold magenta")
        table.add_column("quality", style="cyan")
        table.add_column("ext")
        table.add_column("高度", justify="right")
        table.add_column("大小", justify="right")
        for f in formats[:15]:
            size = f.get("filesize")
            human = f"{size / 1048576:.1f} MB" if size else "-"
            table.add_row(str(f.get("quality") or "-"),
                          str(f.get("ext") or "-"),
                          str(f.get("height") or "-"),
                          human)
        _core.console.print(table)


def _render_episodes(r: dict):
    """显示 expand_episodes 的结果。"""
    if not r.get("count"):
        _core.console.print(f"[red]未找到选集: {r.get('error') or '无结果'}[/red]")
        _core.console.print("[dim]可尝试直接解析单集链接[/dim]")
        return
    _core.console.print(_core.Panel.fit(
        f"[bold cyan]{r.get('title') or '(无标题)'}[/bold cyan]\n"
        f"方式: {r.get('method')}  |  选集: {r.get('count')}  "
        f"|  耗时: {r.get('elapsed')}s",
        title="选集展开",
    ))
    for gi, g in enumerate(r.get("groups", []), 1):
        _core.console.print(f"[bold]组 {gi}:[/bold] {g.get('template')} —— "
                      f"[green]{g.get('count')}[/green] 集")
        table = _core.Table(show_header=True, header_style="bold magenta")
        table.add_column("#", style="dim", width=5)
        table.add_column("标题", style="cyan", width=42)
        table.add_column("URL", style="dim", width=50)
        for i, it in enumerate(g.get("items", []), 1):
            table.add_row(str(i), str(it.get("label") or "")[:40],
                          str(it.get("url") or "")[:48])
        _core.console.print(table)


def _render_done(paths):
    """显示 download_parsed 的产物。"""
    if not paths:
        _core.console.print("[yellow]没有产物[/yellow]")
        return
    total = sum(p.stat().st_size for p in paths)
    human = (f"{total / 1048576:.1f} MB" if total > 1048576
             else f"{total / 1024:.1f} KB")
    if len(paths) == 1:
        _core.console.print(f"  [green]Saved[/green] {paths[0]} ({human})")
    else:
        _core.console.print(f"  [green]Saved[/green] {len(paths)} files ({human})")
        for i, p in enumerate(paths, 1):
            s = p.stat().st_size
            sz = f"{s / 1024:.1f} KB" if s < 1048576 else f"{s / 1048576:.1f} MB"
            _core.console.print(f"    {i}. {p.name[:60]} ({sz})")


def _pick_indexes(choice: str, n: int) -> list[int]:
    """'1,3' / '1-4' / 'a' → 0 基索引列表（越界/非法剔除，去重保序）。"""
    choice = (choice or "").strip()
    if not choice:
        return []
    if choice.lower() == "a":
        return list(range(n))
    picked: list[int] = []
    for part in (p.strip() for p in choice.split(",")):
        if not part:
            continue
        if "-" in part:
            try:
                a, b = part.split("-", 1)
                for i in range(int(a), int(b) + 1):
                    if 1 <= i <= n:
                        picked.append(i - 1)
            except ValueError:
                pass
        elif part.isdigit():
            i = int(part)
            if 1 <= i <= n:
                picked.append(i - 1)
    return sorted(dict.fromkeys(picked))


def _parse_selection(choice: str, songs: list) -> list:
    selected = []
    if choice.strip().lower() == "a":
        return songs
    parts = [p.strip() for p in choice.split(",")]
    for part in parts:
        if part.isdigit():
            idx = int(part) - 1
            if 0 <= idx < len(songs):
                selected.append(songs[idx])
        elif "-" in part:
            try:
                start, end = part.split("-", 1)
                for idx in range(int(start) - 1, int(end)):
                    if 0 <= idx < len(songs):
                        selected.append(songs[idx])
            except ValueError:
                pass
    return selected


def _download_selected(selected: list, output_dir: str | None = None):
    _core.console.print(f"\n[bold]正在下载 [cyan]{len(selected)}[/cyan] 首歌曲...[/bold]\n")
    with _core.Progress(
        _core.TextColumn("[progress.description]{task.description}"),
        _core.BarColumn(),
        _core.TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
    ) as progress:
        overall = progress.add_task("[cyan]总体进度", total=len(selected))
        success, failed = 0, 0
        for song in selected:
            task = progress.add_task(f"[dim]{song.title[:30]}", total=100)
            result = _core.run_async(_core.download_song(song, progress=None, output_dir=output_dir))
            progress.update(task, completed=100, visible=False)
            progress.update(overall, advance=1)
            if result:
                success += 1
            else:
                failed += 1

    _core.console.print(f"\n[bold green]完成！[/bold green] 成功 [green]{success}[/green] 首，失败 [red]{failed}[/red] 首")
    dest = output_dir or str(_core.get_download_subdir('music'))
    _core.console.print(f"文件保存在：[dim]{dest}[/dim]")


@_core.main.command()
@_core.click.option("--json", "as_json", is_flag=True, help="输出 JSON（管道/脚本友好）")
def status(as_json):
    """显示当前全局状态概览：服务连通性、队列、收藏、历史与代理。

    各字段含义：
      server_up        — 能否连通正在运行的 DownloadKit 服务
      queue_active     — 当前活跃下载（pending / downloading / paused）
      queue_done       — 已完成数
      queue_failed     — 失败数
      subscriptions    — 订阅创作者数量
      collections      — 收藏歌单数量
      history_count    — 历史总条数
      proxy_mode       — 当前代理模式（direct / system / manual）
    """
    from . import _queue
    from pathlib import Path

    def _try_get(path, fallback=None):
        from . import _queue
        code, data = _queue._queue_api("GET", path)
        if code != 200 or not isinstance(data, dict):
            return fallback
        return data

    def _try_post(path, body=None, fallback=None):
        from . import _queue
        code, data = _queue._queue_api("POST", path, body)
        if code != 200 or not isinstance(data, dict):
            return fallback
        return data

    server_up = False
    queue_info = None
    subscriptions_count = None
    collections_count = None
    history_count = None
    proxy_mode = None

    # 1. 服务连通性
    ok_code, ok_data = _queue._queue_api("GET", "/api/settings/get")
    server_up = ok_code == 200

    if server_up:
        # 2. 队列状态
        queue_info = _try_get("/api/queue/status")

        # 3. 订阅数量
        sub_list = _try_get("/api/subscriptions")
        if isinstance(sub_list, list):
            subscriptions_count = len(sub_list)

        # 4. 收藏数量
        coll_list = _try_get("/api/collections")
        if isinstance(coll_list, list):
            collections_count = len(coll_list)

        # 5. 历史数量
        hist_count = _try_get("/api/history/count")
        if isinstance(hist_count, dict):
            history_count = hist_count.get("count", 0)

        # 6. 代理模式
        cfg = ok_data.get("settings", {}) if isinstance(ok_data, dict) else {}
        proxy_cfg = cfg.get("proxy", {}) if isinstance(cfg, dict) else {}
        proxy_mode = proxy_cfg.get("mode", "unknown")

    if as_json:
        result = {
            "server_up": server_up,
            "queue": queue_info,
            "subscriptions_count": subscriptions_count,
            "collections_count": collections_count,
            "history_count": history_count,
            "proxy_mode": proxy_mode,
        }
        _core.click.echo(_core.json.dumps(result, ensure_ascii=False))
        return

    if not server_up:
        _core.console.print("[red]服务未运行（无法连通）。请确认 DownloadKit 后端已启动。[/red]")
        return

    _core.console.print("[bold]=== DownloadKit 状态 ===[/bold]")

    q = queue_info or {}
    active = q.get("pending", 0) + q.get("downloading", 0) + q.get("paused", 0)
    done = q.get("completed", 0)
    failed = q.get("failed", 0)
    _core.console.print(f"  服务：[green]运行中[/green]")
    _core.console.print(f"  队列 — 活跃 [cyan]{active}[/cyan]  完成 [green]{done}[/green]  失败 [red]{failed}[/red]")

    _core.console.print(f"  订阅创作者：[cyan]{subscriptions_count or 0}[/cyan] 位")
    _core.console.print(f"  收藏歌单：[cyan]{collections_count or 0}[/cyan] 个")
    _core.console.print(f"  历史下载记录：[cyan]{history_count or 0}[/cyan] 条")
    _core.console.print(f"  代理模式：[cyan]{proxy_mode or '未知'}[/cyan]")
