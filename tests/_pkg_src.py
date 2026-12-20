# -*- coding: utf-8 -*-
"""测试辅助：读取已拆分为包的模块的完整源码（按文件名排序拼接）。

`downloadkit.douyin` 与 `downloadkit.douyin_browser` 已从单文件拆成包，
源码级断言（顺序、计数、禁用字面量）需要拼出包内全部 `.py` 源码。
拼接分隔符固定为 `\n`，不插入额外空行，以免影响按 `\n\n` 切片的断言。
"""

from pathlib import Path


def package_source(package) -> str:
    """读取包目录下所有 `.py` 文件，按文件名排序后用 `\n` 拼接。"""
    pkg_dir = Path(package.__file__).parent
    return "\n".join(
        f.read_text(encoding="utf-8") for f in sorted(pkg_dir.glob("*.py"))
    )


def module_source(module) -> str:
    """单文件模块直接读自身；包则拼接包内全部 `.py`。"""
    path = Path(module.__file__)
    if path.name == "__init__.py":
        return package_source(module)
    return path.read_text(encoding="utf-8")
