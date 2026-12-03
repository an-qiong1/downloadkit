"""网易云扫码登录 —— 供 MDA 子进程在 MDA 自己的 venv 里执行。

DLK 的 .venv 没有 pyncm/qrcode（也故意不装，避免 bloated），
而 MDA 的 venv 里全都有。本脚本由 DLK 后端 downloadkit/netease_login.py
用子进程调用（MDA 的 python 跑本文件），两者通过 stdout 的 JSON 行通信。

生命周期：
  1. 生成 unikey + 二维码图片 → 打印 stage=start 的 JSON（含二维码文件路径）
  2. 每 ~2s 轮询扫码状态 → 每次状态变化打印 stage=state 的 JSON
  3. 扫码成功（code=803）→ 从 session.cookies 取 MUSIC_U
     （MDA 自己 auth.py 在这里有 bug：只读响应体 cookie，而 code=803
      时响应体没有 cookie；必须从 session.cookies 拿）→ 写回 MDA 的
     DPAPI 存储 → 打印 stage=saved 的成功 JSON
  4. 超时 / 二维码过期 / 出错 → 打印对应 JSON 并以非零码退出

每行都是独立 JSON，DLK 后端逐行解析驱动状态机。
"""
from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from music_assistant.credentials import (
    load_bundle, save_bundle, credential_store_label,
)


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def main(timeout: int, qr_dir: Path) -> int:
    import qrcode
    import pyncm
    from pyncm.apis import login

    session = pyncm.Session()
    session.trust_env = False
    try:
        key_data = login.LoginQrcodeUnikey(session=session)
        key = key_data.get("unikey") or (key_data.get("data") or {}).get("unikey")
        if not key:
            emit({"success": False, "error": "未拿到 unikey"})
            return 1

        url = login.GetLoginQRCodeUrl(key, session=session)
        qr_path = qr_dir
        qr_path.parent.mkdir(parents=True, exist_ok=True)
        qrcode.make(url).save(str(qr_path))
        emit({"success": True, "stage": "start", "qr_image": str(qr_path),
              "qr_url": url})

        deadline = time.monotonic() + timeout
        last_code = None
        while time.monotonic() < deadline:
            data = login.LoginQrcodeCheck(key, session=session)
            code = int(data.get("code") or 0)
            if code != last_code:
                msgs = {800: "二维码过期", 801: "等待扫码", 802: "已扫码请确认",
                        803: "登录成功"}
                emit({"success": True, "stage": "state", "code": code,
                      "message": msgs.get(code, "等待扫码")})
                last_code = code
            if code == 803:
                mus = None
                for c in session.cookies:
                    if c.name == "MUSIC_U":
                        mus = str(c.value)
                        break
                if not mus:
                    emit({"success": False, "error": "登录成功但 session 无 MUSIC_U"})
                    return 1
                bundle = load_bundle()
                bundle["MUSIC_U"] = mus
                save_bundle(bundle)
                check = load_bundle().get("MUSIC_U", "")
                emit({"success": True, "stage": "saved",
                      "provider": "netease", "music_u_len": len(mus),
                      "saved_to": credential_store_label(),
                      "verified_readback": check == mus,
                      "qr_image": str(qr_path)})
                return 0
            if code == 800:
                emit({"success": False, "error": "二维码过期，请重试"})
                return 1
            asyncio.run(asyncio.sleep(2))
        emit({"success": False, "error": "等待扫码超时"})
        return 1
    except Exception as e:  # noqa: BLE001
        emit({"success": False, "error": f"{type(e).__name__}: {e}"})
        return 1
    finally:
        try:
            session.close()
        except Exception:  # noqa: BLE001
            pass


def clear_music_u() -> int:
    """清除网易云登录态（删除 bundle 里的 MUSIC_U）—— 供「退出登录」调用。

    在 MDA 自己的 venv 里执行，读写的是 MDA 的 DPAPI bundle，© 不 port 任何
    实现细节，只是复用 music_assistant.credentials 暴露的接口。
    """
    try:
        bundle = load_bundle()
    except Exception as e:  # noqa: BLE001
        emit({"ok": False, "error": f"读取凭据失败: {type(e).__name__}: {e}"})
        return 1
    if not bundle.get("MUSIC_U"):
        emit({"ok": True, "already_clear": True})
        return 0
    bundle["MUSIC_U"] = ""
    try:
        save_bundle(bundle)
    except Exception as e:  # noqa: BLE001
        emit({"ok": False, "error": f"写入凭据失败: {type(e).__name__}: {e}"})
        return 1
    check = load_bundle().get("MUSIC_U", "")
    emit({"ok": check == "", "cleared": check == ""})
    return 0 if check == "" else 1


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--qr-dir", type=str)
    ap.add_argument("--clear", action="store_true", help="只清除登录态，不做扫码")
    args = ap.parse_args()

    if args.clear:
        sys.exit(clear_music_u())
    if not args.qr_dir:
        ap.error("--qr-dir 是必须的")
    sys.exit(main(args.timeout, Path(args.qr_dir)))