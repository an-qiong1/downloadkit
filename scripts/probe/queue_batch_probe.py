# -*- coding: utf-8 -*-
"""方向 B：queueDownloadAll 串行 O(N²) 改造 回归探针（静态断言）。

覆盖：
  B1 registerTask 拆出 makeTaskRecord/pruneTasks 纯函数（批量登记不再逐项读写）
  B2 queueDownloadAll 用 Promise.all([loadQueue, loadTasks]) 一次读、结尾一次 saveTasks
  B3 并发上限常量 QUEUE_CONCURRENCY + worker 游标模式
  B4 每项独立终态：results 固定下标写入 + 单条异常只占自己那格
  B5 批内/跨批去重：claimed 集合含持久化未终态 + 本批占位
  B6 返回结构不变（popup 消费字段齐全）+ direct 项不进任务表

用法：
  .venv/Scripts/python.exe scripts/probe/queue_batch_probe.py
结果落 scripts/probe/queue_batch_probe.json
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "queue_batch_probe.json"


def slice_between(s, start, end):
    return s[s.index(start):s.index(end)]


def main():
    checks = []
    bg = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    pp = (ROOT / "extension" / "popup.js").read_text(encoding="utf-8")

    # B1：纯函数拆分
    checks.append({"name": "B1_pure_helpers", "ok":
                   "function makeTaskRecord(taskId, meta)" in bg and
                   "function pruneTasks(tasks, max = 20)" in bg and
                   "tasks[taskId] = makeTaskRecord(taskId, meta);" in bg and
                   "pruneTasks(tasks);" in bg, "got": "ok"})

    qa = slice_between(bg, "async function queueDownloadAll()",
                       "/** B 兜底：服务不可用时")

    # B2：一次读、一次写（storage 读写 O(N)→O(1)）
    # loadTasks 允许 2 次（开头 1 次 + 结尾合并前重读 1 次做并发安全），
    # 关键是都不在 worker 循环里 —— 读写次数与 N 无关。
    checks.append({"name": "B2_single_read", "ok":
                   "Promise.all([loadQueue(), loadTasks()])" in qa and
                   qa.count("loadTasks()") == 2 and
                   qa.count("loadQueue()") == 1 and
                   qa.count("loadTasks()") < 3, "got": (qa.count("loadTasks()"), qa.count("loadQueue()"))})
    checks.append({"name": "B2_single_write", "ok":
                   qa.count("saveTasks(") == 1 and
                   "const tasks = { ...latest, ...newTasks };" in qa and
                   "const latest = await loadTasks();" in qa, "got": qa.count("saveTasks(")})
    # 关键：批量登记不再逐项调 registerTask
    checks.append({"name": "B2_no_per_item_register", "ok":
                   "registerTask(" not in qa and
                   "newTasks[d.task_id] = makeTaskRecord(" in qa, "got": "ok"})

    # B3：并发上限 + worker 游标
    checks.append({"name": "B3_concurrency", "ok":
                   "const QUEUE_CONCURRENCY = 3;" in bg and
                   "async function worker()" in qa and
                   "const idx = cursor++;" in qa and
                   "Math.min(QUEUE_CONCURRENCY, pending.length)" in qa and
                   "Promise.all(Array.from({ length: n }, () => worker()))" in qa, "got": "ok"})

    # B4：每项独立终态（固定下标 + 异常隔离）
    checks.append({"name": "B4_independent_terminal", "ok":
                   "new Array(pending.length)" in qa and
                   "results[idx] =" in qa and
                   "results[idx] = { awemeId: it.awemeId, input: it.url, error: String(e) };" in qa, "got": "ok"})

    # B5：去重（持久化未终态 + 本批占位）
    checks.append({"name": "B5_dedup", "ok":
                   "const claimed = new Set(" in qa and
                   '["queued", "running", "paused"].includes(t.status)' in qa and
                   "claimed.add(it.url);" in qa and
                   "claimed.has(it.url)" in qa, "got": "ok"})

    # B6：返回结构不变 + direct 不进任务表
    checks.append({"name": "B6_contract", "ok":
                   "direct: true, count: d.count || 0, failed: d.failed || 0" in qa and
                   "return results;" in qa and
                   "resp.submitted" in pp, "got": "ok"})

    out = {"ok": all(c["ok"] for c in checks), "checks": checks}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
