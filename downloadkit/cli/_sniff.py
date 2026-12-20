"""CLI 子模块：嗅探（sniff，走 HTTP 连运行中的服务）。

由原 downloadkit/cli.py 拆分而来；跨模块名字经模块对象访问，包级兼容代理见 __init__.py。
"""
from . import _core


# ==================================================================
# 嗅探与书签（P5-5）
# ==================================================================
# 还是走 HTTP：L2 嗅探用的是服务进程里那个 DrissionPage 浏览器单例
# （_lock 串行、headless/有头按站点在进程内记忆），CLI 自己再起一份就是
# 两个浏览器抢同一批资源，还会丢掉「这个站回退过有头」的记忆。
#
# 退出码和 queue / subscribe 那两组不一样：那两组是「状态查询」，查到空
# 状态也算查成功（0）；这一组是「探测器」——sniff 没抓到流、书签导不进
# 链接，都意味着命令没做成它该做的事，给 1，脚本据此分支，不必解析中文。

# L2 预算服务端会裁到 10~60 秒，但浏览器启动 + WAF 挑战 + 播放器提升
# 都算在里面，客户端超时必须留足余量——服务端还在干活、客户端先报超时
# 就白跑了（和订阅抓主页同一个坑）。
_API_TIMEOUT_SNIFF = 120.0

_METHOD_LABEL = {"main": "主页面监听", "player": "播放器提升", "js": "JS Hook"}


def _probe_api(path: str, body, *, as_json: bool, timeout: float = 30.0,
               method: str = "POST") -> dict:
    """调服务端并统一处理失败：拿不到结果就以退出码 1 结束。

    --json 模式把错误也结构化到 stdout（管道侧不能只吐半截文本），
    普通模式走 _queue_fail 打中文。method 默认 POST——settings 那组
    有两个 GET 端点，传进来即可。
    """
    from . import _queue
    code, data = _queue._queue_api(method, path, body, timeout=timeout)
    if code == 200 and isinstance(data, dict):
        return data
    msg = f"HTTP {code}: {_queue._detail_of(data)}" if code else str(data)
    if as_json:
        _core.click.echo(_core.json.dumps({"error": msg}, ensure_ascii=False))
    else:
        _queue._queue_fail(code, data)
    _core.sys.exit(1)


def _die_local(msg: str, as_json: bool) -> None:
    """本地失败的收尾：文件读不了、0 条链接这类压根没走到服务端的情况。

    退出码同样是 1（和 _probe_api 一致），--json 侧照样吐 {"error": …}——
    不能因为没 HTTP 码就换一种收尾方式，管道侧只认得「1 = 没做成」。
    """
    if as_json:
        _core.click.echo(_core.json.dumps({"error": msg}, ensure_ascii=False))
    else:
        _core.console.print(f"[red]{_core.escape(msg)}[/red]")
    _core.sys.exit(1)


@_core.main.command()
@_core.click.argument("url")
@_core.click.option("--timeout", "-t", type=float, default=30.0,
              help="L2 总预算秒数（服务端会裁到 10~60）")
@_core.click.option("--json", "as_json", is_flag=True,
              help="输出 JSON（服务端原样返回，管道/脚本友好）")
def sniff(url: str, timeout: float, as_json: bool):
    """L2 浏览器深度嗅探：真实浏览器打开页面抓 m3u8 / mp4 流地址。

    L0 直链、L1 静态解析都拿不到流时的最深层——过 WAF 挑战、监听网络、
    跨域 iframe 播放器提升。每条流自带 referer/ua，可直接进下载接口。

    退出码：0 = 命中至少一条流；1 = 没拿到（含连不上服务）。

    \b
    Examples:
      downloadkit sniff "https://example.com/watch/123"
      downloadkit sniff <url> --json | jq -r '.streams[].url'
    """
    if as_json:
        _core._quiet_logs(_core.logging.ERROR)

    data = _probe_api("/api/sniff", {"url": url, "timeout": timeout},
                      as_json=as_json, timeout=_API_TIMEOUT_SNIFF)

    streams = [s for s in (data.get("streams") or [])
               if isinstance(s, dict) and (s.get("url") or "")]

    if as_json:
        _core.click.echo(_core.json.dumps(data, ensure_ascii=False, indent=2))
        _core.sys.exit(0 if streams else 1)

    if not streams:
        why = (str(data.get("error") or "")).strip() or "页面未发现流地址"
        _core.console.print(f"[yellow]嗅探未命中：{_core.escape(why)}[/yellow]")
        # 导航失败（死域名）和被 WAF 拦是两回事，别让用户对着同一个提示
        # 反复重试一个根本打不开的地址
        if data.get("nav_failed"):
            _core.console.print("[dim]导航失败：这个地址本身打不开，换个源再试。[/dim]")
        _core.sys.exit(1)

    method = _METHOD_LABEL.get(str(data.get("method") or ""),
                                str(data.get("method") or "-"))
    _core.console.print(f"[bold green]✓[/bold green] 命中 {len(streams)} 条流 · "
                  f"{method} · {data.get('elapsed', 0)}s")
    title = (str(data.get("title") or "")).strip()
    if title:
        _core.console.print(f"[dim]页面：{_core.escape(title)}[/dim]")

    # 流地址走 click.echo 而不是 console.print：m3u8/mp4 地址动辄上百字符，
    # rich 按 80 列折行会把它从中间切断，用户就复制不全了。P5-2 的 Task ID
    # 是同一个坑（那次解法是 no_wrap），这里整行本身就比 80 宽，只能绕开。
    for i, s in enumerate(streams, 1):
        _core.click.echo(f"[{i}] {s.get('kind') or '-'}  {s['url']}")

    referer = (str(data.get("referer") or "")).strip()
    if referer:
        _core.click.echo(f"referer: {referer}")
    player_url = (str(data.get("player_url") or "")).strip()
    if player_url:
        _core.click.echo(f"player: {player_url}")
