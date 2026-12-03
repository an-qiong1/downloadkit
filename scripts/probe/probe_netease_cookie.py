"""探针：网易云扫码登录的 cookie 解析问题。

MDA 报「登录成功但没有返回 MUSIC_U」——登录其实成功了（code=803），
是 _music_u() 的 SimpleCookie 解析失败。看真实 cookie 长什么样。
"""
import asyncio
import sys
from http.cookies import SimpleCookie
from pathlib import Path

SKILL_ROOT = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0")
sys.path.insert(0, str(SKILL_ROOT))


async def main():
    import pyncm
    from pyncm.apis import login
    import qrcode, time

    session = pyncm.Session()
    session.trust_env = False
    try:
        key_data = login.LoginQrcodeUnikey(session=session)
        key = key_data.get("unikey") or (key_data.get("data") or {}).get("unikey")
        url = login.GetLoginQRCodeUrl(key, session=session)
        qr_path = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\cache\login") \
            / f"probe-{int(time.time())}.png"
        qrcode.make(url).save(qr_path)
        print(f"二维码: {qr_path}")
        print("请用网易云 App 扫码并确认...")
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            data = login.LoginQrcodeCheck(key, session=session)
            code = int(data.get("code") or 0)
            if code == 803:
                cookie_text = data.get("cookie") or ""
                print("\n=== 登录成功！原始 cookie 字段 ===")
                print(f"  type={type(cookie_text).__name__} len={len(cookie_text) if isinstance(cookie_text,str) else 'N/A'}")
                print(f"  repr 前 300: {repr(cookie_text)[:300]}")
                if isinstance(cookie_text, dict):
                    print(f"  dict keys: {list(cookie_text.keys())[:20]}")
                    for k in list(cookie_text.keys())[:20]:
                        print(f"    {k} = {str(cookie_text[k])[:60]}")
                # 尝试各种解析
                jar = SimpleCookie()
                try:
                    jar.load(cookie_text)
                    print(f"  SimpleCookie 解析: {'OK' if 'MUSIC_U' in jar else '无 MUSIC_U'}")
                    if "MUSIC_U" in jar:
                        print(f"    MUSIC_U = {jar['MUSIC_U'].value[:50]}")
                except Exception as e:
                    print(f"  SimpleCookie 异常: {type(e).__name__}: {e}")
                # 手工解析
                if isinstance(cookie_text, str):
                    for part in cookie_text.split(";"):
                        if "MUSIC_U" in part:
                            print(f"  手工解析命中: {part.strip()[:120]}")
                return
            if code == 800:
                print("二维码过期")
                return
            await asyncio.sleep(2)
    finally:
        session.close()


if __name__ == "__main__":
    asyncio.run(main())
