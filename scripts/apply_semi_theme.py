# -*- coding: utf-8 -*-
"""把 DownloadKit 主样式从 MD3 品牌色换成 Semi Design 观感。

只替换 :root / [data-theme="dark"] / @media(dark) 三处 token 的「值」，
不改变量名、不动结构。每个替换都断言命中次数，全部命中才落盘；
落盘前自动备份 main.css 为 main.css.bak-<时间戳>。

Semi 官方语义色（DESIGN.md）：primary #0064FA（暗 #54A9FF）、
success #3BB346（暗 #5DC264）、warning #FC8800（暗 #FFAE43）、danger #F93920（暗 #FC725A）。
"""
import shutil
import sys
import datetime

CSS = r"C:/我的仓库/工作空间/项目/downloadkit/downloadkit/static/css/main.css"

# (old, new, expect_count)；old 一定要写「变量全名: 值;」完整串，
# 避免同一个 hex 值挂在不同变量名下互相误伤。
REPL = [
    # ── 亮色 :root（各 1 次）──
    ("--md-primary: #3b5bf6;", "--md-primary: #0064FA;", 1),
    ("--md-primary-container: #dbe4ff;", "--md-primary-container: #E8F1FF;", 1),
    ("--md-on-primary-container: #001d4d;", "--md-on-primary-container: #00349E;", 1),
    ("--md-error: #ba1a1a;", "--md-error: #F93920;", 1),
    ("--md-error-container: #fef0f0;", "--md-error-container: #FFECE8;", 1),
    ("--md-on-error-container: #410002;", "--md-on-error-container: #B02A18;", 1),
    ("--md-surface: #f4f5f7;", "--md-surface: #F5F5F5;", 1),
    ("--md-success: #2e7d4f;", "--md-success: #3BB346;", 1),
    ("--md-success-container: #b6f0c9;", "--md-success-container: #E8F8EA;", 1),
    ("--md-on-success-container: #0a2415;", "--md-on-success-container: #1E7A2E;", 1),
    ("--md-warning: #8a5a00;", "--md-warning: #FC8800;", 1),
    ("--md-warning-container: #ffdfa0;", "--md-warning-container: #FFF3E8;", 1),
    ("--md-on-warning-container: #2b1a00;", "--md-on-warning-container: #B85E00;", 1),
    # 形状
    ("--md-shape-xs: 4px;", "--md-shape-xs: 3px;", 1),
    ("--md-shape-sm: 8px;", "--md-shape-sm: 6px;", 1),
    ("--md-shape-md: 12px;", "--md-shape-md: 8px;", 1),
    ("--md-shape-lg: 16px;", "--md-shape-lg: 12px;", 1),
    # 阴影（亮色）
    ("--md-elevation-1: 0 1px 2px 0 rgba(20, 20, 26, 0.06), 0 1px 3px 0 rgba(20, 20, 26, 0.08);",
     "--md-elevation-1: 0 0 1px 0 rgba(28, 31, 35, 0.08), 0 2px 6px 0 rgba(28, 31, 35, 0.06);", 1),
    ("--md-elevation-2: 0 1px 2px 0 rgba(20, 20, 26, 0.08), 0 2px 6px 0 rgba(20, 20, 26, 0.08);",
     "--md-elevation-2: 0 0 1px 0 rgba(28, 31, 35, 0.08), 0 4px 12px 0 rgba(28, 31, 35, 0.08);", 1),
    ("--md-elevation-3: 0 1px 3px 0 rgba(20, 20, 26, 0.10), 0 4px 8px 0 rgba(20, 20, 26, 0.08);",
     "--md-elevation-3: 0 0 1px 0 rgba(28, 31, 35, 0.10), 0 8px 24px 0 rgba(28, 31, 35, 0.12);", 1),
    ("--md-elevation-4: 0 2px 3px 0 rgba(20, 20, 26, 0.12), 0 6px 10px 0 rgba(20, 20, 26, 0.08);",
     "--md-elevation-4: 0 0 1px 0 rgba(28, 31, 35, 0.10), 0 12px 32px 0 rgba(28, 31, 35, 0.14);", 1),
    ("--md-elevation-5: 0 4px 4px 0 rgba(20, 20, 26, 0.14), 0 8px 12px 0 rgba(20, 20, 26, 0.10);",
     "--md-elevation-5: 0 0 1px 0 rgba(28, 31, 35, 0.12), 0 16px 40px 0 rgba(28, 31, 35, 0.16);", 1),
    # 主色衍生（亮色硬编码）
    ("--primary-hover: #2a47d8;", "--primary-hover: #0052D9;", 1),
    ("--primary-light: rgba(59, 91, 246, 0.08);", "--primary-light: rgba(0, 100, 250, 0.08);", 1),
    ("--primary-lighter: rgba(59, 91, 246, 0.04);", "--primary-lighter: rgba(0, 100, 250, 0.04);", 1),
    ("--link-deep: #2a47d8;", "--link-deep: #0052D9;", 1),

    # ── 暗色（[data-theme=dark] 与 @media(dark) 各一次，共 2 次）──
    ("--md-primary: #9db4ff;", "--md-primary: #54A9FF;", 2),
    ("--md-on-primary: #06205f;", "--md-on-primary: #002A63;", 2),
    ("--md-primary-container: #2a3f8f;", "--md-primary-container: #1E3A5F;", 2),
    ("--md-on-primary-container: #dbe4ff;", "--md-on-primary-container: #B8D4FF;", 2),
    ("--md-error: #ffb4ab;", "--md-error: #FC725A;", 2),
    ("--md-on-error: #690005;", "--md-on-error: #4A1208;", 2),
    ("--md-error-container: #93000a;", "--md-error-container: #4A201B;", 2),
    ("--md-on-error-container: #fde8e7;", "--md-on-error-container: #FFC4B8;", 2),
    ("--md-surface: #1a1c1e;", "--md-surface: #16161A;", 2),
    ("--md-success: #7fe0a6;", "--md-success: #5DC264;", 2),
    ("--md-on-success: #053018;", "--md-on-success: #0A3316;", 2),
    ("--md-success-container: #1d5a39;", "--md-success-container: #1B3A24;", 2),
    ("--md-on-success-container: #b6f0c9;", "--md-on-success-container: #B7E5BC;", 2),
    ("--md-warning: #ffc66a;", "--md-warning: #FFAE43;", 2),
    ("--md-on-warning: #4a3200;", "--md-on-warning: #3D2400;", 2),
    ("--md-warning-container: #5d4500;", "--md-warning-container: #452E14;", 2),
    ("--md-on-warning-container: #ffdfa0;", "--md-on-warning-container: #FFD9AC;", 2),
    # 阴影（暗色）
    ("--md-elevation-1: 0 1px 3px 0 rgba(0, 0, 0, 0.40), 0 1px 2px 0 rgba(0, 0, 0, 0.30);",
     "--md-elevation-1: 0 0 1px 0 rgba(0, 0, 0, 0.50), 0 4px 8px 0 rgba(0, 0, 0, 0.40);", 2),
    ("--md-elevation-2: 0 2px 6px 0 rgba(0, 0, 0, 0.40), 0 1px 2px 0 rgba(0, 0, 0, 0.30);",
     "--md-elevation-2: 0 0 1px 0 rgba(0, 0, 0, 0.50), 0 6px 16px 0 rgba(0, 0, 0, 0.50);", 2),
    ("--md-elevation-3: 0 4px 8px 0 rgba(0, 0, 0, 0.40), 0 1px 3px 0 rgba(0, 0, 0, 0.30);",
     "--md-elevation-3: 0 0 1px 0 rgba(0, 0, 0, 0.60), 0 10px 28px 0 rgba(0, 0, 0, 0.60);", 2),
    ("--md-elevation-4: 0 6px 10px 0 rgba(0, 0, 0, 0.40), 0 2px 3px 0 rgba(0, 0, 0, 0.30);",
     "--md-elevation-4: 0 0 1px 0 rgba(0, 0, 0, 0.60), 0 14px 36px 0 rgba(0, 0, 0, 0.60);", 2),
    ("--md-elevation-5: 0 8px 12px 0 rgba(0, 0, 0, 0.40), 0 4px 4px 0 rgba(0, 0, 0, 0.30);",
     "--md-elevation-5: 0 0 1px 0 rgba(0, 0, 0, 0.60), 0 18px 44px 0 rgba(0, 0, 0, 0.60);", 2),
    # 主色衍生（暗色硬编码）
    ("--primary-hover: #8aa2ff;", "--primary-hover: #6FB7FF;", 2),
    ("--primary-light: rgba(157, 180, 255, 0.14);", "--primary-light: rgba(84, 169, 255, 0.16);", 2),
    ("--primary-lighter: rgba(157, 180, 255, 0.08);", "--primary-lighter: rgba(84, 169, 255, 0.10);", 2),
    ("--link-deep: #8aa2ff;", "--link-deep: #6FB7FF;", 2),
]


def main():
    with open(CSS, "r", encoding="utf-8") as f:
        src = f.read()

    errors = []
    for old, new, expect in REPL:
        got = src.count(old)
        if got != expect:
            errors.append(f"期望 {expect} 次实得 {got} 次: {old}")

    if errors:
        print("== 校验未通过，未做任何改动 ==")
        for e in errors:
            print("  [MISS] " + e)
        sys.exit(1)

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = CSS + ".bak-" + ts
    shutil.copyfile(CSS, bak)
    print(f"备份完成: {bak}")

    for old, new, _ in REPL:
        src = src.replace(old, new)

    with open(CSS, "w", encoding="utf-8", newline="\n") as f:
        f.write(src)

    print(f"替换完成: 共 {len(REPL)} 条，全部命中预期次数")
    # 反向自检：旧主色应已消失
    leftovers = [s for s in ("#3b5bf6", "#9db4ff", "#ba1a1a", "#2a47d8", "#8aa2ff")
                 if s in src]
    print("旧值残留检查:", leftovers if leftovers else "无（干净）")


if __name__ == "__main__":
    main()