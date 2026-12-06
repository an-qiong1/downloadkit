"""开发期 UI 预览服务：只服务 downloadkit/static，监听 127.0.0.1:8800。

用途：改 UI 后刷新 http://127.0.0.1:8800 即可看到工作树最新界面，无需重新打包 exe。
不加载任何业务 API —— 本阶段只预览界面呈现，不需要真实下载能力。
红线：本脚本是预览工具，不属于业务代码；不放进 PyInstaller 打包。
"""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
import uvicorn

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "downloadkit" / "static"
HOST = "127.0.0.1"
PORT = 8800

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def no_cache(request: Request, call_next):
    resp: Response = await call_next(request)
    path = request.url.path
    if path.startswith(("/js/", "/css/", "/vendor/")) or path in ("/", "/index.html"):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


@app.get("/__preview_health")
async def preview_health():
    return {"ok": True, "static": str(STATIC_DIR), "port": PORT}


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")


if __name__ == "__main__":
    print(f"[dev-preview] serving {STATIC_DIR} at http://{HOST}:{PORT}", flush=True)
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
