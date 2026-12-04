# -*- coding: utf-8 -*-
"""第四轮性能/边缘修复回归：
  P1 文件列表 to_thread + 一次 stat
  P6 代理 DNS 缓存
  F1 queue 隐藏停轮询 + 去重复 lucide
  F2 files 全选批量
  F3 music 轮询失败上限
  F4 resource 进度 toast 节流
  E2 sanitize_filename Windows 保留名/控制字符
  E5 history_max_records 裁剪
"""
import json
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = Path(__file__).resolve().parent / "perf_edge_fix_probe.json"

def main():
    checks = []
    sv = (ROOT / "server.py").read_text(encoding="utf-8")
    q = (ROOT / "downloadkit" / "static" / "js" / "queue.js").read_text(encoding="utf-8")
    f = (ROOT / "downloadkit" / "static" / "js" / "files.js").read_text(encoding="utf-8")
    m = (ROOT / "downloadkit" / "static" / "js" / "music.js").read_text(encoding="utf-8")
    r = (ROOT / "downloadkit" / "static" / "js" / "resource.js").read_text(encoding="utf-8")

    checks.append({"name": "P1_files_thread", "ok":
                   "def _scan_files_sync" in sv and "await asyncio.to_thread(_scan_files_sync" in sv and
                   "st = de.stat()" in sv, "got": "ok"})
    checks.append({"name": "P6_dns_cache", "ok":
                   "_host_public_cache" in sv and "if _host_public_cache.get(host)" in sv, "got": "ok"})
    # F1: buildQueueRow 开头不再 lucide.createIcons（原来逐行全文档扫描）；tick 有 hidden 守卫
    seg = q[q.index("function buildQueueRow"):q.index("function buildQueueRow") + 400]
    checks.append({"name": "F1_no_dup_lucide", "ok": "lucide.createIcons()" not in seg, "got": "ok"})
    checks.append({"name": "F1_hidden_guard", "ok":
                   "document.hidden" in q and "visibilitychange" in q, "got": "ok"})
    sa = f.index("$('#select-all')", f.index("$('.file-select'", f.index("function toggleFileSelect"))) if "$('.file-select'" in f else f.index("$('#select-all')")
    # 取最后一个（真正的 change 监听）到其后 400 字符
    sa = f.rindex("$('#select-all').addEventListener")
    seg2 = f[sa:sa + 500]
    checks.append({"name": "F2_select_all", "ok":
                   "updateFilesToolbar();" in seg2 and
                   "toggleFileSelect(checkbox.dataset.path" not in seg2 and
                   "selectedFiles[checkbox.dataset.path]" in seg2, "got": "ok"})
    checks.append({"name": "F3_poll_limit", "ok":
                   "failCount >= 10" in m and "failCount + 1" in m, "got": "ok"})
    checks.append({"name": "F4_toast_throttle", "ok":
                   "__dlkLastBatchProgress" in r, "got": "ok"})

    # E2 行为级
    from downloadkit.utils import sanitize_filename as sf
    checks.append({"name": "E2_reserved_name", "ok": sf("CON") == "_CON" and sf("aux.") == "_aux", "got": sf("CON")})
    checks.append({"name": "E2_control_char", "ok": sf("a\x00b") == "ab" and sf("NUL.mp3") == "_NUL.mp3", "got": "ok"})
    checks.append({"name": "E5_history_clamp", "ok":
                   "max(1, min(int(history_max), 100000))" in sv, "got": "ok"})

    out = {"ok": all(c["ok"] for c in checks), "checks": checks}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
