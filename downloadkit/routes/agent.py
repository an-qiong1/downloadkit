"""R4 统一 agent 接口（薄路由，业务全在 downloadkit/agent_service.py）。

从 server.py 拆出：download / tasks status / cancel / pause / resume。
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

router = APIRouter()


class AgentDownloadRequest(BaseModel):
    """R4 统一下载接口请求。"""
    input: str = ""          # 链接或抖音分享文案
    kind: str = "auto"       # auto / douyin_work / douyin_creator / ...
    options: dict = {}       # {skip_existing, place_music, rename_strategy, ...}


@router.post("/api/agent/download")
async def api_agent_download(req: AgentDownloadRequest):
    from downloadkit.agent_service import agent_service
    return await agent_service.submit(req.input, kind=req.kind,
                                      options=req.options)


@router.get("/api/agent/tasks/{task_id}")
async def api_agent_task_status(task_id: str):
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.status(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")


@router.post("/api/agent/tasks/{task_id}/cancel")
async def api_agent_task_cancel(task_id: str):
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.cancel(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")


@router.post("/api/agent/tasks/{task_id}/pause")
async def api_agent_task_pause(task_id: str):
    """暂停 agent 任务（仅批量任务有效）。"""
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.pause(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")


@router.post("/api/agent/tasks/{task_id}/resume")
async def api_agent_task_resume(task_id: str):
    """恢复被暂停的 agent 任务。"""
    from downloadkit.agent_service import agent_service
    try:
        return await agent_service.resume(task_id)
    except KeyError:
        raise HTTPException(404, "Task not found")
