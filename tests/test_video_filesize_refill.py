# -*- coding: utf-8 -*-
"""真机回归：B站 DASH 下载完成后，队列里的文件大小必须是**合并后真实体积**。

真机证据（2026-12-18，插件闭环探针 plugin_e2e_loop_probe.py）：
  产物  bilibili_BV1Ut5RzXEka_….mp4  实际 7538269 字节（7.2MB）
  队列  file_size=1089714 / downloaded_size=1089714（1.04MB）——只有真实值的 1/7

根因：B 站 DASH 是「视频轨 + 音频轨」两段下载，download_file 最后一次
update_progress 上报的是**音频轨**的大小；两轨合并成单个 mp4 后没人回填，
队列页就一直显示音频轨那个数。

修法：视频任务完成后按落盘产物实测大小回填 task.file_size / downloaded_size。
"""
import pytest

from downloadkit.routes import video as video_mod


def _src():
    return (video_mod.__file__)


def test_video_task_refills_real_file_size_after_merge():
    """源码级钉：完成后必须有回填真实大小的逻辑，且发生在写 _downloads 之前。"""
    src = open(_src(), encoding="utf-8").read()
    assert "回填真实文件大小" in src, "视频任务完成后没有回填真实文件大小的逻辑"
    assert "task.file_size = _real_total" in src
    assert "task.downloaded_size = _real_total" in src
    # 回填必须发生在 _downloads.update 之前，否则接口返回的仍是旧值
    i_refill = src.index("task.file_size = _real_total")
    i_sync = src.index("_downloads[task_id].update({")
    assert i_refill < i_sync, "回填写在写 _downloads 之后，接口仍返回旧大小"


@pytest.mark.asyncio
async def test_refill_uses_real_file_on_disk(monkeypatch, tmp_path):
    """行为级钉：产物落盘 7.5MB 时，回填后的 file_size 必须是 7.5MB 而不是音频轨大小。"""
    videos = tmp_path / "videos"
    videos.mkdir()
    real = videos / "bilibili_BV1Ut5RzXEka_x.mp4"
    real.write_bytes(b"0" * 7_538_269)

    monkeypatch.setattr(video_mod, "get_download_subdir", lambda sub: videos)

    from downloadkit.download_queue import DownloadTask, TaskStatus

    task = DownloadTask(task_id="t", url="u", platform="bilibili", title="x",
                        status=TaskStatus.DOWNLOADING)
    # 模拟下载器最后上报的音频轨大小（错的）
    task.file_size = 1_089_714
    task.downloaded_size = 1_089_714

    # 复用生产代码里的同一段回填逻辑
    src = open(_src(), encoding="utf-8").read()
    block = src.split("# 完成后回填真实文件大小。", 1)[1].split("# 同步到 _downloads", 1)[0]
    # 去掉 logger 依赖后直接 exec 这段逻辑
    body = block.split("try:", 1)[1]
    body = body.rsplit("except Exception as _e:", 1)[0]
    body = body.replace("logger.warning(f\"[Task] 回填真实文件大小失败: {_e}\")", "")
    ns = {"_locate_result_file": video_mod._locate_result_file,
          "get_download_subdir": video_mod.get_download_subdir, "logger": video_mod.logger}
    exec(  # noqa: S102 - 复刻生产代码路径，测的是同一段逻辑
        "def _refill(task, filenames):\n" +
        "".join("    " + ln + "\n" for ln in body.splitlines() if ln.strip()),
        ns,
    )
    ns["_refill"](task, ["bilibili_BV1Ut5RzXEka_x.mp4"])

    assert task.file_size == 7_538_269
    assert task.downloaded_size == 7_538_269
