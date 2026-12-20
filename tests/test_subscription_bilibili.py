# -*- coding: utf-8 -*-
"""B站订阅链路测试。

覆盖：平台识别、订阅入库（platform=bilibili）、基线用 pubdate 当排序键、
新作品判定、入队带 platform 参数、下载函数走 bilibili 分支。
B站网络接口全部用假数据替身，不真联网。
"""

import pytest

import downloadkit.subscription as store
import downloadkit.subscription_service as svc
from downloadkit.bilibili_space import BilibiliCreator, BilibiliWork

MID = "946974"


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".downloadkit").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(store.Path, "home", staticmethod(lambda: home))
    store._DB_DIR = home / ".downloadkit"
    store._DB_PATH = store._DB_DIR / "subscriptions.db"
    if getattr(store._local, "conn", None) is not None:
        store._local.conn.close()
    store._local.conn = None

    holder = {"enqueued": [], "works": []}

    def make_creator(works):
        c = BilibiliCreator(mid=MID, nickname="影视飓风", avatar="http://a/b.jpg")
        c.works = works
        c.video_ids = [w.bvid for w in works]
        return c

    async def fake_fetch(mid, max_scrolls=3):
        return make_creator(holder["works"])

    async def fake_enqueue(aweme_id, sec_uid, nickname, **kwargs):
        holder["enqueued"].append((aweme_id, sec_uid, kwargs.get("platform")))
        return True, f"sub_{sec_uid[:12]}_{aweme_id}", ""

    monkeypatch.setattr(svc, "_enqueue_video", fake_enqueue)
    monkeypatch.setattr(
        "downloadkit.bilibili_space.fetch_creator", fake_fetch)
    holder["make_creator"] = make_creator
    yield holder
    if getattr(store._local, "conn", None) is not None:
        store._local.conn.close()
    store._local.conn = None


def w(bvid, pubdate):
    return BilibiliWork(bvid=bvid, title=f"标题{bvid}", pubdate=pubdate)


def test_detect_platform():
    assert svc.detect_platform("https://space.bilibili.com/123") == "bilibili"
    assert svc.detect_platform("https://b23.tv/abcde 分享文案") == "bilibili"
    assert svc.detect_platform("https://v.douyin.com/x/") == "douyin"


@pytest.mark.asyncio
async def test_add_subscription_bilibili(env):
    env["works"] = [w("BV1NEW411E7x", 1700000000)]
    rec = await svc.add_subscription(f"https://space.bilibili.com/{MID}")
    assert rec["sec_uid"] == MID
    assert rec["platform"] == "bilibili"
    assert rec["nickname"] == "影视飓风"
    assert rec["home_url"].endswith(MID)


@pytest.mark.asyncio
async def test_first_check_baselines_by_pubdate(env):
    env["works"] = [w("BVold2", 1700000100), w("BVold1", 1700000000)]
    await svc.add_subscription(f"https://space.bilibili.com/{MID}")
    r = await svc.check_creator(MID)
    assert r["baselined"] is True
    # 水位线是最新的 pubdate，不是 bvid（bvid 没法比数字大小）
    assert r["baseline"] == "1700000100"

    # 一轮后发新视频：pubdate 更大 → 算新作品
    env["works"] = [w("BVnew1", 1700000500),
                    w("BVold2", 1700000100), w("BVold1", 1700000000)]
    r2 = await svc.check_creator(MID)
    assert r2["new_count"] == 1
    assert env["enqueued"][0][0] == "BVnew1"
    assert env["enqueued"][0][2] == "bilibili"
    # 标题随作品入库，预览面板能显示
    detail = await svc.get_creator_detail(MID)
    titles = {x["aweme_id"]: x["title"] for x in detail["works"]}
    assert titles.get("BVnew1") == "标题BVnew1"


@pytest.mark.asyncio
async def test_download_func_uses_bilibili_branch(env):
    fn = svc._make_subscription_download_func(
        "BV1x", MID, "影视飓风", platform="bilibili")
    # B站分支只 import bilibili 模块，不碰抖音浏览器 —— 用个假 task 探路径
    import downloadkit.bilibili as bili

    called = {}

    async def fake_fetch_and_download(url, out_dir):
        called["url"] = url
        called["out"] = str(out_dir)
        import pathlib
        return pathlib.Path(out_dir) / "v.mp4"

    monkey_src = bili.fetch_and_download
    bili.fetch_and_download = fake_fetch_and_download
    try:
        import asyncio
        task = type("T", (), {})()
        await fn(task)
    finally:
        bili.fetch_and_download = monkey_src
    assert called["url"].endswith("/video/BV1x")
    assert "影视飓风" in called["out"]
