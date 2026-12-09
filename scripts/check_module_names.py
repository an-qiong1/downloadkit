"""静态扫描：找出模块里「运行时才会炸」的未定义名（拆分模块后必跑）。

为什么需要它：把函数从一个模块搬到另一个模块时，原本靠原模块全局导入的名字
（time / httpx / Query / JSONResponse / 某个 helper）会悄悄丢链，而
import server 只执行模块顶层，懒调用路径上的 NameError 完全看不出来。
2026-12-09 拆 server.py 时就靠它一次性揪出 13 处
（account 域 9 处、登录/文件/队列各若干）。

用法：
    python scripts/check_module_names.py               # 默认扫 server.py + downloadkit/**
    python scripts/check_module_names.py path.py ...   # 指定文件

退出码 1 表示发现未定义名（可直接接进 CI 或提交前检查）。
"""
import ast
import builtins
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# __file__ 在函数里是合法的（由框架注入），静态分析看不到，统一当内置名
EXTRA_BUILTINS = {"__file__", "__name__", "__doc__", "__package__", "__spec__"}


class Scope:
    def __init__(self, parent=None, name="<module>"):
        self.parent = parent
        self.name = name
        self.defined = set()
        self.used = []  # [(name, lineno)]


def _collect_bindings(node, scope):
    """收集本层作用域直接绑定的名字，不下钻嵌套函数/类。"""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope.defined.add(child.name)
            for dec in child.decorator_list:
                _collect_bindings(dec, scope)
            continue
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            for a in child.names:
                if a.name == "*":
                    continue
                scope.defined.add(a.asname or a.name.split(".")[0])
            continue
        if isinstance(child, (ast.Global, ast.Nonlocal)):
            scope.defined.update(child.names)
            continue
        if isinstance(child, ast.Name):
            if isinstance(child.ctx, ast.Store):
                scope.defined.add(child.id)
            else:
                scope.used.append((child.id, child.lineno))
            continue
        if isinstance(child, ast.arg):
            scope.defined.add(child.arg)
            continue
        if isinstance(child, ast.ExceptHandler) and child.name:
            scope.defined.add(child.name)
        _collect_bindings(child, scope)


def _walk_scopes(node, parent, found):
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            s = Scope(parent, child.name)
            _collect_bindings(child, s)
            args = child.args
            for a in args.posonlyargs + args.args + args.kwonlyargs:
                s.defined.add(a.arg)
            if args.vararg:
                s.defined.add(args.vararg.arg)
            if args.kwarg:
                s.defined.add(args.kwarg.arg)
            found.append(s)
            _walk_scopes(child, s, found)
        elif isinstance(child, ast.ClassDef):
            s = Scope(parent, child.name)
            _collect_bindings(child, s)
            found.append(s)
            _walk_scopes(child, s, found)
        else:
            _walk_scopes(child, parent, found)


def scan_file(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    module = Scope()
    _collect_bindings(tree, module)
    scopes = [module]
    _walk_scopes(tree, module, scopes)

    base = set(dir(builtins)) | EXTRA_BUILTINS
    problems = []
    for scope in scopes:
        visible = set(base)
        cur = scope
        while cur is not None:
            visible |= cur.defined
            cur = cur.parent
        for name, lineno in scope.used:
            if name not in visible:
                problems.append((scope.name, name, lineno))
    return problems


def main(argv):
    targets = [Path(a) for a in argv[1:]]
    if not targets:
        targets = [ROOT / "server.py"] + sorted(ROOT.glob("downloadkit/**/*.py"))
    bad = 0
    for path in targets:
        if not path.exists():
            print(f"MISSING FILE {path}")
            bad += 1
            continue
        try:
            problems = scan_file(path)
        except SyntaxError as exc:
            print(f"SYNTAX ERROR {path}: {exc}")
            bad += 1
            continue
        seen = set()
        for scope, name, lineno in problems:
            if (scope, name) in seen:
                continue
            seen.add((scope, name))
            print(f"{path}:{lineno}: {scope}() uses undefined name {name!r}")
            bad += 1
    if bad:
        print(f"\n{bad} problem(s) found")
        return 1
    print("OK: no undefined names")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
