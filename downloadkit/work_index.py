# -*- coding: utf-8 -*-
"""全局作品去重索引 —— 以 aweme_id 为稳定主键。

**为什么需要第四个存储（以及它和现有三套去重的关系）**

现有三套去重各有明确职责，但都不适合「批量下载」场景：

| 存储 | 现有职责 | 局限 |
|---|---|---|
| `douyin.py` 的 `_existing_target()` | 下**单个**作品前按文件名找盘上是否已有 | 只是文件系统探测，不记录状态；文件名变了就找不到 |
| `subscription.py` 的 `seen_works` | 订阅增量：这个作者的新作品我见过没 | **绑在 (aweme_id, sec_uid) 上**，且「见过」不等于「下过」；不跨作者 |
| `history.py` 的 `history` 表 | 给用户看的下载历史列表 | **用户清空历史就没了**，不能拿它当去重依据 |
| **本模块 `aweme_index`** | 全局「这个作品下过没、下到哪、现在还在不在」 | — |

关系与边界（很重要，避免出现互相矛盾的判据）：

- **本索引是批量下载的唯一去重判据。** 批量入队前查这里，不看 history。
- **history 仍是展示层**，用户清空历史不影响本索引（这是 PLAN R3-2 的硬要求）。
- **seen_works 仍归订阅**，继续用它判「新作品」。本索引不去改它的语义，
  两者主键不同（本索引只用 aweme_id，不带 sec_uid），因为同一个作品
  可能从作者主页、单作品链接、订阅三条路进来，都该算「同一个作品」。
- **`_existing_target` 仍是落盘时的最后一道兜底**（文件被用户手动改名/移动），
  本索引发现路径失效时会重新标记为需重下，由它兜住。

**状态机**

    pending    已占位、等待真正下载（并发入口原子占位用）
    downloading 正在下载
    done       已成功，且 paths 有效
    failed     失败（可重试）
    missing    曾成功但文件已不在（被删/被移走）→ 需重下

`done` 但路径失效时不会一直死守旧路径：`verify_paths()` 会把它降级为
`missing`，下次入队照样重下。

**原子占位**

并发入口（插件、AI、订阅、批量）可能同时要下同一个作品。
`reserve()` 用 SQLite 的唯一主键 + 事务做原子「查询-占位」：
抢到的返回 True 并进入 downloading，没抢到的拿到已有记录，
直接复用它的路径或任务，**不会并发出多份**。
"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# 状态常量
ST_PENDING = "pending"
ST_DOWNLOADING = "downloading"
ST_DONE = "done"
ST_FAILED = "failed"
ST_MISSING = "missing"

ALL_STATUSES = (ST_PENDING, ST_DOWNLOADING, ST_DONE, ST_FAILED, ST_MISSING)


@dataclass
class WorkRecord:
    """一条索引记录。"""
    aweme_id: str
    status: str = ST_PENDING
    paths: list[str] = field(default_factory=list)
    kind: str = ""
    title: str = ""
    author_sec_uid: str = ""
    task_id: str = ""
    source: str = ""            # plugin|ai|subscription|batch|cli
    error: str = ""
    created_at: float = 0.0
    updated_at: float = 0.0
    attempts: int = 0

    @property
    def is_done(self) -> bool:
        return self.status == ST_DONE

    def to_dict(self) -> dict:
        return {
            "aweme_id": self.aweme_id,
            "status": self.status,
            "paths": list(self.paths),
            "kind": self.kind,
            "title": self.title,
            "author_sec_uid": self.author_sec_uid,
            "task_id": self.task_id,
            "source": self.source,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "attempts": self.attempts,
        }


def _default_db_path() -> Path:
    return Path.home() / ".downloadkit" / "work_index.db"


class WorkIndex:
    """全局作品索引（SQLite）。

    并发安全：每次操作开自己的连接，开 WAL + busy_timeout，
    与 collection.py / history.py 的做法一致。
    """

    def __init__(self, db_path: str | Path | None = None):
        self.db_path = str(db_path or _default_db_path())
        # 同一个进程内的写互斥（SQLite 自己也有锁，这里减少 busy 重试）
        self._lock = threading.RLock()
        self._init_db()

    # ------------------------------------------------------------------
    # 连接与建表
    # ------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self._connect() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS aweme_index (
                    aweme_id       TEXT PRIMARY KEY,
                    status         TEXT NOT NULL DEFAULT 'pending',
                    paths          TEXT NOT NULL DEFAULT '',   -- 换行分隔
                    kind           TEXT NOT NULL DEFAULT '',
                    title          TEXT NOT NULL DEFAULT '',
                    author_sec_uid TEXT NOT NULL DEFAULT '',
                    task_id        TEXT NOT NULL DEFAULT '',
                    source         TEXT NOT NULL DEFAULT '',
                    error          TEXT NOT NULL DEFAULT '',
                    created_at     REAL NOT NULL DEFAULT 0,
                    updated_at     REAL NOT NULL DEFAULT 0,
                    attempts       INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_status ON aweme_index(status);
                CREATE INDEX IF NOT EXISTS idx_author ON aweme_index(author_sec_uid);
                CREATE INDEX IF NOT EXISTS idx_updated ON aweme_index(updated_at DESC);
            """)

    # ------------------------------------------------------------------
    # 读
    # ------------------------------------------------------------------

    def get(self, aweme_id: str) -> Optional[WorkRecord]:
        if not aweme_id:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM aweme_index WHERE aweme_id = ?", (aweme_id,)
            ).fetchone()
        return self._row_to_record(row) if row else None

    def get_many(self, aweme_ids: list[str]) -> dict[str, WorkRecord]:
        """批量查，返回 {aweme_id: record}。查不到的键不存在。"""
        ids = [a for a in (aweme_ids or []) if a]
        if not ids:
            return {}
        out: dict[str, WorkRecord] = {}
        with self._lock, self._connect() as conn:
            # 分批，避开 SQLite 变量上限（默认 999）
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                ph = ",".join("?" * len(chunk))
                for row in conn.execute(
                    f"SELECT * FROM aweme_index WHERE aweme_id IN ({ph})", chunk
                ):
                    rec = self._row_to_record(row)
                    out[rec.aweme_id] = rec
        return out

    def filter_new(self, aweme_ids: list[str],
                   skip_statuses: tuple[str, ...] = (ST_DONE, ST_DOWNLOADING,
                                                     ST_PENDING)) -> list[str]:
        """从一批 ID 里筛出「还没下过/没在下的」，保持原顺序。

        这是批量下载最常用的入口：已有的直接跳过，返回真正需要下的。
        """
        seen = self.get_many(aweme_ids)
        out = []
        for a in aweme_ids or []:
            rec = seen.get(a)
            if rec is None:
                out.append(a)
            elif rec.status not in skip_statuses:
                out.append(a)
        return out

    def stats(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM aweme_index GROUP BY status"
            ).fetchall()
        out = {s: 0 for s in ALL_STATUSES}
        for r in rows:
            out[r["status"]] = r["n"]
        out["total"] = sum(v for k, v in out.items() if k in ALL_STATUSES)
        return out

    # ------------------------------------------------------------------
    # 原子占位
    # ------------------------------------------------------------------

    def reserve(self, aweme_id: str, source: str = "", task_id: str = "",
                kind: str = "", title: str = "",
                author_sec_uid: str = "") -> tuple[bool, WorkRecord]:
        """原子「查询-占位」。

        Returns:
            (是否抢到, 当前记录)
            - 抢到：记录状态为 downloading，调用方负责真正下载。
            - 没抢到：状态是 done/missing/failed/pending/downloading 之一，
              调用方应按状态决定复用路径、跳过还是等对方完成。
        """
        if not aweme_id:
            raise ValueError("aweme_id 不能为空")

        now = time.time()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT * FROM aweme_index WHERE aweme_id = ?", (aweme_id,)
                ).fetchone()

                if row is None:
                    conn.execute(
                        """INSERT INTO aweme_index
                           (aweme_id, status, paths, kind, title, author_sec_uid,
                            task_id, source, error, created_at, updated_at, attempts)
                           VALUES (?, ?, '', ?, ?, ?, ?, ?, '', ?, ?, 1)""",
                        (aweme_id, ST_DOWNLOADING, kind, title, author_sec_uid,
                         task_id, source, now, now),
                    )
                    conn.commit()
                    return True, WorkRecord(
                        aweme_id=aweme_id, status=ST_DOWNLOADING, kind=kind,
                        title=title, author_sec_uid=author_sec_uid,
                        task_id=task_id, source=source,
                        created_at=now, updated_at=now, attempts=1,
                    )

                rec = self._row_to_record(row)
                # 已成功且路径还在 -> 不抢，直接复用
                if rec.status == ST_DONE and rec.paths:
                    conn.commit()
                    return False, rec
                # 已成功但 paths 为空（历史脏数据/从未落盘）——
                # 不该永远卡住，按 missing 处理允许重下走下面的分支。
                # 注意：ST_DONE 且 paths 非空但文件已被删的情况，
                # 必须靠 verify_paths() 先降级为 missing，不在这里判断，
                # 否则每次 reserve 都要做磁盘 IO，批量时会极慢。
                effective = ST_MISSING if rec.status == ST_DONE else rec.status

                # missing / failed -> 允许重试占位
                if effective in (ST_MISSING, ST_FAILED):
                    conn.execute(
                        """UPDATE aweme_index
                           SET status=?, task_id=?, source=?, error='',
                               updated_at=?, attempts=attempts+1
                           WHERE aweme_id=?""",
                        (ST_DOWNLOADING, task_id, source or rec.source,
                         now, aweme_id),
                    )
                    conn.commit()
                    rec.status = ST_DOWNLOADING
                    rec.task_id = task_id
                    rec.source = source or rec.source
                    rec.error = ""
                    rec.updated_at = now
                    rec.attempts += 1
                    return True, rec

                # pending / downloading -> 别人在做，不抢
                conn.commit()
                return False, rec
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
            finally:
                conn.close()

    # ------------------------------------------------------------------
    # 状态更新
    # ------------------------------------------------------------------

    def mark_done(self, aweme_id: str, paths: list[str],
                  task_id: str = "") -> None:
        self._update(aweme_id, ST_DONE, paths=paths, task_id=task_id, error="")

    def mark_failed(self, aweme_id: str, error: str = "",
                    task_id: str = "") -> None:
        self._update(aweme_id, ST_FAILED, error=str(error)[:500],
                     task_id=task_id)

    def mark_missing(self, aweme_id: str, reason: str = "") -> None:
        """标记为「曾下过但文件没了」，下次入队会重下。"""
        self._update(aweme_id, ST_MISSING, error=str(reason)[:500])

    def release(self, aweme_id: str) -> None:
        """取消/异常时释放占位，避免留下假的「正在下载」。

        pending 状态下取消 -> 直接置 failed（可重试），
        不删除记录，保留「曾尝试过」的历史。
        """
        self._update(aweme_id, ST_FAILED, error="cancelled")

    def _update(self, aweme_id: str, status: str, paths: Optional[list[str]] = None,
                task_id: str = "", error: Optional[str] = None) -> None:
        if not aweme_id:
            return
        now = time.time()
        sets = ["status=?", "updated_at=?"]
        vals: list = [status, now]
        if paths is not None:
            sets.append("paths=?")
            vals.append("\n".join(p for p in paths if p))
        if task_id:
            sets.append("task_id=?")
            vals.append(task_id)
        if error is not None:
            sets.append("error=?")
            vals.append(error)
        vals.append(aweme_id)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"UPDATE aweme_index SET {', '.join(sets)} WHERE aweme_id=?",
                vals,
            )

    # ------------------------------------------------------------------
    # 路径有效性
    # ------------------------------------------------------------------

    def verify_paths(self, aweme_id: str) -> tuple[bool, list[str]]:
        """检查记录的产物路径是否都还在。

        Returns:
            (是否有效, 仍然存在的路径列表)

        失效时会把记录降级为 missing —— 不死守旧路径，
        下次入队会重下。这是 PLAN R3-2「文件被移动/删除」的要求。
        """
        rec = self.get(aweme_id)
        if rec is None:
            return False, []
        if not rec.paths:
            return False, []

        alive = [p for p in rec.paths if Path(p).exists()]
        if len(alive) == len(rec.paths):
            return True, alive
        if alive:
            # 部分还在：保留还活着的，但整体仍算需重下
            self.mark_missing(aweme_id, "部分产物已丢失")
            return False, alive
        self.mark_missing(aweme_id, "产物已全部丢失")
        return False, []

    def verify_all_done(self, limit: int = 500) -> dict[str, int]:
        """批量体检所有 done 记录的路径有效性，返回统计。

        用于启动时/维护任务：把「文件被用户删了」的记录降级为 missing。
        """
        result = {"checked": 0, "missing": 0, "still_ok": 0}
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT aweme_id FROM aweme_index WHERE status=? LIMIT ?",
                (ST_DONE, limit),
            ).fetchall()
        for r in rows:
            aid = r["aweme_id"]
            ok, _ = self.verify_paths(aid)
            result["checked"] += 1
            result["missing" if not ok else "still_ok"] += 1
        return result

    # ------------------------------------------------------------------
    # 工具
    # ------------------------------------------------------------------

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> WorkRecord:
        raw_paths = row["paths"] or ""
        return WorkRecord(
            aweme_id=row["aweme_id"],
            status=row["status"],
            paths=[p for p in raw_paths.split("\n") if p],
            kind=row["kind"] or "",
            title=row["title"] or "",
            author_sec_uid=row["author_sec_uid"] or "",
            task_id=row["task_id"] or "",
            source=row["source"] or "",
            error=row["error"] or "",
            created_at=row["created_at"] or 0.0,
            updated_at=row["updated_at"] or 0.0,
            attempts=row["attempts"] or 0,
        )


# 进程级单例（延迟构造，避免 import 时就建目录）
_default_index: Optional[WorkIndex] = None


def get_work_index() -> WorkIndex:
    global _default_index
    if _default_index is None:
        _default_index = WorkIndex()
    return _default_index
