"""DownloadKit 服务端路由模块（从 server.py 按域拆分）。

每个子模块导出一个 ``APIRouter``，``server.py`` 用 ``include_router`` 挂载，
并 re-export 路由函数与请求模型，保持向后兼容——测试与外部引用
``server.api_xxx`` / ``server.XxxRequest`` 不中断。
"""


def iter_routes(app_or_router):
    """递归展开路由表，兼容 fastapi>=0.141 的 ``_IncludedRouter`` 延迟展开。

    fastapi 0.141 起 ``include_router`` 不再立即展开，``app.routes`` 里会出现
    ``_IncludedRouter`` 包装对象（无 ``path`` / ``path_regex``）。本辅助递归
    展开其 ``original_router.routes``，返回带 ``path`` / ``methods`` /
    ``path_regex`` 的实际路由，供路由存在性 / 遮蔽测试遍历。
    """
    routes = getattr(app_or_router, "routes", None)
    if not routes:
        return []
    out = []
    for r in routes:
        if type(r).__name__ == "_IncludedRouter":
            out.extend(iter_routes(getattr(r, "original_router", None)))
        else:
            out.append(r)
    return out
