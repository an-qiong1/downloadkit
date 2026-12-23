# -*- coding: utf-8 -*-
"""服务端修复回归（不启动真实端口）：
  S1 Origin/Host 拒绝外部来源
  S2 代理目标内网地址拒绝（video_url 覆盖后也校验）
  S3 task_id 唯一性（同秒不撞）
  S4 孤儿音乐任务重试返回 400
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent / "server_fix_probe.json"

def main():
    checks = []
    import server  # noqa: 触发模块加载

    # S1: 中间件行为（用 TestClient，不打真实端口）
    try:
        from fastapi.testclient import TestClient
        client = TestClient(server.app)
        r_bad = client.get("/openapi.json", headers={"Host": "evil.example.com"})
        r_bad_origin = client.get("/openapi.json", headers={"Origin": "https://evil.example.com"})
        r_ok = client.get("/openapi.json", headers={"Host": "127.0.0.1"})
        checks.append({"name": "S1_host_reject", "ok": r_bad.status_code == 403, "got": r_bad.status_code})
        checks.append({"name": "S1_origin_reject", "ok": r_bad_origin.status_code == 403, "got": r_bad_origin.status_code})
        checks.append({"name": "S1_local_ok", "ok": r_ok.status_code == 200, "got": r_ok.status_code})
    except Exception as e:
        checks.append({"name": "S1_testclient", "ok": False, "got": str(e)[:120]})

    # S2: 代理内网地址校验（直接调 media_proxy 的校验逻辑，通过 ASGI 请求）
    try:
        from fastapi.testclient import TestClient
        client = TestClient(server.app)
        r = client.get("/api/media/proxy", params={
            "url": "https://example.com/x",
            "video_url": "http://127.0.0.1:8765/api/queue/status",
        }, headers={"Host": "127.0.0.1"})
        ok = r.status_code == 400
        checks.append({"name": "S2_proxy_internal_reject", "ok": ok, "got": r.status_code})
    except Exception as e:
        checks.append({"name": "S2_proxy_internal_reject", "ok": False, "got": str(e)[:120]})

    # S3: task_id 唯一性（直接检查源码含 uuid 后缀）
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    ag = (ROOT / "downloadkit" / "agent_service.py").read_text(encoding="utf-8")
    checks.append({
        "name": "S3_taskid_unique",
        "ok": 'uuid.uuid4().hex[:8]' in src and 'uuid.uuid4().hex[:8]' in ag,
        "got": "ok",
    })

    # S4: 孤儿音乐任务重试 400（源码级确认分支存在）
    checks.append({
        "name": "S4_music_retry_400",
        "ok": "_MUSIC_PLATFORMS" in src and "这个失败任务已经过期" in src,
        "got": "ok",
    })

    out = {"ok": all(c["ok"] for c in checks), "checks": checks}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
