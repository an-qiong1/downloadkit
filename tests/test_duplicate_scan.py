# -*- coding: utf-8 -*-
"""重复文件只读扫描（待办 1.4 / 优化建议 7）回归测试。

要求：按文件名/大小/hash 判定、只报告不删除（扫描前后文件原封不动）。
"""
import asyncio
import os
from pathlib import Path

from downloadkit import duplicate_scan as ds

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "downloadkit" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
JS = (STATIC / "js" / "files.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "main.css").read_text(encoding="utf-8")


def _write(base: Path, rel: str, content: bytes):
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(content)
    return p


def test_exact_duplicates_detected_and_sorted_by_reclaimable(tmp_path):
    _write(tmp_path, "music/晴天 - 周杰伦.mp3", b"A" * 5000)
    _write(tmp_path, "作者A/music/晴天 - 周杰伦 (1).mp3", b"A" * 5000)  # 同内容不同名
    _write(tmp_path, "videos/clip.mp4", b"B" * 90000)
    _write(tmp_path, "作者B/videos/clip.mp4", b"B" * 90000)
    _write(tmp_path, "music/unique.mp3", b"C" * 3000)

    res = ds.scan_duplicates(tmp_path)
    assert res["scanned"] == 5
    assert res["summary"]["duplicate_groups"] == 2
    assert res["summary"]["duplicate_files"] == 2
    # 视频组可释放 90000，排在 mp3 组（5000）前面
    groups = res["exact_groups"]
    assert groups[0]["size"] == 90000
    assert groups[0]["reclaimable"] == 90000
    assert groups[1]["files"][0]["path"].startswith("music/")
    assert res["summary"]["reclaimable_bytes"] == 95000
    assert res["same_name_groups"] == []
    # 最早的文件排第一（建议保留）
    for g in groups:
        times = [f["time"] for f in g["files"]]
        assert times == sorted(times)


def test_same_size_different_content_not_reported(tmp_path):
    """大小碰巧一样但内容不同，不能被算成重复。"""
    # 前 8 字节与后 8 字节相同、中段不同：快速指纹命中但完整 sha256 不同
    _write(tmp_path, "music/a.mp3", b"HEAD1234" + b"MID-A" + b"TAIL5678")
    _write(tmp_path, "music/b.mp3", b"HEAD1234" + b"MID-B" + b"TAIL5678")
    res = ds.scan_duplicates(tmp_path, quick_bytes=8)
    assert res["summary"]["duplicate_groups"] == 0
    assert res["exact_groups"] == []
    assert res["scanned"] == 2


def test_same_name_different_content_listed_separately(tmp_path):
    """同名但内容不同单独列出，不算逐字节重复、不计可释放空间。"""
    _write(tmp_path, "作者A/music/起风了.mp3", b"X" * 2000)
    _write(tmp_path, "作者B/music/起风了.mp3", b"Y" * 3000)
    res = ds.scan_duplicates(tmp_path)
    assert res["summary"]["duplicate_groups"] == 0
    assert res["summary"]["reclaimable_bytes"] == 0
    assert res["summary"]["same_name_groups"] == 1
    g = res["same_name_groups"][0]
    assert g["name"] == "起风了.mp3"
    assert g["count"] == 2
    assert {f["path"] for f in g["files"]} == {
        "作者A/music/起风了.mp3", "作者B/music/起风了.mp3"}


def test_same_name_and_exact_duplicate_not_double_counted(tmp_path):
    """同名且内容完全相同：只进 exact_groups，不再重复列进同名组。"""
    _write(tmp_path, "作者A/music/稻香.mp3", b"Z" * 1234)
    _write(tmp_path, "作者B/music/稻香.mp3", b"Z" * 1234)
    res = ds.scan_duplicates(tmp_path)
    assert res["summary"]["duplicate_groups"] == 1
    assert res["summary"]["same_name_groups"] == 0


def test_non_media_and_hidden_entries_ignored(tmp_path):
    _write(tmp_path, "music/a.mp3", b"1" * 100)
    _write(tmp_path, "music/a.mp3.lrc", b"1" * 100)
    _write(tmp_path, "music/a.lrc", b"1" * 100)
    _write(tmp_path, "batch.jsonl", b"1" * 100)
    _write(tmp_path, "_tmp/x.mp3", b"1" * 100)
    _write(tmp_path, ".cache/y.mp3", b"1" * 100)
    _write(tmp_path, "music/.hidden.mp3", b"1" * 100)
    res = ds.scan_duplicates(tmp_path)
    assert res["scanned"] == 1
    assert res["summary"]["duplicate_groups"] == 0


def test_scan_is_read_only(tmp_path):
    """只读保证：扫描前后文件列表、大小、内容完全一致。"""
    a = _write(tmp_path, "music/a.mp3", b"hello" * 100)
    b = _write(tmp_path, "music/b.mp3", b"hello" * 100)

    def snapshot():
        out = {}
        for dirpath, dirs, files in os.walk(tmp_path):
            for f in files:
                p = Path(dirpath) / f
                out[str(p.relative_to(tmp_path))] = (p.stat().st_size, p.read_bytes())
        return out

    before = snapshot()
    res = ds.scan_duplicates(tmp_path)
    assert res["summary"]["duplicate_groups"] == 1
    assert snapshot() == before
    assert a.exists() and b.exists()


def test_empty_and_missing_download_dir(tmp_path):
    res = ds.scan_duplicates(tmp_path)
    assert res["scanned"] == 0
    assert res["exact_groups"] == []
    assert res["summary"] == {
        "duplicate_groups": 0, "duplicate_files": 0,
        "reclaimable_bytes": 0, "same_name_groups": 0,
    }
    res2 = ds.scan_duplicates(tmp_path / "not-exist")
    assert res2["scanned"] == 0
    assert res2["exact_groups"] == []


def test_route_returns_scan_report(tmp_path, monkeypatch):
    """GET /api/files/duplicates 走下载目录并返回只读报告。"""
    from downloadkit.routes import files as files_route

    _write(tmp_path, "music/dup.mp3", b"D" * 2048)
    _write(tmp_path, "作者/music/dup.mp3", b"D" * 2048)
    monkeypatch.setattr(files_route, "get_download_dir", lambda: tmp_path)

    res = asyncio.run(files_route.api_files_duplicates())
    assert res["scanned"] == 2
    assert res["summary"]["duplicate_groups"] == 1
    assert res["exact_groups"][0]["reclaimable"] == 2048


def test_route_registered_before_param_routes():
    """静态子路由不能被参数化路由吃掉（参考 test_server_routes）。"""
    from server import app
    from downloadkit.routes import iter_routes

    route = None
    for r in iter_routes(app):
        methods = getattr(r, "methods", None) or set()
        if "GET" not in methods:
            continue
        regex = getattr(r, "path_regex", None)
        if regex and regex.match("/api/files/duplicates"):
            route = r
            break
    assert route is not None and route.path == "/api/files/duplicates"


def test_frontend_wiring():
    """按钮、接口调用、只读提示与样式都接上了。"""
    assert 'id="files-scan-dup"' in HTML
    assert "/api/files/duplicates" in JS
    assert "只读扫描：仅报告结果，不会删除或修改任何文件。" in JS
    assert "dup-report-overlay" in CSS
    assert ".dup-report-modal" in CSS
    # 报告弹窗里不提供删除（只报告）
    block = JS.split("// ===== 重复文件只读扫描")[1].split("// ===== 键盘快捷键")[0]
    assert "batch-delete" not in block
    assert "deleteOneFile" not in block
