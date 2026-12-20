"""拆包后的相对导入回归守卫

上一轮把 cli / douyin / douyin_browser 拆成包时，漏改了两处相对导入：

  - `downloadkit/douyin/login.py`: `from . import poller`
    （poller 在上一级 → 点扫码登录直接 ImportError）
  - `downloadkit/douyin_browser/_browser.py`: `from .download_queue import ...`
    （download_queue 在上一级 → 带 task_id 的浏览器下载进暂停/取消检查就崩）

两处都在函数体里，平时 import 模块不会触发，单测很难踩到。
这里静态扫一遍 `downloadkit/` 下的 relative import，模块/属性解析不到就失败。
"""

import ast
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "downloadkit"


def _package_parts(py: Path) -> list[str]:
    """py 文件所属的包（__init__.py 属于包本身，普通模块属于所在目录）"""
    rel = py.relative_to(ROOT).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        return parts[:-1]
    return parts[:-1]


def _module_exists(pkg_parts: list[str], module: str) -> bool:
    base = ROOT.joinpath(*pkg_parts, *module.split("."))
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def _relative_imports():
    for py in sorted(PKG.rglob("*.py")):
        tree = ast.parse(py.read_text(encoding="utf-8"))
        pkg_parts = _package_parts(py)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level > 0:
                yield py, pkg_parts, node


def test_no_unresolved_relative_imports():
    failures = []
    pkg_attrs = {}

    for py, pkg_parts, node in _relative_imports():
        up = node.level - 1
        if up > len(pkg_parts):
            failures.append(f"{py.relative_to(ROOT)}:{node.lineno}: relative level too deep")
            continue
        base = pkg_parts[:len(pkg_parts) - up] if up else pkg_parts

        if node.module:
            if not _module_exists(base, node.module):
                failures.append(
                    f"{py.relative_to(ROOT)}:{node.lineno}: "
                    f"from {'.' * node.level}{node.module} import ... 模块不存在"
                )
            continue

        # `from . import name`：name 可以是子模块，也可以是包 __init__ 导出的属性
        pkg_name = ".".join(base)
        if pkg_name not in pkg_attrs:
            pkg_attrs[pkg_name] = importlib.import_module(pkg_name)
        pkg_obj = pkg_attrs[pkg_name]
        for alias in node.names:
            if alias.name == "*":
                continue
            if _module_exists(base, alias.name) or hasattr(pkg_obj, alias.name):
                continue
            failures.append(
                f"{py.relative_to(ROOT)}:{node.lineno}: "
                f"from {'.' * node.level} import {alias.name} 解析不到"
            )

    assert not failures, "相对导入解析失败：\n" + "\n".join(failures)


@pytest.mark.parametrize("rel_path, needle", [
    ("douyin/login.py", "from .. import poller"),
    ("douyin_browser/_browser.py", "from ..download_queue import download_queue"),
])
def test_split_package_import_regressions(rel_path, needle):
    src = (PKG / rel_path).read_text(encoding="utf-8")
    assert needle in src, f"{rel_path} 的相对导入又写回拆包前了"
