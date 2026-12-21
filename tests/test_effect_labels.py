"""2026-12-19 设置项生效方式徽标文案修正的静态钉死。

问题：下载目录/最大并发标「立即生效」(绿)，但实际要点保存才写盘；
历史记录条数标「需重启」，但后端保存时已调 update_max_records 热更新。
三处统一改为「保存后生效」(eff-save, 主色)。
文件重名策略/日志级别的「需重启」是对的，保留。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

HTML = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")


def _label(label_text):
    """取某个设置项 label 那一行的 HTML"""
    i = HTML.index(label_text)
    return HTML[i:HTML.index("</label>", i)]


def test_save_labels_correct():
    # 2026-12-21：历史记录条数高级项已从通用页删除（面向小白，用不上）
    for item in ("下载目录", "最大并发下载数"):
        row = _label(item)
        assert "eff-save" in row, f"{item} 没标「保存后生效」"
        assert "保存后生效" in row, f"{item} 文案不对"
        assert "立即生效" not in row and "需重启" not in row, f"{item} 还留着旧误导文案"


def test_restart_labels_kept():
    # 2026-12-21：日志级别高级项已删除，仅剩文件重名策略标「需重启」
    for item in ("文件重名策略",):
        row = _label(item)
        assert "eff-restart" in row and "需重启" in row, f"{item} 的「需重启」被误删"


def test_no_misleading_live_label():
    assert "立即生效" not in HTML, "还有「立即生效」误导文案"
    assert "eff-live" not in HTML, "eff-live 徽标还在用"


def test_eff_save_style_exists():
    assert ".eff-save" in CSS, "main.css 缺 .eff-save 样式"
