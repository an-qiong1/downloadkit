# -*- coding: utf-8 -*-
"""核对弹层下载产物真实性：从服务端任务详情拉原始 paths，检查文件存在与大小，
并把原始路径回写进 modal_download_probe.json（避免命令行硬编码丢引号）。
"""
import json
import os
import urllib.request
from pathlib import Path

PROBE = Path(__file__).resolve().parent / "modal_download_probe.json"
TASKS = {
    "m1_download": "agent_douyin_work_1796297080911",
    "m2_download": "agent_douyin_work_1796297112824",
}


def fetch_task(tid):
    with urllib.request.urlopen(
        f"http://127.0.0.1:8765/api/agent/tasks/{tid}", timeout=10
    ) as r:
        return json.load(r)


def verify(paths):
    out = []
    for p in paths:
        if not p or not isinstance(p, str):
            continue
        q = Path(p)
        out.append({
            "path": p,
            "name": q.name,
            "exists": q.exists(),
            "bytes": q.stat().st_size if q.exists() else 0,
            "kind": q.suffix,
        })
    return out


def main():
    probe = json.loads(Path(PROBE).read_text(encoding="utf-8"))
    report = {}
    for tag, tid in TASKS.items():
        t = fetch_task(tid)
        paths = t.get("paths") or []
        report[tag] = {"task_id": tid, "status": t.get("status"), "paths": paths,
                       "verified": verify(paths)}
        d = probe.get(tag) or {}
        d["paths"] = paths
        d["verified"] = report[tag]["verified"]
        probe[tag] = d
        probe[tag.replace("_download", "_prod")] = [
            v["path"] for v in report[tag]["verified"] if v["exists"]
        ] or [v["path"] for v in report[tag]["verified"]]
    Path(PROBE).write_text(json.dumps(probe, ensure_ascii=False, indent=2, default=str),
                           encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    main()