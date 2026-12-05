# -*- coding: utf-8 -*-
"""第二轮修复回归：
  R1 player 让路可恢复（离开播放器后 syncAutoPreview 能接管 URL）
  R2 fetchServiceApi 失败清缓存重试（死代码 clearServiceCache 被接线）
  R3 批量下载入口 finally 用 applyServiceGate（v0.4.0 起「全部下载」按钮已删，改为作者主页 btnBatch；其它入口的 btn.disabled=false 是合理保留，不能一刀切判定）
  R4 Origin 放行 chrome-extension://
  R5 cookie 缓存清理删实例属性
  R6 半开探测 None 当失败
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent / "round2_fix_probe.json"

def main():
    checks = []
    bg = (ROOT / "extension" / "background.js").read_text(encoding="utf-8")
    ct = (ROOT / "extension" / "content.js").read_text(encoding="utf-8")
    pp = (ROOT / "extension" / "popup.js").read_text(encoding="utf-8")
    sv = (ROOT / "server.py").read_text(encoding="utf-8")
    dy = (ROOT / "downloadkit" / "douyin.py").read_text(encoding="utf-8")

    checks.append({"name": "R1_player_relinquish", "ok":
                   "if (detectPlayingWork()) return;" in ct and "lastPreview = null; // 离开播放器" in ct, "got": "ok"})
    checks.append({"name": "R1_both_guards", "ok": ct.count("if (detectPlayingWork()) return;") == 2, "got": ct.count("if (detectPlayingWork()) return;")})
    checks.append({"name": "R2_fetch_failover", "ok":
                   "async function fetchServiceApi" in bg and "clearServiceCache();" in bg and
                   bg.count("fetchServiceApi(") >= 4, "got": "ok"})
    # 精确定位 btnBatch（作者主页批量下载，唯一保留的批量入口）的 finally 块用 applyServiceGate
    # v0.4.0 起 btnQueueAll 已删，这里改看 btnBatch；其它入口的 btn.disabled=false 是合理保留
    qa = pp[pp.index('$("btnBatch").addEventListener'):]
    qa = qa[:qa.index('$("btnDownload").addEventListener')]
    checks.append({"name": "R3_gate_on_finally", "ok":
                   "applyServiceGate();" in qa and "btn.disabled = false;" not in qa, "got": "ok"})
    checks.append({"name": "R4_origin_extension", "ok":
                   'chrome-extension://' in sv and 'moz-extension://' in sv, "got": "ok"})
    checks.append({"name": "R5_cookie_delattr", "ok":
                   "delattr(_parser, \"_cookie_cache\")" in dy, "got": "ok"})
    checks.append({"name": "R6_probe_none_fail", "ok":
                   "if browser_probe and content is None:" in dy and
                   "浏览器后端未产出内容（软失败）" in dy, "got": "ok"})
    # 服务端 P0/P1/P2
    checks.append({"name": "R7_proxy_client_in_generator", "ok":
                   "background=BackgroundTask(_close_upstream)" in sv and
                   "follow_redirects=False" in sv and
                   "async def _close_upstream" in sv, "got": "ok"})
    checks.append({"name": "R8_ssrf_ipaddress", "ok":
                   "socket.getaddrinfo(host, None)" in sv and
                   "ipaddress.ip_address(ip_str)" in sv and
                   "if not host:" in sv, "got": "ok"})
    checks.append({"name": "R9_ttl_timestamps", "ok":
                   sv.count('"_updated_at": time.time()') == 4 and
                   "terminal[:excess]" in sv and "绝不碰活跃任务" in sv, "got": sv.count('"_updated_at": time.time()')})

    # 行为级：Origin 放行扩展 / 拦截外部（用 TestClient，最小 app exec 中间件）
    try:
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import re
        m = re.search(r"class LocalOnlyMiddleware.*?(?=\napp\.add_middleware\(LocalOnlyMiddleware\))", sv, re.S)
        assert m, "middleware not found"
        ns = {"BaseHTTPMiddleware": __import__("starlette.middleware.base", fromlist=["BaseHTTPMiddleware"]).BaseHTTPMiddleware,
              "RequestResponseEndpoint": object, "Request": __import__("starlette.requests", fromlist=["Request"]).Request,
              "Response": __import__("starlette.responses", fromlist=["Response"]).Response,
              "JSONResponse": __import__("starlette.responses", fromlist=["JSONResponse"]).JSONResponse,
              "logger": __import__("logging").getLogger("t"),
              "_ALLOWED_HOSTS": {"127.0.0.1", "localhost", "[::1]", "::1"}}
        exec(m.group(0), ns)
        app = FastAPI()
        app.add_middleware(ns["LocalOnlyMiddleware"])
        @app.get("/t")
        def t(): return {"ok": True}
        client = TestClient(app)
        ext = client.get("/t", headers={"host": "127.0.0.1", "origin": "chrome-extension://mnggeflphfhnlfjaolkjegmnokcbgeij"})
        nul = client.get("/t", headers={"host": "127.0.0.1", "origin": "null"})
        bad = client.get("/t", headers={"host": "127.0.0.1", "origin": "https://evil.com"})
        checks.append({"name": "R4_behavior_ext_allowed", "ok": ext.status_code == 200, "got": ext.status_code})
        checks.append({"name": "R4_behavior_null_allowed", "ok": nul.status_code == 200, "got": nul.status_code})
        checks.append({"name": "R4_behavior_bad_blocked", "ok": bad.status_code == 403, "got": bad.status_code})
    except Exception as e:
        checks.append({"name": "R4_behavior", "ok": False, "got": repr(e)[:150]})

    out = {"ok": all(c["ok"] for c in checks), "checks": checks}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
