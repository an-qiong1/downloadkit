# -*- coding: utf-8 -*-
"""Self-test for the DownloadKit native messaging host protocol.

Simulates what the browser does:
  1. launch the host executable (bridge_host.exe) as a subprocess
  2. write one native-messaging frame to its stdin  (4-byte LE length + UTF-8 JSON)
  3. read one frame from its stdout
  4. assert the response JSON

Usage:
    .venv\\Scripts\\python.exe native-host\\test_bridge_host.py [--no-launch]
        --no-launch: only verify the already-running service (no host executable)
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def send_frame(proc, obj):
    payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    assert proc.stdin is not None
    proc.stdin.write(len(payload).to_bytes(4, "little"))
    proc.stdin.write(payload)
    proc.stdin.flush()


def read_frame(proc):
    assert proc.stdout is not None
    header = proc.stdout.read(4)
    if not header or len(header) < 4:
        return None
    length = int.from_bytes(header, "little")
    payload = proc.stdout.read(length)
    try:
        return json.loads(payload.decode("utf-8"))
    except Exception:
        return None


def test_ping(exe: Path) -> bool:
    proc = subprocess.Popen(
        [str(exe)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    send_frame(proc, {"type": "ping"})
    resp = read_frame(proc)
    proc.stdin.close()
    proc.wait(timeout=10)
    ok = bool(resp and resp.get("ok") and resp.get("kind") == "ping")
    print(f"[ping] -> {resp!r}  {'PASS' if ok else 'FAIL'}")
    return ok


def test_launch(exe: Path, expect_running=False) -> bool:
    proc = subprocess.Popen(
        [str(exe)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    send_frame(proc, {"type": "launch"})
    resp = read_frame(proc)
    proc.stdin.close()
    proc.wait(timeout=90)
    ok = bool(resp and resp.get("ok"))
    print(f"[launch] -> {resp!r}  {'PASS' if ok else 'FAIL'}")
    if expect_running and resp:
        print(f"          expected status 'already_running' or 'started'; got {resp.get('status')}")
    return ok


def main():
    no_launch = "--no-launch" in sys.argv
    exe = ROOT / "native-host" / "dist" / "bridge_host.exe"
    if not no_launch and not exe.is_file():
        print(f"bridge_host.exe not found: {exe}")
        print("Run native-host\\build_host.bat first.")
        return 1

    if no_launch:
        status = test_launch(exe, expect_running=True)
        return 0 if status else 1

    r1 = test_ping(exe)
    r2 = test_launch(exe)
    print(f"\nSummary: ping={r1} launch={r2}")
    return 0 if (r1 and r2) else 1


if __name__ == "__main__":
    sys.exit(main())