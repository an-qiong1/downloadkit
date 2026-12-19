"""P1-4 回归：设置页备注治理

2026-09-27 两件事：

  1. **徽标统一** —— 原来 8 处「立即生效 / 需重启 / 下次启动生效」全是
     各写各的内联 style（字号、颜色、margin 都不一致），收成一种
     `.eff` 药丸样式 + 三个语义修饰类。
  2. **长文迁出** —— Cookie 那张 20 行的说明卡、扫码登录的说明卡整体搬进
     解答页，设置页只留一句话 + `data-help` 内链。

这里要防的是两件事回潮：有人再往设置页塞内联徽标，或者把长文复制回来
（重复内容日后必然改漏一边，解答页刚建好就会跟设置页打架）。
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

HTML = (STATIC / "index.html").read_text(encoding="utf-8")

SETTINGS = HTML.split('id="panel-settings"')[1].split('id="panel-help"')[0]
HELP = HTML.split('id="panel-help"')[1].split("<!-- Toast容器 -->")[0]

# 2026-12-19：eff-live「立即生效」误导（其实要点保存）、eff-next 早已不用 → 移除；
# 新增 eff-save「保存后生效」。eff-restart「需重启」保留（文件重名策略/日志级别确实要重启）。
BADGE_KINDS = {"eff-save", "eff-restart"}


# ---------------- 徽标 ----------------

def test_badges_all_use_one_class():
    """设置页的生效提示必须全是 .eff，且只有三种语义"""
    badges = re.findall(r'<span class="(eff[^"]*)">([^<]+)</span>', SETTINGS)
    assert badges, "设置页一个徽标都没有？那说明被误删了"

    for cls, text in badges:
        kinds = set(cls.split()) - {"eff"}
        assert kinds <= BADGE_KINDS, f"徽标 {text} 用了未定义的修饰类 {cls}"

    texts = {t for _, t in badges}
    assert texts <= {"保存后生效", "需重启", "立即生效", "下次启动生效"}, f"出现新徽标文案：{texts}"

    # 2026-12-19：下载目录/最大并发/历史记录条数改「保存后生效」(eff-save)，
    # 文件重名策略/日志级别仍是「需重启」(eff-restart)。托盘「下次启动生效」收在 data-tip。
    present = {t for _, t in badges}
    assert present == {"保存后生效", "需重启"}, present
    assert "下次启动生效" in SETTINGS, "托盘的「下次启动生效」提示丢了"


def test_no_inline_badge_style_left():
    """旧的内联徽标样式一个都不能留（字号 11px + margin-left 8px 是它的指纹）"""
    assert 'font-size:11px;color:var(--success);margin-left:8px' not in HTML, \
        "还有内联的「立即生效」徽标"
    assert 'font-size:11px;color:var(--warning);margin-left:8px' not in HTML, \
        "还有内联的「需重启」徽标"
    assert 'color:var(--warning)">下次启动生效</span>' not in HTML, \
        "还有内联的「下次启动生效」徽标"


def test_badge_css_exists():
    """样式类得真的在 CSS 里，否则徽标退化成裸文本"""
    css = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
    assert ".eff {" in css, "main.css 缺 .eff"
    for kind in BADGE_KINDS:
        assert f".{kind}" in css, f"main.css 缺 .{kind}"


# ---------------- 长文迁出 ----------------

def test_cookie_docs_are_gone_entirely():
    """Cookie 手动配置的长文整段删除（2026-10-19）

    用户明确要求：登录统一走「登录并获取」，不再教人 F12 导 Cookie。
    这里钉「两边都没有」，防止有人从历史版本里把长文又贴回来。
    """
    for marker in ("# Netscape HTTP Cookie File", "任选一种",
                   "Application</b> → <b>Cookies"):
        assert marker not in SETTINGS, f"设置页又出现了 Cookie 长文：{marker}"
        assert marker not in HELP, f"解答页又出现了 Cookie 长文：{marker}"


def test_login_guidance_is_short_and_points_to_settings():
    """登录说明只保留一句短说明 + 解答页指引

    2026-10-19：抖音与 B站 登录合并成一个「平台登录」块，两行并排。
    2026-12-07 三级菜单重构：块标题改成「平台账号」，整块挪进
    「账号登录」分类；说明文字仍按平台各自说明用途
    （抖音：需登录的作品 + 订阅；B站：1080P）。
    """
    assert "平台账号" in SETTINGS, "账号分类缺平台账号块标题"
    assert 'data-settings-view="account"' in SETTINGS, "账号登录分类没了"
    assert "抖音" in SETTINGS and "B站" in SETTINGS, "两个平台都要在登录块里露面"
    # 「哪些平台要登录」这节要把必须登录 / 可选登录说清楚
    assert "必须登录" in HELP and "可选登录" in HELP
    assert "1080P" in HELP, "B站要登录才能 1080P 这条不能丢"
    # 2026-12-08：网易云登录的两项收益（320k 音质 + 直接同步账号歌单）
    # 必须写在解答页 —— 用户最容易以为「登录没用」。
    assert "网易云" in HELP, "网易云登录说明没了"
    assert "320k" in HELP, "网易云登录提升 320k 这条不能丢"
    assert "netease_account_sync.py" in HELP, "同步账号歌单的命令入口不能丢"


def test_every_help_link_points_to_existing_anchor():
    """设置页每个 data-help 内链，解答页里都得有对应锚点（点了不能没反应）"""
    links = re.findall(r'class="help-link"\s+data-help="([^"]+)"', SETTINGS)
    assert len(links) >= 1, f"设置页应至少保留 1 个解答内链，实际 {links}"

    anchors = set(re.findall(r'<section class="help-block" id="([^"]+)"', HELP))
    for target in links:
        assert target in anchors, f"内链指向的 #{target} 在解答页不存在"



def test_help_js_binds_data_help():
    """内链的点击是 help.js 绑的，别在重构时被漏掉"""
    help_js = (STATIC / "js" / "help.js").read_text(encoding="utf-8")
    assert "[data-help]" in help_js, "help.js 没绑 [data-help]"
    assert "openHelp(el.dataset.help" in help_js, "help.js 没把锚点透传"
    css = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
    assert ".help-link" in css, "main.css 缺 .help-link 样式"
