# -*- coding: utf-8 -*-
"""M4 ffmpeg 按需化：运行时解析、按需下载校验/解压、手动指定与 utils 接入。

隔离原则：
- 工具目录、冻结态随包目录、PATH 全部指向 tmp_path；
- load_config / save_config 用内存假配置替换，不读写用户真实配置；
- _http_client 默认直接拒绝，所有下载测试注入内存假 httpx 客户端，
  绝不出网、绝不写真实 %LOCALAPPDATA%/DownloadKit/tools；
- 每个用例结束 reset_state_for_tests()，不污染模块全局状态。
"""
from __future__ import annotations

import copy
import hashlib
import io
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from downloadkit import ffmpeg_manager as fm
from downloadkit import utils


# ──────────────────────────────────────────────────────────────────────
# 隔离夹具与小工具
# ──────────────────────────────────────────────────────────────────────


def _forbidden_http(*args, **kwargs):
    raise AssertionError("测试禁止真实网络访问：该用例没有注入假的 _http_client")


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    """把 manager 的所有外部依赖重定向到 tmp_path / 内存。"""
    bundle = tmp_path / "app"
    bundle.mkdir()
    system_bin = tmp_path / "system-bin"
    system_bin.mkdir()
    tools = tmp_path / "tools"

    env = SimpleNamespace(
        tmp_path=tmp_path,
        tools=tools,
        bundle=bundle,
        system_bin=system_bin,
        config={"general": {}},
        saved=[],
    )

    def fake_load():
        return copy.deepcopy(env.config)

    def fake_save(payload):
        env.saved.append(copy.deepcopy(payload))
        for section, values in payload.items():
            if isinstance(values, dict):
                env.config.setdefault(section, {}).update(copy.deepcopy(values))
            else:
                env.config[section] = copy.deepcopy(values)

    # 冻结态：随包目录 = env.bundle，与源码项目根（可能存在的 bin/）解耦
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(bundle / "DownloadKit.exe"))
    # PATH / 工具目录 / 相关环境变量全部重定向
    monkeypatch.setenv("PATH", str(system_bin))
    monkeypatch.setenv("DOWNLOADKIT_TOOLS_DIR", str(tools))
    for var in (
        "DOWNLOADKIT_FFMPEG_ZIP_URL",
        "DOWNLOADKIT_FFMPEG_SHA256_URL",
        "DOWNLOADKIT_FFMPEG_ALLOW_NONWIN",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setattr(fm, "load_config", fake_load)
    monkeypatch.setattr(fm, "save_config", fake_save)
    monkeypatch.setattr(fm, "_proxy_for_tools", lambda: None)
    monkeypatch.setattr(fm, "_http_client", _forbidden_http)
    monkeypatch.setattr(fm, "_THREAD", None, raising=False)

    fm.reset_state_for_tests()
    yield env
    fm.reset_state_for_tests()


def _write_exe(path: Path, payload: bytes | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if payload is None:
        payload = b"MZ" + b"\x90" * 2046
    path.write_bytes(payload)
    try:
        path.chmod(0o755)
    except OSError:
        pass
    return path


def _write_pair(directory: Path) -> dict[str, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    return {
        name: _write_exe(directory / fm._tool_exe_name(name))
        for name in ("ffmpeg", "ffprobe")
    }


def _install_old_versions(env) -> dict[Path, bytes]:
    """在受管目录放一套“已有可用版本”，用于验证失败不覆盖。"""
    old_ffmpeg = b"MZ" + b"old-ffmpeg-" * 200
    old_ffprobe = b"MZ" + b"old-ffprobe-" * 200
    env.tools.mkdir(parents=True, exist_ok=True)
    files = {
        fm.managed_ffmpeg_path(): old_ffmpeg,
        fm.managed_ffprobe_path(): old_ffprobe,
    }
    for path, payload in files.items():
        path.write_bytes(payload)
    return files


def _tool_names(env) -> set[str]:
    if not env.tools.exists():
        return set()
    return {p.name for p in env.tools.iterdir()}


def _assert_old_versions_untouched(env, old: dict[Path, bytes]) -> None:
    for path, payload in old.items():
        assert path.is_file(), f"已有可用版本 {path.name} 被删除"
        assert path.read_bytes() == payload, f"已有可用版本 {path.name} 被覆盖"
    names = _tool_names(env)
    assert names == {p.name for p in old}, f"残留临时/多余文件：{names}"
    assert not any(n.endswith(".part") or n.endswith(".zip") for n in names)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha_response(expected: str, *, uppercase: bool = False):
    digest = expected.upper() if uppercase else expected
    return SimpleNamespace(status_code=200, text=f"{digest}  ffmpeg-release-essentials.zip\n")


def _make_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    return buf.getvalue()


def _exe_payload(fill: bytes, size: int) -> bytes:
    assert len(fill) >= 1 and size >= 2
    body = (fill * ((size - 2) // len(fill) + 1))[: size - 2]
    return b"MZ" + body


def _chunks(data: bytes, sizes: tuple[int, ...] = (128, 37, 1024)) -> list[bytes]:
    out = []
    offset = 0
    index = 0
    while offset < len(data):
        size = sizes[index % len(sizes)]
        out.append(data[offset: offset + size])
        offset += size
        index += 1
    return out


class FakeZipStreamResponse:
    """假 httpx 流式响应：按块吐出内存 zip，可注入取消/断流。"""

    def __init__(
        self,
        data: bytes = b"",
        *,
        status_code: int = 200,
        chunks: list[bytes] | None = None,
        content_length: int | None | object = ...,
        cancel_after: int | None = None,
        error_after: int | None = None,
        error: BaseException | None = None,
    ):
        self.status_code = status_code
        self.chunks = list(chunks) if chunks is not None else _chunks(data)
        self.headers = {}
        if status_code == 200:
            length = len(data) if content_length is ... else content_length
            if length is not None:
                self.headers["content-length"] = str(length)
        self.cancel_after = cancel_after
        self.error_after = error_after
        self.error = error
        self.chunk_sizes: list[int] = []
        self.yielded = 0

    def iter_bytes(self, chunk_size: int = 65536):
        self.chunk_sizes.append(chunk_size)
        for index, chunk in enumerate(self.chunks):
            self.yielded += 1
            yield chunk
            if self.cancel_after is not None and index == self.cancel_after:
                fm._CANCEL_EVENT.set()
            if self.error_after is not None and index == self.error_after:
                raise self.error


class _StreamContext:
    def __init__(self, response):
        self.response = response

    def __enter__(self):
        return self.response

    def __exit__(self, *exc):
        return False


class FakeHttpClient:
    def __init__(self, state, timeout, proxy):
        self.state = state
        self.timeout = timeout
        self.proxy = proxy

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, headers=None):
        self.state.get_calls.append(
            {"url": url, "headers": headers, "timeout": self.timeout, "proxy": self.proxy}
        )
        if self.state.get_exc is not None:
            raise self.state.get_exc
        return self.state.sha_response

    def stream(self, method, url, headers=None):
        self.state.stream_calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "timeout": self.timeout,
                "proxy": self.proxy,
            }
        )
        if self.state.stream_exc is not None:
            raise self.state.stream_exc
        return _StreamContext(self.state.zip_response)


class FakeHttpState:
    def __init__(
        self,
        sha_response=None,
        zip_response=None,
        *,
        get_exc: BaseException | None = None,
        stream_exc: BaseException | None = None,
    ):
        self.sha_response = sha_response
        self.zip_response = zip_response
        self.get_exc = get_exc
        self.stream_exc = stream_exc
        self.clients: list[FakeHttpClient] = []
        self.get_calls: list[dict] = []
        self.stream_calls: list[dict] = []

    def make_client(self, timeout, proxy):
        client = FakeHttpClient(self, timeout, proxy)
        self.clients.append(client)
        return client


def _valid_zip(
    *,
    ffmpeg_payload: bytes | None = None,
    ffprobe_payload: bytes | None = None,
    prefix: str = "ffmpeg-7.1-essentials_build",
) -> tuple[bytes, bytes, bytes]:
    ffmpeg_payload = ffmpeg_payload if ffmpeg_payload is not None else _exe_payload(b"\x11", 2048)
    ffprobe_payload = ffprobe_payload if ffprobe_payload is not None else _exe_payload(b"\x22", 1024)
    entries = {
        f"{prefix}/bin/ffmpeg.exe": ffmpeg_payload,
        f"{prefix}/bin/ffprobe.exe": ffprobe_payload,
        f"{prefix}/bin/ffplay.exe": _exe_payload(b"\x33", 1500),
        f"{prefix}/bin/avcodec-61.dll": _exe_payload(b"\x44", 1400),
        f"{prefix}/README.txt": b"ffmpeg docs should never be extracted",
        f"{prefix}/LICENSE": b"license text",
        "../escape.txt": b"path traversal payload",
    }
    return _make_zip(entries), ffmpeg_payload, ffprobe_payload


def _success_http(zip_bytes: bytes, *, uppercase_sha: bool = False, **zip_kwargs):
    expected = _sha256_hex(zip_bytes)
    response = FakeZipStreamResponse(zip_bytes, **zip_kwargs)
    http = FakeHttpState(_sha_response(expected, uppercase=uppercase_sha), response)
    return http, expected, response


def _run_worker(monkeypatch, http: FakeHttpState) -> None:
    monkeypatch.setattr(fm, "_http_client", http.make_client)
    fm._download_worker()


# ──────────────────────────────────────────────────────────────────────
# 目录 / 解析优先级 / 来源标记
# ──────────────────────────────────────────────────────────────────────


def test_tools_dir_env_override_and_localappdata_fallback(monkeypatch, env):
    assert fm.tools_dir() == env.tools
    assert fm.managed_ffmpeg_path() == env.tools / fm._tool_exe_name("ffmpeg")
    assert fm.managed_ffprobe_path() == env.tools / fm._tool_exe_name("ffprobe")

    monkeypatch.delenv("DOWNLOADKIT_TOOLS_DIR")
    local = env.tmp_path / "LocalAppData"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    assert fm.tools_dir() == local / "DownloadKit" / "tools" / "ffmpeg"
    assert fm.managed_ffmpeg_path() == (
        local / "DownloadKit" / "tools" / "ffmpeg" / fm._tool_exe_name("ffmpeg")
    )


@pytest.mark.parametrize("name", ["ffmpeg", "ffprobe"])
def test_resolve_tool_priority_bundled_manual_managed_system(monkeypatch, env, name):
    exe = fm._tool_exe_name(name)
    bundled = _write_exe(env.bundle / exe)
    manual_pair = _write_pair(env.tmp_path / "manual")
    managed = _write_exe(env.tools / exe)
    system = _write_exe(env.system_bin / exe)
    env.config = {
        "general": {
            "ffmpeg_path": str(manual_pair["ffmpeg"]),
            "ffprobe_path": str(manual_pair["ffprobe"]),
        }
    }

    def resolve():
        path, source = fm.resolve_tool(name)
        return (Path(path).resolve() if path else None), source

    got, source = resolve()
    assert (got, source) == (bundled.resolve(), "bundled")

    bundled.unlink()
    got, source = resolve()
    assert (got, source) == (manual_pair[name].resolve(), "manual")

    manual_pair[name].unlink()
    got, source = resolve()
    assert (got, source) == (managed.resolve(), "managed")

    managed.unlink()
    got, source = resolve()
    assert (got, source) == (system.resolve(), "system")

    system.unlink()
    assert fm.resolve_tool(name) == (None, "")


@pytest.mark.parametrize("form", ["file", "dir"])
def test_resolve_tool_manual_paths_accept_file_and_directory_forms(env, form):
    manual = _write_pair(env.tmp_path / "manual")
    env.config = {
        "general": {
            "ffmpeg_path": str(manual["ffmpeg"] if form == "file" else manual["ffmpeg"].parent),
            "ffprobe_path": str(manual["ffprobe"] if form == "file" else manual["ffprobe"].parent),
        }
    }
    for name in ("ffmpeg", "ffprobe"):
        path, source = fm.resolve_tool(name)
        assert source == "manual"
        assert Path(path).resolve() == manual[name].resolve()


def test_manual_ffmpeg_file_implicitly_reuses_sibling_ffprobe(env):
    manual = _write_pair(env.tmp_path / "manual")
    env.config = {"general": {"ffmpeg_path": str(manual["ffmpeg"])}}
    ff_path, ff_source = fm.resolve_tool("ffmpeg")
    fp_path, fp_source = fm.resolve_tool("ffprobe")
    assert (Path(ff_path).resolve(), ff_source) == (manual["ffmpeg"].resolve(), "manual")
    assert (Path(fp_path).resolve(), fp_source) == (manual["ffprobe"].resolve(), "manual")


def test_manual_ffmpeg_directory_implicitly_reuses_sibling_ffprobe(env):
    """回归：config 里 ffmpeg_path 填目录时，同目录 ffprobe 也必须被复用。"""
    manual = _write_pair(env.tmp_path / "manual")
    env.config = {"general": {"ffmpeg_path": str(manual["ffmpeg"].parent)}}
    ff_path, ff_source = fm.resolve_tool("ffmpeg")
    fp_path, fp_source = fm.resolve_tool("ffprobe")
    assert (Path(ff_path).resolve(), ff_source) == (manual["ffmpeg"].resolve(), "manual")
    assert (Path(fp_path).resolve(), fp_source) == (manual["ffprobe"].resolve(), "manual")


def test_manual_ffmpeg_without_sibling_does_not_invent_ffprobe(env):
    lone = _write_exe(env.tmp_path / "lone" / fm._tool_exe_name("ffmpeg"))
    env.config = {"general": {"ffmpeg_path": str(lone)}}
    ff_path, ff_source = fm.resolve_tool("ffmpeg")
    assert (Path(ff_path).resolve(), ff_source) == (lone.resolve(), "manual")
    assert fm.resolve_tool("ffprobe") == (None, "")


@pytest.mark.parametrize("bad_kind", ["missing_file", "missing_dir"])
@pytest.mark.parametrize("name", ["ffmpeg", "ffprobe"])
def test_invalid_manual_paths_fall_back_to_managed_then_none(env, bad_kind, name):
    missing = env.tmp_path / "gone"
    raw = str(missing) if bad_kind == "missing_dir" else str(missing / fm._tool_exe_name(name))
    env.config = {"general": {"ffmpeg_path": raw, "ffprobe_path": raw}}
    managed = _write_exe(env.tools / fm._tool_exe_name(name))
    path, source = fm.resolve_tool(name)
    assert (Path(path).resolve(), source) == (managed.resolve(), "managed")
    managed.unlink()
    assert fm.resolve_tool(name) == (None, "")


def test_invalid_manual_ffprobe_path_falls_back_to_manual_ffmpeg_sibling(env):
    manual = _write_pair(env.tmp_path / "manual")
    env.config = {
        "general": {
            "ffmpeg_path": str(manual["ffmpeg"]),
            "ffprobe_path": str(env.tmp_path / "gone" / fm._tool_exe_name("ffprobe")),
        }
    }
    fp_path, fp_source = fm.resolve_tool("ffprobe")
    assert (Path(fp_path).resolve(), fp_source) == (manual["ffprobe"].resolve(), "manual")


# ──────────────────────────────────────────────────────────────────────
# get_status 字段 / 状态提示
# ──────────────────────────────────────────────────────────────────────


def test_get_status_unavailable_fields_and_defaults(monkeypatch, env):
    status = fm.get_status()
    assert status["ok"] is True
    assert status["ffmpeg_available"] is False
    assert status["ffprobe_available"] is False
    assert status["ready"] is False
    assert status["ffmpeg_path"] == ""
    assert status["ffprobe_path"] == ""
    assert status["ffmpeg_source"] == ""
    assert status["ffprobe_source"] == ""
    assert status["managed_dir"] == str(env.tools)
    assert status["managed_exists"] is False
    assert status["manual_ffmpeg_path"] == ""
    assert status["manual_ffprobe_path"] == ""
    assert status["download_url"] == fm.FFMPEG_ZIP_URL
    assert status["approx_size_mb"] == fm.APPROX_SIZE_MB == 114
    assert status["platform_supported"] is fm.is_windows()
    assert status["message"] == "未检测到 ffmpeg，需要合并/转码时可一键下载"

    download = status["download"]
    assert download == {
        "status": "idle",
        "progress": 0.0,
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "error": "",
        "message": "",
        "sha256": "",
    }
    # 返回的是状态副本，外部改动不应污染模块全局状态
    download["status"] = "tampered"
    assert fm.get_status()["download"]["status"] == "idle"

    monkeypatch.setenv("DOWNLOADKIT_FFMPEG_ZIP_URL", "https://mirror.invalid/custom.zip")
    assert fm.get_status()["download_url"] == "https://mirror.invalid/custom.zip"


@pytest.mark.parametrize(
    ("source", "label"),
    [
        ("bundled", "随包内置"),
        ("manual", "手动指定"),
        ("managed", "按需下载缓存"),
        ("system", "系统已安装"),
    ],
)
def test_get_status_reports_source_and_availability(env, source, label):
    if source == "manual":
        manual = _write_pair(env.tmp_path / "manual")
        env.config = {
            "general": {
                "ffmpeg_path": str(manual["ffmpeg"]),
                "ffprobe_path": str(manual["ffprobe"]),
            }
        }
        expected = manual
    else:
        directory = {
            "bundled": env.bundle,
            "managed": env.tools,
            "system": env.system_bin,
        }[source]
        expected = _write_pair(directory)

    status = fm.get_status()
    assert status["ok"] is True
    assert status["ffmpeg_available"] is True
    assert status["ffprobe_available"] is True
    assert status["ready"] is True
    assert status["ffmpeg_source"] == source
    assert status["ffprobe_source"] == source
    assert Path(status["ffmpeg_path"]).resolve() == expected["ffmpeg"].resolve()
    assert Path(status["ffprobe_path"]).resolve() == expected["ffprobe"].resolve()
    assert status["managed_exists"] is (source == "managed")
    assert status["message"] == f"ffmpeg 可用（{label}）"
    if source == "manual":
        assert status["manual_ffmpeg_path"] == str(expected["ffmpeg"])
        assert status["manual_ffprobe_path"] == str(expected["ffprobe"])
    else:
        assert status["manual_ffmpeg_path"] == ""
        assert status["manual_ffprobe_path"] == ""


def test_get_status_ready_requires_both_ffmpeg_and_ffprobe(env):
    _write_exe(fm.managed_ffmpeg_path())
    status = fm.get_status()
    assert status["ffmpeg_available"] is True
    assert status["ffprobe_available"] is False
    assert status["ready"] is False
    assert status["ffmpeg_source"] == "managed"
    assert status["ffprobe_source"] == ""
    assert status["managed_exists"] is True
    assert status["message"] == "ffmpeg 可用（按需下载缓存）"

    _write_exe(fm.managed_ffprobe_path())
    status = fm.get_status()
    assert status["ready"] is True
    assert status["ffprobe_source"] == "managed"


@pytest.mark.parametrize(
    ("updates", "expected"),
    [
        ({}, "未检测到 ffmpeg，需要合并/转码时可一键下载"),
        ({"status": "downloading", "progress": 0.25}, "正在下载 ffmpeg…"),
        ({"status": "extracting", "progress": 0.99}, "正在解压 ffmpeg…"),
        ({"status": "error", "error": "SHA256 不匹配"}, "SHA256 不匹配"),
        ({"status": "error", "error": ""}, "ffmpeg 下载失败"),
        ({"status": "cancelled", "message": "已取消下载 ffmpeg"}, "未检测到 ffmpeg，需要合并/转码时可一键下载"),
        ({"status": "done", "progress": 1.0}, "未检测到 ffmpeg，需要合并/转码时可一键下载"),
    ],
)
def test_get_status_message_for_download_states(env, updates, expected):
    fm._set_state(**updates)
    status = fm.get_status()
    assert status["message"] == expected
    assert status["download"]["status"] == updates.get("status", "idle")


def test_get_status_available_message_wins_over_download_error(env):
    _write_pair(env.tools)
    fm._set_state(status="error", error="上次下载失败")
    status = fm.get_status()
    assert status["message"] == "ffmpeg 可用（按需下载缓存）"
    assert status["download"]["status"] == "error"
    assert status["download"]["error"] == "上次下载失败"


# ──────────────────────────────────────────────────────────────────────
# set_manual_paths（/api/tools/ffmpeg/select 的业务实现）
# ──────────────────────────────────────────────────────────────────────


def test_set_manual_paths_file_form_auto_reuses_sibling(env):
    manual = _write_pair(env.tmp_path / "manual")
    result = fm.set_manual_paths(str(manual["ffmpeg"]))
    ff = manual["ffmpeg"].resolve()
    fp = manual["ffprobe"].resolve()
    assert result["ok"] is True
    assert result["message"].startswith("已使用手动指定的 ffmpeg：")
    assert "未找到同目录 ffprobe" not in result["message"]
    assert env.saved[-1] == {
        "general": {"ffmpeg_path": str(ff), "ffprobe_path": str(fp)}
    }
    assert result["manual_ffmpeg_path"] == str(ff)
    assert result["manual_ffprobe_path"] == str(fp)
    assert result["ffmpeg_source"] == "manual"
    assert result["ffprobe_source"] == "manual"
    assert result["ready"] is True


def test_set_manual_paths_accepts_directories_and_strips_quotes(env):
    ff_dir = env.tmp_path / "ff-dir"
    fp_dir = env.tmp_path / "fp-dir"
    ff = _write_exe(ff_dir / fm._tool_exe_name("ffmpeg"))
    fp = _write_exe(fp_dir / fm._tool_exe_name("ffprobe"))
    result = fm.set_manual_paths(f'  "{ff_dir}"  ', f' "{fp_dir}" ')
    assert result["ok"] is True
    assert "未找到同目录 ffprobe" not in result["message"]
    saved = env.saved[-1]["general"]
    assert saved == {
        "ffmpeg_path": str(ff.resolve()),
        "ffprobe_path": str(fp.resolve()),
    }
    assert result["ffmpeg_source"] == "manual"
    assert result["ffprobe_source"] == "manual"
    assert result["ready"] is True


def test_set_manual_paths_explicit_ffprobe_overrides_sibling(env):
    ff_dir = env.tmp_path / "ff-dir"
    other_dir = env.tmp_path / "other"
    ff = _write_exe(ff_dir / fm._tool_exe_name("ffmpeg"))
    _write_exe(ff_dir / fm._tool_exe_name("ffprobe"))  # 同目录有个“错误”的 sibling
    other_fp = _write_exe(other_dir / fm._tool_exe_name("ffprobe"))
    result = fm.set_manual_paths(str(ff), str(other_fp))
    saved = env.saved[-1]["general"]
    assert saved["ffmpeg_path"] == str(ff.resolve())
    assert saved["ffprobe_path"] == str(other_fp.resolve())
    assert Path(result["ffprobe_path"]).resolve() == other_fp.resolve()


def test_set_manual_paths_without_sibling_ffprobe_saves_empty_with_note(env):
    lone = _write_exe(env.tmp_path / "lone" / fm._tool_exe_name("ffmpeg"))
    result = fm.set_manual_paths(str(lone))
    assert result["ok"] is True
    assert "未找到同目录 ffprobe" in result["message"]
    assert env.saved[-1] == {
        "general": {"ffmpeg_path": str(lone.resolve()), "ffprobe_path": ""}
    }
    assert result["ffmpeg_available"] is True
    assert result["ffprobe_available"] is False
    assert result["ready"] is False
    assert result["ffmpeg_source"] == "manual"
    assert result["ffprobe_source"] == ""
    assert result["ffprobe_path"] == ""


def test_set_manual_paths_empty_values_clear_configuration(env):
    env.config = {
        "general": {
            "ffmpeg_path": str(env.tmp_path / "old" / "ffmpeg.exe"),
            "ffprobe_path": str(env.tmp_path / "old" / "ffprobe.exe"),
        }
    }
    result = fm.set_manual_paths("   ", "")
    assert env.saved[-1] == {
        "general": {"ffmpeg_path": "", "ffprobe_path": ""}
    }
    assert result["ok"] is True
    assert result["message"] == "已清除手动指定的 ffmpeg 路径"
    assert result["manual_ffmpeg_path"] == ""
    assert result["manual_ffprobe_path"] == ""
    assert result["ffmpeg_source"] == ""
    assert result["ready"] is False


def test_set_manual_paths_rejects_ffprobe_without_ffmpeg(env):
    fp = _write_exe(env.tmp_path / "fp" / fm._tool_exe_name("ffprobe"))
    with pytest.raises(fm.FFmpegToolError, match="请选择 ffmpeg.exe 文件"):
        fm.set_manual_paths("", str(fp))
    assert env.saved == []


@pytest.mark.parametrize("form", ["missing_file", "missing_dir"])
def test_set_manual_paths_rejects_missing_ffmpeg_and_keeps_old_config(env, form):
    old = {
        "general": {
            "ffmpeg_path": str(env.tmp_path / "old" / "ffmpeg.exe"),
            "ffprobe_path": "",
        }
    }
    env.config = copy.deepcopy(old)
    missing = env.tmp_path / "gone"
    raw = str(missing) if form == "missing_dir" else str(missing / "ffmpeg.exe")
    with pytest.raises(fm.FFmpegToolError, match="找不到 ffmpeg 文件"):
        fm.set_manual_paths(raw)
    assert env.saved == []
    assert env.config == old


def test_set_manual_paths_rejects_missing_explicit_ffprobe(env):
    ff = _write_exe(env.tmp_path / "ff" / fm._tool_exe_name("ffmpeg"))
    with pytest.raises(fm.FFmpegToolError, match="找不到 ffprobe 文件"):
        fm.set_manual_paths(str(ff), str(env.tmp_path / "gone" / "ffprobe.exe"))
    assert env.saved == []
    assert env.config == {"general": {}}


# ──────────────────────────────────────────────────────────────────────
# start_download / cancel_download（不启动真实后台线程/网络）
# ──────────────────────────────────────────────────────────────────────


def test_start_download_spawns_daemon_worker_and_is_idempotent_while_active(monkeypatch, env):
    created = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None, **kwargs):
            self.target = target
            self.daemon = daemon
            self.name = name
            self.kwargs = kwargs
            self.started = False
            created.append(self)

        def start(self):
            self.started = True

    monkeypatch.setattr(fm, "threading", SimpleNamespace(Thread=FakeThread))
    result = fm.start_download()
    assert result["download"]["status"] == "downloading"
    assert result["download"]["progress"] == 0.0
    assert result["download"]["message"] == "正在连接下载源…"
    assert len(created) == 1
    worker = created[0]
    assert worker.target is fm._download_worker
    assert worker.daemon is True
    assert worker.name == "downloadkit-ffmpeg"
    assert worker.started is True
    assert worker.kwargs == {}
    assert fm._THREAD is worker

    # 已处于 downloading/extracting 时再次点击：不重复起线程，直接回当前状态
    again = fm.start_download()
    assert again["download"]["status"] == "downloading"
    assert len(created) == 1
    fm._set_state(status="extracting")
    third = fm.start_download()
    assert third["download"]["status"] == "extracting"
    assert len(created) == 1


def test_start_download_refuses_non_windows_without_override(monkeypatch, env):
    created = []

    class FakeThread:
        def __init__(self, target=None, daemon=None, name=None):
            self.target = target
            self.daemon = daemon
            self.name = name
            created.append(self)

        def start(self):
            pass

    monkeypatch.setattr(fm, "is_windows", lambda: False)
    monkeypatch.setattr(fm, "threading", SimpleNamespace(Thread=FakeThread))
    monkeypatch.delenv("DOWNLOADKIT_FFMPEG_ALLOW_NONWIN", raising=False)
    with pytest.raises(fm.FFmpegToolError, match="仅提供 Windows 版 ffmpeg"):
        fm.start_download()
    assert created == []
    assert fm.get_status()["download"]["status"] == "idle"

    monkeypatch.setenv("DOWNLOADKIT_FFMPEG_ALLOW_NONWIN", "1")
    allowed = fm.start_download()
    assert allowed["download"]["status"] == "downloading"
    assert len(created) == 1
    assert created[0].target is fm._download_worker


def test_cancel_download_sets_event_only_while_active(env):
    idle = fm.cancel_download()
    assert idle["download"]["status"] == "idle"
    assert fm._CANCEL_EVENT.is_set() is False

    fm._set_state(status="downloading")
    active = fm.cancel_download()
    assert fm._CANCEL_EVENT.is_set() is True
    assert active["download"]["status"] == "downloading"
    assert active["download"]["message"] == "正在取消下载…"

    fm.reset_state_for_tests()
    assert fm._CANCEL_EVENT.is_set() is False
    fm._set_state(status="extracting")
    extracting = fm.cancel_download()
    assert fm._CANCEL_EVENT.is_set() is True
    assert extracting["download"]["message"] == "正在取消下载…"
    assert extracting["download"]["status"] == "extracting"


@pytest.mark.parametrize("status", ["idle", "error", "done", "cancelled"])
def test_cancel_download_ignored_when_not_active(env, status):
    fm._set_state(status=status)
    result = fm.cancel_download()
    assert fm._CANCEL_EVENT.is_set() is False
    assert result["download"]["status"] == status


# ──────────────────────────────────────────────────────────────────────
# 下载 worker：成功路径（流式 → SHA256 → 仅解出两个 exe → 原子落盘）
# ──────────────────────────────────────────────────────────────────────


def test_worker_stream_download_verifies_sha_extracts_only_exes_and_atomically_installs(
    monkeypatch, env
):
    old = _install_old_versions(env)
    zip_bytes, ffmpeg_payload, ffprobe_payload = _valid_zip()
    http, expected_sha, response = _success_http(zip_bytes, uppercase_sha=True)
    monkeypatch.setenv("DOWNLOADKIT_FFMPEG_ZIP_URL", "https://mirror.invalid/ffmpeg.zip")
    monkeypatch.setenv(
        "DOWNLOADKIT_FFMPEG_SHA256_URL", "https://mirror.invalid/ffmpeg.zip.sha256"
    )
    monkeypatch.setattr(fm, "_proxy_for_tools", lambda: "http://127.0.0.1:7890")

    real_replace = fm.os.replace
    replacements = []

    def recording_replace(src, dst):
        src, dst = Path(src), Path(dst)
        assert src.is_file(), f"原子替换前源文件不存在：{src}"
        replacements.append((src, dst))
        return real_replace(src, dst)

    monkeypatch.setattr(fm.os, "replace", recording_replace)
    _run_worker(monkeypatch, http)

    # 请求目标 / UA / proxy / 流式分块
    assert [c["url"] for c in http.get_calls] == ["https://mirror.invalid/ffmpeg.zip.sha256"]
    assert http.get_calls[0]["headers"] == {"User-Agent": "DownloadKit-FFmpegSetup/1.0"}
    assert len(http.stream_calls) == 1
    stream_call = http.stream_calls[0]
    assert stream_call["method"] == "GET"
    assert stream_call["url"] == "https://mirror.invalid/ffmpeg.zip"
    assert stream_call["headers"] == {"User-Agent": "DownloadKit-FFmpegSetup/1.0"}
    assert all(c.proxy == "http://127.0.0.1:7890" for c in http.clients)
    assert http.clients[0].timeout == 20.0
    assert isinstance(http.clients[1].timeout, fm.httpx.Timeout)
    assert response.chunk_sizes == [fm.CHUNK_SIZE]
    assert len(response.chunks) > 1
    assert response.yielded == len(response.chunks)

    # 状态：完成、哈希/字节数与临时文件清理
    state = dict(fm._STATE)
    assert state["status"] == "done"
    assert state["progress"] == 1.0
    assert state["downloaded_bytes"] == len(zip_bytes)
    assert state["total_bytes"] == len(zip_bytes)
    assert state["error"] == ""
    assert state["message"] == "ffmpeg / ffprobe 已就绪"
    assert state["sha256"] == expected_sha

    # 只落盘两个 exe：旧版本被新内容替换，无关文件一律不落盘
    assert _tool_names(env) == {
        fm.managed_ffmpeg_path().name,
        fm.managed_ffprobe_path().name,
    }
    assert fm.managed_ffmpeg_path().read_bytes() == ffmpeg_payload
    assert fm.managed_ffprobe_path().read_bytes() == ffprobe_payload
    assert fm.managed_ffmpeg_path().read_bytes() != old[fm.managed_ffmpeg_path()]
    assert not (env.tmp_path / "escape.txt").exists()
    assert "ffplay.exe" not in _tool_names(env)
    assert "README.txt" not in _tool_names(env)
    assert "avcodec-61.dll" not in _tool_names(env)

    # 原子落盘：两个 .part 先写完整，再逐个 os.replace 到最终路径
    assert replacements == [
        (env.tools / "ffmpeg.exe.part", fm.managed_ffmpeg_path()),
        (env.tools / "ffprobe.exe.part", fm.managed_ffprobe_path()),
    ]

    status = fm.get_status()
    assert status["ready"] is True
    assert status["ffmpeg_source"] == "managed"
    assert status["ffprobe_source"] == "managed"
    assert status["message"] == "ffmpeg 可用（按需下载缓存）"


def test_worker_accepts_root_level_members_case_insensitively(monkeypatch, env):
    ffmpeg_payload = _exe_payload(b"\x51", 1200)
    ffprobe_payload = _exe_payload(b"\x52", 1100)
    zip_bytes = _make_zip(
        {
            "FFMPEG.EXE": ffmpeg_payload,
            "ffprobe.exe": ffprobe_payload,
            "ffplay.exe": _exe_payload(b"\x53", 1100),
            "README.txt": b"ignored",
        }
    )
    http, _, _ = _success_http(zip_bytes)
    _run_worker(monkeypatch, http)
    state = dict(fm._STATE)
    assert state["status"] == "done"
    assert _tool_names(env) == {
        fm.managed_ffmpeg_path().name,
        fm.managed_ffprobe_path().name,
    }
    assert fm.managed_ffmpeg_path().read_bytes() == ffmpeg_payload
    assert fm.managed_ffprobe_path().read_bytes() == ffprobe_payload


# ──────────────────────────────────────────────────────────────────────
# 下载 worker：校验失败 / 格式失败 / 取消失败均清理且不覆盖旧版本
# ──────────────────────────────────────────────────────────────────────


def test_worker_rejects_sha256_mismatch_cleans_temp_and_preserves_installed(monkeypatch, env):
    old = _install_old_versions(env)
    zip_bytes, _, _ = _valid_zip()
    actual = _sha256_hex(zip_bytes)
    wrong = ("0" if actual[0] != "0" else "1") + actual[1:]
    response = FakeZipStreamResponse(zip_bytes)
    http = FakeHttpState(_sha_response(wrong), response)
    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "error"
    assert "SHA256 不匹配" in state["error"]
    assert state["message"] == state["error"]
    assert state["sha256"] == wrong
    assert response.yielded == len(response.chunks)  # 确实完整下载后才校验
    _assert_old_versions_untouched(env, old)


def test_worker_rejects_non_zip_archive_even_when_sha_matches(monkeypatch, env):
    old = _install_old_versions(env)
    not_zip = b"this is definitely not a zip archive" * 4
    http, _, _ = _success_http(not_zip)
    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "error"
    assert "ffmpeg 压缩包格式异常" in state["error"]
    _assert_old_versions_untouched(env, old)


@pytest.mark.parametrize("missing_name", ["ffmpeg.exe", "ffprobe.exe"])
def test_worker_rejects_archive_missing_required_exe(monkeypatch, env, missing_name):
    old = _install_old_versions(env)
    ffmpeg_payload = _exe_payload(b"\x61", 2048)
    ffprobe_payload = _exe_payload(b"\x62", 2048)
    entries = {
        "ffmpeg-build/bin/ffmpeg.exe": ffmpeg_payload,
        "ffmpeg-build/bin/ffprobe.exe": ffprobe_payload,
        "ffmpeg-build/README.txt": b"docs",
    }
    entries.pop(f"ffmpeg-build/bin/{missing_name}")
    zip_bytes = _make_zip(entries)
    http, _, _ = _success_http(zip_bytes)
    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "error"
    assert "缺少 ffmpeg.exe / ffprobe.exe" in state["error"]
    _assert_old_versions_untouched(env, old)


@pytest.mark.parametrize(
    ("bad_member", "bad_payload", "expected_error"),
    [
        pytest.param("ffmpeg.exe", b"MZ" + b"\x00" * 100, "体积过小", id="ffmpeg-too-small"),
        pytest.param("ffprobe.exe", b"MZ" + b"\x00" * 100, "体积过小", id="ffprobe-too-small"),
        pytest.param(
            "ffmpeg.exe", b"ZM" + b"\x00" * 2046, "不是有效的 Windows 程序", id="ffmpeg-bad-mz"
        ),
        pytest.param(
            "ffprobe.exe", b"ZM" + b"\x00" * 2046, "不是有效的 Windows 程序", id="ffprobe-bad-mz"
        ),
    ],
)
def test_worker_rejects_invalid_exe_payloads(monkeypatch, env, bad_member, bad_payload, expected_error):
    old = _install_old_versions(env)
    ffmpeg_payload = _exe_payload(b"\x71", 2048)
    ffprobe_payload = _exe_payload(b"\x72", 2048)
    if bad_member == "ffmpeg.exe":
        ffmpeg_payload = bad_payload
    else:
        ffprobe_payload = bad_payload
    zip_bytes, _, _ = _valid_zip(
        ffmpeg_payload=ffmpeg_payload, ffprobe_payload=ffprobe_payload
    )
    http, _, _ = _success_http(zip_bytes)
    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "error"
    assert expected_error in state["error"]
    assert state["message"] == state["error"]
    _assert_old_versions_untouched(env, old)


@pytest.mark.parametrize(
    ("case", "expected_error"),
    [
        ("sha_http_503", "获取 ffmpeg 校验值失败（HTTP 503）"),
        ("sha_bad_format", "ffmpeg 校验值格式异常"),
        ("sha_network", "获取 ffmpeg 校验值失败：连接失败"),
        ("zip_http_404", "下载 ffmpeg 失败（HTTP 404）"),
    ],
)
def test_worker_reports_checksum_and_http_failures(monkeypatch, env, case, expected_error):
    old = _install_old_versions(env)
    zip_bytes, _, _ = _valid_zip()
    actual = _sha256_hex(zip_bytes)
    zip_response = FakeZipStreamResponse(zip_bytes)
    if case == "sha_http_503":
        http = FakeHttpState(
            SimpleNamespace(status_code=503, text="Service Unavailable"), zip_response
        )
    elif case == "sha_bad_format":
        http = FakeHttpState(
            SimpleNamespace(status_code=200, text="<html>no sha256 here</html>"), zip_response
        )
    elif case == "sha_network":
        http = FakeHttpState(get_exc=ConnectionError("连接失败"))
    elif case == "zip_http_404":
        http = FakeHttpState(_sha_response(actual), FakeZipStreamResponse(status_code=404))
    else:  # pragma: no cover - 参数表保护
        raise AssertionError(case)

    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "error"
    assert state["error"] == expected_error
    assert state["message"] == expected_error
    assert len(http.get_calls) == 1
    if case == "zip_http_404":
        assert len(http.stream_calls) == 1
        assert zip_response.yielded == 0
    else:
        assert http.stream_calls == []
    _assert_old_versions_untouched(env, old)


def test_worker_network_error_mid_stream_cleans_partial_zip_and_preserves_installed(
    monkeypatch, env
):
    old = _install_old_versions(env)
    zip_bytes, _, _ = _valid_zip()
    http, _, response = _success_http(
        zip_bytes, error_after=0, error=ConnectionError("连接中断")
    )
    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "error"
    assert state["error"] == "下载 ffmpeg 失败：连接中断"
    assert state["message"] == state["error"]
    assert response.yielded == 1
    assert len(response.chunks) > 1
    _assert_old_versions_untouched(env, old)


def test_worker_cancel_during_stream_cleans_temp_and_preserves_installed(monkeypatch, env):
    old = _install_old_versions(env)
    zip_bytes, _, _ = _valid_zip()
    http, expected_sha, response = _success_http(
        zip_bytes, chunks=_chunks(zip_bytes, sizes=(16,)), cancel_after=0
    )
    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "cancelled"
    assert state["progress"] == 0.0
    assert state["downloaded_bytes"] == 0
    assert state["error"] == ""
    assert state["message"] == "已取消下载 ffmpeg"
    assert state["sha256"] == expected_sha
    assert response.yielded < len(response.chunks)
    _assert_old_versions_untouched(env, old)


@pytest.mark.parametrize("cancel_on_check", [1, 2, 3, 4])
def test_worker_cancel_during_extraction_cleans_partial_parts_and_preserves_installed(
    monkeypatch, env, cancel_on_check
):
    old = _install_old_versions(env)
    zip_bytes, _, _ = _valid_zip()
    http, _, _ = _success_http(zip_bytes)

    class CancelWhenExtracting:
        """模拟：下载/哈希完成后、解压写 .part 的各个检查点用户点了取消。"""

        def __init__(self, flip_on):
            self.extracting_checks = 0
            self.flip_on = flip_on
            self.forced = False

        def clear(self):
            self.extracting_checks = 0
            self.forced = False

        def set(self):
            self.forced = True

        def is_set(self):
            if self.forced:
                return True
            if fm._STATE.get("status") == "extracting":
                self.extracting_checks += 1
                return self.extracting_checks >= self.flip_on
            return False

    cancel_event = CancelWhenExtracting(cancel_on_check)
    monkeypatch.setattr(fm, "_CANCEL_EVENT", cancel_event)
    _run_worker(monkeypatch, http)

    state = dict(fm._STATE)
    assert state["status"] == "cancelled"
    assert state["progress"] == 0.0
    assert state["error"] == ""
    assert state["message"] == "已取消安装 ffmpeg"
    assert cancel_event.extracting_checks == cancel_on_check
    _assert_old_versions_untouched(env, old)


# ──────────────────────────────────────────────────────────────────────
# utils.resolve_ffmpeg / resolve_ffprobe 接入 manager 的优先级行为
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("name", "resolver"),
    [("ffmpeg", utils.resolve_ffmpeg), ("ffprobe", utils.resolve_ffprobe)],
)
def test_utils_resolvers_follow_manager_priority(env, name, resolver):
    exe = fm._tool_exe_name(name)
    bundled = _write_exe(env.bundle / exe)
    manual_pair = _write_pair(env.tmp_path / "manual")
    managed = _write_exe(env.tools / exe)
    system = _write_exe(env.system_bin / exe)
    env.config = {
        "general": {
            "ffmpeg_path": str(manual_pair["ffmpeg"]),
            "ffprobe_path": str(manual_pair["ffprobe"]),
        }
    }

    assert Path(resolver()).resolve() == bundled.resolve()
    bundled.unlink()
    assert Path(resolver()).resolve() == manual_pair[name].resolve()
    manual_pair[name].unlink()
    assert Path(resolver()).resolve() == managed.resolve()
    managed.unlink()
    assert Path(resolver()).resolve() == system.resolve()
    system.unlink()
    assert resolver() is None


@pytest.mark.parametrize(
    ("name", "resolver"),
    [("ffmpeg", utils.resolve_ffmpeg), ("ffprobe", utils.resolve_ffprobe)],
)
def test_utils_resolvers_fall_back_to_portable_bin_then_path_when_manager_fails(
    monkeypatch, env, name, resolver
):
    exe = fm._tool_exe_name(name)

    def broken_manager(*args, **kwargs):
        raise RuntimeError("manager unavailable")

    monkeypatch.setattr(fm, "resolve_tool", broken_manager)
    portable = _write_exe(env.bundle / exe)
    assert Path(resolver()).resolve() == portable.resolve()
    portable.unlink()

    system = _write_exe(env.system_bin / exe)
    assert Path(resolver()).resolve() == system.resolve()
