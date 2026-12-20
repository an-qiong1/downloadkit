"""CLI 子模块：浏览器书签导入与探测（bookmarks）。

由原 downloadkit/cli.py 拆分而来；跨模块名字经模块对象访问，包级兼容代理见 __init__.py。
"""
from . import _core


@_core.main.group()
def bookmarks():
    """浏览器书签导入（Netscape 格式 HTML，浏览器「导出书签」得到的那份）。

    \b
    Examples:
      downloadkit bookmarks import bookmarks.html
      downloadkit bookmarks import bookmarks.html --urls
      downloadkit bookmarks import bookmarks.html --json | jq '.links'
    """
    pass


def _read_bookmark_file(path: str) -> str:
    """按浏览器导出的惯例读书签 HTML（UTF-8，可带 BOM）。

    导出文件绝大多数是 UTF-8（浏览器 FileReader 也按 UTF-8 读）；万一在
    中文 Windows 上被别的工具转过码，再退回 cp936。但必须**真解不开**才
    退——把好好的 UTF-8 当 GBK 读会把标题读成乱码，还照样能解析成功，
    那种静默损坏最难查。
    """
    raw = _core.Path(path).read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("cp936")
    except UnicodeDecodeError as e:
        # 抛 ValueError 而不是 click.ClickException：那个走 stderr，而这一组
        # 的失败信息都在 stdout（--json 侧要的是能直接 parse 的 {"error": …}）
        raise ValueError(
            f"书签文件编码认不出（既不是 UTF-8 也解不开 cp936）：{e}") from e


def _walk_bookmarks(nodes, depth: int = 0):
    """深度优先展平书签树，产出 (depth, kind, name, url)。

    用生成器而不是「先算完再截断」：书签动辄上千条，渲染到 limit 就该
    直接停下，不必先把整棵树走完。
    """
    for n in nodes or ():
        kind = str(n.get("type") or "")
        if kind == "folder":
            yield depth, "folder", str(n.get("name") or "未命名文件夹"), ""
            yield from _walk_bookmarks(n.get("children") or (), depth + 1)
        elif kind == "link":
            url = str(n.get("url") or "").strip()
            if url:
                yield depth, "link", str(n.get("title") or "").strip(), url


@bookmarks.command("import")
@_core.click.argument("file", type=_core.click.Path(exists=True, dir_okay=False))
@_core.click.option("--urls", "as_urls", is_flag=True,
              help="一行一个 URL（去重保序，管道/脚本友好）")
@_core.click.option("--limit", "-n", "limit", type=int, default=50,
              help="树视图最多显示多少条链接（0 = 不限）")
@_core.click.option("--json", "as_json", is_flag=True,
              help="输出服务端原样返回（与 --urls 同给时以 --json 为准）")
def bookmarks_import(file: str, as_urls: bool, limit: int, as_json: bool):
    """导入书签 HTML 并批量解析出全部链接。

    服务端按 NETSCAPE-Bookmark 结构解析，返回树与统计（链接数 / 文件夹
    数）。默认渲染成缩进树，--urls 只吐链接，--json 吐原始结构。

    退出码：0 = 至少解析出一条链接；1 = 没解析到或读不了文件。
    """
    from . import _sniff
    if as_json:
        _core._quiet_logs(_core.logging.ERROR)

    try:
        text = _read_bookmark_file(file)
    except OSError as e:
        _sniff._die_local(f"读不了 {file}：{e}", as_json)
    except ValueError as e:
        _sniff._die_local(str(e), as_json)

    data = _sniff._probe_api("/api/bookmarks/import", {"html": text}, as_json=as_json)

    tree = list(data.get("tree") or [])
    links = int(data.get("links") or 0)
    folders = int(data.get("folders") or 0)

    if links <= 0:
        # 服务端 0 链接时本来就会 400，走到这说明它认了文件却没吐出链接，
        # 同样是「没做成该做的事」
        _sniff._die_local("书签里没有可用链接", as_json)

    if as_json:
        _core.click.echo(_core.json.dumps(data, ensure_ascii=False, indent=2))
        return

    if as_urls:
        # flatten_bookmarks 负责去重保序（首见标题为准），喂给下游工具前
        # 去重是必要的——浏览器书签里同一条链接存三份是常事
        for item in _core.flatten_bookmarks(tree):
            _core.click.echo(item["url"])
        return

    _core.console.print(f"[bold green]✓[/bold green] 导入成功：{links} 条链接 / "
                  f"{folders} 个文件夹")
    shown = 0
    capped = False
    for depth, kind, name, url in _walk_bookmarks(tree):
        if limit and shown >= limit:
            capped = True
            break
        pad = "  " * depth
        if kind == "folder":
            _core.console.print(f"{pad}[cyan]{_core.escape(name)}/[/cyan]")
        else:
            shown += 1
            # 标题是网页内容，可能自带方括号（rich 标记），必须 escape
            _core.console.print(f"{pad}• {_core.escape(name or url)}")
    if capped and links > shown:
        _core.console.print(f"[dim]… 还有 {links - shown} 条没显示"
                      f"（--limit 0 看全部，--urls 只要链接）[/dim]")


# ==================================================================
# 设置（P5-6）
# ==================================================================
# 走 HTTP 的理由：配置文件在**服务进程**的 HOME 下
# （~/.downloadkit/config.toml），CLI 自己写会写到另一份配置里去；而且
# 有些项保存后是服务进程当场改内存的（history_max_records 保存时就
# update_max_records），CLI 直接改文件只会弄出「文件改了、内存还是老值」
# 的分裂。


# ==================================================================
# 书签批量探测（P5-9：bookmarks probe，P3 服务端已有端点，P5 补齐 CLI）
# ==================================================================
# 三个端点协同工作：
#   POST /api/bookmarks/probe            → 启动 → 返回 {probe_id, total}
#   GET  /api/bookmarks/probe/{id}       → 轮询进度与结果
#   POST /api/bookmarks/probe/{id}/stop  → 停止（可选）
# 服务端在独立线程里跑 L0 直链判定 / L1 静态深挖 / L2 浏览器嗅探，
# CLI 只管发请求、轮询、渲染结果。退出码沿用「状态查询」组约定：
# 连不上服务 → 0（打中文提示），业务结果（没抓到流）不算失败。


@bookmarks.command("probe")
@_core.click.argument("file", type=_core.click.Path(exists=True, dir_okay=False),
                metavar="文件")
@_core.click.option("--l2", is_flag=True, default=True,
              help="启用 L2 浏览器深度嗅探（默认开；--no-l2 只跑 L0/L1 快速通道）")
@_core.click.option("--no-l2", "l2", flag_value=False,
              help="关闭 L2 浏览器嗅探，只用 L0/L1 快速通道")
@_core.click.option("--urls", "as_urls", is_flag=True,
              help="输出格式：一行一个 URL（去重保序，管道友好）")
@_core.click.option("-n", "--limit", "limit", type=int, default=0,
              help="最多显示几条命中结果（0 = 全部）")
@_core.click.option("--json", "as_json", is_flag=True,
              help="服务端原样返回（与 --urls 同给时以 --json 为准）")
@_core.click.option("--dry-run", is_flag=True,
              help="只列出要探测的链接，不实际启动探测")
def bookmarks_probe(file, l2, as_urls, limit, as_json, dry_run):
    """从书签 HTML 提取链接并批量探测可用流（需要 DownloadKit 正在运行）。

    每个链接走三层降级：L0 直链判定（ms 级）→ L1 静态深挖（并发 4，3s/条）→
    L2 浏览器嗅探（串行，30s/条，过 WAF）。探测结果保留在服务端内存里直到重启。

    \\b
    Examples:
      downloadkit bookmarks probe bookmarks.html
      downloadkit bookmarks probe bookmarks.html --urls
      downloadkit bookmarks probe bookmarks.html --json | jq '.results[]'
      downloadkit bookmarks probe bookmarks.html --no-l2   # 只跑 L0/L1
      downloadkit bookmarks probe bookmarks.html --dry-run # 只看链接
    """
    from . import _sniff
    if as_json or dry_run:
        _core._quiet_logs(_core.logging.ERROR)

    try:
        text = _read_bookmark_file(file)
    except OSError as e:
        _sniff._die_local(f"读不了 {file}：{e}", as_json)
        return
    except ValueError as e:
        _sniff._die_local(str(e), as_json)
        return

    # 本地解析书签，提取链接（不去重，让服务端去重；但 URL 过滤本地做更快）
    from ..bookmarks import parse_bookmarks_html, flatten_bookmarks
    from ..generic_video import is_http_url
    try:
        tree, stats = parse_bookmarks_html(text)
    except ValueError as e:
        _sniff._die_local(f"书签解析失败：{e}", as_json)
        return

    items = flatten_bookmarks(tree)
    # 过滤非 HTTP 链接（本地快速过滤，省一次网络往返）
    items = [item for item in items if is_http_url((item.get("url") or "").strip())]
    if not items:
        _core.console.print("[yellow]书签里没有可探测的 HTTP 链接[/yellow]")
        return

    if dry_run:
        if as_json:
            _core.click.echo(_core.json.dumps(
                {"dry_run": True, "total": len(items),
                 "urls": [it["url"] for it in items]},
                ensure_ascii=False, indent=2))
            return
        _core.console.print(f"[dim]·dry-run：共 {len(items)} 条链接，不启动探测：[/dim]")
        for it in items:
            title = _core.escape(str(it.get("title") or ""))
            url = _core.escape(it["url"])
            _core.console.print(f"  {url}" + (f"  [{title}]" if title else ""))
        return

    # 构建请求体：title 作为命名提示传过去
    body = {"items": [
        {"url": item["url"], "title": item.get("title") or "",
         "folder": item.get("folder") or "", "referer": ""}
        for item in items
    ], "urls": [], "l2": l2}

    if as_json:
        code, data = _sniff._probe_api("POST", "/api/bookmarks/probe", body, as_json=True)
        if code != 200 or not isinstance(data, dict):
            _sniff._die_local(f"启动失败（HTTP {code}）", as_json)
            return
        _core.click.echo(_core.json.dumps(data, ensure_ascii=False, indent=2))
        return

    # 启动探测任务
    code, data = _sniff._probe_api("POST", "/api/bookmarks/probe", body, as_json=False)
    if code != 200 or not isinstance(data, dict):
        _sniff._die_local(f"启动失败（HTTP {code}）", as_json)
        return

    pid = data.get("probe_id")
    total = data.get("total", len(items))
    if not pid:
        _sniff._die_local("服务端未返回 probe_id", as_json)
        return

    _core.console.print(f"[bold]已启动探测[/bold] [dim]ID: {pid} · 共 {total} 条链接"
                  f"{'（含 L2）' if l2 else '（仅 L0/L1）'}[/dim]")

    # 轮询直到结束
    import time
    last_done = -1
    last_hit = -1
    with _core.Progress(
        _core.TextColumn("[progress.description]{task.description}"),
        _core.BarColumn(),
        _core.TextColumn("[progress.percentage]{task.percentage:>3.0f}%"),
    ) as progress:
        task = progress.add_task("探测中...", total=total)
        while True:
            time.sleep(0.5)
            code, data = _sniff._probe_api("GET", f"/api/bookmarks/probe/{pid}",
                                    as_json=False)
            if code != 200 or not isinstance(data, dict):
                break
            status = data.get("status", "running")
            done = data.get("done", 0)
            hit = data.get("hit", 0)
            progress.update(task, completed=done)
            if done != last_done or hit != last_hit:
                last_done, last_hit = done, hit
                _core.console.print(f"  [dim]进度 {done}/{total} · 命中 {hit}[/dim]")
            if status in ("done", "stopped", "failed"):
                break

    if as_urls:
        # 一行一个 URL（去重保序，优先命中的）
        seen = set()
        results = (data or {}).get("results") or []
        for r in results:
            u = (r.get("url") or "").strip()
            if u and u not in seen:
                seen.add(u)
                _core.click.echo(u)
        return

    # 渲染结果表格
    results = (data or {}).get("results") or []
    if not results:
        _core.console.print("[yellow]没有探测结果（服务可能已重启，任务已清理）[/yellow]")
        return

    # 命中 / 未命中分开统计
    hits = [r for r in results if r.get("status") == "hit"]
    misses = [r for r in results if r.get("status") != "hit"]

    _core.console.print(f"\n[bold green]探测完成[/bold green]：命中 [green]{len(hits)}[/green]"
                  f" 未命中 [red]{len(misses)}[/red]"
                  f"  共 {len(results)} 条")

    if hits:
        shown = hits[:limit] if limit > 0 else hits
        table = _core.Table(title=f"命中 · 共 {len(hits)} 条（显示前 {len(shown)} 条）")
        table.add_column("#", justify="right", no_wrap=True)
        table.add_column("标题", overflow="fold")
        table.add_column("层", no_wrap=True)
        table.add_column("流数", justify="right", no_wrap=True)
        table.add_column("耗时", justify="right", no_wrap=True)
        for i, r in enumerate(shown, 1):
            streams = r.get("streams") or []
            table.add_row(
                str(i),
                _core.escape(str(r.get("title") or r.get("url", "")[:40])),
                _core.escape(str(r.get("layer") or "-")),
                str(len(streams)),
                f"{r.get('elapsed', 0):.1f}s",
            )
        _core.console.print(table)
        if limit > 0 and len(hits) > limit:
            _core.console.print(f"[dim]只显示前 {limit} 条，共 {len(hits)} 条命中[/dim]")

    if misses:
        shown_miss = misses[:limit] if limit > 0 else misses
        _core.console.print(f"\n[yellow]未命中（前 {len(shown_miss)} 条）:[/yellow]")
        for r in shown_miss:
            url = (r.get("url") or "")[:60]
            layer = r.get("layer") or "?"
            err = (r.get("error") or "")[:50]
            _core.console.print(f"  [dim]{layer}[/dim]  {_core.escape(url)}"
                          + (f"  [red]{_core.escape(err)}</red>" if err else ""))
