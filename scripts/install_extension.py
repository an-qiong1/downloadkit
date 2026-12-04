# -*- coding: utf-8 -*-
"""一键安装/修复 DownloadKit 浏览器插件（Edge）。

做的事（全部可回滚、可重跑）：
  1. 把插件源码复制到固定目录:
     %LOCALAPPDATA%\\DownloadKit\\extension
     （插件改动后重新运行本脚本即可更新，Edge 里点「重新加载」生效）
  2. 校验 manifest.json（JSON 合法 + 必填字段齐全）
  3. 打开 edge://extensions 开发者模式页，提示手动「加载解压缩的扩展」
     （MV3 本地插件只能开发者模式加载，安装器不能完全静默装 —— PLAN R6-1-3）

用法:
  python scripts/install_extension.py [--edge]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXT_SRC = ROOT / "extension"
EDGE_PATHS = [
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
]


def find_edge() -> Path:
    for p in EDGE_PATHS:
        if p.exists():
            return p
    return None


def validate_manifest(ext_dir: Path) -> tuple[bool, str]:
    mf = ext_dir / "manifest.json"
    try:
        data = json.loads(mf.read_text(encoding="utf-8"))
    except Exception as e:
        return False, f"manifest.json 解析失败: {e}"
    required = ("manifest_version", "name", "version", "background",
                "action", "host_permissions")
    missing = [k for k in required if k not in data]
    if missing:
        return False, f"manifest 缺少字段: {', '.join(missing)}"
    if data.get("manifest_version") != 3:
        return False, f"manifest_version 必须是 3，当前 {data.get('manifest_version')}"
    return True, f"manifest OK: {data['name']} v{data['version']}"


def main() -> int:
    ap = argparse.ArgumentParser(description="安装 DownloadKit 浏览器插件到 Edge")
    ap.add_argument("--edge", action="store_true",
                    help="安装后直接打开 Edge 扩展页（开发者模式手动加载）")
    args = ap.parse_args()

    dest = Path(os.environ["LOCALAPPDATA"]) / "DownloadKit" / "extension"
    dest.mkdir(parents=True, exist_ok=True)

    # 1. 复制（shutil.copytree dirs_exist_ok 覆盖式更新，保留旧文件风险低）
    for item in EXT_SRC.iterdir():
        if item.name.startswith("."):
            continue
        # 签名私钥/公钥绝不复制出开发目录：私钥泄露可签出同 ID 的恶意扩展
        # 调用本机服务（第三轮审查 P2）。
        if item.name in ("key.pem", "key_pub.b64"):
            continue
        target = dest / item.name
        if item.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)

    # 2. 校验
    ok, msg = validate_manifest(dest)
    print(f"[{ 'OK' if ok else 'FAIL'}] {msg}")
    print(f"插件目录: {dest}")
    if not ok:
        return 1

    # 3. 打开 Edge 扩展页（开发者模式）
    if args.edge:
        edge = find_edge()
        if edge is None:
            print("未找到 Edge，请手动打开 edge://extensions")
            return 1
        subprocess.Popen([str(edge), "--enable-unsafe-extension-debugging",
                          "edge://extensions/"], shell=False)
        print("已打开 Edge 扩展页：请打开右上角「开发人员模式」，"
              "点「加载解压缩的扩展」，选择上面的插件目录，然后固定 DownloadKit 图标。")
    print("\n完成。加载后点扩展图标即可使用（需先启动 DownloadKit 服务）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())