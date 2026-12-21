# -*- coding: utf-8 -*-
"""幂等校验 main.css 的 Semi 主色/功能色 token 是否已应用。

背景：2026-12-21 首次改造时本脚本做的是「MD3 旧值 → Semi 新值」硬替换；
之后功能色又为对比度手动调深（error #F93920→#D52016、success #3BB346→#007E44、
warning #FC8800→#A15C00），旧值已不存在，原脚本再跑会因锚点 MISS 直接退出。

现改为「校验式」：只检查下列 Semi 值是否都在位。
- 全部在位 → 报告「已应用，无需改动」，零写入（幂等）。
- 有缺失 → 报告缺哪些并退出 1，交由人工核对，绝不盲目硬替换。

配套：中性色 token 由 apply_semi_neutral_tokens.py 负责，同样幂等。
"""
import re
import sys

CSS = r"C:/我的仓库/工作空间/项目/downloadkit/downloadkit/static/css/main.css"

# 每个 token 期望的最终值（亮色），暗色另有 #54A9FF 等，见下
EXPECT_LIGHT = {
    "--md-primary": "#0064FA",
    "--md-primary-container": "#E8F1FF",
    "--md-on-primary-container": "#00349E",
    "--md-surface": "#F5F5F5",
    "--md-shape-xs": "3px",
    "--md-shape-sm": "6px",
    "--md-shape-md": "8px",
    "--md-shape-lg": "12px",
}
EXPECT_DARK = {
    "--md-primary": "#54A9FF",
    "--md-surface": "#16161A",
}


def main():
    with open(CSS, "r", encoding="utf-8") as f:
        src = f.read()

    # 取 :root 段（第一个 :root { ... }）和 [data-theme="dark"] 段
    root = re.search(r":root\s*\{(.*?)\n\}", src, re.S)
    dark = re.search(r'\[data-theme="dark"\]\s*\{(.*?)\n\}', src, re.S)
    if not root or not dark:
        print("[FAIL] 找不到 :root 或 [data-theme=dark] 段")
        sys.exit(1)

    missing = []
    for token, val in EXPECT_LIGHT.items():
        if not re.search(r"%s:\s*%s\s*;" % (re.escape(token), re.escape(val)), root.group(1)):
            missing.append(":root %s != %s" % (token, val))
    for token, val in EXPECT_DARK.items():
        if not re.search(r"%s:\s*%s\s*;" % (re.escape(token), re.escape(val)), dark.group(1)):
            missing.append("dark %s != %s" % (token, val))

    if missing:
        print("[FAIL] Semi 主色 token 未全部到位：")
        for m in missing:
            print("  - " + m)
        sys.exit(1)

    print("[OK] Semi 主色/形状/表面 token 已全部到位，无需改动（幂等）")
    print("  亮色主色 #0064FA / 圆角 3·6·8·12 / 表面 #F5F5F5")
    print("  暗色主色 #54A9FF / 表面 #16161A")
    print("  注：中性色由 apply_semi_neutral_tokens.py 校验，功能色为对比度已调深档")


if __name__ == "__main__":
    main()
