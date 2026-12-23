"""探针：精确定位 MUSIC_U 的位置。

上次输出被截断，只看到 session.cookies 里有 MUSIC_A_T / MUSIC_R_T。
需要看：
  1. code=803 响应体的完整 keys 与值
  2. session.cookies 里**全部** cookie 名（MUSIC_U 可能在里面但被前面输出挤掉了）
  3. session.login_info / session.auth 的内容
"""
import asyncio
import sys
import time
from pathlib import Path

SKILL_ROOT = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0")
sys.path.insert(0, str(SKILL_ROOT))

OUT = Path(r"C:\我的仓库\工作空间\项目\downloadkit\.tmp\cookie_report.txt")


async def main():
    import pyncm
    from pyncm.apis import login
    import qrcode

    lines = []
    def say(s):
        print(s, flush=True)
        lines.append(s)

    session = pyncm.Session()
    session.trust_env = False
    try:
        key_data = login.LoginQrcodeUnikey(session=session)
        key = key_data.get("unikey") or (key_data.get("data") or {}).get("unikey")
        url = login.GetLoginQRCodeUrl(key, session=session)
        qr_path = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\cache\login") \
            / f"probe3-{int(time.time())}.png"
        qrcode.make(url).save(qr_path)
        say(f"二维码: {qr_path}")
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            data = login.LoginQrcodeCheck(key, session=session)
            code = int(data.get("code") or 0)
            if code == 803:
                say("=== 803 响应体（逐 key）===")
                for k in sorted(data.keys()):
                    v = data.get(k)
                    s = repr(v)
                    say(f"  {k} (len={len(s)}): {s[:300]}")
                say("")
                say("=== session.cookies 全部（去重）===")
                seen = {}
                for c in session.cookies:
                    seen.setdefault(c.name, []).append((c.domain, str(c.value)[:80]))
                for name, vals in seen.items():
                    dom, val = vals[0]
                    say(f"  {name:<18} domain={dom:<18} value={val}  (出现{len(vals)}次)")
                say("")
                say("=== 找 MUSIC_U ===")
                found = None
                for c in session.cookies:
                    if c.name == "MUSIC_U":
                        found = str(c.value)
                        break
                say(f"  session.cookies 里的 MUSIC_U: {found[:80] if found else '无'}")
                if not found:
                    for k in data:
                        v = data.get(k)
                        if isinstance(v, str) and "MUSIC_U" in v:
                            say(f"  响应 {k} 里含 MUSIC_U: {v[:200]}")
                            found = v
                            break
                say("")
                say("=== session.login_info ===")
                try:
                    say(f"  {repr(session.login_info)[:400]}")
                except Exception as e:
                    say(f"  ERR {e}")
                say("=== session.auth ===")
                try:
                    say(f"  {repr(session.auth)[:400]}")
                except Exception as e:
                    say(f"  ERR {e}")
                OUT.write_text("\n".join(lines), encoding="utf-8")
                say(f"\n报告已写入 {OUT}")
                return
            if code == 800:
                say("二维码过期")
                return
            await asyncio.sleep(2)
    finally:
        session.close()


if __name__ == "__main__":
    asyncio.run(main())
