"""设置 / 代理探测 / 开机自启动路由。

从 server.py 拆出：settings get / proxy test / download-dir-info / autostart。
SettingsUpdateRequest 留在 server.py 顶部（多域共用），由 re-export 暴露。
"""
import time

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

import logging

from downloadkit.utils import (load_config, save_config, get_download_dir,
                              validate_download_dir, CREATE_NO_WINDOW)
from downloadkit.history import download_history
from downloadkit.download_queue import download_queue

logger = logging.getLogger(__name__)

router = APIRouter()

@router.get("/api/version")
async def api_version():
    """返回版本与构建溯源信息（commit / 构建时间），供关于页展示。

    BUILD_INFO.json 由 build-release.ps1 在构建成功后写入并随产物分发：
    冻结态（PyInstaller）从 exe 同目录读，源码态从仓库根读。
    """
    import json
    import sys
    from pathlib import Path
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).resolve().parent
    else:
        root = Path(__file__).resolve().parent.parent.parent
    version = "0.9.0"
    commit = "unknown"
    build_time = "unknown"
    try:
        from downloadkit import __version__
        version = __version__
    except Exception:
        pass
    p = root / "BUILD_INFO.json"
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            commit = d.get("commit", commit)
            build_time = d.get("build_time", build_time)
            version = d.get("version", version)
        except Exception:
            pass
    else:
        # 源码态无构建产物（BUILD_INFO.json 不入库）：从 git HEAD 兜底取 commit，
        # 避免溯源静默显示 unknown；打包态始终有 BUILD_INFO，不走这里。
        if commit == "unknown":
            try:
                import subprocess
                commit = subprocess.run(
                    ["git", "rev-parse", "HEAD"], cwd=str(root),
                    capture_output=True, text=True, timeout=5,
                    creationflags=CREATE_NO_WINDOW,
                ).stdout.strip() or commit
            except Exception:
                pass
    return {"version": version, "commit": commit, "build_time": build_time}



# ========== 设置接口 ==========

@router.get("/api/settings/get")
async def api_settings_get():
    """获取当前配置。

    附带 proxy_system：系统代理探测结果（读注册表/环境变量，很快）。
    前端「跟随系统」态要回显「当前系统代理是什么」，不然用户看不到
    生效值，等于三态里有一态是黑盒。
    """
    from downloadkit.proxy import get_system_proxy
    try:
        system_proxy = get_system_proxy() or ""
    except Exception:
        system_proxy = ""
    return {"settings": load_config(), "proxy_system": system_proxy}


class ProxyTestRequest(BaseModel):
    proxy: str = ""   # 要测的代理地址；空 = 测直连
    url: str = ""     # 目标地址；空 = 用内置默认


@router.post("/api/proxy/test")
async def api_proxy_test(req: ProxyTestRequest):
    """测一个代理（或直连）的可用性与延迟（P3-1）。

    永远返回 200，可用性放在 body 的 ok 字段里 —— 「代理不通」是
    测试结果不是服务故障，抛 4xx/5xx 会让前端把两种情况混为一谈。

    Returns:
        {ok, latency_ms, message}，message 是给用户看的中文结论
    """
    target = (req.url or "").strip() or "http://www.baidu.com"
    proxy = (req.proxy or "").strip() or None
    timeout = 10.0
    t0 = time.monotonic()
    try:
        async with httpx.AsyncClient(
            proxy=proxy, timeout=timeout, follow_redirects=True,
        ) as client:
            resp = await client.get(target)
        ms = int((time.monotonic() - t0) * 1000)
        if resp.status_code < 400:
            msg = f"连接成功（HTTP {resp.status_code}），延迟 {ms} ms"
        else:
            msg = f"对端返回 HTTP {resp.status_code}，延迟 {ms} ms"
        return {"ok": resp.status_code < 400, "latency_ms": ms, "message": msg}
    except httpx.TimeoutException:
        ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": False, "latency_ms": ms,
            "message": f"连接超时（{int(timeout)} 秒无响应），代理地址或端口可能不对",
        }
    except httpx.ConnectError as e:
        # 连不上要分代理/直连说：前者九成是地址端口错或代理软件没开，
        # 后者是网络本身不通 —— 混成一句英文原文用户没法照着排查
        ms = int((time.monotonic() - t0) * 1000)
        if proxy:
            msg = f"连不上代理（{e}）—— 地址/端口可能不对，或代理软件没开"
        else:
            msg = f"网络不通（{e}）"
        return {"ok": False, "latency_ms": ms, "message": msg}
    except Exception as e:
        ms = int((time.monotonic() - t0) * 1000)
        return {"ok": False, "latency_ms": ms, "message": f"连接失败：{e}"}


@router.get("/api/settings/download-dir-info")
async def api_settings_download_dir_info(path: str = Query("")):
    """获取下载目录信息（实际解析后的绝对路径、是否存在、是否可写）

    Query:
        path: 用户输入的路径（空字符串表示当前配置值）

    create=False：GET 端点必须无副作用（2026-10-20 审查 P1）——
    目录不存在时只探测父目录可写性，不真建；创建动作留给
    POST /api/settings/update 之后的显式保存流程。
    """
    if not path or not path.strip():
        # 用当前配置值
        cfg = load_config()
        path = (cfg.get("general", {}) or {}).get("download_dir", "./downloads")

    result = validate_download_dir(path, create=False)
    result["input"] = path
    return result




# ------------------------------------------------------------------
# 开机自启动
# ------------------------------------------------------------------
# 与 /api/settings/update 的区别：那个写 config.toml（应用自己的配置），
# 这个写 HKCU\...\Run（系统状态，决定登录时谁被拉起来）。
# 所以它是独立端点，不塞进 general 段里，也不跟着「保存」按钮一起提交 ——
# 用户勾完就该立即生效，攒着不保存会让人以为开关没反应。


@router.get("/api/settings/autostart")
async def api_settings_autostart_get():
    """查询开机自启动状态。

    源码运行时返回 available=False（没有可自启的程序），
    前端据此禁用开关并显示原因，而不是让用户点了没反应。
    """
    from downloadkit import autostart
    return autostart.get_status()


class AutostartSetRequest(BaseModel):
    enabled: bool


@router.post("/api/settings/autostart")
async def api_settings_autostart_set(req: AutostartSetRequest):
    """开启/关闭开机自启动（写/删 HKCU\\Software\\...\\Run\\DownloadKit）"""
    from downloadkit import autostart
    res = autostart.set_enabled(req.enabled)
    if not res.get("ok", True):
        raise HTTPException(400, res.get("message") or "设置开机启动失败")
    return res


# ------------------------------------------------------------------
# 保存设置（唯一写 config.toml 的入口）
# ------------------------------------------------------------------
class SettingsUpdateRequest(BaseModel):
    general: dict | None = None
    proxy: dict | None = None
    cookie: dict | None = None


@router.post("/api/settings/update")
async def api_settings_update(req: SettingsUpdateRequest):
    """更新配置，只更新传入的字段"""
    config = {}
    if req.general is not None:
        config["general"] = req.general
    if req.proxy is not None:
        config["proxy"] = req.proxy
    if req.cookie is not None:
        config["cookie"] = req.cookie
    if not config:
        return {"status": "ok"}
    # 系统右键菜单（M3）：先写/清理 HKCU，成功后再落盘配置。
    # 失败时抛 500 且不写配置，避免「配置显示已开、菜单没装上」的状态不一致。
    if req.general is not None and "system_context_menu" in req.general:
        try:
            from downloadkit import shell_integration as _shell_mod
            if _shell_mod.is_windows():
                res = _shell_mod.set_enabled(bool(req.general.get("system_context_menu")))
                if not res.get("ok"):
                    raise HTTPException(500, res.get("message") or "更新系统右键菜单失败")
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"更新系统右键菜单失败: {e}")
            raise HTTPException(500, f"更新系统右键菜单失败：{e}")
    save_config(config)
    # 如果更新了 general 部分，同步 history_max_records
    if req.general is not None:
        history_max = req.general.get("history_max_records")
        if history_max is not None:
            # 非数字/0/负数会让设置保存 500 或清空历史，照 max_concurrent 做裁剪
            try:
                n = max(1, min(int(history_max), 100000))
                download_history.update_max_records(n)
            except (TypeError, ValueError):
                logger.warning(f"[Settings] 忽略非法 history_max_records: {history_max!r}")
        # 并发上限热生效（与启动时同一套 1~10 裁剪），否则改了要重启才动
        max_concurrent = req.general.get("max_concurrent")
        if max_concurrent is not None:
            try:
                applied = download_queue.set_max_concurrent(
                    max(1, min(int(max_concurrent), 10))
                )
                logger.info(f"下载并发上限已更新：{applied}")
            except (TypeError, ValueError):
                logger.warning(f"忽略非法 max_concurrent: {max_concurrent!r}")
        # 剪贴板感知（M3）：保存后立即生效
        if "clipboard_watch" in req.general:
            try:
                from downloadkit import clipboard_monitor as _clipboard_mod
                _clipboard_mod.clipboard_monitor.set_enabled(bool(req.general.get("clipboard_watch")))
            except Exception as e:
                logger.warning(f"更新剪贴板感知开关失败: {e}")
    return {"status": "ok", "settings": load_config()}
