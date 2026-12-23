"""探针：为什么 DownloadKit 的源不登录也能下？MDA 的为什么不行？

关键对比：
  DownloadKit gequbao/kuwo/kugou/soda —— 全是**第三方站点**，不是平台官方 API
  MDA 的 netease/qq/migu —— 全是**平台官方接口**，平台会校验登录态

我要验证：DownloadKit 现有源在匿名下拿到的音频，其**来源域名**是谁？
以及这些域名和网易云/QQ官方域名的区别。
"""
import asyncio
import sys
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from downloadkit.platforms import gequbao, kugou, kuwo, soda

CASES = [
    ("默", "那英", 267),
    ("海阔天空", "Beyond", 320),
    ("浮夸", "陈奕迅", 282),
]


async def probe(name, coro):
    try:
        u = await coro
        if not u:
            return None
        host = urlparse(u).hostname
        return host, u
    except Exception as e:
        print(f"  {name}: ERR {type(e).__name__}: {str(e)[:60]}")
        return None


async def main():
    print("############ 各源直链的域名（= 音频实际托管方） ############")
    for title, artist, ref in CASES:
        print(f"\n--- {title} / {artist} (参考 {ref}s) ---")
        for name, mod in [("gequbao", gequbao), ("kuwo", kuwo),
                          ("kugou", kugou), ("soda", soda)]:
            r = await probe(name, mod.search_and_get_url(title, artist))
            if r:
                host, url = r
                print(f"  {name:<9} {host:<32} {url[:70]}")
            else:
                print(f"  {name:<9} MISS")

    print("\n\n############ 平台官方域名（对照） ############")
    for h in ["music.126.net", "music.163.com", "ws.stream.qqmusic.qq.com",
              "ws.stream.qqmusic.qq.com", "freetyst.nf.migu.cn",
              "kw-er.kuwo.cn", "fsandroid.tx.kugou.com", "v5-se-ex-mc-luna.douyinvod.com",
              "kw-er.kuwo.cn"]:
        print(f"  {h}")
    print("""
  说明：
    平台官方（music.126.net / qqmusic / migu）→ 平台自己鉴权，匿名拿不到完整音频
    第三方站点（gequbao→kw-er.kuwo.cn / kugou→tx.kugou.com / soda→douyinvod）
      → 它们是**聚合/缓存**服务，用自己的账号池取流再分发，不看用户的登录态
  """)


if __name__ == "__main__":
    asyncio.run(main())
