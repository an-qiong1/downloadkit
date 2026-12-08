"""歌单收藏路由（/api/collections*）。

从 server.py 拆出：收藏歌单的增删改查与刷新。业务逻辑全在
``downloadkit.collection``，这里只做 HTTP 层与参数校验。
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from downloadkit.collection import (
    list_collections as _list_collections,
    get_collection as _get_collection,
    create_collection as _create_collection,
    update_collection as _update_collection,
    delete_collection as _delete_collection,
    refresh_collection as _refresh_collection,
)

router = APIRouter()


class CreateCollectionRequest(BaseModel):
    url: str
    name: str = ""


class UpdateCollectionRequest(BaseModel):
    name: str | None = None


@router.get("/api/collections")
async def api_collections_list():
    """获取所有收藏歌单列表"""
    return _list_collections()


@router.post("/api/collections")
async def api_collections_create(req: CreateCollectionRequest):
    """添加收藏歌单"""
    try:
        return _create_collection(url=req.url, name=req.name)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/api/collections/{collection_id}")
async def api_collections_get(collection_id: int):
    """获取收藏歌单详情（含缓存曲目）"""
    result = _get_collection(collection_id)
    if not result:
        raise HTTPException(404, "收藏歌单不存在")
    return result


@router.put("/api/collections/{collection_id}")
async def api_collections_update(collection_id: int, req: UpdateCollectionRequest):
    """更新收藏歌单信息"""
    kwargs = {}
    if req.name is not None:
        kwargs["name"] = req.name
    result = _update_collection(collection_id, **kwargs)
    if not result:
        raise HTTPException(404, "收藏歌单不存在")
    return result


@router.delete("/api/collections/{collection_id}")
async def api_collections_delete(collection_id: int):
    """删除收藏歌单"""
    ok = _delete_collection(collection_id)
    if not ok:
        raise HTTPException(404, "收藏歌单不存在")
    return {"status": "deleted"}


@router.post("/api/collections/{collection_id}/refresh")
async def api_collections_refresh(collection_id: int):
    """刷新收藏歌单"""
    try:
        result = _refresh_collection(collection_id)
        if not result:
            raise HTTPException(404, "收藏歌单不存在")
        song_count = len(result.get("tracks", []))
        return {
            "collection": result,
            "status": "ok",
            "message": f"刷新成功，共 {song_count} 首歌曲",
        }
    except ValueError as e:
        raise HTTPException(400, str(e))
