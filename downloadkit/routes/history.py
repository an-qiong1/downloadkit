"""下载历史路由（/api/history/*）。

从 server.py 拆出：P5-7b 的下载历史端点。业务逻辑全在
``downloadkit.history.download_history``，这里只做 HTTP 层。

注意：``download_history`` 在 server.py 里还被视频下载完成记录、
设置更新等处共享，故 server.py 顶部保留自己的 import；本模块
独立 import 一份，测试 monkeypatch 需指向 ``downloadkit.routes.history.download_history``。
"""
from fastapi import APIRouter, HTTPException

from downloadkit.history import download_history

router = APIRouter()


@router.get("/api/history")
async def api_history_list(limit: int = 50, offset: int = 0):
    """列出下载历史（分页）"""
    if limit < 0 or offset < 0:
        raise HTTPException(400, "limit 和 offset 必须是非负整数")
    records = download_history.get_records(limit=int(limit), offset=int(offset))
    return [r.__dict__ for r in records]


@router.post("/api/history/search")
async def api_history_search(keyword: str):
    """按标题或作者搜索下载历史"""
    if not keyword or not keyword.strip():
        raise HTTPException(400, "keyword 不能为空")
    records = download_history.search_records(keyword=keyword.strip())
    return [r.__dict__ for r in records]


@router.delete("/api/history/{record_id}")
async def api_history_delete(record_id: int):
    """删除一条下载记录"""
    download_history.delete_record(record_id=int(record_id))
    return {"status": "deleted"}


@router.post("/api/history/clear")
async def api_history_clear():
    """清空全部下载历史"""
    download_history.clear_history()
    return {"status": "cleared"}


@router.get("/api/history/count")
async def api_history_count():
    """获取历史总条数"""
    return {"count": download_history.get_total_count()}
