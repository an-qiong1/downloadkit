"""CLI 子模块：通用视频解析与下载（parse / video）。

由原 downloadkit/cli.py 拆分而来；跨模块名字经模块对象访问，包级兼容代理见 __init__.py。
"""
from . import _core


@_core.main.command()
@_core.click.argument("url")
@_core.click.option("-e", "--episodes", is_flag=True,
              help="展开选集（合集/播放列表类链接），不解析单集")
@_core.click.option("--json", "as_json", is_flag=True, help="输出 JSON（管道/脚本友好）")
@_core.click.option("--referer", default="",
              help="来源页 Referer（generic 防盗链：嗅探拿到的真实来源页）")
@_core.click.option("--name", "name_hint", default="",
              help="命名提示（书签标题等，参与文件名推导 suggested_name）")
def parse(url: str, episodes: bool, as_json: bool, referer: str, name_hint: str):
    """解析视频链接（抖音/B站/YouTube/X/小红书/通用网页），只看不下载。

    \b
    Examples:
      downloadkit parse "https://www.bilibili.com/video/BV1xx411c7mD"
      downloadkit parse "https://v.douyin.com/xxx/" --json
      downloadkit parse "https://example.com/play/1" --episodes
    """
    from . import _render
    from ..video_service import detect_platform, parse_url as video_parse_url

    if as_json:
        # --json 面向管道：stdout 必须只有 JSON，日志一律不许出现
        _core._quiet_logs(_core.logging.ERROR)

    platform = detect_platform(url)
    if not platform:
        _core.console.print("[red]不支持的平台链接[/red]")
        return

    if episodes:
        from ..episodes import expand_episodes
        with _core.console.status(f"[bold]展开选集（{platform}）..."):
            try:
                # generic 影视站 yt-dlp generic extractor 几乎必失败，
                # 跳过省 20s 白跑（与 /api/video/episodes 同参）
                r = _core.run_async(expand_episodes(
                    url, timeout=60.0,
                    try_ytdlp=(platform != 'generic'),
                    use_browser=True,
                ))
            except Exception as e:
                _core.console.print(f"[red]展开选集失败: {e}[/red]")
                return
        if as_json:
            _core.click.echo(_core.json.dumps(r, ensure_ascii=False, indent=2))
            return
        _render._render_episodes(r)
        return

    with _core.console.status(f"[bold]解析 {platform}..."):
        try:
            info = _core.run_async(video_parse_url(
                url, referer=referer, title_hint=name_hint))
        except Exception as e:
            _core.console.print(f"[red]解析失败: {e}[/red]")
            return

    if as_json:
        _core.click.echo(_core.json.dumps(_render._public_info(info), ensure_ascii=False, indent=2))
        return
    _render._render_parse(info)


@_core.main.command()
@_core.click.argument("url")
@_core.click.option("-o", "--output", default=None,
              help="输出根目录（抖音会再建 videos/images/animated 分类子目录，"
                   "其余平台直接落该目录；不指定则用设置里的下载目录）")
@_core.click.option("-q", "--quality", default="best", show_default=True,
              type=_core.click.Choice(["best", "1080", "720", "480", "360"],
                                case_sensitive=False),
              help="画质（YouTube/X/generic 生效）")
@_core.click.option("-e", "--episodes", is_flag=True, help="展开选集并批量下载")
@_core.click.option("-n", "--select", "sel", default=None,
              help="选集选择（配合 -e：如 3 或 1,3 或 1-5 或 a=全部）")
@_core.click.option("--referer", default="", help="来源页 Referer（generic 防盗链）")
@_core.click.option("--name", "name_hint", default="", help="命名提示（决定产物文件名）")
def video(url: str, output: str | None, quality: str, episodes: bool,
          sel: str | None, referer: str, name_hint: str):
    """解析并下载视频（抖音/B站/YouTube/X/小红书/通用网页与直链）。

    \b
    Examples:
      downloadkit video "https://www.bilibili.com/video/BV1xx411c7mD"
      downloadkit video "https://example.com/v.m3u8" -q 720
      downloadkit video "https://example.com/play/1" -e            # 全部选集
      downloadkit video "https://example.com/play/1" -e -n 1-5     # 只下前 5 集
    """
    from . import _render
    from ..video_service import (
        detect_platform, parse_url as video_parse_url, download_parsed)

    platform = detect_platform(url)
    if not platform:
        _core.console.print("[red]不支持的平台链接[/red]")
        return

    # 收集待下载目标：默认单条；-e 时展开选集后按选择填入
    targets: list[dict] = [{"url": url, "label": name_hint}]
    if episodes:
        from ..episodes import expand_episodes
        with _core.console.status(f"[bold]展开选集（{platform}）..."):
            try:
                r = _core.run_async(expand_episodes(
                    url, timeout=60.0,
                    try_ytdlp=(platform != 'generic'),
                    use_browser=True,
                ))
            except Exception as e:
                _core.console.print(f"[red]展开选集失败: {e}[/red]")
                return
        if not r.get("count"):
            _core.console.print(f"[red]未找到选集: {r.get('error') or '无结果'}[/red]")
            return
        groups = r.get("groups", [])
        g = groups[0]  # expand_episodes 已按 count 降序，取最大组
        if len(groups) > 1:
            _core.console.print(f"[yellow]发现 {len(groups)} 组选集，"
                          f"使用最大组（{g.get('count')} 集）[/yellow]")
        items = g.get("items", [])
        _core.console.print(f"[bold]{r.get('title') or url}[/bold] —— 共 {len(items)} 集")
        if sel:
            picked = _render._pick_indexes(sel, len(items))
        else:
            choice = _core.click.prompt(
                "选择要下载的集（如 1-5 / 1,3 / a=全部 / q=退出）", default="a")
            if choice.strip().lower() == "q":
                return
            picked = _render._pick_indexes(choice, len(items))
        if not picked:
            _core.console.print("[yellow]未选择任何集[/yellow]")
            return
        targets = [{"url": items[i]["url"], "label": items[i].get("label", "")}
                   for i in picked]

    total = len(targets)
    ok, failed = 0, 0
    for idx, t in enumerate(targets, 1):
        head = f"[{idx}/{total}] " if total > 1 else ""
        with _core.console.status(f"{head}解析 {t['url'][:60]}..."):
            try:
                info = _core.run_async(video_parse_url(
                    t["url"], referer=referer,
                    title_hint=t["label"] or name_hint))
            except Exception as e:
                _core.console.print(f"[red]{head}解析失败: {e}[/red]")
                failed += 1
                continue
        title = (info.get("title") or t["label"] or t["url"])[:46]
        _core.console.print(f"{head}[cyan]{title}[/cyan]")
        with _core.console.status(f"{head}下载中..."):
            try:
                paths = _core.run_async(download_parsed(
                    info, out_dir=output, quality=quality.lower(),
                    name_hint=t["label"] or name_hint, referer=referer))
            except Exception as e:
                _core.console.print(f"[red]{head}下载失败: {e}[/red]")
                failed += 1
                continue
        ok += 1
        _render._render_done(paths)

    if total > 1:
        _core.console.print(f"\n[bold green]Done![/bold green] 成功 [green]{ok}[/green]，"
                      f"失败 [red]{failed}[/red]")
