"""账号歌单勾选下载：真实入队路径（防 _make_batch_download_func 未导入的 NameError 回归）。

2026-12-09：拆 server.py 时发现 account.py 调用了 _make_batch_download_func 却没 import，
只是既有测试只覆盖「全部跳过」的早退分支，所以一直没暴露。补一条真实入队用例。
"""
import pytest

from downloadkit.download_queue import DownloadQueue
from downloadkit.platforms.base import SongInfo
from downloadkit.routes import queue as queue_mod
from downloadkit.routes import playlist as playlist_mod
from downloadkit.routes import account as account_mod


@pytest.fixture
def env(monkeypatch):
    import server

    q = DownloadQueue(max_concurrent=3)
    d = {}
    for mod in (queue_mod, playlist_mod, account_mod):
        monkeypatch.setattr(mod, "download_queue", q, raising=False)
        monkeypatch.setattr(mod, "_downloads", d, raising=False)
    monkeypatch.setattr(server, "download_queue", q)
    monkeypatch.setattr(server, "_downloads", d)
    return server, q, d


@pytest.mark.asyncio
async def test_account_download_enqueues_when_nothing_skipped(env):
    server, q, d = env
    req = server.AccountDownloadRequest(
        platform="netease",
        songs=[server.PreviewRequest(title="歌一", artist="歌手", platform="netease",
                                    song_id="sid1")],
        skip_existing=False,
    )
    r = await server.api_account_download(req)
    assert r["task_id"], "没有入队：task_id 为空"
    assert r["total"] == 1
    tid = r["task_id"]
    assert d[tid]["type"] == "playlist_batch"
    assert d[tid]["total"] == 1
    # 关键：download_func 必须真的构造出来（这就是原先 NameError 的地方）
    assert f"{tid}_s0" in q.active_tasks, "任务没进队列"
    assert callable(q.active_tasks[f"{tid}_s0"].download_func)


@pytest.mark.asyncio
async def test_account_download_persists_once_for_big_batch(env, monkeypatch):
    """大歌单逐首入队不能每首落盘（O(n²) 卡事件循环，前端表现为无反应）。"""
    server, q, d = env
    calls = []
    monkeypatch.setattr(q, "_persist", lambda force=True: calls.append(force))
    songs = [server.PreviewRequest(title=f"歌{i}", artist="歌手", platform="netease",
                                   song_id=f"sid{i}") for i in range(20)]
    req = server.AccountDownloadRequest(platform="netease", songs=songs,
                                        skip_existing=False)
    r = await server.api_account_download(req)
    assert r["total"] == 20
    assert len(q.active_tasks) >= 20
    assert len(calls) == 1, f"应只在循环结束后统一落盘一次，实际 {len(calls)} 次"
