# -*- coding: utf-8 -*-
"""M4 发布构建脚本（build/build-release.ps1）契约测试。

用户 2026-12-21 已定稿：只发布完整版（full-only），全部开箱即用，不再有 lite 变体。
运行时按需下载能力保留作兜底，但发布包必须始终携带 ffmpeg/ffprobe。

本文件绝不执行构建脚本：
- 用 Windows PowerShell 的 Parser.ParseInput 只解析源码（UTF-8 解码后，不执行 AST）；
- 其余断言全部基于 PowerShel AST 的结构化事实（参数、赋值、哈希表、if 分支、
  WriteAllText/Get-FileHash 等调用），不绑定行号或整行原文。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BUILD_SCRIPT = ROOT / "build" / "build-release.ps1"


# 只在 PowerShell 内用 Parser 解析，不执行被解析脚本。
# 显式按 UTF-8 读入再 ParseInput：Windows PowerShell 5.1 的 ParseFile 对无 BOM 的
# UTF-8 脚本会按 ANSI 解码，中文串被误读后可能把后续代码吞进字符串里。
_PS_AST_ANALYZER = r"""
$ErrorActionPreference = 'Stop'
$srcPath = $env:DK_BUILD_SCRIPT
$outPath = $env:DK_BUILD_AST_OUT
$src = [System.IO.File]::ReadAllText($srcPath, [System.Text.Encoding]::UTF8)
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseInput($src, [ref]$tokens, [ref]$errors)
$fileTokens = $null
$fileErrors = $null
$null = [System.Management.Automation.Language.Parser]::ParseFile($srcPath, [ref]$fileTokens, [ref]$fileErrors)
$facts = [ordered]@{}
$facts.parse_errors = @($errors | ForEach-Object { [string]$_.Message })
$facts.parse_file_errors = @($fileErrors | ForEach-Object { [string]$_.Message })
$facts.has_param_block = ($null -ne $ast.ParamBlock)
$facts.param_names = @()
if ($null -ne $ast.ParamBlock) {
    $facts.param_names = @($ast.ParamBlock.Parameters | ForEach-Object { [string]$_.Name.VariablePath.UserPath })
}
$facts.parameter_names = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.ParameterAst] }, $true) | ForEach-Object { [string]$_.Name.VariablePath.UserPath })
$facts.command_parameters = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.CommandParameterAst] }, $true) | ForEach-Object { [string]$_.ParameterName })
$facts.variable_names = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.VariableExpressionAst] }, $true) | ForEach-Object { [string]$_.VariablePath.UserPath } | Sort-Object -Unique)
$facts.commands = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.CommandAst] }, $true) | ForEach-Object {
    $cmdName = $_.GetCommandName()
    if ($null -eq $cmdName) { $cmdName = '' }
    [ordered]@{ name = [string]$cmdName; text = [string]$_.Extent.Text }
})
$facts.members = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.InvokeMemberExpressionAst] }, $true) | ForEach-Object {
    [ordered]@{ member = [string]$_.Member.Extent.Text; text = [string]$_.Extent.Text }
})
$facts.strings = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.StringConstantExpressionAst] }, $true) | ForEach-Object { [string]$_.Value })
$facts.expandables = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.ExpandableStringExpressionAst] }, $true) | ForEach-Object { [string]$_.Extent.Text })
$facts.assignments = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.AssignmentStatementAst] }, $true) | ForEach-Object {
    [ordered]@{ left = [string]$_.Left.Extent.Text; right = [string]$_.Right.Extent.Text }
})
$facts.hashtables = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.HashtableAst] }, $true) | ForEach-Object {
    $pairs = @($_.KeyValuePairs | ForEach-Object { [ordered]@{ key = [string]$_.Item1.Extent.Text; value = [string]$_.Item2.Extent.Text } })
    [ordered]@{ text = [string]$_.Extent.Text; pairs = $pairs }
})
$facts.ifs = @($ast.FindAll({ $args[0] -is [System.Management.Automation.Language.IfStatementAst] }, $true) | ForEach-Object {
    $hasElse = ($null -ne $_.ElseClause)
    $elseText = ''
    if ($hasElse) { $elseText = [string]$_.ElseClause.Extent.Text }
    [ordered]@{ condition = [string]$_.Clauses[0].Item1.Extent.Text; body = [string]$_.Clauses[0].Item2.Extent.Text; has_else = $hasElse; else_text = $elseText }
})
$json = $facts | ConvertTo-Json -Depth 10 -Compress
[System.IO.File]::WriteAllText($outPath, $json, (New-Object System.Text.UTF8Encoding($false)))
"""


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


@pytest.fixture(scope="module")
def script_src() -> str:
    assert BUILD_SCRIPT.is_file(), f"找不到构建脚本：{BUILD_SCRIPT}"
    return BUILD_SCRIPT.read_text(encoding="utf-8-sig")


@pytest.fixture(scope="module")
def ast_facts(script_src, tmp_path_factory) -> dict:
    if sys.platform != "win32":
        pytest.skip("build-release.ps1 的 PowerShell AST 契约测试仅在 Windows 上运行")
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if not powershell:
        pytest.skip("本机没有可用的 PowerShell，无法调用 Parser")
    out_file = tmp_path_factory.mktemp("build_ast") / "ast.json"
    env = os.environ.copy()
    env["DK_BUILD_SCRIPT"] = str(BUILD_SCRIPT)
    env["DK_BUILD_AST_OUT"] = str(out_file)
    proc = subprocess.run(
        [
            powershell,
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-Command",
            _PS_AST_ANALYZER,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    assert proc.returncode == 0, (
        f"PowerShell 仅解析失败（未执行脚本）：rc={proc.returncode}\n"
        f"stdout={proc.stdout}\nstderr={proc.stderr}"
    )
    assert out_file.is_file(), "PowerShell Parser 没有产出 AST 事实文件"
    facts = json.loads(out_file.read_text(encoding="utf-8"))
    for key in (
        "parse_errors",
        "parse_file_errors",
        "param_names",
        "parameter_names",
        "command_parameters",
        "variable_names",
        "commands",
        "members",
        "strings",
        "expandables",
        "assignments",
        "hashtables",
        "ifs",
    ):
        facts[key] = _as_list(facts.get(key))
    for key in ("commands", "members", "assignments", "hashtables", "ifs"):
        facts[key] = [item for item in facts[key] if isinstance(item, dict)]
    for table in facts["hashtables"]:
        table["pairs"] = [
            pair for pair in _as_list(table.get("pairs")) if isinstance(pair, dict)
        ]
    return facts


def _assignments_for(facts: dict, left: str) -> list[str]:
    target = left.lower()
    return [a["right"] for a in facts["assignments"] if a["left"].strip().lower() == target]


def _single_assignment(facts: dict, left: str) -> str:
    values = _assignments_for(facts, left)
    assert len(values) == 1, f"{left} 应恰好赋值一次，实际 {len(values)} 次：{values}"
    return values[0]


def _collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _normalized_ps_string_expr(raw: str) -> str:
    """把 PowerShell 字符串字面量规范化，便于比较产物名。"""
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1]
    text = re.sub(r"\$\{(\w+)\}", r"$\1", text)
    return text.lower()


def _commands_named(facts: dict, name: str) -> list[dict]:
    target = name.lower()
    return [c for c in facts["commands"] if c["name"].lower() == target]


def _member_calls(facts: dict, member: str) -> list[str]:
    target = member.lower()
    return [m["text"] for m in facts["members"] if m["member"].lower() == target]


_NO_LITE_WORD = re.compile(r"(?i)(?<![a-z])_?lite(?![a-z])")
_EDITION_SWITCH_WORD = re.compile(r"(?i)(?<![a-z])_?(lite|edition)(?![a-z])")


# ──────────────────────────────────────────────────────────────────────
# 语法 / 参数：无 Edition 切换
# ──────────────────────────────────────────────────────────────────────


def test_build_script_parses_without_syntax_errors(ast_facts):
    assert ast_facts["parse_errors"] == [], f"build-release.ps1 语法错误：{ast_facts['parse_errors']}"
    assert ast_facts["parse_file_errors"] == [], (
        f"Parser.ParseFile 直接读盘失败（Windows PowerShell 5.1 编码问题？）："
        f"{ast_facts['parse_file_errors'][:3]}"
    )
    assert ast_facts["has_param_block"] is True, "脚本应显式保留空的 param()"
    assert ast_facts["param_names"] == []
    assert ast_facts["parameter_names"] == []


def test_build_script_keeps_utf8_bom_for_windows_powershell_5(script_src):
    """README 用 powershell -File（5.1）构建：无 BOM 的中文 here-string 会解析崩。"""
    raw = BUILD_SCRIPT.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), (
        "build-release.ps1 必须保留 UTF-8 BOM，否则 Windows PowerShell 5.1 会把中文 here-string 读成乱码"
    )
    text = raw.decode("utf-8-sig")
    assert "\ufffd" not in text, "脚本按 UTF-8 解码不应出现替换字符"


def test_build_script_has_no_edition_switch(ast_facts):
    assert ast_facts["param_names"] == []
    for name in ast_facts["parameter_names"] + ast_facts["command_parameters"]:
        assert not _EDITION_SWITCH_WORD.search(name), f"发现版本切换参数：-{name}"
    for name in ast_facts["variable_names"]:
        assert not _NO_LITE_WORD.search(name), f"发现 lite 相关变量：${name}"
        assert name.lower() != "edition", f"发现 edition 切换变量：${name}"
    for branch in ast_facts["ifs"]:
        assert not _EDITION_SWITCH_WORD.search(branch["condition"]), (
            f"条件分支不应按 edition/lite 分流：{branch['condition']}"
        )


# ──────────────────────────────────────────────────────────────────────
# 只产出完整版命名
# ──────────────────────────────────────────────────────────────────────


def test_build_script_only_produces_full_named_artifacts(ast_facts):
    exe_expr = _normalized_ps_string_expr(_single_assignment(ast_facts, "$ExeName"))
    zip_expr = _normalized_ps_string_expr(_single_assignment(ast_facts, "$ZipName"))
    dir_expr = _normalized_ps_string_expr(_single_assignment(ast_facts, "$PortableDirName"))

    # 完整版命名：downloadkit_v<ver>.exe / DownloadKit_v<ver>_portable.zip / DownloadKit_v<ver>/
    assert exe_expr == "downloadkit_v$version.exe"
    assert zip_expr == "downloadkit_v$version_portable.zip"
    assert dir_expr == "downloadkit_v$version"
    for expr in (exe_expr, zip_expr, dir_expr):
        assert not _NO_LITE_WORD.search(expr), f"完整版产物名不应含 lite：{expr}"

    # 产物路径由带版本号的完整版变量拼出
    assert _collapse_ws(_single_assignment(ast_facts, "$PortableDir")) == (
        'Join-Path "dist" $PortableDirName'
    )
    assert _collapse_ws(_single_assignment(ast_facts, "$ZipPath")) == (
        'Join-Path "dist" $ZipName'
    )
    # exe 是 PyInstaller 固定产物改名到 $ExeName（不存在另一套 lite 重命名）
    moves = [c["text"] for c in _commands_named(ast_facts, "Move-Item")]
    assert len(moves) == 1
    assert "dist\\downloadkit.exe" in moves[0]
    assert "$ExeName" in moves[0]

    # 代码里的字符串字面量（不含注释）不得出现 lite 变体
    all_strings = ast_facts["strings"] + ast_facts["expandables"]
    offenders = [s for s in all_strings if _NO_LITE_WORD.search(s)]
    assert offenders == [], f"脚本字符串中不应再有 lite 版本痕迹：{offenders}"


def test_build_version_comes_from_pyproject_single_source(ast_facts):
    rhs = _collapse_ws(_single_assignment(ast_facts, "$Version"))
    assert "pyproject.toml" in rhs
    assert "tomllib" in rhs
    assert "['project']['version']" in rhs


# ──────────────────────────────────────────────────────────────────────
# BUILD_INFO：edition=full / bundled_ffmpeg=true / commit / build_time
# ──────────────────────────────────────────────────────────────────────


def test_build_info_declares_full_edition_with_bundled_ffmpeg(ast_facts):
    candidates = []
    for table in ast_facts["hashtables"]:
        pairs = {str(p["key"]).strip().strip("\"'").lower(): str(p["value"]).strip() for p in table["pairs"]}
        if {"version", "commit", "build_time", "edition", "bundled_ffmpeg"} <= set(pairs):
            candidates.append(pairs)
    assert len(candidates) == 1, f"应只有一个 BUILD_INFO 哈希表，实际 {len(candidates)}"
    info = candidates[0]
    assert info["edition"].strip().strip("\"'").lower() == "full"
    assert info["bundled_ffmpeg"].lower() == "$true"
    assert info["version"] == "$Version"
    assert info["commit"] == "$Commit"
    assert info["build_time"] == "$BuildTime"


def test_build_info_records_git_commit_and_build_time(ast_facts):
    git_cmds = [
        c["text"]
        for c in _commands_named(ast_facts, "git")
        if re.search(r"-C\s+\$Root\b", c["text"])
        and re.search(r"\brev-parse\s+HEAD\b", c["text"])
    ]
    assert len(git_cmds) == 1, f"应从构建目录读取 git HEAD：{git_cmds}"

    commit_assignments = _assignments_for(ast_facts, "$Commit")
    assert any(
        "rev-parse HEAD" in rhs and "git" in rhs for rhs in commit_assignments
    ), f"$Commit 应来自 git rev-parse HEAD：{commit_assignments}"
    assert any(
        _normalized_ps_string_expr(rhs) == "unknown" for rhs in commit_assignments
    ), "$Commit 取不到时应落回 unknown"

    build_time = _single_assignment(ast_facts, "$BuildTime")
    assert "Get-Date" in build_time
    assert "ToString(" in build_time
    assert "yyyy-MM-dd HH:mm:ss" in build_time

    # 紧凑 JSON，写入 UTF-8 无 BOM 编码对象
    info_json = _collapse_ws(_single_assignment(ast_facts, "$BuildInfoJson"))
    assert "ConvertTo-Json" in info_json and "-Compress" in info_json
    for var in ("$utf8NoBom", "$Utf8Hash"):
        rhs = re.sub(r"\s+", "", _single_assignment(ast_facts, var)).lower()
        assert "utf8encoding($false)" in rhs, f"{var} 应为无 BOM 的 UTF-8 编码"


def test_build_info_written_to_root_dist_and_portable_dir(ast_facts):
    writes = _member_calls(ast_facts, "WriteAllText")
    info_writes = [text for text in writes if "BUILD_INFO.json" in text]
    assert any(
        'Join-Path $Root "BUILD_INFO.json"' in text
        and "$BuildInfoJson" in text
        and "$utf8NoBom" in text
        for text in info_writes
    ), "BUILD_INFO.json 应写到仓库根（源码态读取）"
    assert any(
        'Join-Path "dist" "BUILD_INFO.json"' in text
        and "$BuildInfoJson" in text
        and "$utf8NoBom" in text
        for text in info_writes
    ), "BUILD_INFO.json 应写到 dist（exe 同级，冻结态读取）"

    copies = [c["text"] for c in _commands_named(ast_facts, "Copy-Item")]
    assert any(
        "BUILD_INFO.json" in text and "$PortableDir" in text for text in copies
    ), "BUILD_INFO.json 应复制进便携包目录"


# ──────────────────────────────────────────────────────────────────────
# ffmpeg / ffprobe：始终随完整版打包，缺失时必须告警
# ──────────────────────────────────────────────────────────────────────


def test_build_always_packages_ffmpeg_and_ffprobe_from_build_bin(ast_facts):
    assert _collapse_ws(_single_assignment(ast_facts, "$BinDir")) == (
        'Join-Path $Root "build\\bin"'
    )
    assert _collapse_ws(_single_assignment(ast_facts, "$FfmpegSrc")) == (
        'Join-Path $BinDir "ffmpeg.exe"'
    )
    assert _collapse_ws(_single_assignment(ast_facts, "$FfprobeSrc")) == (
        'Join-Path $BinDir "ffprobe.exe"'
    )


@pytest.mark.parametrize(
    ("tool", "var"),
    [("ffmpeg", "$FfmpegSrc"), ("ffprobe", "$FfprobeSrc")],
)
def test_build_copies_each_tool_unconditionally_and_warns_when_missing(ast_facts, tool, var):
    copy_re = re.compile(rf"Copy-Item\s+{re.escape(var)}\s+\$PortableDir\b", re.I)
    branches = [i for i in ast_facts["ifs"] if copy_re.search(i["body"])]
    assert branches, f"脚本中没有把 {tool} 复制进便携包的 Copy-Item"

    # 取包含该复制动作的最内层 if：守卫条件只能是“源文件存在”，不能是 edition/lite
    branch = min(branches, key=lambda i: len(i["body"]))
    assert _collapse_ws(branch["condition"]).lower() == f"test-path {var.lower()}"
    assert not _EDITION_SWITCH_WORD.search(branch["condition"])
    assert branch["has_else"] is True, f"{tool} 缺失时没有 else 告警分支"
    else_text = branch["else_text"]
    assert "Write-Host" in else_text, f"{tool} 缺失分支应输出可见告警"
    assert re.search(r"NOT found|missing|缺少|未找到|警告|\[warn\]", else_text, re.I), (
        f"{tool} 缺失分支未给出明确告警：{else_text}"
    )


# ──────────────────────────────────────────────────────────────────────
# 输出 .sha256 / SHA256SUMS.txt
# ──────────────────────────────────────────────────────────────────────


def test_build_outputs_sha256_files_and_checksum_manifest(ast_facts):
    hashes = _commands_named(ast_facts, "Get-FileHash")
    assert len(hashes) == 2, f"应分别计算 exe 与 zip 的 SHA256：{hashes}"
    for cmd in hashes:
        assert re.search(r"-Algorithm\s+SHA256\b", cmd["text"], re.I)
    assert any("$ExeName" in c["text"] for c in hashes)
    assert any("$ZipPath" in c["text"] for c in hashes)

    for var in ("$HashExe", "$HashZip"):
        rhs = _single_assignment(ast_facts, var)
        assert "Get-FileHash" in rhs and "SHA256" in rhs
        assert ".Hash.ToLower()" in rhs, f"{var} 应输出小写十六进制"

    writes = _member_calls(ast_facts, "WriteAllText")

    def _hash_write(filename_literal: str) -> str:
        matches = [
            text
            for text in writes
            if filename_literal in text and 'Join-Path "dist"' in text
        ]
        assert len(matches) == 1, f"应在 dist 下写出 {filename_literal}，实际 {len(matches)} 处"
        return matches[0]

    exe_write = _hash_write('"$ExeName.sha256"')
    assert '"$HashExe  $ExeName`n"' in exe_write
    assert "$Utf8Hash" in exe_write

    zip_write = _hash_write('"$ZipName.sha256"')
    assert '"$HashZip  $ZipName`n"' in zip_write
    assert "$Utf8Hash" in zip_write

    sums_write = _hash_write('"SHA256SUMS.txt"')
    assert '"$HashExe  $ExeName`n$HashZip  $ZipName`n"' in sums_write
    assert "$Utf8Hash" in sums_write

    # 便携 zip 的产物来自完整版便携目录
    archives = _commands_named(ast_facts, "Compress-Archive")
    assert len(archives) == 1
    assert "$PortableDir" in archives[0]["text"]
    assert "-DestinationPath $ZipPath" in archives[0]["text"]
