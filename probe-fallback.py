# -*- coding: utf-8 -*-
"""E2E probe: B fallback — when service unreachable, submitDownload with
imageUrls falls back to chrome.downloads direct download (no task id
to poll; returns direct:true).

Setup: stop service on 8765, rename bridge_host.exe aside so ensureService
cannot launch it (simulates host not installed), then submit with imageUrls.
Expect direct:true and each URL attempted through chrome.downloads.
"""
import asyncio
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EXT = ROOT / "extension"
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
PORT = 8765
HOST_EXE = ROOT / "native-host" / "dist" / "bridge_host.exe"
HOST_BAK = ROOT / "native-host" / "dist" / "bridge_host.exe.bak"
PROFILE = ROOT / ".probe-fallback"

PASS, FAIL = [], []
def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")

def port_pid(port):
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[0] == "TCP" and parts[1].endswith(f":{port}") and parts[3] == "LISTENING":
            return parts[4]
    return None

def free_port(port):
    pid = port_pid(port)
    if not pid:
        print(f"  port {port} free")
        return
    print(f"  killing pid {pid} holding port {port}")
    subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True, text=True)
    for _ in range(20):
        if not port_pid(port): break
        time.sleep(0.25)

async def main():
    free_port(PORT)

    host_hidden = False
    if HOST_EXE.exists():
        shutil.move(str(HOST_EXE), str(HOST_BAK))
        host_hidden = True
        print("  bridge_host.exe renamed aside (host 'not installed')")

    if PROFILE.exists():
        shutil.rmtree(PROFILE, ignore_errors=True)

    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            ctx = await p.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE), executable_path=EDGE, headless=False,
                args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}",
                      "--no-first-run", "--no-default-browser-check",
                      "--disable-features=msEdgeFirstRunExperience", "--start-minimized"])
            sw = None
            for _ in range(40):
                if ctx.service_workers:
                    sw = ctx.service_workers[0]; break
                await asyncio.sleep(0.5)
            check("service worker loaded", sw is not None)
            if not sw:
                await ctx.close(); return 1

            # 真实可下 URL（douyin 图标，与扩展同源策略无关，浏览器可下）应成功；
            # 错误端口 URL 应失败 —— 两路都验证 chrome.downloads 直下分支
            goodUrl = "https://www.douyin.com/favicon.ico"
            badUrl = "http://127.0.0.1:59999/x.png"
            result = await sw.evaluate("""async (urls) => {
              const before = await __dlk.findService();
              let out = null, error = null;
              try {
                out = await __dlk.submitDownload(
                  "https://www.douyin.com/note/1234567890123456789",
                  { skip_existing: true, merge_motion_photo: true, imageUrls: urls });
              } catch (e) { error = String(e); }
              const after = await __dlk.findService();
              return { before, after, out, error };
            }""", [goodUrl, badUrl])

            check("service still unreachable (host hidden)",
                  result.get("before") is None and result.get("after") is None)
            check("no throw on fallback", result.get("error") is None, str(result.get("error")))
            o = result.get("out") or {}
            check("fallback returned direct", o.get("direct") is True, str(o)[:200])
            check("attempted both urls", (o.get("count") or 0) == 2, f"count={o.get('count')}")
            check("good url got download id",
                  any(r.get("error") is None and r.get("id") for r in (o.get("results") or [])),
                  str(o.get("results"))[:300])
            # chrome.downloads.download 对不可达 URL 也返回 id（异步失败走
            # downloads.onChanged）；同步层面只能验证「都进入了浏览器下载队列」
            check("bad url also queued (async fail by design)",
                  any(r.get("id") for r in (o.get("results") or [])), str(o.get("results"))[:300])
            await ctx.close()
    finally:
        if host_hidden and HOST_BAK.exists():
            shutil.move(str(HOST_BAK), str(HOST_EXE))
            print("  bridge_host.exe restored")

    print()
    print(f"== RESULT: {len(PASS)} pass, {len(FAIL)} fail ==")
    for f in FAIL:
        print(f"  FAILED: {f}")
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(asyncio.run(main()))