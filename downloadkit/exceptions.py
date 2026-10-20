"""
自定义异常模块
"""

class PauseException(Exception):
    """下载暂停异常"""
    pass


class CancelException(Exception):
    """下载取消异常"""
    pass


class DownloadBudgetExceeded(Exception):
    """整首下载超过时间预算。

    与「本次源失败」不同：它表示这首歌在 8 个源上逐个试已经花光了
    允许的时间（每源 8-15s 超时，死歌最坏要 60-100 秒），应当直接
    判失败、立刻去下一首，而不是继续在后面的源上耗。

    由 download_song 抛出、批任务的 _download_func 捕获后记账为 failed。
    """
    pass
