# -*- coding: utf-8 -*-
"""M2 取证：全屏播放页 / 推荐流里"正在播放"的作品怎么识别。
真实路径：首页 → 点卡片进弹层 → 点弹层里的"进入全屏/下一集" → 全屏沉浸播放。
记录每一步 URL、可见 video、播放器容器、DOM 上挂的 aweme_id 来源、SW preview。
重点找：不依赖 URL 也能读出当前 awemeId 的 DOM 信号（data 属性/链接/React fiber/全局数据）。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "fullscreen_dom_diag.json"

# 从可见 video 往上找 12 层，收集任何带 aweme_id 信号的东西
SIGNAL_JS = """() => {
  const out = {url: location.href, path: location.pathname, search: location.search};
  const vids = [...document.querySelectorAll('video')].filter(v => {
    const r = v.getBoundingClientRect(); return r.width > 200 && r.height > 200;
  });
  out.visibleVideos = vids.slice(0, 3).map(v => {
    const r = v.getBoundingClientRect();
    return {src: (v.currentSrc || v.src || '').slice(0, 100), ready: v.readyState,
            w: Math.round(r.width), h: Math.round(r.height)};
  });
  // 收集 DOM 上的 aweme_id 信号
  const signals = new Set();
  const walk = (root) => {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll('[data-aweme-id], [data-id], [aweme_id], [data-e2e]').forEach(el => {
      for (const a of ['data-aweme-id','data-id','aweme_id','data-e2e']) {
        const v = el.getAttribute(a);
        if (v && /^\\d{15,20}$/.test(v)) signals.add(a + '=' + v);
      }
    });
    root.querySelectorAll('a[href*="/video/"], a[href*="/note/"]').forEach(a => {
      const m = (a.getAttribute('href')||'').match(/\\/(video|note)\\/(\\d{15,20})/);
      if (m) signals.add('href=' + m[2]);
    });
  };
  walk(document);
  out.idSignals = [...signals].slice(0, 15);

  // 从可见 video 往上找带 awemeId 信号的祖先 / React fiber
  if (vids.length) {
    let n = vids[0];
    const chain = [];
    for (let i = 0; i < 12 && n && n.tagName !== 'BODY'; i++) {
      const cls = (n.className || '').toString().slice(0, 60);
      const id = n.id || '';
      const da = n.getAttribute && (n.getAttribute('data-aweme-id') || n.getAttribute('data-id') || '');
      chain.push({tag: n.tagName, cls, id, dataId: da});
      n = n.parentElement;
    }
    out.videoAncestors = chain;
    // React fiber：从 video 元素找 __reactFiber$ 键，向上翻 memoizedProps 找 awemeId
    try {
      const fk = Object.keys(vids[0]).find(k => k.startsWith('__reactFiber$'));
      if (fk) {
        let f = vids[0][fk], found = null, depth = 0;
        while (f && depth < 30) {
          const p = f.memoizedProps;
          if (p) {
            for (const key of ['awemeId','aweme_id','aweme','item','videoId','id']) {
              const v = p[key];
              if (typeof v === 'string' && /^\\d{15,20}$/.test(v)) { found = key+'='+v; break; }
              if (v && typeof v === 'object') {
                const id2 = v.aweme_id || v.awemeId || v.id;
                if (typeof id2 === 'string' && /^\\d{15,20}$/.test(id2)) { found = key+'.id='+id2; break; }
              }
            }
          }
          if (found) break;
          f = f.return; depth++;
        }
        out.reactFiberId = found || null;
      } else out.reactFiberId = 'no-fiber-key';
    } catch (e) { out.reactFiberErr = String(e).slice(0, 100); }
  }
  return out;
}"""


async def sw_state(sw):
    try:
        return await sw.evaluate(
            "async () => { const tabs = await chrome.tabs.query({});"
            " for (const t of tabs) { if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            " try { const s = await globalThis.__dlk.getStateForTab(t.id); if (s && s.preview) return s; }"
            " catch (_) {} } return null; }")
    except Exception as e:
        return {"error": str(e)[:120]}


async def main():
    from playwright.async_api import async_playwright
    res = {"snapshots": []}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_full_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"],
        )
        sw = None
        for _ in range(40):
            if ctx.service_workers:
                sw = ctx.service_workers[0]; break
            await asyncio.sleep(0.5)
        res["sw"] = bool(sw)

        page = await ctx.new_page()
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate("() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
        except Exception:
            pass

        async def snap(label):
            try:
                dom = await page.evaluate(SIGNAL_JS)
            except Exception as e:
                dom = {"error": str(e)[:150]}
            st = await sw_state(sw) if sw else None
            res["snapshots"].append({"label": label, "dom": dom,
                                     "swPreview": (st or {}).get("preview")})
            print(f"[{label}] url={dom.get('url','?')[:90]} signals={dom.get('idSignals',[])[:5]} "
                  f"fiber={dom.get('reactFiberId')} swId={((st or {}).get('preview') or {}).get('awemeId')}", flush=True)

        await snap("home")

        # 点第一张可见卡片 → 弹层
        pos = await page.evaluate(
            "() => { const cards=[...document.querySelectorAll('[data-aweme-id], a[href*=\"/video/\"]')];"
            " for (const c of cards) { const r=c.getBoundingClientRect();"
            " if (r.width>80 && r.height>80 && c.offsetParent!==null)"
            " return {x:r.x+r.width/2, y:r.y+r.height/2, id:c.getAttribute('data-aweme-id')||''}; } return null; }")
        res["clickTarget"] = pos
        if pos:
            await page.mouse.click(pos["x"], pos["y"])
            await page.wait_for_timeout(6000)
            await snap("after_card_click")

        # 尝试进入"全屏播放"：优先点带 全屏/进入 字样的元素；否则按方向键/点播放器
        entered = await page.evaluate("""() => {
          const cands = [...document.querySelectorAll('button,[role="button"],div,span')].filter(el => {
            const t = (el.textContent||'').trim(); const r = el.getBoundingClientRect();
            return /全屏|进入|查看|播放/.test(t) && t.length<12 && r.width>30 && r.height>20 && r.width<300;
          });
          if (cands.length) { const r=cands[0].getBoundingClientRect();
            return {x:r.x+r.width/2,y:r.y+r.height/2,text:cands[0].textContent.trim().slice(0,20)}; }
          return null;
        }""")
        res["fullscreenEntry"] = entered
        if entered:
            await page.mouse.click(entered["x"], entered["y"])
            await page.wait_for_timeout(6000)
            await snap("after_fullscreen_click")
        else:
            # 直接访问一个单作品页（全屏播放形态）取证
            await page.goto("https://www.douyin.com/video/7712737964660477224",
                            wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(8000)
            try:
                await page.evaluate("() => document.querySelectorAll('[id^=\"login-full-panel\"], [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]').forEach(e=>e.remove())")
            except Exception:
                pass
            await snap("work_page_direct")

        # 键盘方向键（沉浸流切换下一个）
        await page.keyboard.press("ArrowDown")
        await page.wait_for_timeout(5000)
        await snap("after_arrow_down")

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print("SAVED", OUT, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
