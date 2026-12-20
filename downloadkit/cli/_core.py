"""CLI entry -- click commands + rich console output."""

import sys
import os

# Fix Windows console encoding for Unicode (e.g. Douyin titles with special chars)
if sys.platform == "win32":
    os.system("")  # enable VT sequences
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from pathlib import Path
_vendor = Path(__file__).parents[2] / "_vendor"
if _vendor.exists():
    sys.path.insert(0, str(_vendor))

import asyncio
import json
import logging
import urllib.parse
from datetime import datetime

import click
from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn
from rich.markup import escape
from rich import print as rprint

from urllib.parse import urlencode

from ..searcher import search_all
from ..playlist import parse_playlist
from ..downloader import download_song, download_batch
from ..bookmarks import flatten_bookmarks
from ..utils import DEFAULT_CONFIG, get_download_subdir
from ..douyin import fetch as douyin_fetch, fetch_content, parse_url, download_content, ContentType

console = Console()
logging.basicConfig(level=logging.WARNING)


def _quiet_logs(level: int = logging.WARNING):
    """压低 downloadkit 日志级别，保证 CLI 输出（尤其 --json）不被污染。

    downloadkit/logger.py 在 import 时给 "downloadkit" logger 挂了
    stdout handler（INFO 级）——server 服务端这样正合适，但 CLI 的
    stdout 是给用户/管道看的：INFO 日志会盖过 rich 界面，--json 时
    更会直接把 JSON 挤成非法文本。
    """
    lg = logging.getLogger("downloadkit")
    lg.setLevel(level)
    for h in lg.handlers:
        h.setLevel(level)


def run_async(coro):
    """安全地从同步代码中运行协程，兼容有无正在运行的事件循环两种场景。

    注意「没有事件循环」的判断必须与 asyncio.run() 调用分开：如果连
    asyncio.run() 一起罩在 except RuntimeError 里，工作线程（或线程池）
    里协程实际抛出的 RuntimeError 会被当成「没有事件循环」再从主线程调
    一次 —— 那次必然撞上「cannot be called from a running event loop」，
    把解析器真正的报错盖得严严实实（DrissionPage 一类浏览器驱动很爱抛
    RuntimeError，实测踩到过）。
    参考 collection.py 的 _run_async，两者共用同一套模式。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        # 没有事件循环 → 直接创建
        return asyncio.run(coro)
    # 已有事件循环 → 在独立线程中运行
    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


@click.group()
@click.version_option(version="0.9.0", prog_name="downloadkit")
@click.option("-v", "--verbose", is_flag=True,
              help="显示详细日志（默认已压掉 INFO，保持界面干净）")
@click.option("--server", default=None, envvar="DOWNLOADKIT_SERVER",
              help="服务地址，queue 等远程命令用（默认 http://127.0.0.1:8765，"
                   "也可用环境变量 DOWNLOADKIT_SERVER）")
def main(verbose: bool, server: str | None):
    """downloadkit -- Multi-platform resource downloader.

    \b
    Music:    search / playlist / download（QQ音乐、网易云、酷我、咪咕…）
    Video:    parse（只解析）/ video（解析+下载，支持抖音、B站、YouTube、
              小红书、以及任意网页/直链的 generic 兜底）
    Douyin:   douyin（支持分享文本）
    Queue:    queue（列任务/暂停/重试/移除，需服务在跑）
    """
    _quiet_logs(logging.INFO if verbose else logging.WARNING)
    if server:
        from . import _queue
        _queue._SERVER = server.rstrip('/')
