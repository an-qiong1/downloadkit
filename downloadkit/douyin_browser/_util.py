"""抖音浏览器后端：工具函数、常量与短链缓存（原 douyin_browser.py 前半）。"""

import asyncio
import base64
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ..logger import get_logger

logger = get_logger("douyin_browser")


def playwright_importable() -> bool:
    """playwright Python 包是否可导入（浏览器驱动是否就位）。"""
    try:
        from playwright.async_api import async_playwright  # noqa: F401
        return True
    except Exception:
        return False


def check_browser_available() -> tuple[bool, str]:
    """预检抖音浏览器后端能否启动（不真启动，避免卡顿）。

    抖音靠真实 Chromium：系统 Edge 优先，Playwright 自带 Chromium 兜底。
    朋友机器若两者都没有，抖音会连续失败→熔断，但头几次仍要卡十几秒才报错。
    本函数快速探测两者是否就位，让前端能立刻给出"缺浏览器内核"的提示。

    Returns:
        (available, detail): available=True 时 detail="edge"/"chromium"；
        available=False 时 detail=缺什么 + 怎么装。
    """
    import os, glob

    # 0) 先确认 playwright Python 包可导入 —— 只有浏览器内核、没有驱动包
    # 照样起不来（_browser.start() 会抛「缺少 playwright 依赖」）。此前本函数
    # 只看 Edge/Chromium 二进制，前端据此显示「引擎正常」，实际订阅检查报缺
    # 依赖，正是用户遇到的假阴性。
    if not playwright_importable():
        return False, (
            "缺少 playwright 依赖包。请在项目目录执行 "
            "pip install -e \".[browser]\" 后重启；"
            "打包版请更新到内置 playwright 的最新版本。"
        )

    # 1) 系统 Edge（Playwright channel="msedge" 在 win32 找的就是这几个位置）
    for env in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            cand = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if cand.is_file():
                return True, "edge"

    # 2) Playwright 自带 Chromium（缓存 %LOCALAPPDATA%\\ms-playwright\\chromium-*）
    local = os.environ.get("LOCALAPPDATA")
    if local:
        for d in glob.glob(str(Path(local) / "ms-playwright" / "chromium-*")):
            if (Path(d) / "chrome-win" / "chrome.exe").is_file():
                return True, "chromium"

    return False, (
        "未找到 Microsoft Edge 或 Playwright Chromium。"
        "Windows 一般自带 Edge；若被卸载请重装 Microsoft Edge，"
        "或在命令行执行 playwright install chromium。"
    )


# 作品链接中的 aweme_id
# 2026-12-16 修复：抖音图文/实况类作品主页链接是 /note/{id} 或 /slides/{id}，
# 不是 /video/{id}。旧正则只认 /video/，导致订阅主页抓取时图文/实况新作品
# 整条漏掉 —— 用户实测订阅的博主发了实况作品却始终「检测不到新作品」。
# 三类路径 ID 同为纯数字，统一用 group(1) 提取，调用处无需改。
VIDEO_ID_RE = re.compile(r"/(?:video|note|slides)/(\d+)")

# 只取「该创作者自己的作品网格」里的链接。
#
# 为什么不能用裸的 'a[href*="/video/"]'：抖音创作者主页上除了作品
# 网格，页脚还有全站推荐位（8 条，带 ?source=Baiduspider 的 SEO 链接），
# 它们也是 /video/ 结构，混进来会：
#   1. 把别人的视频当成该创作者的作品下载（实测下错过作者
#      「别想我没必要」的视频，而任务标题写的却是「笔吧评测室」）
#   2. 页脚推荐每次加载都变，导致「新作品」判定反复漂移
#
# 实测 DOM 结构（2026-09-26）：
#   <div data-e2e="user-post-list">        ← 外层：该作者帖子列表
#     <ul data-e2e="scroll-list">           ← 作品网格
#       <li><a href="/video/xxx">
#   <footer data-e2e="page-footer">         ← 不在 user-post-list 里，被排除
#
# 两个选择器取并集：querySelectorAll 本身去重，且滚动列表（scroll-list）
# 位于帖子列表（user-post-list）内部，任一改名都还能工作。
# 2026-12-16：图文/实况作品走 /note/ 与 /slides/，一并纳入选择，
# 否则主页上的实况新作品在作品区就选不中（与 VIDEO_ID_RE 同步）。
POST_LINK_SELECTOR = (
    '[data-e2e="user-post-list"] a[href*="/video/"], '
    '[data-e2e="user-post-list"] a[href*="/note/"], '
    '[data-e2e="user-post-list"] a[href*="/slides/"], '
    '[data-e2e="scroll-list"] a[href*="/video/"], '
    '[data-e2e="scroll-list"] a[href*="/note/"], '
    '[data-e2e="scroll-list"] a[href*="/slides/"]'
)

# 整页作品链接（含图文/实况），仅用于诊断「有多少被过滤掉了」
ANY_VIDEO_LINK_SELECTOR = (
    'a[href*="/video/"], a[href*="/note/"], a[href*="/slides/"]'
)


class RateLimited(Exception):
    """抖音触发风控（验证码中间页 / 安全验证 / 人机校验）。

    和「未登录」是两回事：未登录要引导用户扫码，风控要**停下来退避**，
    继续请求只会让风控更严。轮询调度器会据此指数退避，不硬刚。
    """


# 风控页的识别特征（页面标题或 URL 命中任一即判定）
# 抖音风控页标题实测为「验证码中间页」，跳转 URL 含 /captcha/
CAPTCHA_TITLE_MARKERS = ("验证码", "安全验证", "人机校验", "请完成验证")
CAPTCHA_URL_MARKERS = ("/captcha/", "verify.douyin", "/verify?")


def looks_like_captcha(title: str = "", url: str = "") -> bool:
    """判断当前页面是不是抖音的风控验证页。

    判不出来时返回 False（宁可漏判让上层按普通错误退避，
    也不要误判成风控而把正常请求停掉）。
    """
    t = (title or "").strip()
    u = (url or "").strip()
    if any(m in t for m in CAPTCHA_TITLE_MARKERS):
        return True
    return any(m in u for m in CAPTCHA_URL_MARKERS)

# 默认分块大小（实测 2MB/块 效果良好）
DEFAULT_CHUNK_SIZE = 2 * 1024 * 1024
# 小文件分块：短视频（<8MB）用更小的块，进度条才有中间点可显示
SMALL_FILE_CHUNK_SIZE = 256 * 1024
SMALL_FILE_THRESHOLD = 8 * 1024 * 1024


def chunk_size_for(total: int, default: int = DEFAULT_CHUNK_SIZE) -> int:
    """按文件总长选分块大小。

    大文件维持默认 2MB（请求数不变，避免风控）；<8MB 的小视频用 256KB，
    让 1MB 级的短视频也能分出 4~8 个进度点，进度条才不会只有 0/100。
    """
    if 0 < total <= SMALL_FILE_THRESHOLD:
        return SMALL_FILE_CHUNK_SIZE
    return default

# 短链解析结果缓存
# 抖音短链指向的内容不变，可长期缓存。
# 必要原因：v.douyin.com 限流很严（约 1 分钟放行 1~2 次），
# 订阅任务入库后不应重复请求短链域名。
_SHORT_URL_CACHE: dict[str, str] = {}

# 页面加载后的固定等待（毫秒）
PAGE_SETTLE_MS = 6000
STREAM_SETTLE_MS = 9000
SCROLL_SETTLE_MS = 1200

# 额外等待更高清晰度流出现的时间上限（毫秒）
STREAM_EXTRA_WAIT_MS = 12000

# 判定「已登录抖音」所需的 cookie 名。
# ⚠️ 只能当快速预筛，不能单独作为判定依据：
#    未登录访客抖音也会发一个「占位 sessionid」，
#    实测 4 个 cookie 全是同一个 32 位哈希值（e693e34d…），页面却没有用户信息。
#    早期版本只看 cookie 存在性，导致未登录被误判成已登录，
#    订阅功能会静默失效。最终判定见 DouyinBrowser.check_login_via_api()。
LOGIN_COOKIE_NAMES = ("sessionid", "sessionid_ss", "sid_tt", "sid_guard")

# 抖音首页（登录入口在页面右上角）
DOUYIN_HOME = "https://www.douyin.com/"

# 抖音自己的「当前登录用户」接口，未登录时返回 status_code=8 且 user 为空。
# 同源请求，浏览器会自动带上 cookie 与风控凭据。
LOGIN_PROBE_URL = (
    "https://www.douyin.com/aweme/v1/web/user/profile/self/"
    "?device_platform=webapp&aid=6383&channel=channel_pc_web"
)

_LOGIN_PROBE_JS = r"""
async ([url]) => {
    try {
        const r = await fetch(url, {
            method: 'GET',
            credentials: 'include',
            headers: {'accept': 'application/json'},
        });
        const t = await r.text();
        let j = null;
        try { j = JSON.parse(t); } catch (e) { /* 非 JSON */ }
        if (!j) {
            return {ok: false, err: '响应不是 JSON: ' + t.slice(0, 100)};
        }
        const u = j.user || j.user_info || (j.data && j.data.user);
        const logged = !!(u && (u.nickname || u.uid || u.sec_uid || u.unique_id));
        // msg 只描述「服务端说了什么」，不带「已登录/未登录」这类结论词。
        // 结论由调用方自己拼（前端会显示成「已登录：xxx」），
        // 早先这里带了「已登录: 」前缀，界面上就出现
        // 「已登录：已登录: 安琼」这种重复文案。
        if (logged) {
            // 与其他平台统一：只报「昵称」，不再把 uid 数字拼进状态栏。
            // 没有昵称时回落到 unique_id（抖音号），都没有就显示「已登录账号」。
            return {ok: true, logged_in: true,
                    msg: u.nickname || u.unique_id || '已登录账号'};
        }
        return {ok: true, logged_in: false,
                msg: '抖音返回 status_code=' + j.status_code + '（未登录）'};
    } catch (e) {
        return {ok: false, err: String(e)};
    }
}
"""
