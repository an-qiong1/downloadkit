"""探针：验证酷狗 r_register_dev 设备注册能否拿到 dfid，以及签名口径是否被接受。

register_dev 用 AES-128-CBC(PKCS7) + RSA(PKCS1v1.5)，算法对齐上游
MakcRe/KuGouMusicApi：
  key   = randomString(6).lower()          # 6 位 [0-9A-Za-z] 转小写
  encK  = md5(key)[0:16]  iv = md5(key)[16:32]
  body  = base64(AES-CBC-PKCS7(JSON.stringify(dataMap)))   （不带 iv 前缀）
  p     = hexupper(RSA_PKCS1(JSON.stringify({aes:key,uid:userid,token})))
  signature = md5(SALT_ANDROID + sorted(k=v).join + body + SALT_ANDROID)

跑：python scripts/probe/probe_kugou_register.py
"""
from __future__ import annotations

import base64
import hashlib
import json
import random
import string
import time
import uuid as uuidlib
from urllib.parse import urlencode

import httpx
from Crypto.Cipher import AES, PKCS1_v1_5
from Crypto.PublicKey import RSA
from Crypto.Util.Padding import pad

APPID = 1005
CLIENTVER = 20489
UA_ANDROID = "Android15-1070-11083-46-0-DiscoveryDRADProtocol-wifi"
SALT_ANDROID = "OIlwieks28dk2k092lksi2UIkp"

PUB_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDIAG7QOELSYoIJvTFJhMpe1s/g\n"
    "bjDJX51HBNnEl5HXqTW6lQ7LC8jr9fWZTwusknp+sVGzwd40MwP6U5yDE27M/X1+\n"
    "UR4tvOGOqp94TJtQ1EPnWGWXngpeIW5GxoQGao1rmYWAu6oi1z9XkChrsUdC6DJE\n"
    "5E221wf/4WLFxwAtRQIDAQAB\n"
    "-----END PUBLIC KEY-----"
)


def md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def calculate_mid(s: str) -> str:
    return str(int(md5(s), 16))


def random_string(length: int = 6) -> str:
    pool = string.digits + string.ascii_uppercase
    return "".join(random.choice(pool) for _ in range(length))


def playlist_aes_encrypt(data) -> dict:
    use = json.dumps(data, ensure_ascii=False, separators=(",", ":")) if isinstance(data, (dict, list)) else data
    key = random_string(6).lower()
    h = md5(key)
    enc_key, iv = h[:16].encode(), h[16:32].encode()
    cipher = AES.new(enc_key, AES.MODE_CBC, iv)
    ct = cipher.encrypt(pad(use.encode("utf-8"), AES.block_size))
    return {"key": key, "str": base64.b64encode(ct).decode()}


def rsa_encrypt_hex(obj) -> str:
    use = json.dumps(obj, ensure_ascii=False, separators=(",", ":")) if isinstance(obj, (dict, list)) else obj
    key = RSA.import_key(PUB_PEM)
    ct = PKCS1_v1_5.new(key).encrypt(use.encode("utf-8"))
    return ct.hex().upper()


def sign_android(params: dict, body: str = "") -> str:
    def ser(v):
        return json.dumps(v, ensure_ascii=False, separators=(",", ":")) if isinstance(v, (dict, list)) else str(v)
    ps = "".join(f"{k}={ser(params[k])}" for k in sorted(params))
    return md5(f"{SALT_ANDROID}{ps}{body}{SALT_ANDROID}")


def base_params(mid: str, dfid: str = "-") -> dict:
    return {"appid": APPID, "clientver": CLIENTVER, "clienttime": int(time.time()),
            "dfid": dfid, "mid": mid, "uuid": "-"}


DEV_DATA = {
    "availableRamSize": 4983533568, "availableRomSize": 48114719,
    "availableSDSize": 48114717, "basebandVer": "", "batteryLevel": 100,
    "batteryStatus": 3, "brand": "Redmi", "buildSerial": "unknown",
    "device": "marble", "imei": "", "imsi": "", "manufacturer": "Xiaomi",
    "uuid": "", "accelerometer": False, "accelerometerValue": "",
    "gravity": False, "gravityValue": "", "gyroscope": False,
    "gyroscopeValue": "", "light": False, "lightValue": "", "magnetic": False,
    "magneticValue": "", "orientation": False, "orientationValue": "",
    "pressure": False, "pressureValue": "", "step_counter": False,
    "step_counterValue": "", "temperature": False, "temperatureValue": "",
}


def aes_decrypt(b64: str, key: str) -> str:
    h = md5(key)
    cipher = AES.new(h[:16].encode(), AES.MODE_CBC, h[16:32].encode())
    raw = cipher.decrypt(base64.b64decode(b64))
    # strip pkcs7
    n = raw[-1]
    return raw[:-n].decode("utf-8", "replace")


async def register_dev(mid: str, guid: str) -> str | None:
    aes = playlist_aes_encrypt(DEV_DATA | {"imei": guid, "uuid": guid})
    p = rsa_encrypt_hex({"aes": aes["key"], "uid": 0, "token": ""})
    params = base_params(mid)
    params.update({"part": 1, "platid": 1, "p": p})
    params["signature"] = sign_android(params, aes["str"])
    url = "https://userservice.kugou.com/risk/v3/r_register_dev?" + urlencode(params)
    async with httpx.AsyncClient(timeout=15, trust_env=False) as c:
        r = await c.post(url, content=aes["str"].encode(), headers={
            "User-Agent": UA_ANDROID, "Content-Type": "application/json",
            "dfid": "-", "clienttime": str(params["clienttime"]), "mid": mid})
        print(f"[register] http={r.status_code} ct={r.headers.get('content-type')} len={len(r.content)}")
        raw = r.content
        # 1) 若直接是明文 JSON
        txt = raw.decode("utf-8", "replace").strip()
        try:
            j = json.loads(txt)
            if isinstance(j, dict):
                print("  plain JSON:", json.dumps(j, ensure_ascii=False)[:300])
                if j.get("status") == 1 and isinstance(j.get("data"), dict):
                    return j["data"].get("dfid")
        except Exception:
            pass
        # 2) 上游路径：把原始字节当 base64 解出来的密文，用同一 aes key 解密
        b64 = base64.b64encode(raw).decode()
        try:
            dec = aes_decrypt(b64, aes["key"])
            j2 = json.loads(dec)
            print("  decrypted:", json.dumps(j2, ensure_ascii=False)[:300])
            if j2.get("status") == 1 and isinstance(j2.get("data"), dict):
                return j2["data"].get("dfid")
        except Exception as e:
            print("  decrypt失败:", type(e).__name__, e)
    return None


async def main() -> int:
    guid = str(uuidlib.uuid4())
    mid = calculate_mid(guid)
    print(f"guid={guid}\nmid={mid}")
    dfid = await register_dev(mid, guid)
    print("\n=> dfid =", dfid)
    return 0 if dfid else 1


if __name__ == "__main__":
    import asyncio
    raise SystemExit(asyncio.run(main()))
