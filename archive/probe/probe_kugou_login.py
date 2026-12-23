"""探针：验证酷狗「扫码登录 → token → 我的歌单」这条链路免第三方依赖能否跑通。

对照上游 MakcRe/KuGouMusicApi 的签名口径（util/helper.js + util/request.js）：
  web 签名     md5(SALT + "".join(f"{k}={v}" for k in sorted(params)) + body + SALT)
               SALT = NVPh5oo715z5DIWAeQlhMDsWXXQV4hwt
  android 签名 同上，SALT = OIlwieks28dk2k092lksi2UIkp（标准版）
  mid = str(int(md5(guid).hexdigest(), 16))   # calculateMid
  appid=1005 / clientver=20489 / srcappid=2919

用法：
    python scripts/probe/probe_kugou_login.py qrcode   # 只测出码 + 打印扫码链接
    python scripts/probe/probe_kugou_login.py poll     # 出码 + 轮询到 status=4 拿 token
    python scripts/probe/probe_kugou_login.py full     # 上面 + 用 token 拉我的歌单
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import time
import uuid as uuidlib
from urllib.parse import urlencode

import httpx

SALT_WEB = "NVPh5oo715z5DIWAeQlhMDsWXXQV4hwt"
SALT_ANDROID = "OIlwieks28dk2k092lksi2UIkp"
APPID = 1005
CLIENTVER = 20489
SRCAPPID = 2919
UA_ANDROID = "Android15-1070-11083-46-0-DiscoveryDRADProtocol-wifi"


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def calculate_mid(s: str) -> str:
    """calculateMid：把 md5 十六进制串当 16 进制大整数，输出十进制字符串。"""
    return str(int(md5(s), 16))


def sign_web(params: dict, body: str = "") -> str:
    ps = "".join(f"{k}={params[k]}" for k in sorted(params))
    return md5(f"{SALT_WEB}{ps}{body}{SALT_WEB}")


def sign_android(params: dict, body: str = "") -> str:
    def ser(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":")) if isinstance(v, (dict, list)) else str(v)
    ps = "".join(f"{k}={ser(params[k])}" for k in sorted(params))
    return md5(f"{SALT_ANDROID}{ps}{body}{SALT_ANDROID}")


def new_device() -> dict:
    guid = str(uuidlib.uuid4())
    return {"guid": guid, "mid": calculate_mid(guid), "dfid": "-", "uuid": "-"}


def base_params(dev: dict) -> dict:
    return {
        "appid": APPID,
        "clientver": CLIENTVER,
        "clienttime": int(time.time()),
        "dfid": dev["dfid"],
        "mid": dev["mid"],
        "uuid": dev["uuid"],
    }


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=15, trust_env=False, follow_redirects=True)


async def fetch_qrcode_key(dev: dict) -> dict | None:
    """GET login-user.kugou.com/v2/qrcode —— 返回二维码 key。"""
    p = base_params(dev)
    p.update({
        "plat": 4,
        "type": 1,
        "srcappid": SRCAPPID,
        "qrcode_txt": f"https://h5.kugou.com/apps/loginQRCode/html/index.html?appid={APPID}&",
    })
    p["signature"] = sign_web(p)
    url = "https://login-user.kugou.com/v2/qrcode?" + urlencode(p)
    async with _client() as c:
        r = await c.get(url, headers={"User-Agent": UA_ANDROID,
                                      "Referer": "https://www.kugou.com/"})
        print(f"[qrcode] http={r.status_code}")
        try:
            data = r.json()
        except Exception:
            print("  非 JSON:", r.text[:300])
            return None
        print("  resp:", json.dumps(data, ensure_ascii=False)[:400])
        if data.get("status") == 1 and (data.get("data") or {}).get("qrcode"):
            return {"key": data["data"]["qrcode"], "raw": data}
        return None


def qr_target_url(key: str) -> str:
    """二维码内容（用酷狗 App 扫这个）。"""
    return (f"https://h5.kugou.com/apps/loginQRCode/html/index.html"
            f"?appid={APPID}&qrcode={key}")


async def poll_qrcode(dev: dict, key: str) -> dict | None:
    """GET login-user.kugou.com/v2/get_userinfo_qrcode —— status: 0过期 1待扫 2待确认 4成功。"""
    p = base_params(dev)
    p.update({"plat": 4, "srcappid": SRCAPPID, "qrcode": key, "dev": ""})
    p["signature"] = sign_web(p)
    url = "https://login-user.kugou.com/v2/get_userinfo_qrcode?" + urlencode(p)
    async with _client() as c:
        r = await c.get(url, headers={"User-Agent": UA_ANDROID})
        try:
            return r.json()
        except Exception:
            print(f"[poll] http={r.status_code} 非 JSON: {r.text[:200]}")
            return None


async def get_my_playlists(dev: dict, token: str, userid: str) -> dict | None:
    """POST gateway.kugou.com/v7/get_all_list（x-router: cloudlist）—— 我的歌单列表。"""
    body_map = {"userid": userid, "token": token, "total_ver": 979,
                "type": 2, "page": 1, "pagesize": 30}
    body = json.dumps(body_map, ensure_ascii=False, separators=(",", ":"))
    p = base_params(dev)
    p.update({"token": token, "userid": userid, "plat": 1})
    p["signature"] = sign_android(p, body)
    url = "https://gateway.kugou.com/v7/get_all_list?" + urlencode(p)
    async with _client() as c:
        r = await c.post(url, content=body.encode("utf-8"), headers={
            "User-Agent": UA_ANDROID,
            "Content-Type": "application/json",
            "x-router": "cloudlist.service.kugou.com",
            "dfid": dev["dfid"], "clienttime": str(p["clienttime"]), "mid": dev["mid"],
        })
        print(f"[playlists] http={r.status_code}")
        try:
            data = r.json()
        except Exception:
            print("  非 JSON:", r.text[:300])
            return None
        print("  resp:", json.dumps(data, ensure_ascii=False)[:600])
        return data


async def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "qrcode"
    dev = new_device()
    print(f"device mid={dev['mid'][:18]}...  login-user 可用")

    got = await fetch_qrcode_key(dev)
    if not got:
        print("\n[X] 出码失败：qrcode 接口没返回 key")
        return 1
    key = got["key"]
    target = qr_target_url(key)
    print(f"\n[OK] 出码成功 key={key}")
    print(f"   扫码内容(URL): {target}")
    if mode == "qrcode":
        return 0

    print("\n请用酷狗 App 扫码并确认，轮询中（最多 120 秒）…")
    token = userid = None
    t0 = time.time()
    while time.time() - t0 < 120:
        d = await poll_qrcode(dev, key)
        st = (d or {}).get("data", {}).get("status") if d else None
        print(f"   [{int(time.time()-t0):>3}s] status={st}")
        if st == 4:
            token = d["data"].get("token")
            userid = str(d["data"].get("userid") or "")
            print(f"\n[OK] 登录成功 userid={userid} token={token[:24]}...")
            break
        if st == 0:
            print("[X] 二维码过期")
            return 1
        await asyncio.sleep(2)
    if not token:
        print("[X] 超时未扫")
        return 1
    if mode != "full":
        return 0

    print("\n拉取「我的歌单」…")
    await get_my_playlists(dev, token, userid)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
