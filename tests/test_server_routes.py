"""server.py 路由注册顺序回归测试

FastAPI / Starlette 按**注册顺序**匹配路径。带路径参数的路由
（`/api/subscriptions/{sec_uid}`）如果注册在静态子路由
（`/api/subscriptions/poller`）之前，静态路由会被参数先吃掉，
表现为接口返回 404 且错误文案是「没有订阅这个创作者」。

这个坑 2026-09-26 踩过一次：A5 的轮询接口加在文件末尾，
本地单元测试全绿（测的是 poller 模块本身），但真实请求 404。
所以专门留一条测试锁住顺序。
"""

import pytest

URL = "/api/subscriptions/poller"


def _first_match(method: str, url: str):
    """按 Starlette 的方式找第一个能匹配上这个 URL 的路由"""
    from server import app
    from downloadkit.routes import iter_routes

    for route in iter_routes(app):
        if getattr(route, "methods", None) and method not in route.methods:
            continue
        regex = getattr(route, "path_regex", None)
        if regex is None:
            continue
        if regex.match(url):
            return route
    return None


def test_get_poller_route_not_shadowed():
    route = _first_match("GET", URL)
    assert route is not None, "GET /api/subscriptions/poller 根本没注册"
    assert route.path == URL, (
        f"/poller 被 {route.path} 先匹配掉了：静态子路由必须注册在"
        f"参数化路由 /api/subscriptions/{{sec_uid}} 之前"
    )


def test_post_poller_route_not_shadowed():
    route = _first_match("POST", URL)
    assert route is not None, "POST /api/subscriptions/poller 根本没注册"
    assert route.path == URL, (
        f"/poller POST 被 {route.path} 先匹配掉了"
    )


def test_param_route_still_works_for_real_sec_uid():
    """修顺序别修过头：正常的创作者详情路由必须还能匹配"""
    sec = "MS4wLjABAAAA9jVXMI9P5Gye45GdF88OIr1Frk2Gf1q7PS416m3PxGo"
    route = _first_match("GET", f"/api/subscriptions/{sec}")
    assert route is not None
    assert route.path == "/api/subscriptions/{sec_uid}"


def test_check_all_route_not_shadowed():
    """/check-all 和 /{sec}/check 分段数不同，不该互相吃"""
    route = _first_match("POST", "/api/subscriptions/check-all")
    assert route is not None
    assert route.path == "/api/subscriptions/check-all"


# ----------------------------------------------------------------------
# R4 agent 路由不被静态挂载吞掉（2026-12-03 真机踩坑）
# ----------------------------------------------------------------------
# FastAPI/Starlette 的 Mount("/", StaticFiles(html=True)) 是 catch-all，
# 按注册顺序匹配。若挂在 agent 路由之前（曾在 3193 行），会把
# POST /api/agent/download 等全部吸进静态兜底：GET→404、POST→405
# （且无 Allow 头——这正是当初表象）。老接口正常是因为注册在 mount 前。
# 这次已把 mount 挪到全部 API 路由之后，用下面三条测试钉死顺序。

AGENT_DL = "/api/agent/download"
AGENT_STATUS = "/api/agent/tasks/agent_test_123"
AGENT_CANCEL = "/api/agent/tasks/agent_test_123/cancel"


def _first_route(method: str, url: str):
    from server import app
    from downloadkit.routes import iter_routes

    for route in iter_routes(app):
        methods = getattr(route, "methods", None)
        if methods is not None and method not in methods:
            continue
        regex = getattr(route, "path_regex", None)
        if regex is None:
            continue
        if regex.match(url):
            return route
    return None


def test_agent_download_route_not_shadowed_by_static_mount():
    route = _first_route("POST", AGENT_DL)
    assert route is not None, "POST /api/agent/download 根本没注册"
    assert route.path == AGENT_DL, (
        f"/api/agent/download 被 {route.path} 先匹配掉了："
        f"StaticFiles(html=True) 挂载 '/' 是 catch-all，必须注册在所有 API 路由之后"
    )


def test_agent_status_get_route_not_shadowed():
    route = _first_route("GET", AGENT_STATUS)
    assert route is not None, "GET /api/agent/tasks/{task_id} 根本没注册"
    assert route.path == "/api/agent/tasks/{task_id}", (
        f"status 路由被 {route.path} 先匹配掉了"
    )


def test_agent_cancel_post_route_not_shadowed():
    route = _first_route("POST", AGENT_CANCEL)
    assert route is not None, "POST /api/agent/tasks/{task_id}/cancel 根本没注册"
    assert route.path == "/api/agent/tasks/{task_id}/cancel", (
        f"cancel 路由被 {route.path} 先匹配掉了"
    )


def test_static_mount_is_last():
    """静态兜底必须注册在所有 API 路由之后（最后一个挂载点）"""
    from server import app

    mounts = [r for r in app.routes if type(r).__name__ == "Mount"]
    # app.routes 末尾是 mount 且没有 API 路由注册在它之后
    mount_idx = {id(r): i for i, r in enumerate(app.routes)}
    last_api_idx = max(
        (i for i, r in enumerate(app.routes)
         if type(r).__name__ == "APIRoute" and getattr(r, "path", "").startswith("/api")),
        default=-1,
    )
    for m in mounts:
        mi = mount_idx[id(m)]
        assert mi > last_api_idx, (
            f"Mount({m.path!r}) 在第 {mi} 位，而 /api 路由最晚在第 {last_api_idx} 位——"
            f"静态挂载必须先于所有 API 路由之后"
        )


PLUGIN_ROUTES = [
    ("GET", "/api/plugin/status"),
    ("POST", "/api/plugin/prepare"),
    ("POST", "/api/plugin/open-dir"),
    ("POST", "/api/plugin/open-extensions"),
]


def test_plugin_routes_not_shadowed_by_static_mount():
    """一键准备插件接口注册在静态兜底之前（否则 POST 会被 Mount 吞成 405）。"""
    for method, url in PLUGIN_ROUTES:
        route = _first_route(method, url)
        assert route is not None, f"{method} {url} 根本没注册"
        assert route.path == url, f"{url} 被 {route.path} 先匹配掉了"
