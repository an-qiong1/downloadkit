# -*- coding: utf-8 -*-
"""M7-① 取证：播放页（/video/<id>）的封面到底挂在哪个 DOM 节点。

背景：用户反馈「直接播放页没有预览图，只有主页 hover 的才有」。
当前实现 detectPlayingWork() → extractCover(n)，n 是 video_<id> class 的祖先容器，
extractCover 第一优先 img[alt]，可能拿不到 → cover 为空。

本 probe 不改代码，只 dump 播放页上所有可能的封面来源，用来定新选择器：
  S1 video 元素的 poster / currentSrc
  S2 video 祖先链上各层容器里有多少 img、各自 src/尺寸
  S3 class 含 video_<id> 的容器内部 img 明细
  S4 页面上 douyinpic/byteimg 图片（按尺寸排序，识别头像 vs 大图）
  S5 CSS background-image
  S6 og:image / meta
  S7 插件当下上报的 preview.cover（对照）
"""
import asyncio
import json
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXT_DIR = ROOT / "extension"
OUT = Path(__file__).resolve().parent / "player_cover_diag.json"

# 固定用真实作品：奶龙那条（历史 probe 都验证过可访问）
VIDEO_ID = "7712737964660477224"
VIDEO_URL = f"https://www.douyin.com/video/{VIDEO_ID}"

DUMP_JS = """() => {
  const out = {url: location.href, steps: {}};

  // S1 可见 video 本体
  const vids = [...document.querySelectorAll('video')];
  out.steps.S1_video = vids.slice(0, 4).map(v => {
    const r = v.getBoundingClientRect();
    return {
      w: Math.round(r.width), h: Math.round(r.height),
      poster: v.getAttribute('poster') || '',
      currentSrc: (v.currentSrc || '').slice(0, 120),
      src: (v.getAttribute('src') || '').slice(0, 120),
      style: (v.getAttribute('style') || '').slice(0, 120),
    };
  });

  const big = vids.find(v => {
    const r = v.getBoundingClientRect();
    return r.width > 200 && r.height > 200;
  });

  // S2 video 祖先链每层里的 img
  out.steps.S2_ancestorImgs = [];
  if (big) {
    let n = big;
    for (let i = 0; i < 10 && n && n.tagName !== 'BODY'; i++) {
      const imgs = [...n.querySelectorAll('img')].slice(0, 6).map(im => {
        const r = im.getBoundingClientRect();
        return {
          cls: (im.className || '').toString().slice(0, 40),
          src: (im.getAttribute('src') || '').slice(0, 110),
          alt: (im.getAttribute('alt') || '').slice(0, 40),
          w: Math.round(r.width), h: Math.round(r.height),
        };
      });
      out.steps.S2_ancestorImgs.push({
        depth: i,
        tag: n.tagName,
        cls: (n.className || '').toString().slice(0, 70),
        imgCount: n.querySelectorAll('img').length,
        imgs,
      });
      n = n.parentElement;
    }
  }

  // S3 class 含 video_<id> 的容器内部
  out.steps.S3_playerContainer = [];
  document.querySelectorAll('[class*="video_"]').forEach(el => {
    const cls = String(el.className || '');
    const m = cls.match(/(^|\\s)video_(\\d{15,20})(\\s|$)/);
    if (!m) return;
    const r = el.getBoundingClientRect();
    const imgs = [...el.querySelectorAll('img')].slice(0, 8).map(im => {
      const ir = im.getBoundingClientRect();
      return {src: (im.getAttribute('src') || '').slice(0, 110),
              alt: (im.getAttribute('alt') || '').slice(0, 40),
              w: Math.round(ir.width), h: Math.round(ir.height)};
    });
    out.steps.S3_playerContainer.push({
      id: m[2], w: Math.round(r.width), h: Math.round(r.height),
      imgCount: imgs.length, imgs,
      posterVideos: [...el.querySelectorAll('video[poster]')]
        .map(v => (v.getAttribute('poster') || '').slice(0, 110)),
    });
  });

  // S4 全页 douyinpic/byteimg 图，按面积排序（大头像 vs 封面）
  out.steps.S4_douyinImgs = [...document.querySelectorAll('img')]
    .filter(im => /douyinpic|byteimg/.test(im.getAttribute('src') || ''))
    .map(im => {
      const r = im.getBoundingClientRect();
      return {src: (im.getAttribute('src') || '').slice(0, 110),
              w: Math.round(r.width), h: Math.round(r.height),
              area: Math.round(r.width * r.height),
              alt: (im.getAttribute('alt') || '').slice(0, 40)};
    })
    .sort((a, b) => b.area - a.area)
    .slice(0, 10);

  // S5 CSS background-image
  out.steps.S5_backgrounds = [];
  document.querySelectorAll('div,span,section').forEach(el => {
    const bg = getComputedStyle(el).backgroundImage || '';
    if (bg && bg !== 'none' && /url\\(/.test(bg)) {
      const r = el.getBoundingClientRect();
      if (r.width > 100 && r.height > 100) {
        out.steps.S5_backgrounds.push({
          cls: String(el.className || '').slice(0, 50),
          bg: bg.slice(0, 130),
          w: Math.round(r.width), h: Math.round(r.height),
        });
      }
    }
  });
  out.steps.S5_backgrounds = out.steps.S5_backgrounds.slice(0, 8);

  // S6 meta
  out.steps.S6_meta = {};
  document.querySelectorAll('meta[property], meta[name]').forEach(m => {
    const k = m.getAttribute('property') || m.getAttribute('name');
    const v = m.getAttribute('content') || '';
    if (/image/i.test(k) || /og:/i.test(k)) out.steps.S6_meta[k] = v.slice(0, 130);
  });

  return out;
}"""


async def sw_preview(sw):
    return await sw.evaluate(
        "async () => { const tabs = await chrome.tabs.query({});"
        " for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
        "  try { const s = await chrome.tabs.sendMessage(t.id, {type:'getState'});"
        "   if (s && s.preview) return s.preview; } catch(_) {} } return null; }")


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "url": VIDEO_URL, "snapshots": []}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_cover_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"],
        )
        sw = None
        deadline = time.time() + 25
        while time.time() < deadline:
            if ctx.service_workers:
                sw = ctx.service_workers[0]; break
            await asyncio.sleep(0.5)
        if sw is None:
            result["error"] = "SW 未启动"
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2, default=str), flush=True)
            return

        page = await ctx.new_page()
        await page.goto(VIDEO_URL, wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(12000)
        try:
            await page.evaluate("() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass

        # 多个时间点各 dump 一次：封面可能晚渲染
        for tag, wait_ms in [("t0_after_load", 0), ("t1_+3s", 3000), ("t2_+6s", 6000)]:
            if wait_ms:
                await page.wait_for_timeout(wait_ms)
            dump = await page.evaluate(DUMP_JS)
            prev = await sw_preview(sw)
            result["snapshots"].append({"tag": tag, "dump": dump,
                                        "pluginPreview": prev})
            print(f"\n========== {tag} ==========", flush=True)
            print("plugin preview.cover =",
                  json.dumps((prev or {}).get("cover", "")[:160], ensure_ascii=False), flush=True)
            print("S1_video:", json.dumps(dump["steps"]["S1_video"], ensure_ascii=False)[:600], flush=True)
            print("S3_playerContainer:", json.dumps(dump["steps"]["S3_playerContainer"], ensure_ascii=False)[:800], flush=True)
            print("S4_douyinImgs(top3):", json.dumps(dump["steps"]["S4_douyinImgs"][:3], ensure_ascii=False)[:700], flush=True)
            print("S5_backgrounds:", json.dumps(dump["steps"]["S5_backgrounds"], ensure_ascii=False)[:500], flush=True)
            print("S6_meta:", json.dumps(dump["steps"]["S6_meta"], ensure_ascii=False)[:500], flush=True)

        result["ok"] = True
        await ctx.close()

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                   encoding="utf-8")
    print("\n\nsaved ->", OUT, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
