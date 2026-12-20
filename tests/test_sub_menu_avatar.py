"""订阅卡片两处修复的回归钉（2026-12-07 打包后复检轮）

1. 下载范围下拉 → MD3 menu select
   原生 select 在 WebView2 里展开是系统菜单（字体/配色/圆角全不跟随主题），
   用户点名「下拉选项还是没适配 MD3」。解法与 chip/stepper 同口径：
   select 留 DOM 当数据源，MD3 trigger + menu-list 浮层接管视觉。
   防回潮断言：buildMenu 存在、renderList 挂载它、CSS 有菜单浮层、
   外部关闭是全局单次绑定（每次 render 再 document.addEventListener
   就是监听器泄漏——修过一次，别改回去）。

2. 抖音真实头像 → sec_uid 锚定 + CDN 特征过滤
   旧逻辑「全局 DFS 任何 avatar 键」会抓到奥运活动装饰图
   （bytednsdoc 域 bg.png），比首字回退还误导。
   防回潮断言：抓取 JS 里有 sec_uid 锚定、bytednsdoc 排除、
   不再存在旧的全局 avatar DFS。
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"

JS = (STATIC / "js" / "subscriptions.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
BROWSER = (ROOT / "downloadkit" / "douyin_browser" / "_browser.py").read_text(encoding="utf-8")


def test_scope_select_enhanced_to_md3_menu():
    """下载范围走 buildMenu；原生 select 只当数据源"""
    assert "function buildMenu(sel)" in JS
    assert "enhance-host is-menu" in JS
    assert "menu-trigger" in JS and "menu-list" in JS and "menu-option" in JS
    # renderList 里挂载（动态卡片每次重渲染都要挂）
    assert "select.sub-scope" in JS, "renderList 不再增强下载范围下拉"
    assert "enhanceOne(s, 'menu')" in JS

    # CSS：浮层必须走 MD3 token（菜单背景/圆角/阴影），不能裸色值
    assert ".menu-list" in CSS
    block = CSS[CSS.index(".menu-list {"):]
    block = block[:block.index("}")]
    assert "var(--md-surface-container-high)" in block
    assert "var(--md-shape-sm)" in block
    assert "var(--md-elevation-2)" in block

    # 本轮改动必须已 bump 到 index.html 缓存版本。
    # 断言「版本 >= 本轮」而不是写死等值：写死会让后续正常 bump 误报
    # （2026-12-08 加酷狗/账号歌单区 bump 到 20261208a 就假失败过一次）。
    # 版本号格式 YYYYMMDD+字母，字典序即时间序。
    def _ver(path: str) -> str:
        marker = f'{path}?v='
        i = HTML.index(marker)
        return HTML[i + len(marker): i + len(marker) + 9]

    assert _ver("js/subscriptions.js") >= "20261207b", "subscriptions.js 缓存版本被回退了"
    assert _ver("css/main.css") >= "20261207b", "main.css 缓存版本被回退了"


def test_menu_close_handlers_bound_once():
    """外部关闭（点别处/Esc/滚动）全局只绑一次

    buildMenu 每张卡片每次 renderList 都会跑；若内部再
    document.addEventListener，监听器随刷新次数线性增长（已修过一次）。
    """
    body = JS[JS.index("function buildMenu"):]
    body = body[:body.index("function enhanceOne")]
    assert "document.addEventListener" not in body, \
        "buildMenu 内部又给 document 绑监听器了（会泄漏）"
    assert "ensureMenuDoc()" in body
    assert JS.count("var _menuDocBound = false;") == 1


def test_avatar_extract_anchored_and_filtered():
    """头像抓取：锚定当前用户 sec_uid + 排除官方静态资源域

    实测教训：全局 DFS avatar 键抓到过 olympics_2024/bg.png（活动背景图），
    用户看到「这根本不是本人照片」。
    """
    i = BROWSER.index("_extract_creator_meta")
    blk = BROWSER[i:BROWSER.index("return data.get", i)]
    assert "sec_uid === sec || o.secUid === sec" in blk, "丢了 sec_uid 锚定"
    assert "bytednsdoc" in blk, "丢了官方静态资源域排除（会误抓活动图）"
    assert "douyinpic" in blk, "丢了抖音图片 CDN 特征"
    assert "digAvatar" not in blk, "旧的无锚定全局 DFS 又回来了"


def test_subscription_load_is_navigation_target_and_stale_safe():
    """点导航图标/文字均触发订阅刷新，较早失败不能抹掉成功结果。"""
    assert ".nav-item[data-tab=\"subscriptions\"]" in JS
    assert "item.addEventListener('click', function ()" in JS
    assert JS.count("if (seq !== refreshSeq) return;") >= 2
    refresh = JS[JS.index("function refresh()"):JS.index("// ---------- 动作 ----------")]
    assert "renderList([])" not in refresh
    assert "读取订阅列表失败" in refresh
