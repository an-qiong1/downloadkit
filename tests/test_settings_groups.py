"""设置页分组结构回归

历史：
  * 2026-09-27（P1-2）把设置页从一条流水账重排成 5 组卡片：
        下载 / 应用 / 网络 / 启动与后台 / 关于
  * 2026-10-19「开箱即用」改造：5 组收成 2 组 ——
        下载（首屏只留常用项 + 高级设置折叠） / 关于
  * 2026-10-19 二次收紧：抖音登录提到首屏（订阅和需登录作品都要它，
    藏折叠里等于找不到入口）；Cookie 输入框整段删除，只留 B站
    「登录并获取」；首屏固定为 5 项。

这类「把大段 HTML 拆开重组」的改动，最容易出的事故是：

  1. 块复制粘贴重复 —— 同一个 input 出现两次，id 撞车，浏览器按第一个算，
     表面上看不出来，保存时却可能读到旧的那个
  2. 块搬丢了 / 少包一层 div —— 设置页直接白屏或后半截控件全没反应
  3. 控件放错组 —— 「历史记录条数」跑到「下载」组里，用户找不着
  4. 折叠没包住 —— 本该收起的高级项还露在首屏，开箱即用就白改了

所以这里断言：组顺序、控件归属、控件确实在/不在高级折叠内、
id 全局唯一、整份 HTML 标签配平。
另外把版本号和 pyproject.toml 钉死，免得发版忘了同步关于页。
"""

import re
import tomllib
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

HTML = (STATIC / "index.html").read_text(encoding="utf-8")

GROUPS = ["下载", "关于"]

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


# ---------------- 组结构 ----------------

def _group_blocks() -> list:
    """按出现顺序取出每个 setting-group 的 <section>…</section> 原文"""
    blocks, pos = [], 0
    while True:
        i = HTML.find('<section class="setting-group">', pos)
        if i < 0:
            break
        j = HTML.index("</section>", i)
        blocks.append(HTML[i:j])
        pos = j
    return blocks


def _title(block: str) -> str:
    m = re.search(r'setting-group-title"><i[^>]*></i>([^<]+)</h4>', block)
    assert m, "有组卡片缺 setting-group-title"
    return m.group(1).strip()


def test_two_groups_in_order():
    """组收成 2 个，顺序固定：下载 → 关于"""
    assert [_title(b) for b in _group_blocks()] == GROUPS


def test_first_screen_only_has_the_five_essentials():
    """首屏（高级折叠之外）只允许那 5 项露面"""
    dl = [b for b in _group_blocks() if _title(b) == "下载"][0]
    adv_start = dl.index('class="adv"')
    before = dl[:adv_start]
    after = dl[adv_start:]

    for _id in FIRST_SCREEN:
        assert f'id="{_id}"' in before, f"#{_id} 该在首屏，却不在「高级设置」之前"

    # 反向：这些都得收进高级折叠，露在首屏就是没做到「能少就少」
    hidden = [
        "setting-download-dir-music", "setting-download-dir-video",
        "setting-download-dir-animated", "setting-download-dir-images",
        "setting-motion-photo-default", "setting-log-level",
        "setting-history-max-records", "setting-proxy-mode-system",
        "proxy-test-btn", "setting-close-to-tray",
    ]
    for _id in hidden:
        assert f'id="{_id}"' in after, f"#{_id} 没在高级折叠里"
        assert f'id="{_id}"' not in before, f"#{_id} 还露在首屏"


def test_both_logins_share_one_first_screen_block():
    """抖音 / B站 / 网易云 登录必须并排放在首屏同一块里

    三个都是「登录一次、期效内长期有效」的同一类操作，分开放（一个首屏、
    一个在高级折叠里）会让用户以为别的平台是次要功能、甚至找不到。
    这里钉住：三者都在 .login-inline 里，且这一块在高级折叠之外。
    """
    dl = [b for b in _group_blocks() if _title(b) == "下载"][0]
    adv_start = dl.index('class="adv"')
    before = dl[:adv_start]

    assert 'class="login-inline"' in before, "平台登录块不在首屏"
    block = before.split('class="login-inline"')[1]

    for _id in ("dy-login-btn", "bili-login-btn", "ne-login-btn"):
        assert f'id="{_id}"' in block, f"#{_id} 不在平台登录块里"

    # 三行都用同一个行容器，标签列宽才会对齐（网易云 2026-10-24 加入）
    assert block.count('class="login-row"') == 3, \
        "平台登录应是抖音 / B站 / 网易云 三行"

    # 高级折叠里不能再有 B站登录的副本（id 重复会让浏览器只认第一个）
    after = dl[adv_start:]
    for _id in ("bili-login-btn", "bili-logout-btn", "bili-login-status"):
        assert f'id="{_id}"' not in after, f"高级折叠里还有 #{_id} 的副本"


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
        "setting-motion-photo-default", "setting-log-level",
        "setting-history-max-records", "setting-proxy-mode-off",
        "setting-proxy-mode-system", "setting-proxy-mode-manual",
        "proxy-test-btn", "proxy-system-hint",
        "setting-proxy-global", "setting-proxy-youtube", "setting-proxy-douyin",
        "setting-proxy-bilibili", "setting-proxy-xiaohongshu",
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


def test_advanced_blocks_have_subtitles():
    """高级折叠里每个 .adv-block 都得有子标题，否则展开就是第二滩流水账

    2026-10-19：B站登录移到首屏与抖音并排后，高级折叠剩
    存放位置 / 下载行为 / 代理 / 启动行为 四块。
    """
    dl = [b for b in _group_blocks() if _title(b) == "下载"][0]
    adv = dl[dl.index('class="adv"'):]
    blocks = re.findall(r'<div class="adv-block">(.*?)</div>\s*(?=<div class="adv-block">|</details>)', adv, re.S)
    assert len(blocks) == 4, f"高级块数量异常：{len(blocks)}"
    for i, b in enumerate(blocks):
        assert 'class="setting-subtitle"' in b, f"第 {i + 1} 个高级块缺子标题"

    subs = re.findall(r'class="setting-subtitle">([^<]+)<', adv)
    for want in ("存放位置", "下载行为", "代理", "启动行为"):
        assert any(want in s for s in subs), f"高级块丢了「{want}」"
    # 平台登录已上首屏，折叠里不该再有 B站/Cookie 块
    assert not any("B站" in s or "Cookie" in s for s in subs), \
        "平台登录不该再留在高级折叠里"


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
