# -*- coding: utf-8 -*-
"""回归：B站 bvid / YouTube 视频 ID 非数字，backfill 累计上限必须靠 order_keys。

真 bug：count_backfilled 用 int(aweme_id) 判断水位线，bvid/视频 ID 非数字，
ValueError 被 except 吞掉 → 恒返回 0 → 每轮都能再补 N 个，累计上限失效。
"""
import sqlite3

import pytest

import downloadkit.subscription as store


@pytest.fixture
def db(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".downloadkit").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(store.Path, "home", staticmethod(lambda: home))
    store._DB_DIR = home / ".downloadkit"
    store._DB_PATH = store._DB_DIR / "subscriptions.db"
    if getattr(store._local, "conn", None) is not None:
        store._local.conn.close()
    store._local.conn = None
    yield
    if getattr(store._local, "conn", None) is not None:
        store._local.conn.close()
    store._local.conn = None


def test_count_backfilled_non_numeric_with_order_keys(db):
    sec = "UC_bilibili_up"
    wm = "1700000000"
    # 直接写 2 条已入队补下的作品：bvid 非数字，task_id 非空
    conn = sqlite3.connect(str(store._DB_PATH))
    store._init_db()
    conn = store._get_db()
    for bvid in ("BV1xx411c7mD", "BV2yy411c7mE"):
        conn.execute(
            "INSERT OR REPLACE INTO seen_works(aweme_id, sec_uid, title, found_at, task_id) "
            "VALUES(?, ?, '', '2024-01-01', ?)",
            (bvid, sec, f"task_{bvid}"),
        )
    conn.commit()

    keys = {"BV1xx411c7mD": "1699999999", "BV2yy411c7mE": "1699999000"}
    assert store.count_backfilled(sec, wm, order_keys=keys) == 2
    # 不带 order_keys 时旧行为恒 0（证明修复点就在这里）
    assert store.count_backfilled(sec, wm) == 0
