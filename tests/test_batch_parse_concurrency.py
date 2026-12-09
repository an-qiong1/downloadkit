"""第五轮待办1：/api/video/batch-parse 并发化回归测试。

守住五条：
  1. 结果顺序 == 输入顺序（gather 天然保序，解析快慢不影响）；
  2. 通用平台并发峰值 <= 4（Semaphore 生效）；
  3. 抖音解析并发峰值 == 1（全局共享 browser，必须串行防串台）；
  4. 某条抛异常不影响其他条（部分失败隔离）；
  5. 边界：空列表 / 单条 / 500 条 / 空链接跳过。

不连真实网络，全部 monkeypatch downloadkit.routes.video 命名空间的解析函数。
"""
import asyncio
import types

import pytest

import server
from downloadkit.routes import video as video_mod


# ── 假的解析结果对象 ────────────────────────────────────────────
def _video(title="t", **kw):
    d = dict(title=title, author="a", cover="c",
             content_type=types.SimpleNamespace(value="video"),
             duration=1, quality="q", is_playlist=False, entry_count=0,
             page_title="")
    d.update(kw)
    return types.SimpleNamespace(**d)


def _patch_detect(monkeypatch, platform):
    monkeypatch.setattr(video_mod, "detect_platform", lambda url: platform)


# ── 1. 结果顺序 ────────────────────────────────────────────────
async def test_results_preserve_input_order_despite_reversed_completion(monkeypatch):
    """慢的在前、快的在后：完成顺序被打乱，但返回必须按输入顺序。"""
    _patch_detect(monkeypatch, "bilibili")

    async def fake_parse(url):
        # url 形如 u0..u4，让下标大的更快完成
        idx = int(url[1:])
        await asyncio.sleep((5 - idx) * 0.01)
        return _video(title=url)

    monkeypatch.setattr(video_mod, "parse_bilibili", fake_parse)
    req = server.BatchParseRequest(urls=[f"u{i}" for i in range(5)])
    out = await server.api_batch_parse(req)
    assert [r["title"] for r in out["results"]] == [f"u{i}" for i in range(5)]
    assert all(r["status"] == "success" for r in out["results"])


# ── 2. 通用平台并发上限 ────────────────────────────────────────
async def test_generic_platform_concurrency_capped_at_four(monkeypatch):
    _patch_detect(monkeypatch, "youtube")
    state = {"cur": 0, "max": 0}
    gate = asyncio.Event()

    async def fake_parse(url):
        state["cur"] += 1
        state["max"] = max(state["max"], state["cur"])
        await gate.wait()  # 所有任务都进来后再一起放行
        state["cur"] -= 1
        return _video(title=url)

    monkeypatch.setattr(video_mod, "parse_youtube", fake_parse)
    req = server.BatchParseRequest(urls=[f"u{i}" for i in range(12)])

    task = asyncio.create_task(server.api_batch_parse(req))
    # 等至少 4 个任务进入解析（Semaphore=4 放行上限）
    for _ in range(100):
        if state["cur"] >= 4:
            break
        await asyncio.sleep(0.01)
    assert state["cur"] == 4, f"期望并发恰为 4，实际 {state['cur']}"
    gate.set()
    out = await task
    assert state["max"] == 4
    assert len(out["results"]) == 12


# ── 3. 抖音串行（共享 browser 锁） ─────────────────────────────
async def test_douyin_parse_is_serialized(monkeypatch):
    _patch_detect(monkeypatch, "douyin")
    state = {"cur": 0, "max": 0}

    async def fake_fetch(url):
        state["cur"] += 1
        state["max"] = max(state["max"], state["cur"])
        await asyncio.sleep(0.02)
        state["cur"] -= 1
        return _video()

    monkeypatch.setattr(video_mod, "fetch_content", fake_fetch)
    req = server.BatchParseRequest(urls=[f"d{i}" for i in range(6)])
    out = await server.api_batch_parse(req)
    assert state["max"] == 1, f"抖音解析并发峰值应为 1，实际 {state['max']}"
    assert len(out["results"]) == 6
    assert all(r["status"] == "success" for r in out["results"])


# ── 4. 部分失败隔离 ────────────────────────────────────────────
async def test_one_failure_does_not_kill_the_batch(monkeypatch):
    _patch_detect(monkeypatch, "bilibili")

    async def fake_parse(url):
        if url == "u2":
            raise RuntimeError("boom")
        return _video(title=url)

    monkeypatch.setattr(video_mod, "parse_bilibili", fake_parse)
    req = server.BatchParseRequest(urls=["u0", "u1", "u2", "u3"])
    out = await server.api_batch_parse(req)
    results = out["results"]
    assert [r["url"] for r in results] == ["u0", "u1", "u2", "u3"]
    assert results[2]["status"] == "failed"
    assert "boom" in results[2]["error"]
    assert all(r["status"] == "success" for i, r in enumerate(results) if i != 2)


# ── 5. 边界 ────────────────────────────────────────────────────
async def test_empty_and_single(monkeypatch):
    _patch_detect(monkeypatch, "bilibili")
    monkeypatch.setattr(video_mod, "parse_bilibili", lambda url: _async_video(url))

    out = await server.api_batch_parse(server.BatchParseRequest(urls=[]))
    assert out == {"results": []}

    out = await server.api_batch_parse(server.BatchParseRequest(urls=["u0"]))
    assert len(out["results"]) == 1
    assert out["results"][0]["title"] == "u0"


async def _async_video(url):
    return _video(title=url)


async def test_empty_urls_are_skipped(monkeypatch):
    _patch_detect(monkeypatch, "bilibili")

    async def fake_parse(url):
        return _video(title=url)

    monkeypatch.setattr(video_mod, "parse_bilibili", fake_parse)
    req = server.BatchParseRequest(urls=["", "  ", "u0", "u1"])
    out = await server.api_batch_parse(req)
    # 空链接按原逻辑跳过，不出现在结果里
    assert [r["url"] for r in out["results"]] == ["u0", "u1"]


async def test_500_items_all_returned(monkeypatch):
    _patch_detect(monkeypatch, "youtube")

    async def fake_parse(url):
        await asyncio.sleep(0)
        return _video(title=url)

    monkeypatch.setattr(video_mod, "parse_youtube", fake_parse)
    urls = [f"u{i}" for i in range(500)]
    out = await server.api_batch_parse(server.BatchParseRequest(urls=urls))
    assert len(out["results"]) == 500
    assert [r["title"] for r in out["results"]] == urls
