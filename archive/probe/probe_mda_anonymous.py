"""探针：MDA 在**完全匿名**状态下，各平台各音质档位实际能给什么。

要回答的问题：用户没有 VIP，不登录能下载到吗？能拿到多少码率？
逐个平台 × 逐个 quality 实测，输出平台声称 vs 解码实况。
"""
import asyncio
import sys
from pathlib import Path

SKILL_ROOT = Path(r"C:\Users\AQ\AppData\Local\MusicDownloadAssistant\releases\2.7.0")
sys.path.insert(0, str(SKILL_ROOT))

from music_assistant.models import AssistantError, Track  # noqa: E402


async def probe_netease():
    from music_assistant.providers.netease import NeteaseProvider
    p = NeteaseProvider(use_credentials=False)   # 纯匿名
    print("=== 网易云（匿名）===")
    print("  auth:", p.auth_status())
    t = Track(provider='netease', id='186016', title='晴天', artist='周杰伦',
              album='叶惠美', duration_ms=269000)
    for q in ("best", "mp3", "standard"):
        try:
            s = p.stream(t, q)
            print(f"  quality={q:<9} -> actual={s.actual_quality:<10} bitrate={s.bitrate} "
                  f"size={s.size} trial={s.trial} url={s.url[:60]}")
        except AssistantError as e:
            print(f"  quality={q:<9} -> ERR[{e.code}] {e}")
        except Exception as e:
            print(f"  quality={q:<9} -> EXC {type(e).__name__}: {str(e)[:80]}")


async def probe_qq():
    print("\n=== QQ（匿名）===")
    from music_assistant.providers.qq import QQProvider
    try:
        p = QQProvider(use_credentials=False)
    except TypeError:
        p = QQProvider()
    try:
        st = p.auth_status()
        print("  auth:", st)
    except Exception as e:
        print(f"  auth ERR: {e}")
    t = Track(provider='qq', id='0039MnYb0qxYhV', title='晴天', artist='周杰伦',
              album='叶惠美', duration_ms=269000)
    for q in ("best", "mp3"):
        try:
            s = await p.stream(t, q)
            print(f"  quality={q:<9} -> actual={s.actual_quality:<10} bitrate={s.bitrate} "
                  f"size={s.size} trial={s.trial}")
            print(f"      url={s.url[:100]}")
        except AssistantError as e:
            print(f"  quality={q:<9} -> ERR[{e.code}] {e}")
        except Exception as e:
            print(f"  quality={q:<9} -> EXC {type(e).__name__}: {str(e)[:100]}")


async def probe_migu():
    print("\n=== 咪咕（匿名官方路线）===")
    from music_assistant.providers.migu import MiguProvider
    try:
        p = MiguProvider()
    except Exception as e:
        print(f"  构造失败: {e}")
        return
    t = Track(provider='migu', id='60054701923:600902000006889366', title='晴天',
              artist='周杰伦', album='叶惠美', duration_ms=270000)
    for q in ("best", "mp3", "standard"):
        try:
            s = await p.stream(t, q)
            print(f"  quality={q:<9} -> actual={s.actual_quality:<10} bitrate={s.bitrate} "
                  f"size={s.size} trial={s.trial}")
        except AssistantError as e:
            print(f"  quality={q:<9} -> ERR[{e.code}] {e}")
        except Exception as e:
            print(f"  quality={q:<9} -> EXC {type(e).__name__}: {str(e)[:100]}")


async def main():
    for fn in (probe_netease, probe_qq, probe_migu):
        try:
            await fn()
        except Exception as e:
            print(f"  整体失败: {type(e).__name__}: {e}")


if __name__ == "__main__":
    asyncio.run(main())
