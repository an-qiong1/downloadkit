"""2026-10-19 细节微调批次的静态钉死

三件事各防一种回潮：

1. **CSS 变量必须真的定义过** —— 历史上 index.html / settings.js /
   subscriptions.js / collections.js 里引用了 `--bg-secondary`、`--card-bg`，
   main.css 里引用了 `--surface-hover`、`--accent`，四个全都没定义过。
   `var(--x)` 取不到值不会报错，只会静默退化成「没有背景 / 进度条不显示」，
   所以肉眼走查极难发现，只有横向扫一遍才露出来。

2. **危险按钮走 .btn-danger** —— 「停止下载」原来内联 Bootstrap 红
   （#d9534f/#c9302c）、收藏删除内联 #e74c3c，跟 Vercel 色盘脱节；
   而且 index.html 写的 `class="btn btn-danger"` 在 CSS 里根本没有定义。

3. **解析输入框至少两行高** —— placeholder 是两行的「单条 / 批量」引导，
   原来 `min-height:21px` 把第二行裁了，用户看不到批量用法（用户反馈的
   「文字显示不全要滚动」就是这个）。

4. **等值几何/动效裸值不许写回来**（2026-12-07 收尾轮）—— main.css 里
   与 token 等值的裸值曾散落 184 处，已批量换成引用，并用 A/B 计算样式
   对拍证明 248 个元素 / 4960 个值零差异。没有等值 token 的裸值
   （2/6/10/14/20px、0.15s、ease）有意保留：硬塞进 8dp 网格等于偷偷改视觉。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")

# main.css 里 var(--x, fallback) 的第二参数是合法兜底，不算未定义引用
JS_FILES = sorted((STATIC / "js").glob("*.js"))


def _all_sources():
    yield "index.html", HTML
    for f in JS_FILES:
        if "vendor" in f.parts:
            continue
        yield f.name, f.read_text(encoding="utf-8")
    yield "main.css", CSS


# ---------------- 1. CSS 变量 ----------------

def test_every_referenced_css_variable_is_defined():
    """任何 var(--x) 引用的变量都得在 main.css 里定义过"""
    defined = set(re.findall(r"(?m)^\s*(--[a-zA-Z0-9_-]+)\s*:", CSS))
    assert defined, "main.css 一个自定义属性都没有？"

    missing = {}
    for name, text in _all_sources():
        for m in re.finditer(r"var\((--[a-zA-Z0-9_-]+)", text):
            var = m.group(1)
            if var not in defined:
                missing.setdefault(var, []).append(name)

    assert not missing, "引用了未定义的 CSS 变量（会静默退化成无背景）：\n" + "\n".join(
        f"  {v} ← {', '.join(sorted(set(srcs)))}" for v, srcs in sorted(missing.items())
    )


def test_alias_variables_have_concrete_values():
    """补进来的别名必须指向真实色值/既有变量，不能自指或空指"""
    # 2026-12-07 MD3 迁移后别名直接指向 md token（旧的 --bg-tertiary/--link
    # 互指链已拍平），这里盯「指向具体 token」而不是旧目标
    for var, target in (("--bg-secondary", "--md-surface-container"),
                        ("--accent", "--md-primary")):
        m = re.search(rf"^\s*{re.escape(var)}:\s*([^;]+);", CSS, re.M)
        assert m, f"main.css 缺 {var}"
        assert target in m.group(1), f"{var} 没指向 {target}，实际 {m.group(1)}"


# ---------------- 2. 危险按钮 ----------------

def test_btn_danger_class_defined():
    """.btn-danger 得真的有样式，否则 HTML 写了这个类就是个空壳"""
    assert re.search(r"\.btn-danger\s*\{", CSS), "main.css 缺 .btn-danger"
    # 2026-12-07 MD3 迁移：底色从旧别名 --error 换成 --md-error / --md-on-error
    block = CSS.split(".btn-danger {")[1].split("}")[0]
    assert "var(--md-error)" in block, ".btn-danger 底色没走 --md-error"


def test_stop_batch_button_uses_token_not_inline_red():
    """停止下载按钮不再内联 Bootstrap 红，颜色交给 .btn-danger"""
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)   # 注释里允许历史指代
    assert "#d9534f" not in code and "#c9302c" not in code, "还留着内联红"
    assert 'class="btn btn-danger btn-sm" id="pl-batch-cancel"' in HTML
    rule = code.split("#pl-batch-cancel {")[1].split("}")[0]
    assert "background" not in rule, "#pl-batch-cancel 又自己定义底色了"


def test_no_bootstrap_hex_left_in_collections():
    """收藏页的平台色改用 .plat-badge / .coll-delete 类，不再内联 hex"""
    js = (STATIC / "js" / "collections.js").read_text(encoding="utf-8")
    for bad in ("#e74c3c", "#3498db", "#2ecc71"):
        assert bad not in js, f"collections.js 还内联着 {bad}"
    assert "plat-badge" in js, "平台徽标没走类"
    for cls in (".plat-badge", ".plat-netease", ".plat-qqmusic",
                ".plat-spotify", ".coll-delete"):
        assert cls in CSS, f"main.css 缺 {cls}"


# ---------------- 3. 解析输入框两行高 ----------------

def test_parse_textarea_has_two_line_min_height():
    """资源解析的 textarea 空态至少两行（placeholder 已收成一行，输入多行链接时仍要装得下两行）"""
    block = CSS.split(".search-box .search-textarea {")[1].split("}")[0]
    # 注释里会提到旧值（"原来 21px 会裁掉第二行"），断言前先把注释剥掉
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    m = re.search(r"min-height:\s*(\d+)px", block)
    assert m, "textarea 没有 min-height"
    assert int(m.group(1)) >= 42, f"min-height 只有 {m.group(1)}px，装不下两行"

    # 资源解析 textarea 声明 rows="2"，与 CSS 托底一致（影视 tab 已移除）
    tag = re.search(r'<textarea[^>]*id="resource-input"[^>]*>', HTML)
    assert tag, "缺 #resource-input"
    assert 'rows="2"' in tag.group(0), "#resource-input 还是 rows=1"


def test_settings_first_screen_collapsed_by_default():
    """设置页默认只露「通用」一屏（2026-12-07 三级菜单重构后的新契约）

    旧契约是「高级设置折叠默认收起」；现在设置页是 Windows 风格
    左侧分类（通用/账号登录/网络代理/关于），防回潮的等价物变成：
    ① 四个分类齐全且顺序固定 ② 默认激活的只有「通用」
    ③ 被取代的旧折叠结构（details.adv / account-card）不许复活。
    """
    sections = re.findall(r'data-settings-section="([a-z]+)"', HTML)
    assert sections == ["general", "account", "proxy", "plugin", "about"], sections

    views = re.findall(r'<section class="settings-view([^"]*)" data-settings-view="([a-z]+)"', HTML)
    active = [name for cls, name in views if "is-active" in cls]
    assert active == ["general"], f"默认激活应只有通用，实际 {active}"

    # 旧结构不许长回来（HTML 里已无引用，CSS 里也清干净了；
    # 先剥注释 —— 清理说明里会提到这些死类名，别误伤）
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    assert '<details class="adv"' not in HTML, "高级折叠又回来了"
    assert 'class="account-card"' not in HTML, "账号折叠卡又回来了"
    for gone in (".adv {", ".adv-summary", ".adv-block {", ".account-card {", ".login-inline {"):
        assert gone not in code, f"main.css 又长回死类 {gone}"


# ---------------- 4. 等值几何/动效裸值不许回潮 ----------------

# 有等值 token 的裸值 → 应改用的 token
_EQUAL_VALUE_TOKENS = {
    "4px": "--md-space-1", "8px": "--md-space-2", "12px": "--md-space-3",
    "16px": "--md-space-4", "24px": "--md-space-5", "32px": "--md-space-6",
    "48px": "--md-space-7", "64px": "--md-space-8",
}
_EQUAL_TIME_TOKENS = {
    "0.2s": "--md-motion-short", "200ms": "--md-motion-short",
    "0.3s": "--md-motion-standard", "300ms": "--md-motion-standard",
    "0.4s": "--md-motion-long", "400ms": "--md-motion-long",
}
_SPACE_PROPS = (
    "padding", "padding-top", "padding-right", "padding-bottom", "padding-left",
    "margin", "margin-top", "margin-right", "margin-bottom", "margin-left",
    "gap", "row-gap", "column-gap",
)


def _decls(css, props):
    rx = re.compile(
        r"(?:^|[{;])[ \t]*(?:" + "|".join(props) + r")[ \t]*:[ \t]*([^;{}]*);", re.M
    )
    for m in rx.finditer(css):
        yield m.group(1)


def test_equal_value_spacing_uses_tokens():
    """间距里出现 4/8/12/16/24/32/48/64px 必须写成 --md-space-*

    这 8 个值跟 8dp 网格完全等值，换成 token 视觉零变化（已 A/B 对拍
    248 元素 4960 值零差异）。写回裸值不报错、也不改变外观，但会让
    主题/密度调整失效，属于典型「静默退化」，所以钉住。
    """
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    bad = []
    for val in _decls(code, _SPACE_PROPS):
        for tok in val.split():
            tok = tok.strip()
            if tok in _EQUAL_VALUE_TOKENS:
                bad.append(tok)
    assert not bad, f"间距还有等值裸值 {sorted(set(bad))}，该用 {sorted({_EQUAL_VALUE_TOKENS[b] for b in bad})}"


def test_equal_value_radius_uses_shape_tokens():
    """圆角 4/8/12/999px 必须写成 --md-shape-xs/sm/md/full"""
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    want = {"4px": "--md-shape-xs", "8px": "--md-shape-sm",
            "12px": "--md-shape-md", "999px": "--md-shape-full"}
    bad = []
    for val in _decls(code, ("border-radius", "border-top-left-radius",
                             "border-top-right-radius", "border-bottom-left-radius",
                             "border-bottom-right-radius")):
        for tok in val.split():
            if tok.strip() in want:
                bad.append(tok.strip())
    assert not bad, f"圆角还有等值裸值 {sorted(set(bad))}"


def test_equal_value_motion_uses_tokens():
    """过渡时长 0.2/0.3/0.4s（或 200/300/400ms）必须写成 --md-motion-*"""
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    bad = []
    for val in _decls(code, ("transition", "transition-duration",
                             "animation", "animation-duration")):
        for part in val.split(","):
            for tok in part.split():
                if tok.strip() in _EQUAL_TIME_TOKENS:
                    bad.append(tok.strip())
    assert not bad, f"动效还有等值裸值 {sorted(set(bad))}"


# ---------------- 5. 实色底上的字色必须取主题 on 语义 ----------------

def _rule_body(selector):
    """取顶层（行首、未缩进）的选择器规则体，忽略 @media 内缩进的同名规则。"""
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    rx = re.compile(r"(?m)^" + re.escape(selector) + r"\s*\{([^{}]*)\}")
    bodies = rx.findall(code)
    assert len(bodies) == 1, f"{selector} 顶层规则应唯一，实际 {len(bodies)} 条"
    return bodies[0]


def _theme_block(header_re):
    code = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
    m = re.search(header_re + r"\s*\{(.*?)\}", code, re.S)
    assert m, f"缺主题块 {header_re}"
    return m.group(1)


def test_solid_semantic_controls_use_theme_on_colors():
    """2026-12-17 真机遗留：旧实色组件借用了固定白字 --md-on-filled，
    手动/自动暗色下浅底白字只有 1.5~2.0:1。必须改用成对的 --md-on-*。"""
    # 2026-12-21：Toast 改 Semi 观感（surface 容器底 + text-primary 字 + 语义色圆点），
    # 不再是彩色实底实字，从本表移除，另由 test_toast_semi_surface_contract 验证。
    want = {
        ".search-btn": ("var(--primary)", "var(--md-on-primary)"),
        ".ui-modal-ok": ("var(--primary)", "var(--md-on-primary)"),
        ".ui-modal-ok.danger": ("var(--error)", "var(--md-on-error)"),
    }
    for sel, (bg, fg) in want.items():
        body = _rule_body(sel)
        if bg:
            assert bg in body, f"{sel} 底色应取 {bg}：{body.strip()}"
            assert "var(--md-on-" in body, f"{sel} 字色应取 --md-on-*：{body.strip()}"
            assert "var(--md-on-filled)" not in body, f"{sel} 又借用固定白字：{body.strip()}"
        else:
            assert "var(--md-on-primary)" in body and "var(--md-on-filled)" not in body, body.strip()
        assert fg in body, f"{sel} 应配 {fg}：{body.strip()}"


def test_toast_semi_surface_contract():
    """2026-12-21：Toast 改 Semi 观感——surface 容器底 + 主题文字色 + 语义圆点，
    不再是彩色实底。字色走 text-primary（暗色自动变白），对比度优于旧实色方案。"""
    body = _rule_body(".toast")
    assert "background: var(--surface)" in body, "Toast 底色应取 surface 容器"
    assert "color: var(--text-primary)" in body, "Toast 字色应取主题文字色"
    assert "border: 1px solid var(--border)" in body, "Toast 应有 1px 描边"
    dot = _rule_body(".toast::before")
    assert "width: 8px" in dot and "border-radius: 50%" in dot, "Toast 应有 8px 语义圆点"
    for tone, var in (("success", "--success"), ("error", "--error"),
                      ("info", "--primary"), ("warning", "--warning")):
        rb = _rule_body(".toast.%s::before" % tone)
        assert "var(%s)" % var in rb, "Toast %s 圆点应取 %s" % (tone, var)


def test_hover_and_focus_keep_theme_on_semantics():
    """.search-btn:hover / .ui-modal-ok:hover 只换底色，字色仍是主题 on-primary；
    .ui-modal-btn 的公共字色与 danger 规则不得把字色改回固定白。"""
    for sel in (".search-btn:hover", ".ui-modal-ok:hover"):
        body = _rule_body(sel)
        assert "--primary-hover" in body, f"{sel} 底色应走 --primary-hover"
        assert "color" not in re.sub(r"background[^;]*;", "", body), f"{sel} 不应另行改字色"
    assert "color: var(--md-on-error)" in _rule_body(".ui-modal-ok.danger")


def _contrast(fg_hex, bg_hex):
    def lum(h):
        h = h.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        f = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)
    a, b = sorted((lum(fg_hex), lum(bg_hex)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def test_theme_on_pairs_meet_wcag_aa_in_both_dark_schemes():
    """亮色 + 手动暗色 + 自动暗色，三套 primary/error/success/warning 的 on 配对
    （含暗色 hover 的 #8aa2ff）全部 ≥ 4.5:1（12px 正常字号）。"""
    light = _theme_block(r":root")
    manual = _theme_block(r'\[data-theme="dark"\]')
    auto = _theme_block(r":root:not\(\[data-theme\]\)")
    blocks = [light, manual, auto]
    for token in ("primary", "error", "success", "warning"):
        bg = None
        for blk in blocks:
            m_bg = re.search(rf"--md-{token}:\s*(#[0-9a-fA-F]{{6}})", blk)
            m_on = re.search(rf"--md-on-{token}:\s*(#[0-9a-fA-F]{{6}})", blk)
            assert m_bg and m_on, f"{token} 在某主题块缺值"
            bg, fg = m_bg.group(1), m_on.group(1)
            ratio = _contrast(fg, bg)
            assert ratio >= 4.5, f"{token} on {fg} / {bg} 只有 {ratio:.2f}:1"
        # 暗色两种 hover 都是 #8aa2ff，配暗色 on 仍须达标
        hover = re.search(r"--primary-hover:\s*(#[0-9a-fA-F]{6})", manual).group(1)
        on_p = re.search(r"--md-on-primary:\s*(#[0-9a-fA-F]{6})", manual).group(1)
        assert _contrast(on_p, hover) >= 4.5, f"暗色 primary hover 对比度不足 {on_p}/{hover}"
    # 媒体层固定白字保持不动（灯箱/二维码仍要白）
    for blk in (manual, auto):
        assert "--md-on-filled" not in blk and "--md-media-on" not in blk
    assert "--md-on-filled: #ffffff" in light
    # 样式表版本戳：改 main.css 必须同步 bump，避免 WebView 还吃旧缓存
    m = re.search(r'css/main\.css\?v=(\d+)', HTML)
    assert m and int(m.group(1)) >= 20261217
