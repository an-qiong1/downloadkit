"""探针：网易云扫码登录后，凭据到底藏在哪。

现象：LoginQrcodeCheck 返回 code=803（登录成功）但 cookie 字段是空串。
可能的原因：
  1. cookie 藏在 data 的别的字段里
  2. 凭据在 session.cookies 里（pyncm 内部已设置）
  3. 需要另一个接口（如 GetCurrentLoginStatus）才能拿到 MUSIC_U
"""
import asyncio
import sys
import time
from pathlib import Path

SKILL_ROOT = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0")
sys.path.insert(0, str(SKILL_ROOT))


async def main():
    import pyncm
    from pyncm.apis import login
    import qrcode

    session = pyncm.Session()
    session.trust_env = False
    try:
        key_data = login.LoginQrcodeUnikey(session=session)
        key = key_data.get("unikey") or (key_data.get("data") or {}).get("unikey")
        url = login.GetLoginQRCodeUrl(key, session=session)
        qr_path = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\cache\login") \
            / f"probe2-{int(time.time())}.png"
        qrcode.make(url).save(qr_path)
        print(f"二维码: {qr_path}")
        print("请扫码并确认...\n")
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            data = login.LoginQrcodeCheck(key, session=session)
            code = int(data.get("code") or 0)
            if code == 803:
                print("=== code=803 登录成功 ===")
                print(f"  整个响应 keys: {sorted(data.keys())}")
                for k, v in data.items():
                    s = repr(v)
                    print(f"    {k}: {s[:220]}")
                print("\n=== session.cookies ===")
                for c in session.cookies:
                    print(f"    {c.name} (domain={c.domain}) = {str(c.value)[:60]}")
                print("\n=== 试 GetCurrentLoginStatus ===")
                try:
                    st = login.GetCurrentLoginStatus(session=session)
                    print(f"  keys: {sorted(st.keys()) if isinstance(st, dict) else type(st)}")
                    print(f"  account: {str(st.get('account'))[:120] if isinstance(st, dict) else ''}")
                    print(f"  profile: {str(st.get('profile'))[:200] if isinstance(st, dict) else ''}")
                except Exception as e:
                    print(f"  ERR {type(e).__name__}: {e}")
                print("\n=== 试 login.GetLoginStatus / 其他 ===")
                for fn_name in ("GetCurrentLoginStatus", "GetLoginStatus"):
                    fn = getattr(login, fn_name, None)
                    if fn:
                        print(f"  {fn_name} 存在")
                # 看 pyncm 内部有没有别的取 cookie 的方法
                print("\n=== pyncm session 相关方法 ===")
                for name in dir(session):
                    if 'cookie' in name.lower() or 'login' in name.lower() or 'auth' in name.lower():
                        print(f"    session.{name}")
                return
            if code == 800:
                print("二维码过期")
                return
            await asyncio.sleep(2)
    finally:
        session.close()


if __name__ == "__main__":
    asyncio.run(main())
