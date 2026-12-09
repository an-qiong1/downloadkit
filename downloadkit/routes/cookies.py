"""Cookie 管理路由（/api/cookies/*）。

从 server.py 拆出：弹浏览器登录、从浏览器读取 Cookie、保存 Cookie。
"""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from downloadkit.utils import load_config, save_config

router = APIRouter()


class CookieLoadFromBrowserRequest(BaseModel):
    platform: str  # "douyin" / "bilibili" / "xhs" / "youtube"
    browser: str = "edge"  # "edge" / "chrome" / "firefox"

# 平台登录页 URL（用于"弹浏览器登录"流程）
_LOGIN_URLS = {
    "douyin": "https://www.douyin.com/",
    "bilibili": "https://passport.bilibili.com/login",
}


@router.get("/api/cookies/open-login")
async def api_cookies_open_login(platform: str = Query(...)):
    """在用户默认浏览器中打开指定平台的登录页

    流程：前端请求 → 后端调 webbrowser.open() 打开 URL → 返回 URL 让前端展示
    用户在浏览器里登录完成后，回到 app 点"已完成登录"，再调 /api/cookies/load-from-browser 读取。
    """
    if platform not in _LOGIN_URLS:
        raise HTTPException(400, f"不支持的平台: {platform}")
    url = _LOGIN_URLS[platform]
    try:
        import webbrowser
        opened = webbrowser.open(url, new=2)  # new=2: 新标签页
        return {"ok": True, "url": url, "opened": opened, "platform": platform}
    except Exception as e:
        # 打不开时仍把 URL 返给前端，让前端展示给用户自己复制
        return {"ok": False, "url": url, "platform": platform, "error": f"自动打开浏览器失败：{e}"}


@router.post("/api/cookies/load-from-browser")
async def api_cookies_load_from_browser(req: CookieLoadFromBrowserRequest):
    """从指定浏览器读取指定平台的 Cookie 列表

    用于 Cookie 设置页的"从浏览器读取"按钮，列出可用的 Cookie 项供用户选择保存。
    """
    if req.platform not in ("douyin", "bilibili", "xhs", "youtube"):
        raise HTTPException(400, f"不支持的平台: {req.platform}")

    # 延迟导入，避免 browser_cookie 在某些环境下加载失败
    try:
        from downloadkit.browser_cookie import (
            get_douyin_cookie_string,
            get_bilibili_cookie_string,
        )
    except Exception as e:
        raise HTTPException(500, f"无法加载 browser_cookie 模块: {e}")

    cookie_string = ""
    source_browser = ""
    if req.platform == "douyin":
        try:
            cookie_string = get_douyin_cookie_string(req.browser) or ""
            source_browser = req.browser
        except Exception as e:
            return {"ok": False, "platform": req.platform, "browser": req.browser,
                    "cookies": [], "count": 0, "cookie_string": "",
                    "error": f"从 {req.browser} 浏览器读取失败：{e}"}
    elif req.platform == "bilibili":
        try:
            cookie_string = get_bilibili_cookie_string(req.browser) or ""
            source_browser = req.browser
        except Exception as e:
            return {"ok": False, "platform": req.platform, "browser": req.browser,
                    "cookies": [], "count": 0, "cookie_string": "",
                    "error": f"从 {req.browser} 浏览器读取失败：{e}"}
    else:
        return {"ok": False, "platform": req.platform, "browser": req.browser,
                "cookies": [], "count": 0, "cookie_string": "",
                "error": f"{req.platform} 平台暂不支持浏览器自动读取，请使用文件方式"}

    # 解析为 dict（name -> value）让前端能展示
    cookies = {}
    if cookie_string:
        for part in cookie_string.split(";"):
            part = part.strip()
            if "=" in part:
                k, v = part.split("=", 1)
                cookies[k.strip()] = v.strip()

    return {
        "ok": bool(cookies),
        "platform": req.platform,
        "browser": source_browser,
        "cookies": [{"name": k, "value": v} for k, v in cookies.items()],
        "count": len(cookies),
        "cookie_string": cookie_string,  # 同时返回原始字符串，方便直接保存
    }


class CookieSaveRequest(BaseModel):
    platform: str  # "douyin" / "bilibili"
    cookie_string: str  # Cookie 字符串
    save_to_config: bool = True  # 是否同时保存到 UI 配置路径
    custom_path: str = ""  # 自定义保存路径，为空时用默认路径


@router.post("/api/cookies/save")
async def api_cookies_save(req: CookieSaveRequest):
    """保存 Cookie 到文件（同时更新 UI 配置路径）"""
    from pathlib import Path

    if not req.cookie_string or not req.cookie_string.strip():
        raise HTTPException(400, "Cookie 字符串不能为空")

    if req.platform not in ("douyin", "bilibili"):
        raise HTTPException(400, f"不支持的平台: {req.platform}")

    # 决定保存路径。
    # 2026-10-20 审查 P1：custom_path 原先无任何约束 —— 本地单用户下接近
    # 「设计如此」，但与 media/proxy 的同源 XSS 组合即是 RCE 落点
    # （写 .bat 到启动文件夹）。现在把自定义路径钉死在 cookies 目录内：
    #   · 必须落在 ~/.downloadkit/cookies/ 之下（resolve + relative_to 双保险）
    #   · 只允许 .txt 扩展名（防 .bat/.hta/.vbs 等可执行后缀）
    #   · 老配置里已经指向外部的路径不受影响（读取端不设限），只是新写入被约束
    cookies_root = (Path.home() / ".downloadkit" / "cookies").resolve()

    if req.custom_path and req.custom_path.strip():
        save_path = Path(req.custom_path.strip()).expanduser()
        if save_path.suffix.lower() != ".txt":
            raise HTTPException(400, "自定义路径只能用 .txt 扩展名")
        resolved = save_path.resolve()
        try:
            resolved.relative_to(cookies_root)
        except ValueError:
            raise HTTPException(
                400,
                f"Cookie 文件只能保存在 {cookies_root} 目录内",
            )
        save_path = resolved
    else:
        save_path = cookies_root / f"{req.platform}.txt"

    try:
        save_path.parent.mkdir(parents=True, exist_ok=True)
        save_path.write_text(req.cookie_string.strip(), encoding="utf-8")
    except Exception as e:
        raise HTTPException(500, f"写入 Cookie 文件失败: {e}")

    # 同时保存到 config.toml 让 UI 路径生效
    if req.save_to_config:
        cfg = load_config()
        cfg.setdefault("cookie", {})[f"{req.platform}_path"] = str(save_path)
        save_config(cfg)

    return {"ok": True, "path": str(save_path), "message": f"已保存 {len(req.cookie_string)} 字符到 {save_path}"}
