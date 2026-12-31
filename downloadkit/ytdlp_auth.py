# -*- coding: utf-8 -*-
"""yt-dlp 解析/下载的公共选项：按平台代理 + Cookie 鉴权。

YouTube 与 X（Twitter）都基于 yt-dlp，都需要这两件事：
  · 代理：``get_yt_dlp_proxy(platform, config)``（手动模式下平台专属优先）
  · Cookie：``config["cookie"][<key>]`` 指向的文件，用于绕过平台登录/机器人校验
      - Netscape cookies.txt（yt-dlp 标准导出格式）→ 直接当 cookiefile
      - 单行 ``name=value; ...`` 或 JSON → 转成临时 Netscape 文件交给 yt-dlp

用上下文管理器 ``ytdlp_auth_options`` 拿到 opts，退出时自动清理临时文件。
"""
from __future__ import annotations

import logging
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from .proxy import get_yt_dlp_proxy
from .utils import load_config, read_cookie_from_file

logger = logging.getLogger(__name__)


def _netscape_text(cookie_string: str, domain: str) -> str:
    """把 ``name=value; name2=value2`` 转成 Netscape cookies.txt 文本。"""
    lines = ["# Netscape HTTP Cookie File"]
    for part in cookie_string.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name, value = name.strip(), value.strip()
        if not name:
            continue
        lines.append("\t".join([domain, "TRUE", "/", "TRUE", "0", name, value]))
    return "\n".join(lines) + "\n"


def _is_netscape_file(path: Path) -> bool:
    """文件本身是否已是 yt-dlp 可用的 Netscape cookies.txt。"""
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:200]
    except OSError:
        return False
    if head.startswith("# Netscape") or head.startswith("# HTTP Cookie File"):
        return True
    for line in head.splitlines():
        if line.strip() and not line.startswith("#") and line.count("\t") >= 6:
            return True
    return False


@contextmanager
def ytdlp_auth_options(
    platform: str,
    config: Optional[dict] = None,
    cookie_key: Optional[str] = None,
    cookie_domain: str = "",
) -> Iterator[dict]:
    """产出 yt-dlp 的代理/Cookie 选项片段（退出时清理临时文件）。

    Args:
        platform: 'youtube' / 'x'，用于取代理配置
        config: 整份配置；None 时读 load_config()
        cookie_key: config["cookie"] 里的键，默认 ``f"{platform}_path"``
        cookie_domain: 非 Netscape Cookie 转临时文件时写入的域（如 ``.youtube.com``）
    """
    cfg = config if config is not None else load_config()
    opts: dict = {}

    proxy = get_yt_dlp_proxy(platform, cfg)
    if proxy:
        opts["proxy"] = proxy
        logger.info(f"[{platform}] 使用代理: {proxy}")

    key = cookie_key or f"{platform}_path"
    cookie_path = str((cfg.get("cookie") or {}).get(key) or "").strip()
    tmp_path: Optional[str] = None
    try:
        if cookie_path:
            p = Path(cookie_path).expanduser()
            if not p.is_file():
                logger.warning(f"[{platform}] Cookie 文件不存在: {cookie_path}")
            elif _is_netscape_file(p):
                opts["cookiefile"] = str(p)
            else:
                cookie_string = read_cookie_from_file(cookie_path)
                if cookie_string:
                    domain = cookie_domain or f".{platform}.com"
                    fd, tmp_path = tempfile.mkstemp(prefix=f"dk_{platform}_cookies_", suffix=".txt")
                    with open(fd, "w", encoding="utf-8", newline="\n") as f:
                        f.write(_netscape_text(cookie_string, domain))
                    opts["cookiefile"] = tmp_path
        yield opts
    finally:
        if tmp_path:
            try:
                Path(tmp_path).unlink(missing_ok=True)
            except OSError:
                pass


def friendly_ytdlp_error(exc: object, platform: str = "") -> str:
    """把 yt-dlp 常见英文报错翻成可操作的中文提示（保留原始关键信息）。"""
    msg = str(exc) or type(exc).__name__
    low = msg.lower()

    if "sign in to confirm" in low or "not a bot" in low or "not a robot" in low:
        return (
            "YouTube 要求登录验证（当前网络出口被判定为机器人）。"
            "请在 ~/.downloadkit/config.toml 的 [cookie] 下配置 "
            "youtube_path = \"<cookies.txt 路径>\"（Netscape 格式，浏览器扩展导出），"
            "或切换代理节点后重试"
        )

    if platform == "x":
        if "no video could be found" in low or "no media" in low or "no video" in low:
            return "该 X 帖文不包含可下载的视频"
        if any(k in low for k in (
                "login", "logged-in", "log in", "sign in", "not authorized",
                "authorization", "age-restricted", "protected", "cookie")):
            return (
                "X 需要登录态才能访问该帖文（可能涉及年龄限制或敏感内容）。"
                "可在 ~/.downloadkit/config.toml 的 [cookie] 下配置 "
                "x_path = \"<cookies.txt 路径>\"（Netscape 格式）后重试"
            )

    if "video is unavailable" in low or "has been removed" in low or "does not exist" in low:
        return "视频不存在或已被删除"

    # 原始报错通常带一长串 yt-dlp 日志，只留最后一行有效信息
    lines = [l.strip() for l in msg.splitlines() if l.strip()]
    last = lines[-1] if lines else msg
    for prefix in ("ERROR:", "错误:"):
        if last.startswith(prefix):
            last = last[len(prefix):].strip()
    return last[:300]
