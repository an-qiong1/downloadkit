"""设置页分组结构回归

历史：
  * 2026-09-27（P1-2）把设置页从一条流水账重排成 5 组卡片：
        下载 / 应用 / 网络 / 启动与后台 / 关于
  * 2026-10-19「开箱即用」改造：5 组收成 2 组 ——
        下载（首屏只留常用项 + 高级设置折叠） / 关于
  * 2026-10-19 二次收紧：抖音登录提到首屏（订阅和需登录作品都要它，
    藏折叠里等于找不到入口）；Cookie 输入框整段删除，只留 B站
    「登录并获取」；首屏固定为 5 项。
  * 2026-12-07 三级菜单重构：左侧分类（通用/账号登录/网络代理/关于）
    切页，高级折叠取消；登录三件套整体挪进「账号登录」分类。
    本文件的「组」断言随之从 2 组卡片改成「通用页 4 组 + 4 个分类视图」。

这类「把大段 HTML 拆开重组」的改动，最容易出的事故是：

  1. 块复制粘贴重复 —— 同一个 input 出现两次，id 撞车，浏览器按第一个算，
     表面上看不出来，保存时却可能读到旧的那个
  2. 块搬丢了 / 少包一层 div —— 设置页直接白屏或后半截控件全没反应
  3. 控件放错组 —— 「历史记录条数」跑到「下载」组里，用户找不着
  4. 默认视图错乱 —— 打开设置落在错误分类，或某分类整个丢了

所以这里断言：分类顺序、组顺序、控件归属、id 全局唯一、
整份 HTML 标签配平。
另外把版本号和 pyproject.toml 钉死，免得发版忘了同步关于页。
"""

import re
import tomllib
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

HTML = (STATIC / "index.html").read_text(encoding="utf-8")

# 左侧分类（顺序固定）与「通用」页内的组卡片顺序
SECTIONS = ["general", "account", "proxy", "plugin", "about"]
# 2026-12-21 通用页重分类：删「下载行为 / 启动行为」，
# 实况照片并入「下载」，启动项拆成「启动与后台 / 智能捷径」，高级项（日志/历史）删除。
GENERAL_GROUPS = ["下载", "存放位置", "启动与后台", "智能捷径"]

# 首屏必须露出的项（开箱即用：不展开高级也能改完就走）
FIRST_SCREEN = [
    "setting-download-dir",      # 下载目录
    "setting-rename-strategy",   # 重名策略
    "setting-max-concurrent",    # 最大并发
    "setting-autostart",         # 开机自动启动
    "dy-login-btn",              # 抖音扫码登录
    "bili-login-btn",            # B站扫码登录（与抖音同一块，并排两行）
    "ne-login-btn",              # 网易云扫码登录（同一并排块内）
]


# ---------------- 分类视图结构 ----------------

def _view_block(name: str) -> str:
    """取出某个 data-settings-view 的 <section>…</section> 原文"""
    i = HTML.index(f'data-settings-view="{name}"')
    j = HTML.index("</section>", i)
    return HTML[i:j]


def _group_titles(view: str) -> list:
    """视图内按出现顺序的组卡片标题（h4.setting-group-title）"""
    return [t.strip() for t in re.findall(
        r'setting-group-title"><i[^>]*></i>([^<]+)</h4>', _view_block(view))]


def test_settings_sections_and_general_group_order():
    """四个分类齐全、顺序固定；「通用」页里四个组顺序固定"""
    sections = re.findall(r'data-settings-section="([a-z]+)"', HTML)
    assert sections == SECTIONS, sections
    assert _group_titles("general") == GENERAL_GROUPS, _group_titles("general")


def test_default_screen_is_general_only():
    """默认只露「通用」一屏（旧「首屏 5 项」契约在三级菜单下的等价物）

    防的是把所有设置又平铺回一屏：账号/代理/关于三个视图必须存在且
    默认不激活；常用项留在通用页，登录按钮不许混进来。
    """
    views = re.findall(
        r'<section class="settings-view([^"]*)" data-settings-view="([a-z]+)"', HTML)
    assert [n for _, n in views] == SECTIONS, views
    active = [n for cls, n in views if "is-active" in cls]
    assert active == ["general"], f"默认激活应只有通用，实际 {active}"

    general = _view_block("general")
    for _id in ("setting-download-dir", "setting-rename-strategy",
                "setting-max-concurrent", "setting-autostart"):
        assert f'id="{_id}"' in general, f"#{_id} 不在通用页"
    # 登录按钮在 account 分类，不许留在通用页
    for _id in ("dy-login-btn", "bili-login-btn", "ne-login-btn", "kg-login-btn"):
        assert f'id="{_id}"' not in general, f"#{_id} 还留在通用页"


def test_logins_all_live_in_account_section():
    """抖音 / B站 / 网易云 / 酷狗 必须都在「账号登录」分类的同一块里

    这些都是「登录一次、期内长期有效」的同一类操作，分开放会让用户
    以为别的平台是次要功能、甚至找不到。这里钉住：它们都在 account
    视图的 .login-row 里，且整份 HTML 无副本（id 撞车浏览器只认第一个）。

    行数用集合比对而不是写死数字：2026-12-08 加酷狗登录时，写死的 ==3
    直接把这条守卫打成误报。现在钉的是「每个 login-row 都对应一个已知
    平台按钮」，既能发现漏排，也不会因为正常新增平台而假失败。
    """
    account = _view_block("account")
    login_ids = ("dy-login-btn", "bili-login-btn", "ne-login-btn", "kg-login-btn")
    for _id in login_ids:
        assert f'id="{_id}"' in account, f"#{_id} 不在账号登录分类里"

    # 行数必须与已登记平台数一致，且都用同一个行容器（标签列宽才对齐）
    assert account.count('class="login-row"') == len(login_ids), \
        f"平台登录应为 {'/'.join(login_ids)} 对应的 {len(login_ids)} 行"

    for _id in ("dy-login-btn", "bili-login-btn", "bili-logout-btn",
                "bili-login-status", "kg-login-btn", "kg-logout-btn"):
        assert HTML.count(f'id="{_id}"') == 1, f"#{_id} 出现多次（副本没清干净）"


def test_bilibili_login_mirrors_douyin_ux():
    """B站登录与抖音同一套交互：扫码按钮 + 退出 + 刷新，无浏览器下拉

    2026-10-19：B站原先走「从系统浏览器读 Cookie」，Edge 的
    App-Bound 加密会让读取抛 "This operation requires admin"，
    用户登录了也读不到。改成和抖音一样的 Playwright 扫码窗口后，
    cookie 落在程序自己的 profile / 导出文件里。
    """
    for _id in ("bili-login-btn", "bili-logout-btn", "bili-login-refresh",
                "bili-login-status", "bili-login-box"):
        assert f'id="{_id}"' in HTML, f"#{_id} 不见了"

    # 旧的手动读 Cookie 交互必须清干净
    for gone in ("cookie-login-bilibili", "cookie-browser-bilibili",
                 "cookie-status-bilibili"):
        assert f'id="{gone}"' not in HTML, f"#{gone} 应该已经删掉了"

    js = (STATIC / "js" / "bilibili-login.js").read_text(encoding="utf-8")
    assert "/api/bilibili/login/start" in js
    assert "already_logged" in js, "B站登录没处理「已登录」短路"



def test_cookie_path_inputs_removed():
    """Cookie 文件路径输入框整段删除（登录统一走「登录并获取」）

    断言的是「不存在」，因为这两个 id 一旦回来，settings.js 里对应的
    读写逻辑也会被要求跟着回来 —— 而它正是我们想清掉的手动配置面。
    """
    for gone in ("setting-cookie-douyin", "setting-cookie-bilibili",
                 "cookie-load-douyin", "cookie-load-bilibili",
                 "cookie-browser-douyin"):
        assert f'id="{gone}"' not in HTML, f"#{gone} 应该已经删掉了"

    js = (STATIC / "js" / "settings.js").read_text(encoding="utf-8")
    # saveSettings 里不能再用 data.cookie = {...}：界面已经没有这两个
    # 输入框，读出来是空串，一保存就把「登录并获取」写进 config 的
    # cookie 路径抹掉。注释里解释这件事不算违规，只查真实赋值。
    assert not re.search(r"\bdata\.cookie\s*=", js), \
        "settings.js 还在提交 cookie 段（会抹掉登录态）"
    assert "setting-cookie-" not in js, "settings.js 还在读写 Cookie 输入框"



def test_nothing_got_dropped_when_collapsing():
    """收组时控件一个不能少（settings.js 全靠 id 读写，漏一个就抛）"""
    for _id in FIRST_SCREEN + [
        "setting-download-dir-music", "setting-download-dir-video",
        "setting-download-dir-animated", "setting-download-dir-images",
        "setting-motion-photo-default", "setting-proxy-mode-off",
        "setting-proxy-mode-system", "setting-proxy-mode-manual",
        "proxy-test-btn", "proxy-system-hint",
        "setting-proxy-global", "setting-proxy-youtube", "setting-proxy-x",
        "setting-proxy-douyin", "setting-proxy-bilibili", "setting-proxy-xiaohongshu",
        "bili-login-btn", "bili-logout-btn", "bili-login-refresh",
        "bili-login-status", "bili-login-box",
        "ne-login-btn", "ne-logout-btn", "ne-login-refresh",
        "ne-login-status", "ne-login-box",
        "dy-logout-btn", "dy-login-refresh", "dy-login-status",
        "dir-advanced", "settings-save", "settings-reset",
        "settings-export", "settings-import", "settings-import-file",
        "setting-version", "open-help",
    ]:
        assert f'id="{_id}"' in HTML, f"#{_id} 不见了"


def test_general_groups_have_titles():
    """「通用」页每个组卡片都得有子标题，否则展开就是第二滩流水账

    2026-12-07 三级菜单重构后，原高级折叠的四块（存放位置 / 下载行为 /
    启动行为 + 下载）平铺进「通用」页，代理整块搬去「网络代理」分类。
    """
    titles = _group_titles("general")
    assert len(titles) == len(GENERAL_GROUPS), titles
    for want in GENERAL_GROUPS:
        assert want in titles, f"通用页丢了「{want}」组"

    general = _view_block("general")
    # 登录 / Cookie 相关不许混进通用页（它们归「账号登录」分类）
    for gone in ("dy-login-btn", "bili-login-btn", "setting-cookie-"):
        assert gone not in general, f"通用页混进了 {gone}"


def test_summary_explains_how_effects_work():
    """组卡片标题只允许出现在组级；旧的 border-top 小标题不能再长回来"""
    body = HTML.split('id="panel-settings"')[1].split("<!-- 收藏歌单面板 -->")[0]
    assert 'font-weight:500;font-size:14px' not in body, "设置页还有旧小标题没清干净"


# ---------------- 唯一性与配平 ----------------

def test_all_ids_unique():
    """重组块最怕复制粘贴重复，id 撞车浏览器只认第一个"""
    ids = re.findall(r'\bid="([^"]+)"', HTML)
    dup = {i for i in ids if ids.count(i) > 1}
    assert not dup, f"重复 id：{sorted(dup)}"


class _Balance(HTMLParser):
    VOID = {"br", "img", "input", "meta", "link", "hr", "source", "area",
            "base", "col", "embed", "param", "track", "wbr", "!doctype"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.errs = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append((tag, self.getpos()[0]))

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack:
            self.errs.append(f"多余 </{tag}> 行 {self.getpos()[0]}")
            return
        open_tag, line = self.stack.pop()
        if open_tag != tag:
            self.errs.append(
                f"行 {self.getpos()[0]} </{tag}> 撞上行 {line} 的 <{open_tag}>"
            )


def test_whole_document_tags_balanced():
    """整份 HTML 必须严格配平

    历史包袱：这份文件长期少一个 `.content` 的 </div>，靠浏览器容错兜着，
    重组设置面板时才被 HTMLParser 露出来 —— 现在补上了，锁死别再丢。
    """
    p = _Balance()
    p.feed(HTML)
    assert not p.errs, "标签不配平：" + "; ".join(p.errs)
    assert not [t for t, _ in p.stack if t != "html"], f"有标签没闭合：{p.stack}"


# ---------------- 版本号 ----------------

def test_about_version_matches_pyproject():
    """关于页写死的版本号必须和 pyproject.toml 一致"""
    m = re.search(r'id="setting-version"[^>]*>([^<]+)<', HTML)
    assert m, "关于组缺 version 元素"
    shown = m.group(1).strip().lstrip("v")

    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    real = data["project"]["version"]
    assert shown == real, f"关于页显示 v{shown}，pyproject 是 {real}"
