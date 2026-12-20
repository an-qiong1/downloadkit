"""CLI 子模块：抖音分享链接解析下载（douyin）。

由原 downloadkit/cli.py 拆分而来；跨模块名字经模块对象访问，包级兼容代理见 __init__.py。
"""
from . import _core


@_core.main.command()
@_core.click.argument("input_text")
@_core.click.option("-o", "--output", default=None,
              help="输出根目录（产物落在 <目录>/{videos,images,animated}/；"
                   "不指定则落在下载根/<作者目录>/ 下）")
def douyin(input_text: str, output: str | None):
    """Parse a Douyin link or share text and download watermark-free content.

    Supports video, image, and animated content.
    Supports both short links (https://v.douyin.com/xxx/) and full share text.
    """
    url = _core.parse_url(input_text)
    if not url:
        _core.console.print("[red]未在输入中找到抖音链接[/red]")
        return

    from ..batch_adapter import resolve_author_root_smart

    _core.console.print(f"[bold]解析抖音链接:[/bold] [cyan]{url}[/cyan]")

    # Step 1: fetch content
    with _core.console.status("[bold]获取内容信息..."):
        try:
            content = _core.run_async(_core.fetch_content(input_text))
        except ValueError as e:
            _core.console.print(f"[red]{e}[/red]")
            return

    # Display info based on content type
    type_label = "视频" if content.content_type == _core.ContentType.VIDEO else \
                "图文" if content.content_type == _core.ContentType.IMAGE else "动图"

    content_info = f"[bold]{content.title}[/bold]\n" \
                   f"[dim]作者:[/dim] {content.author or '未知'}  |  [dim]ID:[/dim] {content.item_id}  |  [dim]类型:[/dim] {type_label}"

    if content.content_type == _core.ContentType.IMAGE:
        content_info += f"\n[dim]图片数量:[/dim] {len(content.images)}"

    _core.console.print(_core.Panel.fit(content_info, title="抖音内容"))

    # Step 2: download
    _core.console.print(f"\n[bold]下载中...[/bold]")
    with _core.console.status(f"[bold]下载{type_label}..."):
        try:
            target = output if output else resolve_author_root_smart(
                getattr(content, "author_sec_uid", "") or "", content.author)
            paths = _core.run_async(_core.download_content(content, target))
        except ValueError as e:
            _core.console.print(f"[red]下载失败: {e}[/red]")
            return

    if len(paths) == 1:
        path = paths[0]
        size = path.stat().st_size
        human = f"{size / 1048576:.1f} MB" if size > 1048576 else f"{size / 1024:.1f} KB"
        _core.console.print(f"\n[bold green]完成！[/bold green] 已保存到 [green]{path}[/green] ({human})")
    else:
        total_size = sum(p.stat().st_size for p in paths)
        human = f"{total_size / 1048576:.1f} MB" if total_size > 1048576 else f"{total_size / 1024:.1f} KB"
        # output 可能是 None（未指定 -o），此时用产物实际所在目录
        dest = output if output else str(_core.Path(paths[0]).parent)
        _core.console.print(f"\n[bold green]完成！[/bold green] 已保存 {len(paths)} 个文件到 [green]{dest}[/green] ({human})")
        for i, p in enumerate(paths, 1):
            size = p.stat().st_size
            s = f"{size / 1024:.1f} KB" if size < 1048576 else f"{size / 1048576:.1f} MB"
            _core.console.print(f"  {i}. [green]{p.name}[/green] ({s})")
