"""CREATE_NO_WINDOW 全仓覆盖回归测试（2026-10-17，2026-12-08 加固）

约定（交接文档坑 2）：GUI 打包版（console=False）里任何子进程调用点必须
带 creationflags=CREATE_NO_WINDOW，否则每首失败/转码的歌都会弹黑框。
本批修复前实测漏网的就是 motion_photo.py 的 3 处（挂在抖音实况照片主路径）。

2026-12-08 加固：
  - 扫描范围从 downloadkit/*.py 扩到 downloadkit/**/*.py + backend/**/*.py
    + scripts/*.py + server.py，把 platforms/mda.py、netease 账号歌单等
    子进程调用点也纳入。
  - 拒绝 `getattr(asyncio.subprocess, "CREATE_NO_WINDOW", 0)` 这种写法：
    asyncio.subprocess 根本没有该属性，getattr 静默回退成 0，等于没隐藏，
    但字符串里含 CREATE_NO_WINDOW 会骗过旧的字符串匹配测试。
  - 要求调用块里出现真正的 `creationflags=` 关键字实参。

静态扫描所有 subprocess.run / Popen / create_subprocess_exec /
create_subprocess_shell 调用点：每个调用必须带真正的 CREATE_NO_WINDOW
（或 run.py 重启分支的 DETACHED_PROCESS），除非命中豁免清单。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 扫描范围：GUI 进程会执行到的全部代码（含子包与 backend）
SCAN_TARGETS = [ROOT / "server.py"]
SCAN_TARGETS += sorted((ROOT / "downloadkit").rglob("*.py"))
SCAN_TARGETS += sorted((ROOT / "backend").rglob("*.py"))
SCAN_TARGETS += sorted((ROOT / "scripts").glob("*.py"))

# 匹配四种进程创建调用
CALL_RE = re.compile(
    r"(subprocess\.run\(|subprocess\.Popen\(|"
    r"asyncio\.create_subprocess_exec\(|asyncio\.create_subprocess_shell\()"
)

# 取调用起始后这么长的文本作为"调用块"（够覆盖参数，极少跨行更多）
BLOCK = 520

# 豁免（每项附理由，改代码时别随手删）：
#   - explorer / open / xdg-open / startfile：用户主动"打开文件夹/文件"，本该有窗口响应
#   - networksetup：proxy.py 的 macOS 分支，Windows GUI 路径不执行
EXEMPT_MARKERS = ("'explorer'", "'open'", "'xdg-open'", '"explorer"',
                  '"open"', '"xdg-open"', "networksetup",
                  # install_extension.py：手动打开 Edge 扩展页，本就是 GUI 窗口
                  'edge://extensions')

# 假的隐藏标志：asyncio.subprocess 没有 CREATE_NO_WINDOW，getattr 会回退成 0
BOGUS_RE = re.compile(r'getattr\(\s*asyncio\.subprocess\s*,\s*["\']CREATE_NO_WINDOW["\']')

# 抓 creationflags= 等号右边的表达式（允许 getattr(...) 内含逗号）
FLAG_RE = re.compile(r"creationflags\s*=\s*(getattr\([^\n]*?\)|[^\n,]+)")


def _iter_call_sites():
    for path in SCAN_TARGETS:
        text = path.read_text(encoding="utf-8")
        for m in CALL_RE.finditer(text):
            # 跳过注释行
            line_start = text.rfind("\n", 0, m.start()) + 1
            if text[line_start:m.start()].lstrip().startswith("#"):
                continue
            yield path, m.start(), text[m.start():m.start() + BLOCK]


def test_no_bogus_asyncio_subprocess_getattr():
    """不允许用 getattr(asyncio.subprocess, 'CREATE_NO_WINDOW', 0) 骗过检测。"""
    bad = []
    for path in SCAN_TARGETS:
        text = path.read_text(encoding="utf-8")
        for m in BOGUS_RE.finditer(text):
            lineno = text[:m.start()].count("\n") + 1
            bad.append(f"{path.relative_to(ROOT)}:{lineno}: {m.group(0)}")
    assert not bad, (
        "以下写法用 asyncio.subprocess 取 CREATE_NO_WINDOW，实际回退成 0、"
        "子进程仍会弹黑框：\n" + "\n".join(bad)
    )


def test_every_subprocess_site_has_no_window_flag():
    bad = []
    for path, pos, block in _iter_call_sites():
        if any(k in block for k in EXEMPT_MARKERS):
            continue
        fm = FLAG_RE.search(block)
        if not fm or not any(k in fm.group(0) for k in ("CREATE_NO_WINDOW", "DETACHED_PROCESS")):
            lineno = path.read_text(encoding="utf-8")[:pos].count("\n") + 1
            bad.append(f"{path.relative_to(ROOT)}:{lineno}: {block.splitlines()[0][:70]}")
    assert not bad, (
        "以下子进程调用点缺真正的 CREATE_NO_WINDOW（GUI 打包版会弹黑框）：\n"
        + "\n".join(bad)
    )


def test_motion_photo_three_sites_covered():
    """本批修复直接钉死：motion_photo.py 的三处 ffmpeg/ffprobe 调用"""
    text = (ROOT / "downloadkit" / "motion_photo.py").read_text(encoding="utf-8")
    n_calls = len(CALL_RE.findall(text))
    n_flags = text.count("creationflags=CREATE_NO_WINDOW")
    assert n_calls == n_flags, (
        f"motion_photo.py 有 {n_calls} 处子进程调用但只有 {n_flags} 处带 flags"
    )
