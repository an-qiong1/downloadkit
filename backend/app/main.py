import uvicorn
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.database import init_db
from app.api.router import api_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield
    # 关闭时取消并等待所有后台下载任务（对齐主线 server.py 的 P0 修复）：
    # 让 run_download 走完 finally，释放文件句柄/子进程，避免协程被强杀。
    from app.api.downloads import shutdown_background_tasks
    await shutdown_background_tasks()


app = FastAPI(
    title="Media Fetch",
    description="多平台音视频下载管理系统",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix="/api")


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=True,
    )
