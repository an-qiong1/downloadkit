"""抖音扫码登录：已登录时不该走「弹窗 → 秒关」的流程

实测踩到（2026-10-19）：用户已经是登录态，点设置页的「扫码登录」，
浏览器窗口刚打开、`check_login_via_api()` 第一次轮询就返回 logged=True，
于是窗口立刻被关掉 —— 用户看到的是「闪一下就没了，也没让我扫」，
第一反应是"登录坏了、窗口弹不出来"。

修法是在 `douyin_start_login()` 里先探一次登录态，已登录就直接返回
`already_logged`，不启动有头窗口。前端据此显示「当前已登录」，
并提示换账号要先退出。

这些是行为契约，用源码级断言钉住：真正跑一遍要启动 Chromium +
有真实抖音登录态，不适合放进单测。
"""

import re
from pathlib import Path

from tests._pkg_src import package_source
from downloadkit import douyin as _douyin_pkg

ROOT = Path(__file__).resolve().parent.parent
DOUYIN = package_source(_douyin_pkg)
JS = (ROOT / "downloadkit" / "static" / "js" / "douyin-login.js").read_text(encoding="utf-8")
# douyin 登录路由已拆到 downloadkit/routes/login.py
SERVER = (ROOT / "downloadkit" / "routes" / "login.py").read_text(encoding="utf-8")


def _start_login_body() -> str:
    """取出 douyin_start_login 的函数体（到下一个顶层 def 为止）"""
    m = re.search(
        r"async def douyin_start_login\(.*?\n(.*?)(?=\nasync def |\ndef )",
        DOUYIN, re.S,
    )
    assert m, "找不到 douyin_start_login"
    return m.group(1)


def _start_login_code() -> str:
    """函数体去掉注释后的代码（注释里也会提到 already_logged，会干扰断言）"""
    body = _start_login_body()
    return re.sub(r"#[^\n]*", "", body)


def test_already_logged_short_circuits_before_launching_window():
    body = _start_login_code()
    assert "already_logged" in body, "已登录时没有短路返回 already_logged"

    # 短路必须发生在「创建有头窗口」之前 —— 顺序反了就白改
    probe_pos = body.find("already_logged")
    create_pos = body.find("_run_login")
    assert probe_pos != -1 and create_pos != -1
    assert probe_pos < create_pos, "已登录判断跑在启动登录流程之后，窗口照样会闪"


def test_probe_comes_after_busy_and_poller_guards():
    """已登录探测必须在 busy / poller 两道检查**之后**

    探测本身要在 pages[0] 上导航/发请求，而订阅下载（_download_once）
    与登录探测共用 pages[0]。放在保护之前的话，「下载中/轮询中点扫码
    登录」会先碰一把浏览器再去被拒绝 —— 探测白做还可能干扰在跑的任务。
    2026-10-20 审核时发现初版把 probe 放在了最前面，此测试钉住正确顺序。
    """
    body = _start_login_code()
    positions = []
    for needle in ("_active_download_count()", "poller.is_round_running()",
                   "douyin_login_status()"):
        # 找**最后一次**出现：probe 之后还有复查（见下一个测试），
        # 复查里的 poller 检查在 probe 之后是应该的；这里要断言的是
        # **第一次** busy/poller 检查在 probe 之前。
        pos = body.find(needle)
        assert pos != -1, f"缺 {needle}"
        positions.append(pos)
    busy_pos, poller_pos, probe_pos = positions
    assert busy_pos < probe_pos, "探测跑在 busy 检查之前，下载中会被碰浏览器"
    assert poller_pos < probe_pos, "探测跑在 poller 检查之前，订阅轮询中会被碰浏览器"


def test_recheck_after_probe_closes_race_window():
    """probe 是 await，必须在 probe 之后复查 busy/poller（关掉竞态窗口）

    probe 耗时 0.1~2s，这期间订阅轮询可能恰好醒来开跑、或来了新下载。
    不复查的话，登录流程会在轮询正在抓主页时 close_browser()，直接
    掐断它。复查与 _login_state.update 之间无 await，原子性成立。
    """
    body = _start_login_code()
    probe_pos = body.find("douyin_login_status()")
    update_pos = body.find("_login_state.update(")
    assert probe_pos != -1 and update_pos != -1
    after_probe = body[probe_pos:update_pos]

    # 三项复查都要在 probe 之后、置状态之前
    assert "is_login_running()" in after_probe, "probe 后没复查登录流程"
    assert "_active_download_count()" in after_probe, "probe 后没复查下载任务"
    assert "poller.is_round_running()" in after_probe, "probe 后没复查订阅轮询"

    # 复查与置状态之间必须是同步的（不能有 await），否则原子性又被打破
    last_recheck = max(
        after_probe.rfind("is_login_running()"),
        after_probe.rfind("_active_download_count()"),
        after_probe.rfind("poller.is_round_running()"),
    )
    between = after_probe[last_recheck:]
    assert "await" not in between, \
        "复查与置状态之间出现了 await，竞态窗口又开了"


def test_poller_marks_running_without_await_after_lock():
    """轮询侧「拿锁 → 置 running」之间必须是同步的

    登录侧靠「复查 poller.is_round_running() → 置登录状态」的同步段
    防穿插；对称地，轮询侧 acquire 锁后到 _state['running']=True
    之间也不能有 await，否则两边各让一次事件循环就可能互相穿过。
    """
    poller_src = (ROOT / "downloadkit" / "poller.py").read_text(encoding="utf-8")
    body = poller_src.split("async with round_lock:")[1]
    running_pos = body.find('_state["running"] = True')
    assert running_pos != -1, "轮询没置 running 标志"
    segment = body[:running_pos]
    assert "await" not in segment, \
        "拿锁到置 running 之间有 await，登录侧的原子性检查会被穿过"


def test_already_logged_probe_is_failure_tolerant():
    """探测登录态失败不能阻断登录 —— 可能正是登录态坏了才要重扫"""
    body = _start_login_code()
    # 探测调用必须包在 try 里，且同一 try 有 except 兜底
    probe_call = body.find("await douyin_login_status()")
    assert probe_call != -1, "找不到登录态探测调用"
    before = body[:probe_call]
    assert before.rfind("try:") > before.rfind("await"), \
        "探测调用不在 try 块里，探测一抖整个登录就废了"
    # 该 try 必须有 except Exception 兜底（不能只捕获特定异常）
    tail = body[probe_call:]
    assert re.search(r"except Exception", tail), "探测失败没有兜底"


def test_already_logged_is_ok_not_409():
    """already_logged 是「无需再登录」不是拒绝，不能被当成 409 抛给前端"""
    # server.py 只在 ok=False 时转 409
    assert re.search(r'if not result\.get\("ok"\):\s*\n\s*return JSONResponse\(status_code=409',
                     SERVER), "409 判定条件变了"
    body = _start_login_code()
    idx = body.find('probe.get("logged_in")')
    assert idx != -1, "找不到已登录分支"
    seg = body[idx:idx + 400]
    assert '"ok": True' in seg or "'ok': True" in seg, \
        "already_logged 分支没带 ok=True，会被当成拒绝"


# ---------------- 前端 ----------------

def test_frontend_handles_already_logged():
    assert "already_logged" in JS, "前端没处理 already_logged，会走「无法开始登录」分支"
    seg = JS[JS.find("already_logged"):JS.find("already_logged") + 600]
    assert "setButtons('logged')" in seg, "已登录分支没切到 logged 态"
    assert "退出登录" in seg, "没告诉用户换账号要先退出"


def test_polling_shows_logged_when_flow_still_running():
    """登录成功但流程还在收尾时，不该继续显示「等待扫码…」

    _run_login 在判定成功后要关有头窗口、重拉无头实例（约 2-3 秒），
    这段 login_running 还是 true。原先前端只看 login_running，
    于是用户已经登上了、界面还在转「等待扫码」。
    """
    poll_body = JS.split("function poll()")[1].split("function renderIdle")[0]
    # login_running 分支里要有 logged_in 的二次判断
    running_branch = poll_body.split("if (d.login_running)")[1]
    assert "d.logged_in" in running_branch.split("return")[0], \
        "轮询没在 login_running 里检查 logged_in"


# ---------------- 计时口径 ----------------

def test_scan_deadline_starts_after_window_is_ready():
    """timeout 承诺的是「留给扫码的时间」，不能从流程启动就开始扣

    打包版实测：关无头实例 + 冷启动 Chromium + 打开抖音首页要 3~9 秒。
    早先 deadline = started_mono + timeout，于是窗口刚显示出来就只剩
    一两秒，用户会认为「点了没反应就超时了」。
    正确口径：scan_deadline 在 open_login_page() 之后才算。
    """
    run_body = DOUYIN.split("async def _run_login")[1].split("\nasync def ")[0]
    run_code = re.sub(r"#[^\n]*", "", run_body)

    assert "scan_deadline = time.monotonic() + timeout" in run_code, \
        "没有独立的扫码截止时刻"
    # 顺序：打开登录页 → 才算 deadline
    open_pos = run_code.find("open_login_page()")
    deadline_pos = run_code.find("scan_deadline = time.monotonic()")
    assert open_pos != -1 and deadline_pos != -1
    assert open_pos < deadline_pos, "扫码计时在窗口就绪前就开始了，timeout 会被启动吃掉"

    # 老写法（从流程启动时刻算）必须彻底消失
    assert "started_mono\"] + timeout" not in run_code, \
        "还有从流程启动时刻算 deadline 的旧代码"


def test_scan_deadline_is_not_leaked_to_frontend():
    """scan_deadline_mono 是内部计时量，不该塞进状态快照"""
    snap = DOUYIN.split("def _login_snapshot")[1].split("\ndef ")[0]
    assert "scan_deadline_mono" in snap, \
        "快照没过滤 scan_deadline_mono，前端会多收到一个无意义的浮点数"


# ---------------- 扫码成功后自动重试订阅 ----------------

def test_split_package_imports_poller_from_parent():
    """douyin 拆成包后 poller 在上一级；from . import poller 会直接 ImportError"""
    assert "from . import poller" not in DOUYIN, \
        "残留拆包前的相对导入，点扫码登录会 ImportError"
    assert "from .. import poller" in DOUYIN


def _run_login_code() -> str:
    body = DOUYIN.split("async def _run_login")[1].split("\nasync def ")[0]
    return re.sub(r"#[^\n]*", "", body)


def test_login_success_notifies_poller_to_retry():
    """登录成功后通知 poller：清失效标记并自动补跑一轮"""
    helper = DOUYIN.split("def _notify_login_restored")[1].split("\nasync def ")[0]
    assert "from .. import poller" in helper, "通知函数没引用上一级的 poller"
    assert "poller.on_login_success()" in helper
    assert "except Exception" in helper, "通知失败必须兜底，不能把登录改判失败"

    code = _run_login_code()
    assert code.count("_notify_login_restored()") == 1, \
        "登录成功通知必须且只能在成功分支出现一次"
    success_pos = code.find("status=_state.LOGIN_SUCCESS")
    notify_pos = code.find("_notify_login_restored()")
    assert success_pos != -1 and notify_pos != -1
    assert success_pos < notify_pos, "通知没放在登录成功状态更新之后"
    ret_pos = code.find("return", success_pos)
    assert notify_pos < ret_pos, "通知放在 return 之后，永远执行不到"


def test_already_logged_also_notifies_poller_to_retry():
    """已是登录态时也顺带清失效标记：否则扫不了码、预警又一直挂着"""
    body = _start_login_code()
    idx = body.find('probe.get("logged_in")')
    assert idx != -1
    seg = body[idx:idx + 400]
    assert "_notify_login_restored()" in seg, \
        "already_logged 分支没通知 poller，失效标记会卡住"
