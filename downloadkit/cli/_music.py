"""CLI 子模块：音乐搜索与下载（search / playlist / download）。

由原 downloadkit/cli.py 拆分而来；跨模块名字经模块对象访问，包级兼容代理见 __init__.py。
"""
from . import _core


@_core.main.command()
@_core.click.argument("keyword")
@_core.click.option("-n", "--count", default=20, show_default=True, help="返回条数（默认 20）")
@_core.click.option("-s", "--select", "sel", type=str, default=None, help="直接选曲：如 16 或 1,3,5 或 1-3，不交互")
def search(keyword: str, count: int, sel: str):
    """跨平台搜索歌曲（网易云 / QQ 音乐等）并选曲下载。"""
    from . import _render
    _core.console.print(f"[bold]搜索中:[/bold] [cyan]{keyword}[/cyan]")

    songs = _core.run_async(_core.search_all(keyword, limit=count))

    if not songs:
        _core.console.print("[red]未找到歌曲。[/red]")
        return

    table = _core.Table(title=f"搜索结果 · {keyword}", show_header=True, header_style="bold magenta")
    table.add_column("#", style="dim", width=4)
    table.add_column("Title", style="cyan", width=30)
    table.add_column("Artist", style="green", width=20)
    table.add_column("Album", style="yellow", width=20)
    table.add_column("Platform", style="blue", width=10)

    for i, s in enumerate(songs, 1):
        table.add_row(
            str(i),
            s.title[:28] + ".." if len(s.title) > 30 else s.title,
            s.artist[:18] + ".." if len(s.artist) > 20 else s.artist,
            s.album[:18] + ".." if len(s.album) > 20 else s.album,
            s.platform.upper(),
        )

    _core.console.print(table)

    if sel:
        selected = _render._parse_selection(sel, songs)
    else:
        choice = _core.click.prompt(
            "输入编号下载（逗号分隔，a=全部，q=退出）",
            default="q",
            show_default=False,
        )
        if choice.lower() == "q":
            return
        selected = _render._parse_selection(choice, songs)

    if not selected:
        _core.console.print("[yellow]没有选中歌曲。[/yellow]")
        return

    _render._download_selected(selected, output_dir=None)


@_core.main.command()
@_core.click.argument("url")
@_core.click.option("-o", "--output", default=None,
              help="输出根目录（不指定则用设置里的音乐下载目录）")
@_core.click.option("--dry-run", is_flag=True,
              help="只预览歌单内容，不实际下载")
def playlist(url: str, output: str | None, dry_run: bool):
    """导入歌单并批量下载（QQ 音乐 / 网易云 / 汽水 / 酷狗概念版）。"""
    with _core.console.status("[bold]解析歌单中...[/bold]"):
        try:
            pl = _core.run_async(_core.parse_playlist(url))
        except ValueError as e:
            _core.console.print(f"[red]{e}[/red]")
            return

    _core.console.print(_core.Panel.fit(
        f"[bold cyan]{pl.name}[/bold cyan]\n"
        f"Platform: {pl.platform}  |  Tracks: {pl.song_count}\n"
        f"{pl.description[:100] if pl.description else ''}",
        title="歌单信息",
    ))

    if not pl.songs:
        _core.console.print("[yellow]歌单为空。[/yellow]")
        return

    if dry_run:
        _core.console.print(f"\n[dark_orange]·dry-run：共 {len(pl.songs)} 首，以下曲目将被下载：[/dark_orange]")
        for i, song in enumerate(pl.songs, 1):
            _core.console.print(f"  {i}. [cyan]{song.title}[/cyan] — [dim]{song.artist}[/dim]")
        return

    if not _core.click.confirm("下载全部歌曲？"):
        return

    _core.console.print(f"\n[bold]正在下载 {len(pl.songs)} 首歌曲...[/bold]\n")

    with _core.Progress(
        _core.TextColumn("[progress.description]{task.description}"),
        _core.BarColumn(),
        _core.TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
        _core.TextColumn("*"),
        _core.TextColumn("{task.completed}/{task.total}"),
    ) as progress:
        overall = progress.add_task("[cyan]总体进度", total=len(pl.songs))
        success, failed = 0, 0
        for i, song in enumerate(pl.songs):
            task = progress.add_task(f"[dim]{song.title[:30]}", total=100)
            result = _core.run_async(_core.download_song(song, progress=None, output_dir=output))
            progress.update(task, completed=100, visible=False)
            progress.update(overall, advance=1,
                          description=f"[cyan]总体进度 ({i+1}/{len(pl.songs)})")
            if result:
                success += 1
            else:
                failed += 1

    _core.console.print(f"\n[bold green]完成！[/bold green] 成功 [green]{success}[/green] 首，失败 [red]{failed}[/red] 首")


@_core.main.command()
@_core.click.argument("identifier")
@_core.click.option("-o", "--output", default=None,
              help="输出目录（不指定则用设置里的音乐下载目录）")
@_core.click.option("--dry-run", is_flag=True,
              help="只预览歌曲信息，不实际下载")
def download(identifier: str, output: str | None, dry_run: bool):
    """按链接或 ID 直接下载一首歌。"""
    if "://" not in identifier:
        _core.console.print("[yellow]请提供歌曲链接，或使用 search 命令搜索。[/yellow]")
        return

    from ..playlist import parse_playlist
    try:
        pl = _core.run_async(parse_playlist(identifier))
        if len(pl.songs) == 1:
            song = pl.songs[0]
        else:
            _core.console.print(f"[yellow]这是歌单（{len(pl.songs)} 首），请用 playlist 命令。[/yellow]")
            return
    except Exception:
        _core.console.print("[red]无法解析该链接。[/red]")
        return

    _core.console.print(f"[bold]正在下载:[/bold] {song.title} - {song.artist}")
    if dry_run:
        _core.console.print(f"[dim]·dry-run：跳过下载，仅预览「{song.title} - {song.artist}」[/dim]")
        return
    with _core.console.status("[bold]下载中..."):
        result = _core.run_async(_core.download_song(song, progress=None, output_dir=output))
    if result:
        _core.console.print(f"[green]已保存到:[/green] {result}")
    else:
        _core.console.print("[red]下载失败[/red]")
