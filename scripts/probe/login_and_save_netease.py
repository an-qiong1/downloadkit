"""一键重新登录网易云：生成二维码 → 等扫码 → 提取 MUSIC_U → 写入 DPAPI。

这是重新登录流程的组合脚本：用户在手机上扫码后，本脚本自动从
session.cookies 提取 MUSIC_U（MDA 自己的 auth.py 在这块有 bug ——
只读响应体 cookie 字段，而 code=803 时响应体没有 cookie），并直接
用 MDA 自己的 DPAPI 存储接口写回，之后 DownloadKit 与 MDA 共用同
一份凭据。

用法：
    python scripts/login_and_save_netease.py [--timeout 300] [--out 报告路径]
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

SKILL_ROOT = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0")
sys.path.insert(0, str(SKILL_ROOT))

REPORT = Path(r"C:\我的仓库\工作空间\项目\downloadkit\.tmp\renew_login_report.json")


async def main(timeout: int, report_path: Path):
    import qrcode
    import pyncm
    from pyncm.apis import login
    from music_assistant.credentials import load_bundle, save_bundle, credential_store_label

    session = pyncm.Session()
    session.trust_env = False
    qr_path = None
    data_out: dict = {}
    rc = 1
    try:
        key_data = login.LoginQrcodeUnikey(session=session)
        key = key_data.get("unikey") or (key_data.get("data") or {}).get("unikey")
        if not key:
            print(json.dumps({"success": False, "error": "未拿到 unikey"}, ensure_ascii=False))
            return 1
        url = login.GetLoginQRCodeUrl(key, session=session)
        qr_path = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\cache\login") \
            / f"renew-{int(time.time())}.png"
        qr_path.parent.mkdir(parents=True, exist_ok=True)
        qrcode.make(url).save(qr_path)
        print(json.dumps({"success": True, "stage": "qrcode", "qr_image": str(qr_path),
                          "qr_url": url}, ensure_ascii=False), flush=True)

        deadline = time.monotonic() + timeout
        last_code = None
        while time.monotonic() < deadline:
            data = login.LoginQrcodeCheck(key, session=session)
            code = int(data.get("code") or 0)
            if code != last_code:
                msgs = {800: "二维码过期", 801: "等待扫码", 802: "已扫码等待确认",
                        803: "登录成功"}
                print(json.dumps({"success": True, "stage": "state",
                                  "code": code, "message": msgs.get(code, "等待")},
                                 ensure_ascii=False), flush=True)
                last_code = code
            if code == 803:
                # 提取 MUSIC_U：优先从 session.cookies（正确位置）
                mus = None
                for c in session.cookies:
                    if c.name == "MUSIC_U":
                        mus = str(c.value)
                        break
                if not mus:
                    print(json.dumps({"success": False, "error": "809 但 session 无 MUSIC_U"},
                                     ensure_ascii=False))
                    return 1
                bundle = load_bundle()
                old_keys = sorted(bundle.keys())
                bundle["MUSIC_U"] = mus
                save_bundle(bundle)
                check = load_bundle().get("MUSIC_U", "")
                data_out = {"success": True, "stage": "saved",
                            "provider": "netease",
                            "music_u_len": len(mus),
                            "saved_to": credential_store_label(),
                            "verified_readback": check == mus,
                            "old_bundle_keys": old_keys,
                            "qr_image": str(qr_path)}
                print(json.dumps(data_out, ensure_ascii=False), flush=True)
                rc = 0
                break
            if code == 800:
                print(json.dumps({"success": False, "error": "二维码过期"}, ensure_ascii=False))
                return 1
            await asyncio.sleep(2)
        else:
            print(json.dumps({"success": False, "error": "等待扫码超时"}, ensure_ascii=False))
            return 1
    finally:
        session.close()
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(json.dumps(data_out or {"success": False}, ensure_ascii=False),
                               encoding="utf-8")
    return rc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--out", type=str, default=str(REPORT))
    args = ap.parse_args()
    sys.exit(asyncio.run(main(args.timeout, Path(args.out))))