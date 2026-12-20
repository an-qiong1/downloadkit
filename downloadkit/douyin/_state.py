"""douyin 包的共享可变状态（浏览器实例/熔断、最近解析结果、登录流程状态）。

所有子模块统一 `from . import _state` 后以 `_state.名字` 读写；
包 `downloadkit.douyin` 通过模块级 __getattr__/__setattr__ 代理这些名字，
因此外部 `douyin._browser_instance = ...` 之类的赋值/读取与旧单文件模块一致。
"""
import asyncio
from typing import Optional

_browser_instance = None      # 全局共享的 DouyinBrowser（避免重复启动 Chromium）
_browser_lock = None         # 保护 _browser_instance 的创建
_browser_disabled = False    # 熔断标记：浏览器后端连续失败后不再重试
_browser_fail_count = 0      # 连续失败计数（成功即清零）
_BROWSER_FAIL_THRESHOLD = 3  # 连续失败这么多次后熔断，避免每次解析都卡在浏览器启动上
# 熔断后隔多久放一次半开探测请求（单调钟计时，不受系统时间调整影响）
_BROWSER_HALF_OPEN_INTERVAL = 10 * 60
_browser_disabled_at = 0.0   # 熔断触发时刻（monotonic）；0 表示未熔断
_browser_probe_inflight = False  # 半开探测进行中，防止并发请求重复试探

_last_parse_result = {}  # 调试用：记录最近一次解析结果

LOGIN_IDLE = "idle"            # 未开始
LOGIN_WAITING = "waiting"      # 已开窗口，等用户扫码
LOGIN_SUCCESS = "success"      # 登录成功
LOGIN_FAILED = "failed"        # 出错（含用户把窗口关了）
LOGIN_TIMEOUT = "timeout"      # 超时未扫码
LOGIN_CANCELLED = "cancelled"  # 用户主动取消

_login_state: dict = {
    "status": LOGIN_IDLE,
    "message": "",
    # started_at 是 time.time()（墙钟），只用来给前端显示「已用多少秒」
    # started_mono 是 time.monotonic()（单调钟），记录流程启动时刻
    # scan_deadline_mono 是「扫码截止时刻」，窗口就绪后才写入 ——
    #   timeout 承诺的是留给用户扫码的时间，不该被浏览器冷启动吃掉。
    # 墙钟/单调钟不能混用：早先拿墙钟去和单调钟比，算出 17 亿秒，
    # 结果超时永不触发，登录窗口一直挂着，把后续所有登录请求都堵死。
    "started_at": 0.0,
    "started_mono": 0.0,
    "scan_deadline_mono": 0.0,
    "elapsed": 0,
}
_login_task: Optional[asyncio.Task] = None
