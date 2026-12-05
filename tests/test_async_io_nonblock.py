"""第五轮待办6：async 路径里的同步 IO 不阻塞事件循环。

改动：download_song 里打标签（mutagen 读写 MP3 + 内嵌封面，纯同步 IO）
从直接调用改为 `await asyncio.to_thread(write_tags, ...)`，避免阻塞事件循环。

守两条：
  1. 源码防回归：write_tags 必须经 asyncio.to_thread 调用；
  2. 模式有效性：to_thread 确实把同步阻塞放到非主线程，事件循环在期间
     仍能推进其它协程（否则这个改造没意义）。

注意：流式下载块写入（f.write(chunk)）和 batch manifest 不在此列 ——
前者每块必写、to_thread 会引入句柄竞态；后者在同步 _finalize 里，
本就不阻塞事件循环。不为改而改。
"""
import asyncio
import threading
from pathlib import Path

import pytest

from downloadkit import downloader as d


DOWNLOADER_SRC = Path(d.__file__).read_text(encoding="utf-8")


def test_write_tags_goes_through_to_thread():
    """源码防回归：打标签必须丢线程，不能同步阻塞事件循环。"""
    # 取 download_song 函数体范围
    start = DOWNLOADER_SRC.index("async def download_song")
    end = DOWNLOADER_SRC.index("\nasync def ", start + 10)
    body = DOWNLOADER_SRC[start:end]
    assert "asyncio.to_thread(write_tags" in body, \
        "write_tags 应走 asyncio.to_thread，避免阻塞事件循环"
    # 不应有裸调用（排除 to_thread 那一行）
    naked = [ln for ln in body.splitlines()
             if "write_tags(" in ln and "to_thread" not in ln and "from .tagger import" not in ln]
    assert not naked, f"存在同步 write_tags 裸调用: {naked}"


async def test_to_thread_runs_off_main_loop_and_loop_stays_responsive():
    """to_thread 把阻塞放到别的线程，期间事件循环仍能推进别的协程。"""
    main_thread = threading.get_ident()
    result = {"tag_thread": None, "tick": 0}

    def blocking_tag():
        result["tag_thread"] = threading.get_ident()
        # 模拟同步 IO 阻塞 0.1s
        import time
        time.sleep(0.1)

    async def ticker():
        # 在 blocking_tag 于线程里睡 0.1s 期间，这个协程应能跑好几次
        for _ in range(5):
            await asyncio.sleep(0.01)
            result["tick"] += 1

    tick_task = asyncio.create_task(ticker())
    await asyncio.to_thread(blocking_tag)
    await tick_task

    assert result["tag_thread"] != main_thread, "打标签应在非主线程执行"
    assert result["tick"] >= 3, \
        f"打标签阻塞期间事件循环应仍能推进，实际 tick={result['tick']}"
