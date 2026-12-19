# -*- coding: utf-8 -*-
"""回归：第 3 步遗留的 legacy 弹窗样式统一 + chip 触控区。

背景（2026-12-18 B 阶段日常循环）：
- 收藏页弹窗（.modal-overlay / .modal-box / .modal-title / .modal-footer）与
  全局确认弹窗（.ui-modal-mask / .ui-modal / …）是两套并存的 CSS 壳：
  同样用途、同样行为（Esc/遮罩/焦点陷阱早就统一了），但视觉两样 ——
  legacy 弹窗按钮是方角裸 .btn，uiConfirm 是胶囊 .ui-modal-btn。
  本轮把 legacy 的壳类并入 .ui-modal-* 规则组，删掉重复规则。
- .seg-chip 算出来只有 30px 高（12px 行高 + 6px×2 padding + 2px 边框），
  低于 MD3 filter chip 的 32px 标准；订阅页 12 处 + 设置页 7 处共 19 个可点
  元素的触控区都偏小。补 min-height: 32px。
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "downloadkit" / "static" / "css" / "main.css").read_text(encoding="utf-8")
COLL = (ROOT / "downloadkit" / "static" / "js" / "collections.js").read_text(encoding="utf-8")
HTML = (ROOT / "downloadkit" / "static" / "index.html").read_text(encoding="utf-8")


def _rule_body(selector: str, standalone: bool = False) -> str:
    """取某条规则的花括号内容（用于精确断言）。

    standalone=True 时只找**独立成条**的规则（前面不是逗号续写），
    否则合并选择器里的同名类会先被匹配到。
    """
    i = -1
    while True:
        i = CSS.find(selector, i + 1)
        if i == -1:
            raise AssertionError(f"未找到规则：{selector}")
        if not standalone:
            break
        j = i - 1
        while j >= 0 and CSS[j] in " \t\r\n":
            j -= 1
        if j < 0 or CSS[j] != ",":
            break
    j = CSS.index("{", i)
    depth = 0
    for k in range(j, len(CSS)):
        if CSS[k] == "{":
            depth += 1
        elif CSS[k] == "}":
            depth -= 1
            if depth == 0:
                return CSS[j + 1:k]
    raise AssertionError("规则未闭合")


def _is_standalone_rule(selector: str) -> bool:
    """该选择器是否**独立成一条**规则（不是逗号续写的合并选择器）。"""
    i = CSS.find(selector)
    while i != -1:
        # 取该选择器前的非空白字符；若是 ',' 说明是合并选择器的一部分
        j = i - 1
        while j >= 0 and CSS[j] in " \t\r\n":
            j -= 1
        if j < 0 or CSS[j] != ",":
            return True
        i = CSS.find(selector, i + 1)
    return False


def test_legacy_modal_shell_reuses_ui_modal_rules():
    """legacy 弹窗的壳类必须与 ui-modal 共用同一套规则，不能再各写一份。"""
    # 旧的重复规则必须已删：这些类名不能再独立成一条规则
    for old, why in (
        (".modal-overlay {", "legacy .modal-overlay 仍有独立规则，未并入 .ui-modal-mask"),
        (".modal-box {", "legacy .modal-box 仍有独立规则，未并入 .ui-modal"),
        (".modal-title {", "legacy .modal-title 仍有独立规则"),
    ):
        assert not _is_standalone_rule(old), why
    # .modal-footer 允许保留一条独立规则（合并规则里还要额外加 margin-top），
    # 但它只能是这一条 margin，不能再有自己的一整套 flex 布局。

    # 合并后的选择器必须同时含两套类名
    assert ".ui-modal-mask,\n.modal-overlay {" in CSS
    assert ".ui-modal,\n.modal-box {" in CSS
    assert ".ui-modal-title,\n.modal-title {" in CSS
    assert ".ui-modal-actions,\n.modal-footer {" in CSS

    # 合并后仍保留 legacy 独有的能力：档宽、内边距、描边、滚动
    box = _rule_body(".ui-modal,\n.modal-box {")
    assert "max-width" in box and "border-radius" in box and "overflow-y: auto" in box
    # 底部按钮区要保留 legacy 的额外上边距（它在盒子里，不是贴底）
    assert ".modal-footer { margin-top: var(--md-space-4); }" in CSS
    # .modal-footer 若独立成条，只允许是这一条 margin，布局本身必须来自合并规则
    footer_body = _rule_body(".modal-footer {", standalone=True)
    assert "display" not in footer_body and "gap" not in footer_body


def test_legacy_modal_buttons_use_shared_modal_button_style():
    """legacy 弹窗的按钮要和 uiConfirm 一样是胶囊 ui-modal-btn，主按钮是 ui-modal-ok。"""
    assert '"btn btn-secondary ui-modal-btn" id="coll-add-cancel"' in COLL
    assert '"btn ui-modal-btn ui-modal-ok" id="coll-add-confirm"' in COLL
    assert '"btn btn-secondary ui-modal-btn" id="coll-detail-close"' in COLL
    assert '"btn btn-secondary ui-modal-btn" id="coll-detail-refresh"' in COLL
    assert '"btn ui-modal-btn ui-modal-ok" id="coll-detail-download"' in COLL
    # 不允许还有裸 .btn 留在 legacy 弹窗按钮上
    for bare in ('"btn btn-secondary" id="coll-add-cancel"',
                 '"btn btn-primary" id="coll-add-confirm"',
                 '"btn btn-secondary" id="coll-detail-close"',
                 '"btn btn-secondary" id="coll-detail-refresh"',
                 '"btn btn-primary" id="coll-detail-download"'):
        assert bare not in COLL, f"弹窗按钮仍是裸 .btn：{bare}"


def test_seg_chip_touch_target_is_md3_32px():
    """MD3 filter chip 标准 32px 高；原来只有 30px。"""
    body = _rule_body(".seg-chip {")
    assert "min-height: 32px;" in body, "seg-chip 没补 min-height: 32px（MD3 filter chip 标准）"
    # 不能改行高/字号造成视觉比例变化，只能补最小高度
    assert "font: var(--md-font-label);" in body
    assert "padding: 6px var(--md-space-3);" in body


def test_cache_stamps_bumped():
    """改了 CSS/JS 必须同步 bump index.html 的 ?v= 戳。

    只校验「戳存在且格式合法」(YYYYMMDD + 小写字母)，不写死具体版本 ——
    否则每次 bump 都要回来改测试，且写死值并不能证明戳比代码新。
    戳被误删、留空或写成乱串仍会被这里抓住。
    """
    import re
    for asset in ("main.css", "collections.js"):
        m = re.search(rf"{re.escape(asset)}\?v=([0-9a-z]+)", HTML)
        assert m, f"{asset} 没有 ?v= 缓存戳"
        stamp = m.group(1)
        assert re.fullmatch(r"\d{8}[a-z]", stamp), \
            f"{asset} 缓存戳格式非法：{stamp!r}（应为 8位日期+小写字母，如 20261218a）"
