# -*- coding: utf-8 -*-
"""E2E probe: extension (fixed ID) auto-launches headless service via native host.

Steps:
  1. Free port 8765 (kill whatever listens) -> cold start
  2. Launch Edge with the unpacked extension (pinned key -> fixed ID)
  3. Assert chrome.runtime.id == mnggeflphfhnlfjaolkjegmnokcbgeij
  4. __dlk.findService() must be null (cold)
  5. __dlk.ensureService() -> must succeed (native host launches run.py --headless)
  6. /openapi.json on 8765 must answer
"""
import asyncio
import json
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXT = ROOT / "extension"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 8765
EXPECTED_ID = "mnggeflphfhnlfjaolkjegmnokcbgeij"
PROFILE = ROOT / ".probe-profile-native"

PASS = []
FAIL = []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")


def port_pid(port):
    try:
        out = subprocess.run(
            ["netstat", "-ano"], capture_output=True, text=True, timeout=15
        ).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == "TCP" and parts[1].endswith(f":{port}") \
                and parts[3] == "LISTENING":
            return parts[4]
    return None


def http_ok(timeout=1.0):
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=timeout):
            return True
    except OSError:
        return False


def free_port(port):
    pid = port_pid(port)
    if not pid:
        print(f"  port {port} already free")
        return
    print(f"  killing pid {pid} holding port {port}")
    subprocess.run(["taskkill", "/F", "/PID", pid],
                   capture_output=True, text=True)
    for _ in range(20):
        if not port_pid(port):
            break
        time.sleep(0.25)


async def main():
    print("== free port (cold start) ==")
    free_port(PORT)

    if PROFILE.exists():
        shutil.rmtree(PROFILE, ignore_errors=True)

    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        print("== launch Edge with extension ==")
        ctx = await p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE),
            executable_path=EDGE,
            headless=False,
            args=[
                f"--disable-extensions-except={EXT}",
                f"--load-extension={EXT}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-features=msEdgeFirstRunExperience",
            ],
        )
        # wait for service worker
        sw = None
        for _ in range(40):
            if ctx.service_workers:
                sw = ctx.service_workers[0]
                break
            await asyncio.sleep(0.5)
        check("extension service worker loaded", sw is not None)
        if not sw:
            await ctx.close()
            return 1

        ext_id = await sw.evaluate("() => chrome.runtime.id")
        check("extension id (fixed key)", ext_id == EXPECTED_ID,
              f"got {ext_id}")

        # ensureService 在 SW 上下文里调用（connectNative 只能从那里）
        result = await sw.evaluate("""async () => {
          const before = await __dlk.findService();
          let launched = null;
          let error = null;
          try {
            launched = await __dlk.ensureService();
          } catch (e) { error = String(e); }
          const after = await __dlk.findService();
          return { before, after, launched, error };
        }""")
        check("service cold (null before)", result["before"] is None)
        check("ensureService() launched via native host",
              result["launched"] is True, f"after.url={json.dumps(result.get('after'))}")
        check("no ensureService error", result["error"] is None,
              str(result.get("error")))

        check("port 8765 listening after launch", http_ok(timeout=2.0))

        # HTTP 健康检查
        import urllib.request
        try:
            with urllib.request.urlopen(
                    f"http://127.0.0.1:{PORT}/openapi.json", timeout=3) as r:
                body = r.read().decode("utf-8", "replace")
                check("openapi.json answers", r.status == 200 and body.strip().startswith("{"),
                      f"status={r.status} len={len(body)}")
        except Exception as e:
            check("openapi.json answers", False, str(e))

        await ctx.close()

    print()
    print(f"== RESULT: {len(PASS)} pass, {len(FAIL)} fail ==")
    for f in FAIL:
        print(f"  FAILED: {f}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))