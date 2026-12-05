# -*- coding: utf-8 -*-
"""方向 A：批量任务暂停/继续 回归探针（静态断言，不联网不真下载）。

覆盖：
  A1 server.py 注册 /api/agent/tasks/{id}/pause 与 /resume 两个路由
  A2 agent_service.py 有 pause/resume（服务层 + 注册表层）且明确单作品 unsupported
  A3 BatchRunner 有 pause/resume/is_paused（复用现成能力，没另起炉灶）
  A4 extension/background.js 有 pauseTask/resumeTask + 消息处理 + 状态即时同步
  A5 extension/popup.js 任务条有暂停/继续按钮，只对 douyin_creator 显示
  A6 插件轮询把 paused 当活跃态（不被当终态漏轮询）

用法：
  .venv/Scripts/python.exe scripts/probe/pause_resume_probe.py
结果落 scripts/probe/pause_resume_probe.json
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "pause_resume_probe.json"


def main():
    checks = []
    sv = (ROOT / "server.py").read_text(encoding="utf-8")
    ag = (ROOT / "downloadkit" / "agent_service.py").read_text(encoding="utf-8")
    br = (ROOT / "downloadkit" / "batch_runner.py").read_text(encoding="utf-8")
    bg = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    pp = (ROOT / "extension" / "popup.js").read_text(encoding="utf-8")

    # A1：服务端两个路由
    checks.append({"name": "A1_server_routes", "ok":
                   '@app.post("/api/agent/tasks/{task_id}/pause")' in sv and
                   '@app.post("/api/agent/tasks/{task_id}/resume")' in sv and
                   "agent_service.pause(task_id)" in sv and
                   "agent_service.resume(task_id)" in sv, "got": "ok"})

    # A2：agent_service 服务层 + 注册表层；单作品明确 unsupported
    checks.append({"name": "A2_service_pause_resume", "ok":
                   "async def pause(self, task_id: str) -> dict:" in ag and
                   "async def resume(self, task_id: str) -> dict:" in ag and
                   "def pause(self, task_id: str) -> str:" in ag and
                   "def resume(self, task_id: str) -> str:" in ag, "got": "ok"})
    checks.append({"name": "A2_single_work_unsupported", "ok":
                   'return "unsupported"' in ag and
                   "单作品任务暂不支持暂停" in ag, "got": "ok"})
    checks.append({"name": "A2_paused_status", "ok":
                   "paused" in ag and "rec.status = \"paused\"" in ag, "got": "ok"})

    # A3：复用 BatchRunner 现成 pause/resume（没另写一套）
    checks.append({"name": "A3_batch_runner_reuse", "ok":
                   "def pause(self) -> None:" in br and
                   "def resume(self) -> None:" in br and
                   "def is_paused(self) -> bool:" in br and
                   "self._forward_to_current(\"pause\")" in br, "got": "ok"})

    # A4：background.js 两个函数 + 消息处理 + 状态即时同步
    checks.append({"name": "A4_bg_functions", "ok":
                   "async function pauseTask(taskId)" in bg and
                   "async function resumeTask(taskId)" in bg and
                   "/api/agent/tasks/${taskId}/pause" in bg and
                   "/api/agent/tasks/${taskId}/resume" in bg, "got": "ok"})
    checks.append({"name": "A4_bg_message_handlers", "ok":
                   'msg.type === "pauseTask"' in bg and
                   'msg.type === "resumeTask"' in bg and
                   "updateTask(msg.taskId, { status: \"paused\" })" in bg and
                   "updateTask(msg.taskId, { status: \"running\" })" in bg, "got": "ok"})

    # A5：popup 任务条暂停/继续按钮，仅批量
    checks.append({"name": "A5_popup_buttons", "ok":
                   'data-act="pause"' in pp and 'data-act="resume"' in pp and
                   "const isBatch = t.kind === \"douyin_creator\"" in pp and
                   "const canPause = isBatch" in pp and
                   "const canResume = isBatch" in pp, "got": "ok"})
    checks.append({"name": "A5_status_label", "ok":
                   "paused: \"已暂停\"" in pp, "got": "ok"})

    # A6：轮询把 paused 当活跃；终态列表不含 paused
    poll_seg = bg[bg.index("async function pollTasks"):bg.index("function notifyTaskDone")]
    checks.append({"name": "A6_poll_active", "ok":
                   '"queued", "running", "paused"' in poll_seg and
                   '"done", "failed", "cancelled", "error"' in poll_seg, "got": "ok"})

    out = {"ok": all(c["ok"] for c in checks), "checks": checks}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
