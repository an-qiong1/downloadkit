"""CLI 子模块：下载队列管理（queue，走 HTTP 连运行中的服务）。

由原 downloadkit/cli.py 拆分而来；跨模块名字经模块对象访问，包级兼容代理见 __init__.py。
"""
from . import _core


# ────────────────────────────── 队列（连运行中的服务） ──────────────────────────────
# 队列状态是服务进程的内存态（download_queue.active_tasks + server._downloads），
# CLI 直连模块只会看到一份空队列，必须走 HTTP 读写正在运行的服务。

_SERVER = "http://127.0.0.1:8765"

_STATUS_LABEL = {
    "pending": "等待中",
    "downloading": "下载中",
    "paused": "已暂停",
    "completed": "已完成",
    "failed": "失败",
    "cancelled": "已取消",
}
_STATE_GROUP = {
    "active": ("pending", "downloading", "paused"),
    "done": ("completed",),
    "failed": ("failed",),
}
_STATE_LABEL = {"all": "全部", "active": "进行中", "done": "已完成", "failed": "失败"}


def _queue_api(method: str, path: str, body=None, timeout: float = 30.0):
    """调运行中服务的 API，返回 (状态码, 数据)。

    queue 和 subscribe 两组命令共用这一层：它们要的东西（队列在服务进程
    内存里、订阅要抓主页得用服务进程那份浏览器）CLI 直连模块都拿不到，
    只能问正在跑的服务。名字沿用 _queue_api 是因为 P5-2 先落的它。

    连不上（服务没跑/端口不对）返回 (0, 中文提示)；非 2xx 时数据是
    服务端的 {"detail": "..."} 或 {"ok": false, "error": "..."}，
    由 _queue_fail 统一取出展示。

    timeout 默认 30 秒够队列用；抓主页的检查命令（check/check-all）要
    逐个开页面滚动，远超 30 秒，得由调用方传更长的值——否则服务端还在
    正常干活，客户端先报超时了。
    """
    import httpx
    url = f"{_SERVER.rstrip('/')}{path}"
    try:
        resp = httpx.request(method, url, json=body, timeout=timeout)
    except httpx.HTTPError as e:
        return 0, (f"连不上服务 {_SERVER}（{e.__class__.__name__}）。"
                    "这个命令需要 DownloadKit 正在运行，换地址用 --server 指定。")
    try:
        return resp.status_code, resp.json()
    except ValueError:
        return resp.status_code, resp.text


def _detail_of(data) -> str:
    """从服务端响应里取出可读的错误描述，退化为整段 JSON。

    服务端两种错误写法都得认：HTTPException 是 {"detail": "..."}，
    而 401/429 那类业务状态（没登录、撞风控）是 {"ok": false, "error": "..."}。
    只认 detail 的话，未登录会被原样吐成一坨 JSON。
    """
    if isinstance(data, dict):
        for key in ("detail", "error", "message"):
            if data.get(key):
                return str(data[key])
        return _core.json.dumps(data, ensure_ascii=False)
    return str(data)


def _queue_fail(code: int, data) -> None:
    if code == 0:
        _core.console.print(f"[red]{data}[/red]")  # 网络错误：data 是提示文本
        return
    _core.console.print(f"[red]失败（HTTP {code}）: {_detail_of(data)}[/red]")


def _task_progress(t: dict) -> str:
    try:
        return f"{float(t.get('progress') or 0) * 100:.0f}%"
    except (TypeError, ValueError):
        return "-"


@_core.main.group()
def queue():
    """下载队列管理（需要 DownloadKit 正在运行，直连它的 Web 服务）。

    \b
    Examples:
      downloadkit queue list
      downloadkit queue list failed --json
      downloadkit queue retry-failed
      downloadkit queue open <task_id>
    """
    pass


@queue.command("list")
@_core.click.argument("state", default="all",
                type=_core.click.Choice(["all", "active", "done", "failed"]))
@_core.click.option("--json", "as_json", is_flag=True, help="输出 JSON（管道/脚本友好）")
def queue_list(state: str, as_json: bool):
    """列出队列任务。

    STATE 取 all（默认）/ active（等待中+下载中+已暂停）/ done（已完成）/
    failed（失败）；已取消的任务只在 all 里出现。
    """
    if as_json:
        _core._quiet_logs(_core.logging.ERROR)

    code, data = _queue_api("GET", "/api/queue/status")
    if code != 200:
        if as_json:
            # 管道侧也要结构化错误（含 HTTP 码），别只吐半截文本
            _core.click.echo(_core.json.dumps(
                {"error": f"HTTP {code}: {_detail_of(data)}" if code else str(data)},
                ensure_ascii=False))
        else:
            _queue_fail(code, data)
        return

    tasks = list(data.get("tasks") or []) if isinstance(data, dict) else []
    if state != "all":
        tasks = [t for t in tasks if t.get("status") in _STATE_GROUP[state]]

    if as_json:
        _core.click.echo(_core.json.dumps(tasks, ensure_ascii=False, indent=2))
        return

    if not tasks:
        _core.console.print(f"[yellow]没有{_STATE_LABEL[state]}的任务[/yellow]")
        return

    table = _core.Table(title=f"下载队列 · {_STATE_LABEL[state]}（{len(tasks)} 条）",
                  header_style="bold magenta")
    # Task ID 必须 no_wrap 全长可见：截断了用户就没法把 id 复制给
    # pause/retry/open 用（实测 80 列终端会把 40 字符 id 压没）。
    # 错误列因此砍掉，失败原因挪到表格下方整行打印。
    table.add_column("Task ID", style="dim", no_wrap=True)
    table.add_column("标题", max_width=20)
    table.add_column("状态")
    table.add_column("进度", justify="right")

    errors: list[tuple[str, str]] = []
    for t in tasks:
        st = t.get("status", "?")
        label = _STATUS_LABEL.get(st, st)
        if st == "failed":
            label = f"[red]{label}[/red]"
        elif st == "completed":
            label = f"[green]{label}[/green]"
        err = (t.get("error") or "").strip()
        if st == "failed" and err:
            errors.append((str(t.get("task_id", "")), err))
        table.add_row(
            str(t.get("task_id", "")),
            (t.get("title") or t.get("filename") or ""),
            label,
            _task_progress(t),
        )
    _core.console.print(table)

    if errors:
        _core.console.print("[red]失败原因:[/red]")
        for tid, err in errors:
            _core.console.print(f"  [dim]{tid}[/dim] → {err}")

    if state == "all" and isinstance(data, dict):
        _core.console.print(
            f"下载中 {data.get('downloading', 0)} · 等待 {data.get('pending', 0)}"
            f" · 完成 {data.get('completed', 0)} · 失败 {data.get('failed', 0)}")


def _queue_action(path: str, ok_msg: str) -> dict | None:
    """POST 一个队列动作端点：成功打印确认，失败打印服务端 detail。"""
    code, data = _queue_api("POST", path)
    if code != 200:
        _queue_fail(code, data)
        return None
    _core.console.print(f"[bold green]✓[/bold green] {ok_msg}")
    return data if isinstance(data, dict) else {}


def _require_task(task_id: str) -> bool:
    """pause/resume/cancel 前确认任务在队列里。

    这三个端点是 fire-and-forget：DownloadQueue 只记标志位，任务不在也回 200，
    于是「暂停一个不存在的任务」会报成功。先查一次队列，别给用户假成功。
    """
    code, data = _queue_api("GET", "/api/queue/status")
    if code != 200:
        _queue_fail(code, data)
        return False
    tasks = list((data.get("tasks") or [])) if isinstance(data, dict) else []
    if any(t.get("task_id") == task_id for t in tasks):
        return True
    _core.console.print(f"[red]队列里没有任务 {task_id}（用 queue list 看任务号）[/red]")
    return False


@queue.command("pause")
@_core.click.argument("task_id")
def queue_pause(task_id: str):
    """暂停一个任务（批量任务在条目边界生效）。"""
    if _require_task(task_id):
        _queue_action(f"/api/queue/{task_id}/pause", f"已暂停 {task_id}")


@queue.command("resume")
@_core.click.argument("task_id")
def queue_resume(task_id: str):
    """恢复一个已暂停的任务。"""
    if _require_task(task_id):
        _queue_action(f"/api/queue/{task_id}/resume", f"已恢复 {task_id}")


@queue.command("cancel")
@_core.click.argument("task_id")
def queue_cancel(task_id: str):
    """取消一个任务。"""
    if _require_task(task_id):
        _queue_action(f"/api/queue/{task_id}/cancel", f"已取消 {task_id}")


@queue.command("retry")
@_core.click.argument("task_id")
def queue_retry(task_id: str):
    """重试一个失败任务（断点续传接着下，不清进度）。"""
    data = _queue_action(f"/api/queue/{task_id}/retry", f"已重新入队 {task_id}")
    if data and data.get("new_task_id"):
        _core.console.print(f"[dim]重新创建的任务号: {data['new_task_id']}[/dim]")


@queue.command("retry-failed")
def queue_retry_failed():
    """一键重试队列里全部失败任务。"""
    code, data = _queue_api("POST", "/api/queue/retry-failed")
    if code != 200:
        _queue_fail(code, data)
        return
    retried = data.get("retried", 0) if isinstance(data, dict) else 0
    orphaned = data.get("orphaned", 0) if isinstance(data, dict) else 0
    _core.console.print(f"[bold green]✓[/bold green] 已重新入队 [green]{retried}[/green] 个失败任务")
    if orphaned:
        _core.console.print(f"[yellow]{orphaned} 个失败记录已过期无法重试"
                      f"（原任务已被清理出队列）[/yellow]")


@queue.command("rm")
@_core.click.argument("task_id")
def queue_rm(task_id: str):
    """把已结束的任务移出列表（进行中/已暂停的任务会被服务端拒绝）。"""
    _queue_action(f"/api/queue/{task_id}/dismiss", f"已移除 {task_id}")


@queue.command("open")
@_core.click.argument("task_id")
@_core.click.option("--path", "path_", default=None,
              help="直接给文件路径或裸文件名（不给则按任务记录的文件名在下载目录里找）")
def queue_open(task_id: str, path_: str | None):
    """打开任务产物文件，成功后把该任务移出列表（对齐界面「点完成行」）。"""
    target = path_
    if not target:
        code, data = _queue_api("GET", "/api/queue/status")
        if code != 200:
            _queue_fail(code, data)
            return
        tasks = list((data.get("tasks") or [])) if isinstance(data, dict) else []
        t = next((x for x in tasks if x.get("task_id") == task_id), None)
        if t is None:
            _core.console.print(f"[red]队列里没有任务 {task_id}（用 queue list 看任务号）[/red]")
            return
        target = t.get("filename") or ""
        if not target:
            _core.console.print(f"[red]任务 {task_id} 没记录文件名，用 --path 指定文件[/red]")
            return

    code, data = _queue_api("POST", "/api/open-file", {"path": target})
    if code != 200:
        _queue_fail(code, data)
        return
    opened = data.get("path") if isinstance(data, dict) else None
    _core.console.print(f"[bold green]✓[/bold green] 已打开 [green]{opened or target}[/green]")

    # 打开成功才移除；失败留在列表里（对齐界面行为）
    code, data = _queue_api("POST", f"/api/queue/{task_id}/dismiss")
    if code == 200:
        _core.console.print(f"[dim]已把 {task_id} 移出队列列表[/dim]")
    elif code:  # 0 是网络错误（刚连上过，一般不会出现），409 是任务还在跑
        _queue_fail(code, data)
