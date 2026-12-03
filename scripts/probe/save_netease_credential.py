"""把扫码得到的 MUSIC_U 写入 MDA 的 DPAPI 凭据存储。

背景：2026-10-24 实测发现 MDA 的网易云登录有个 bug ——
`music_assistant/auth.py` 的 `_music_u(data.get("cookie", ""))` 只从
**扫码接口的响应体** 里取 cookie。但网易云现在在 code=803 时响应体只有
`code` 和 `message` 两个字段，cookie 实际在 `session.cookies` 里：

    803 响应体: {'code': 803, 'message': '授权登陆成功'}
    session.cookies: NMTID / __csrf / MUSIC_U / MUSIC_R_T / MUSIC_A_T

所以 MDA 扫码明明成功（code=803），却报「登录成功但没有返回 MUSIC_U」。

本脚本不修改 MDA 的代码（它是 GPL-3.0 的独立程序），
只是用 MDA 自己的 DPAPI 存储接口把 MUSIC_U 存进去，
之后 DownloadKit 与 MDA 共用同一份凭据。
"""
import sys
from pathlib import Path

SKILL_ROOT = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0")
sys.path.insert(0, str(SKILL_ROOT))

# 扫码实测拿到的 MUSIC_U
MUSIC_U = ("00E25D0D615619FBC031CE4C5E9526F83771F1EE1EE539CD843617C6D35244CF49C"
           "29FD41EA01577")


def main():
    from music_assistant.credentials import (
        load_bundle, save_bundle, credential_store_label)
    from music_assistant.config import STATE_DIR

    print(f"凭据存储: {STATE_DIR / 'credentials.dpapi'}")
    print(f"存储方式: {credential_store_label()}")

    bundle = load_bundle()
    print(f"原有字段: {sorted(bundle.keys())}")
    bundle["MUSIC_U"] = MUSIC_U
    save_bundle(bundle)

    # 回读校验
    check = load_bundle()
    got = check.get("MUSIC_U", "")
    if got == MUSIC_U:
        print(f"写入成功，回读校验一致（长度 {len(got)}）")
    else:
        print(f"写入异常！回读得到 {got[:40]!r}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
