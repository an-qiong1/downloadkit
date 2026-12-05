# -*- coding: utf-8 -*-
"""第三轮并发/资源修复回归：
  C1 后台任务 _track_task 登记 + shutdown cancel/await
  C2 ffprobe 两处超时 kill+wait
  C3 yt-dlp 超时/取消 kill+wait
  C4 _download_once 独占 page (reuse=False) + finally close
  C5 登录 close 用 asyncio.shield
"""
import json
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "concurrency_fix_probe.json"

def main():
    checks = []
    sv = (ROOT / "server.py").read_text(encoding="utf-8")
    dl = (ROOT / "downloadkit" / "downloader.py").read_text(encoding="utf-8")
    dy = (ROOT / "downloadkit" / "douyin_browser.py").read_text(encoding="utf-8")
    dn = (ROOT / "downloadkit" / "douyin.py").read_text(encoding="utf-8")

    checks.append({"name": "C1_task_registry", "ok":
                   "_BACKGROUND_TASKS: set = set()" in sv and "def _track_task" in sv and
                   sv.count("_track_task(") >= 4 and
                   "await asyncio.gather(*pending, return_exceptions=True)" in sv, "got": sv.count("_track_task(")})
    # ffprobe 两处超时 kill（probe duration + bitrate 区间 140-210）
    seg = dl[dl.index("async def _probe_duration"):dl.index("async def probe_audio_bitrate")]
    seg2 = dl[dl.index("async def probe_audio_bitrate"):dl.index("async def _", dl.index("async def probe_audio_bitrate")+20)]
    checks.append({"name": "C2_ffprobe_kill", "ok":
                   seg.count("proc.kill()") >= 1 and seg2.count("proc.kill()") >= 1, "got": (seg.count("proc.kill()"), seg2.count("proc.kill()"))})
    # 第五轮：900 提取为 YTDLP_TOTAL_TIMEOUT_SEC 常量，探针改按语义匹配
    import re as _re
    m = _re.search(r"wait_for\(\s*proc\.communicate\(\),\s*timeout=YTDLP_TOTAL_TIMEOUT_SEC\s*\)", dl)
    checks.append({"name": "C3_ytdlp_timeout", "ok":
                   bool(m) and "YTDLP_TOTAL_TIMEOUT_SEC = 900" in dl and
                   "except asyncio.CancelledError:" in dl[m.start():m.start()+400], "got": "ok"})
    # _download_once 独占页：1094 附近 + 对应 finally close
    seg3 = dy[dy.index("async def _download_once"):dy.index("async def download_picture")]
    checks.append({"name": "C4_page_isolation", "ok":
                   "_get_page(reuse=False)" in seg3 and "await page.close()" in seg3, "got": "ok"})
    checks.append({"name": "C5_login_shield", "ok": "await asyncio.shield(headful.close())" in dn, "got": "ok"})

    out = {"ok": all(c["ok"] for c in checks), "checks": checks}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))

if __name__ == "__main__":
    main()
