# -*- coding: utf-8 -*-
"""生成 native messaging host manifest（JSON 合法的 Windows 路径）。

被 install_host.bat 调用，替代原先 bat 里 echo 拼 JSON 的做法——
echo 把单反斜杠写进 JSON 字符串（如 C:\\我的仓库\\...），
json 规范要求转义成双反斜杠，否则 Chrome/Edge 加载 host 失败。
"""
import json
import sys
from pathlib import Path

EXT_ID = "mnggeflphfhnlfjaolkjegmnokcbgeij"

def main():
    if len(sys.argv) != 3:
        print("usage: make_manifest.py <bridge_host.exe 路径> <输出 json 路径>")
        return 1
    host_exe = Path(sys.argv[1]).resolve()
    out = Path(sys.argv[2])
    if not host_exe.exists():
        print(f"NOT FOUND: {host_exe}")
        return 1
    manifest = {
        "name": "com.downloadkit.bridge",
        "description": "DownloadKit background service launcher",
        "path": str(host_exe),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{EXT_ID}/"],
    }
    # ensure_ascii=False 保留中文路径；json.dump 自动把 \ 转义成 \\
    out.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"OK manifest: {out}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
