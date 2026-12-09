"""静态名扫描守门：拆模块后不许留下懒调用路径上的 NameError。

2026-12-09 拆 server.py 时，account / login / bilibili_login / files / queue 五个模块
都出现了「顶层 import 漏了某个名字」的问题，而 import server 冒烟完全看不出来 ——
函数没被调用就不会报错，测试只覆盖早退分支时更是全绿。
这条测试把 scripts/check_module_names.py 钉进常规测试，防止再次发生。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_no_undefined_names_in_modules():
    r = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_module_names.py")],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert r.returncode == 0, (
        "发现未定义名（拆分模块后漏 import）：\n" + r.stdout + r.stderr
    )
