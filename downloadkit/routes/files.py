"""文件管理路由（/api/files/*、open-dir、open-file、utils/*）。

从 server.py 拆出：文件列表/下载/删除、打开文件或所在位置、目录选择。
"""
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
from pathlib import Path
from typing import Optional

import os
import sys
import time
import asyncio
import subprocess
import logging

from downloadkit.utils import get_download_dir, CREATE_NO_WINDOW
from downloadkit.file_manager import (
    safe_download_path, safe_delete_path, list_directory_safe,
    get_media_type, PathTraversalError, FileOutsideBaseError,
)
from downloadkit.download_queue import download_queue

logger = logging.getLogger(__name__)

router = APIRouter()


class OpenDirRequest(BaseModel):
    path: str = ""  # 文件相对路径，为空则打开下载根目录

class OpenFileRequest(BaseModel):
    path: str = ""  # 文件名或相对路径（队列任务只记文件名，可传裸文件名）

class BatchDeleteRequest(BaseModel):
    files: list[str]  # 文件相对路径列表

class FillMetadataRequest(BaseModel):
    files: Optional[list[str]] = None  # 选中的文件（相对路径）；为空则按 scope 扫描
    scope: str = "missing"  # files 为空时生效：missing=只补缺失的，all=全部 MP3

class ListDirectoriesRequest(BaseModel):
    path: str = ""


class PickDirectoryRequest(BaseModel):
    initial: str = ""  # 初始选中路径（用户当前输入框里的值）


def _scan_files_sync(download_dir):
    """同步扫描目录：每个文件只 stat 一次（原来 4 次），结果交给 to_thread。"""
    files = []
    categories = {
        'music': '音乐', 'videos': '视频', 'images': '图片', 'animated': '动图'
    }
    media_exts = {'.mp3', '.m4a', '.flac', '.wav', '.ogg', '.webm', '.mp4',
                  '.jpg', '.jpeg', '.png', '.gif', '.webp'}

    if not download_dir.exists():
        return files
    # 分类子目录：一次 scandir + 一次 stat，按 mtime 倒序
    for subdir, label in categories.items():
        subdir_path = download_dir / subdir
        if not subdir_path.exists():
            continue
        entries = []
        with os.scandir(subdir_path) as it:
            for de in it:
                try:
                    if not de.is_file():
                        continue
                    st = de.stat()  # 只 stat 一次
                    entries.append((st.st_mtime, de.name, st.st_size))
                except OSError:
                    continue
        entries.sort(reverse=True)
        for mtime, name, size in entries:
            files.append({
                "name": name, "path": f"{subdir}/{name}",
                "size": size, "time": mtime,
                "category": subdir, "category_label": label,
            })

    # 作者归档目录：<作者目录>/<分类子目录>/<文件>（2026-12-18 统一归档）。
    # 顶层的 videos/images/animated 保持上面的扁平扫描；其余非隐藏顶层目录
    # 当作作者目录，再往里扫一层分类子目录；非媒体文件（如批量清单 jsonl）跳过。
    # 作者名单独显示在路径里，文件页仍按 mtime 平铺，排序与删除/打开链路不变。
    try:
        top_entries = list(os.scandir(download_dir))
    except OSError:
        top_entries = []
    for top in top_entries:
        try:
            if not top.is_dir() or top.name in categories or top.name.startswith((".", "_")):
                continue
        except OSError:
            continue
        for subdir, label in categories.items():
            cat_path = Path(top.path) / subdir
            if not cat_path.is_dir():
                continue
            entries = []
            try:
                with os.scandir(cat_path) as it:
                    for de in it:
                        try:
                            if not de.is_file():
                                continue
                            if Path(de.name).suffix.lower() not in media_exts:
                                continue
                            st = de.stat()  # 只 stat 一次
                            entries.append((st.st_mtime, de.name, st.st_size))
                        except OSError:
                            continue
            except OSError:
                continue
            entries.sort(reverse=True)
            for mtime, name, size in entries:
                files.append({
                    "name": name, "path": f"{top.name}/{subdir}/{name}",
                    "size": size, "time": mtime,
                    "category": subdir, "category_label": label,
                })

    # 根目录未分类文件
    entries = []
    with os.scandir(download_dir) as it:
        for de in it:
            try:
                if not de.is_file() or Path(de.name).suffix.lower() not in media_exts:
                    continue
                st = de.stat()
                entries.append((st.st_mtime, de.name, st.st_size))
            except OSError:
                continue
    entries.sort(reverse=True)
    for mtime, name, size in entries:
        files.append({
            "name": name, "path": name,
            "size": size, "time": mtime,
            "category": "others", "category_label": "其他",
        })
    return files


@router.get("/api/files")
async def api_files():
    download_dir = get_download_dir()
    # 上千文件的 stat 是同步磁盘 IO，丢到线程跑，别堵住事件循环（第四轮 P2）
    files = await asyncio.to_thread(_scan_files_sync, download_dir)
    return {"files": files}

@router.get("/api/files/duplicates")
async def api_files_duplicates():
    """只读扫描重复文件（文件名 / 大小 / 哈希），只返回报告，不删除任何文件。"""
    from downloadkit.duplicate_scan import scan_duplicates

    download_dir = get_download_dir()
    return await asyncio.to_thread(scan_duplicates, download_dir)


@router.post("/api/files/fill-metadata")
async def api_files_fill_metadata(req: FillMetadataRequest):
    """补全已下载 MP3 的封面 / 歌词 / 标签（后台任务）。

    - 传 files（文件页勾选的相对路径）→ 只处理这些文件
    - 不传 files → 按 scope 扫描下载目录（missing 只补缺失的 / all 全部 MP3）
    """
    from downloadkit.metadata_fill import start_fill_job

    download_dir = get_download_dir()
    invalid = []
    paths: list[Path] = []

    if req.files:
        for rel in req.files:
            try:
                p = safe_download_path(rel, download_dir, check_exists=True)
            except (PathTraversalError, FileOutsideBaseError, HTTPException) as e:
                invalid.append({"path": rel, "error": str(getattr(e, "detail", e))})
                continue
            if p.suffix.lower() != ".mp3":
                invalid.append({"path": rel, "error": "仅支持 MP3"})
                continue
            paths.append(p)
    else:
        scope = "all" if req.scope == "all" else "missing"
        files = await asyncio.to_thread(_scan_files_sync, download_dir)
        for f in files:
            if f.get("category") != "music":
                continue
            if not str(f.get("name", "")).lower().endswith(".mp3"):
                continue
            try:
                p = safe_download_path(f["path"], download_dir, check_exists=True)
            except (PathTraversalError, FileOutsideBaseError, HTTPException):
                continue
            paths.append(p)
        if scope == "missing":
            from downloadkit.metadata_fill import needs_metadata
            paths = await asyncio.to_thread(
                lambda ps: [p for p in ps if needs_metadata(p)], paths)

    # 去重（同一文件不重复排队）
    seen = set()
    unique_paths = []
    for p in paths:
        key = str(p)
        if key in seen:
            continue
        seen.add(key)
        unique_paths.append(p)

    job = start_fill_job(unique_paths)
    return {
        "job_id": job["id"], "total": job["total"],
        "invalid": invalid,
    }


@router.get("/api/files/fill-metadata/{job_id}")
async def api_files_fill_metadata_status(job_id: str):
    from downloadkit.metadata_fill import get_fill_job

    job = get_fill_job(job_id)
    if not job:
        raise HTTPException(404, "补全任务不存在或已过期")
    return job


@router.get("/api/download-file/{file_path:path}")
async def api_download_file(file_path: str):
    download_dir = get_download_dir()
    try:
        filepath = safe_download_path(file_path, download_dir, check_exists=True)
    except (PathTraversalError, FileOutsideBaseError) as e:
        raise e
    
    media = get_media_type(filepath)
    return FileResponse(filepath, media_type=media, filename=filepath.name)

@router.delete("/api/files/{file_path:path}")
async def api_delete_file(file_path: str):
    download_dir = get_download_dir()
    try:
        filepath = safe_delete_path(file_path, download_dir)
    except (PathTraversalError, FileOutsideBaseError) as e:
        raise e
    
    filepath.unlink()
    return {"status": "deleted"}

@router.post("/api/files/batch-delete")
async def api_batch_delete(req: BatchDeleteRequest):
    """批量删除文件"""
    download_dir = get_download_dir()
    deleted = []
    errors = []
    
    for file_path in req.files:
        try:
            filepath = safe_delete_path(file_path, download_dir)
            filepath.unlink()
            deleted.append(file_path)
        except PathTraversalError as e:
            errors.append({"path": file_path, "error": "路径遍历攻击被拒绝"})
        except FileOutsideBaseError as e:
            errors.append({"path": file_path, "error": "路径超出允许范围"})
        except HTTPException as e:
            errors.append({"path": file_path, "error": "文件不存在"})
        except Exception as e:
            errors.append({"path": file_path, "error": str(e)})
    
    return {"deleted": deleted, "errors": errors}

def _is_container():
    """检测是否运行在 Docker/LXC 容器中（无 GUI 环境）"""
    if os.path.exists('/.dockerenv'):
        return True
    try:
        with open('/proc/1/cgroup', 'rt') as f:
            return 'docker' in f.read()
    except Exception:
        pass
    # 环境变量显式标记
    if os.environ.get('RUNNING_IN_CONTAINER', '').lower() in ('1', 'true', 'yes'):
        return True
    return False


def _build_headless_info(target: Path, title: str = "目录位置",
                         hint: str = "该目录在 NAS 上的位置：") -> dict:
    """容器 / headless 模式：拼出文件或目录在 NAS 上的位置信息，由前端弹窗展示"""
    download_dir = get_download_dir()

    rel_path = str(target.relative_to(download_dir)) if target != download_dir else ''
    info = {
        "status": "headless",
        "path": str(target),
        "container_path": str(target),
        "nas_path": os.environ.get('NAS_FILES_PATH', ''),
        "smb_path": os.environ.get('NAS_SMB_PATH', ''),
        "base_url": os.environ.get('NAS_BASE_URL', ''),
        "rel_path": rel_path,
        "title": title,
        "hint": hint,
    }
    if info["nas_path"] and rel_path:
        info["nas_path"] = os.path.join(info["nas_path"], rel_path).replace('\\', '/')
    if info["smb_path"] and rel_path:
        info["smb_path"] = os.path.join(info["smb_path"], rel_path).replace('/', '\\')
    return info


@router.post("/api/open-dir")
async def api_open_dir(req: OpenDirRequest):
    """打开文件所在目录（容器内返回路径信息由前端弹窗展示）"""
    import platform
    
    download_dir = get_download_dir()

    if req.path:
        # 设置页「打开」传的是 download-dir-info 解析后的绝对路径；
        # 绝对路径不交给 _resolve_open_file（它只认下载根内的相对路径/文件名），
        # 但也不能一律放行：必须是下载根目录内的已存在目录。
        raw = (req.path or "").strip()
        _p = raw.replace(chr(92), "/")
        is_absolute = _p.startswith("/") or (len(_p) >= 2 and _p[1] == ":")
        if is_absolute:
            candidate = Path(raw).expanduser().resolve()
            try:
                candidate.relative_to(download_dir.resolve())
            except ValueError:
                raise FileOutsideBaseError()
            if not candidate.exists():
                raise HTTPException(404, "目录不存在")
            if not candidate.is_dir():
                raise HTTPException(400, "目标不是目录")
            dir_path = candidate
        else:
            # 2026-12-16 修复：队列任务只记裸文件名（如 xxx.mp4），真实文件在
            # videos/images/animated/music 分类子目录里。直接用 safe_download_path
            # 查 download_dir/xxx.mp4 会 404 →「找不到目录」。改用与 open-file
            # 相同的 _resolve_open_file：先标准安全解析，404 再递归按文件名找。
            filepath = _resolve_open_file(req.path)
            dir_path = filepath.parent
    else:
        # 打开下载根目录
        dir_path = download_dir.resolve()
    
    # 确保目录存在
    if not dir_path.exists():
        raise HTTPException(404, "目录不存在")
    
    # ── 容器 / headless 模式：返回路径信息，由前端弹窗展示 ──
    if _is_container():
        return _build_headless_info(dir_path)
    
    # ── 桌面环境：直接调用系统文件管理器 ──
    try:
        if platform.system() == 'Windows':
            subprocess.Popen(['explorer', str(dir_path)])
        elif platform.system() == 'Darwin':
            subprocess.Popen(['open', str(dir_path)])
        else:
            subprocess.Popen(['xdg-open', str(dir_path)])
        return {"status": "opened", "path": str(dir_path)}
    except Exception as e:
        raise HTTPException(500, f"打开目录失败: {str(e)}")


def _resolve_open_file(path: str) -> Path:
    """把前端给的文件名或相对路径解析成下载目录内的真实文件。

    队列任务只记文件名（不带目录），而文件实际落在 videos/images/animated/music
    等分类子目录里，所以先按给定路径做标准安全解析（拦截遍历与越界），
    404 时再拿文件名在下载目录内递归查找。
    """
    download_dir = get_download_dir()

    path = (path or "").strip()
    if not path:
        raise HTTPException(400, "缺少文件路径")

    # P2-6：绝对路径一律拒绝，不能靠递归查找兜底越界
    _p = path.replace(chr(92), "/")
    if _p.startswith("/") or (len(_p) >= 2 and _p[1] == ":"):
        raise FileOutsideBaseError()

    try:
        direct = safe_download_path(path, download_dir, check_exists=True)
    except HTTPException as e:
        # 只有「文件不存在」才允许走文件名递归查找；
        # 遍历（PathTraversalError）与越界（FileOutsideBaseError）必须原样抛出
        if e.status_code != 404:
            raise
    else:
        if direct.is_file():
            return direct
        raise HTTPException(400, "目标不是文件")

    # 404：可能只给了裸文件名 —— 在下载目录内按名字找（同名取排序第一个）
    name = Path(path).name
    if not name or name in ('.', '..'):
        raise HTTPException(404, "文件不存在或已被移动")
    matches = sorted(p for p in download_dir.rglob(name) if p.is_file())
    if not matches:
        raise HTTPException(404, "文件不存在或已被移动")
    return matches[0]


@router.post("/api/open-file")
async def api_open_file(req: OpenFileRequest):
    """打开下载目录内的文件（桌面调系统默认程序，容器内返回路径信息）"""
    import platform

    filepath = _resolve_open_file(req.path)

    # ── 容器 / headless 模式：返回路径信息，由前端弹窗展示 ──
    if _is_container():
        return _build_headless_info(filepath, title="文件位置",
                                    hint="该文件在 NAS 上的位置：")

    # ── 桌面环境：用系统默认程序打开文件 ──
    try:
        if platform.system() == 'Windows':
            os.startfile(str(filepath))  # noqa: S606
        elif platform.system() == 'Darwin':
            subprocess.Popen(['open', str(filepath)])
        else:
            subprocess.Popen(['xdg-open', str(filepath)])
        return {"status": "opened", "path": str(filepath)}
    except Exception as e:
        raise HTTPException(500, f"打开文件失败: {str(e)}")

@router.post("/api/utils/list-directories")
async def api_list_directories(req: ListDirectoriesRequest):
    """浏览目录：返回子目录列表"""
    dirs = []
    target = req.path.strip()

    if not target:
        # 返回常用系统目录
        home = Path.home()
        common_dirs = [
            ("Desktop", home / "Desktop"),
            ("Downloads", home / "Downloads"),
            ("Documents", home / "Documents"),
        ]
        for name, p in common_dirs:
            if p.is_dir():
                dirs.append({"name": name, "path": str(p)})

        # 用户主目录
        dirs.append({"name": "~", "path": str(home)})

        # Windows: 扫描所有盘符根目录
        if sys.platform == "win32":
            for letter in range(67, 91):  # C=67 .. Z=90
                drive = Path(f"{chr(letter)}:\\")
                if drive.exists():
                    dirs.append({"name": f"{chr(letter)}:\\", "path": str(drive)})
        else:
            # Unix: 根目录
            dirs.append({"name": "/", "path": "/"})

        # 当前工作目录
        cwd = Path.cwd()
        if any(d["path"] != str(cwd) for d in dirs):
            dirs.append({"name": "cwd", "path": str(cwd)})

        return {"directories": dirs}

    # 验证路径存在且是目录
    p = Path(target).expanduser()
    if not p.is_absolute():
        if getattr(sys, "frozen", False):
            base = Path(sys.executable).parent
        else:
            base = Path.cwd()
        p = (base / p).resolve()
    else:
        p = p.resolve()

    if not p.exists():
        # 路径不存在 → 退回到常用目录，不报错
        home = Path.home()
        dirs = []
        for name in ("Desktop", "Downloads", "Documents"):
            dp = home / name
            if dp.is_dir():
                dirs.append({"name": name, "path": str(dp)})
        dirs.append({"name": "~", "path": str(home)})
        if sys.platform == "win32":
            for letter in range(67, 91):
                drive = Path(f"{chr(letter)}:\\")
                if drive.exists():
                    dirs.append({"name": f"{chr(letter)}:\\", "path": str(drive)})
        else:
            dirs.append({"name": "/", "path": "/"})
        return {"directories": dirs, "fallback": True, "original": target}

    if not p.is_dir():
        raise HTTPException(400, f"不是目录: {target}")

    # 列出子目录
    try:
        entries = sorted(p.iterdir(), key=lambda x: x.name.lower())
    except PermissionError:
        return {"directories": []}

    count = 0
    for entry in entries:
        if count >= 100:
            break
        if entry.name.startswith("."):
            continue
        if not entry.is_dir():
            continue
        # PermissionError guard on is_dir itself
        try:
            if entry.is_dir():
                dirs.append({"name": entry.name, "path": str(entry)})
                count += 1
        except PermissionError:
            continue

    return {"directories": dirs}


@router.post("/api/utils/pick-directory")
async def api_pick_directory(req: PickDirectoryRequest):
    """弹 Windows 原生文件夹选择对话框（FolderBrowserDialog），返回用户选中的路径

    实现方式：subprocess 调 powershell.exe -STA 启动 System.Windows.Forms.FolderBrowserDialog
    - 用户点 [确定]：stdout 输出选中的路径 → 返回 {ok: True, path: "..."}
    - 用户点 [取消]：stdout 为空 → 返回 {ok: False, cancelled: True}
    - 60 秒无响应：自动 kill 进程 → 返回超时错误
    """
    import subprocess
    from pathlib import Path

    # 处理 initial：相对路径展开 + 验证存在（不存在则回退到当前下载根目录）
    initial = (req.initial or "").strip()
    _fallback_dir = get_download_dir()
    if not _fallback_dir.is_dir():
        _fallback_dir = Path.home() / "Downloads"
    if initial:
        p = Path(initial).expanduser()
        if not p.is_absolute():
            if getattr(sys, "frozen", False):
                base = Path(sys.executable).parent
            else:
                base = Path.cwd()
            p = (base / p).resolve()
        if p.is_dir():
            initial = str(p)
        else:
            initial = str(_fallback_dir)
    else:
        initial = str(_fallback_dir)

    # PowerShell 单引号转义（避免注入：' → ''）
    initial_escaped = initial.replace("'", "''")

    # PowerShell 脚本：弹 FolderBrowserDialog，选中后输出路径到 stdout
    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms;"
        "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$dlg.Description = '请选择下载目录';"
        f"$dlg.SelectedPath = '{initial_escaped}';"
        "$dlg.ShowNewFolderButton = $true;"
        "if ($dlg.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {"
        "  Write-Output $dlg.SelectedPath"
        "}"
    )

    try:
        proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-STA", "-Command", ps_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            # 对话框本身是 GUI 窗口，照常弹出；这里只压掉 powershell 自己的控制台黑框
            creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        return {"ok": False, "error": "找不到 powershell.exe，请确认系统已安装"}
    except Exception as e:
        return {"ok": False, "error": f"启动 PowerShell 失败：{e}"}

    try:
        # 2026-10-20 审查 P0-C.1：proc.communicate(timeout=60) 是同步阻塞调用，
        # 在 async def 里直接卡死事件循环 60 秒。用 asyncio.to_thread 把它丢到
        # 线程池执行，事件循环继续处理其他请求。
        stdout, stderr = await asyncio.to_thread(proc.communicate, timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill()
        # kill 后还要 reap，否则僵尸进程
        await asyncio.to_thread(proc.wait)
        proc.communicate()  # 清空管道
        return {"ok": False, "error": "选择超时（60 秒）"}

    if proc.returncode != 0:
        return {"ok": False, "error": f"PowerShell 异常退出（{proc.returncode}）：{stderr.strip()}"}

    selected = stdout.strip()
    if not selected:
        # 用户点取消
        return {"ok": False, "cancelled": True}

    return {"ok": True, "path": selected}
