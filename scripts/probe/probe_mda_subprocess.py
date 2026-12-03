"""探针：MDA 作为 DownloadKit 子进程调用的可行性验证。

要确认的：
  1. run.py 的 JSON 输出格式（能否稳定解析）
  2. 中文/Unicode 路径是否 OK
  3. stdout 是否有非 JSON 噪声（污染解析）
  4. 运行时长（能否塞进下载链的源级预算）
  5. 登录凭据从哪读、能不能共享
"""
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SKILL_PY = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\venvs\2.7.0\Scripts\python.exe")
SKILL_RUN = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0\run.py")
STATE_DIR = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\state")


def run(args, timeout=120):
    """跑 MDA，解析 JSON 输出。"""
    t = time.time()
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    p = subprocess.run([str(SKILL_PY), str(SKILL_RUN), *args],
                       capture_output=True, timeout=timeout, env=env)
    elapsed = time.time() - t
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace")
    return p.returncode, out, err, elapsed


def parse_json(text):
    """从 stdout 里抠出 JSON（MDA 可能前后有噪声）。"""
    text = text.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # 从第一个 { 或 [ 开始抠
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return json.loads(text[i:])
            except json.JSONDecodeError:
                continue
    return None


def main():
    print("############ A. run.py 输出是否纯 JSON ############")
    rc, out, err, el = run(["search", "晴天 周杰伦", "--kind", "song",
                            "--provider", "migu", "--anonymous"])
    print(f"  rc={rc} 耗时={el:.1f}s  stdout={len(out)}B stderr={len(err)}B")
    print(f"  stderr 前 200: {err[:200]!r}")
    d = parse_json(out)
    print(f"  JSON 解析: {'OK' if d is not None else '失败'}")
    if d:
        print(f"    status={d.get('status')} count={d.get('count')}")

    print("\n############ B. 中文路径输出 ############")
    out_dir = Path(r"C:\Users\AQ\Downloads\剪辑素材\音乐\_probe_中文")
    out_dir.mkdir(parents=True, exist_ok=True)
    rc, out, err, el = run(["lyrics", "186016", "--provider", "netease",
                            "-o", str(out_dir / "测试 曲")])
    print(f"  rc={rc} 耗时={el:.1f}s")
    print(f"  stdout: {out[:300]}")
    print(f"  stderr: {err[:200]!r}")
    # 看实际产出
    for f in out_dir.rglob("*"):
        print(f"    产出: {f.name} ({f.stat().st_size} B)")

    print("\n############ C. 凭据文件位置与可读性 ############")
    print(f"  STATE_DIR 存在: {STATE_DIR.exists()}")
    for f in sorted(STATE_DIR.glob("**/*")):
        if f.is_file():
            print(f"    {f.relative_to(STATE_DIR)} ({f.stat().st_size} B)")
    # 找真正的凭据存放处
    for cand in STATE_DIR.rglob("*credential*"):
        print(f"  credential 文件: {cand}")

    print("\n############ D. run.py 是否有可直接调用的 Python API ############")
    # MDA 是个包，可以直接 import
    sys.path.insert(0, str(SKILL_RUN.parent))
    try:
        import music_assistant
        print(f"  music_assistant 导入成功: {music_assistant.__file__}")
        from music_assistant import cli
        print(f"  cli 模块: {[n for n in dir(cli) if not n.startswith('_')][:20]}")
    except Exception as e:
        print(f"  导入失败: {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()
