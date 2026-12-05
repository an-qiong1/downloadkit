"""第五轮待办7：backend/ 遗留 NAS 版后台任务关闭泄漏回归测试。

背景：backend/app/api/downloads.py 的 create_download / retry_download 有两处
裸 asyncio.create_task，应用关闭时不 cancel/await → 协程被强杀、留半截文件。
主线 server.py 早已用 _track_task 登记 + shutdown 统一清理，本测试确保
backend 副本也同步了这个修复。

backend 用独立 requirements.txt（sqlalchemy 等），主 .venv 没装。
这里把 downloads.py 顶层 import 的 app.* 依赖用 stub 注入，只加载
downloads.py 本身的任务生命周期逻辑（不碰真实 DB/网络）。
"""
import asyncio
import importlib.util
import sys
import types
from pathlib import Path

import pytest

BACKEND = str(Path(__file__).resolve().parent.parent / "backend")
DOWNLOADS_PY = Path(BACKEND) / "app" / "api" / "downloads.py"


def _load_downloads_module():
    """用 stub 依赖加载 downloads.py，返回模块对象。"""
    # app 做成真包（有 __path__），子模块用 stub 覆盖，避免触发 sqlalchemy
    app = types.ModuleType("app")
    app.__path__ = [str(Path(BACKEND) / "app")]
    sys.modules["app"] = app

    app_api = types.ModuleType("app.api")
    app_api.__path__ = [str(Path(BACKEND) / "app" / "api")]
    sys.modules["app.api"] = app_api

    def stub(name, **attrs):
        m = types.ModuleType(name)
        for k, v in attrs.items():
            setattr(m, k, v)
        sys.modules[name] = m
        return m

    # downloads.py 顶层直接 import 的 sqlalchemy
    class Session: pass
    sa = stub("sqlalchemy", desc=lambda x: x)
    stub("sqlalchemy.orm", Session=Session)

    stub("app.core")
    stub("app.core.dependencies", get_db=lambda: None)

    class DownloadTask:
        id = "id"  # 供 retry_download 里 DownloadTask.id == task_id 比较
        def __init__(self, **kw):
            self.__dict__.update(kw)
            self.id = kw.get("id", "t1")
    stub("app.models")
    stub("app.models.download_task", DownloadTask=DownloadTask)
    stub("app.models.media_item", MediaItem=types.SimpleNamespace)

    stub("app.schemas")
    stub("app.schemas.download", ParseURLRequest=object, ParseURLResponse=object,
         CreateDownloadRequest=object, DownloadTaskResponse=object,
         DownloadListResponse=object)

    stub("app.services")
    stub("app.services.parser_factory", get_parser_for_url=lambda url: None)
    stub("app.services.aria2_downloader", Aria2Downloader=object)
    stub("app.services.background", run_download=None)

    spec = importlib.util.spec_from_file_location("app.api.downloads", DOWNLOADS_PY)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["app.api.downloads"] = mod
    spec.loader.exec_module(mod)
    return mod


dl = _load_downloads_module()


@pytest.fixture(autouse=True)
def _clean():
    dl._BACKGROUND_TASKS.clear()
    yield
    dl._BACKGROUND_TASKS.clear()


async def test_track_task_registers_and_discards_on_done():
    """_track_task 登记任务，任务结束后自动从集合移除（不泄漏）。"""
    async def quick():
        return 1

    t = dl._track_task(quick(), name="quick")
    assert t in dl._BACKGROUND_TASKS
    await t
    await asyncio.sleep(0)  # 让 done_callback 执行
    assert t not in dl._BACKGROUND_TASKS


async def test_shutdown_cancels_and_awaits_pending_tasks():
    """shutdown_background_tasks 取消 + await 所有在飞任务，无 pending 残留。"""
    started = asyncio.Event()

    async def forever():
        started.set()
        await asyncio.Event().wait()

    t = dl._track_task(forever(), name="forever")
    await asyncio.wait_for(started.wait(), timeout=1.0)
    assert not t.done()

    n = await dl.shutdown_background_tasks()
    assert n == 1
    assert t.done() and t.cancelled()
    assert dl._BACKGROUND_TASKS == set()


async def test_shutdown_with_no_tasks_returns_zero():
    assert await dl.shutdown_background_tasks() == 0


async def test_create_download_registers_task(monkeypatch):
    """create_download 走 _track_task 登记，而不是裸 create_task。"""
    async def fake_run(task_id):
        await asyncio.Event().wait()

    monkeypatch.setattr(dl, "run_download", fake_run)

    class FakeDB:
        def add(self, x): pass
        def commit(self): pass
        def refresh(self, x): self.assigned_id = getattr(x, "id", None)

    req = types.SimpleNamespace(url="u", platform="p", format_id=None,
                                title="t", media_type="video")
    created = await dl.create_download(req, db=FakeDB())
    names = [t.get_name() for t in dl._BACKGROUND_TASKS]
    assert any(n and n.startswith("download-") for n in names), names
    assert created.status == "pending"
    await dl.shutdown_background_tasks()


async def test_retry_download_registers_task(monkeypatch):
    """retry_download 同样走 _track_task 登记。"""
    async def fake_run(task_id):
        await asyncio.Event().wait()

    monkeypatch.setattr(dl, "run_download", fake_run)

    fake_task = types.SimpleNamespace(id="retry-1", status="failed",
                                       progress=100.0, error_message="x")
    class Query:
        def filter(self, *a): return self
        def first(self): return fake_task

    db = types.SimpleNamespace(query=lambda model: Query(), commit=lambda: None)
    out = await dl.retry_download("retry-1", db=db)
    assert out is fake_task
    assert out.status == "pending" and out.progress == 0.0
    names = [t.get_name() for t in dl._BACKGROUND_TASKS]
    assert any(n and n.startswith("retry-") for n in names), names
    await dl.shutdown_background_tasks()


def test_no_bare_create_task_in_source():
    """源码中不存在裸 asyncio.create_task(run_download(...))（防回归）。"""
    src = DOWNLOADS_PY.read_text(encoding="utf-8")
    # 只允许 _track_task 内部的 create_task，不允许 create_task(run_download
    assert "asyncio.create_task(run_download" not in src
    assert src.count("_track_task(run_download") == 2


def test_lifespan_shutdown_wires_cleanup():
    """main.py 的 lifespan 退出段必须调用 shutdown_background_tasks。"""
    main_src = (Path(BACKEND) / "app" / "main.py").read_text(encoding="utf-8")
    assert "shutdown_background_tasks" in main_src
    # 必须在 yield 之后调用（关闭阶段），不能只在启动阶段
    assert main_src.index("shutdown_background_tasks") > main_src.index("yield")
