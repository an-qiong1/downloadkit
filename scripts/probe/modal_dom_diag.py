# -*- coding: utf-8 -*-
"""首页点开作品后的模态（modal）形态取证。

抖音首页点卡片后 URL 变 `/?modal_id=<aweme_id>`，作品在弹层里播放。
本脚本捕获 modal 打开后的 URL、弹层容器结构、标题来源、video 元素、
以及当前插件是否已识别（预期：暂未识别）。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "modal_dom_diag.json"

MODAL_JS = """() => {
  const out = {};
  out.url = location.href;
  out.mode = /modal_id/.test(location.search) ? 'modal' : 'no-modal';

  // e2e 标签
  const e2e = [];
  document.querySelectorAll('[data-e2e]').forEach(el => {
    const v = el.getAttribute('data-e2e');
    if (v && !e2e.includes(v)) e2e.push(v);
  });
  out.e2eTags = e2e.slice(0, 40);

  // 弹层容器候选：出现 video 且 visible 的最近容器
  out.videoCount = document.querySelectorAll('video').length;
  const vids = [...document.querySelectorAll('video')];
  out.videos = vids.slice(0, 5).map(v => ({
    src: (v.currentSrc || v.src || '').slice(0, 80),
    ready: v.readyState,
    w: v.getBoundingClientRect().width,
    h: v.getBoundingClientRect().height,
    visible: v.getBoundingClientRect().width > 50,
  }));

  // 标题候选
  const titleCands = [];
  document.querySelectorAll('h1, [data-e2e*="title"], [class*="title"]').forEach(el => {
    const t = (el.textContent || '').trim();
    if (t && t.length > 2 && t.length < 120) titleCands.push({tag: el.tagName,
      cls: (el.className || '').toString().slice(0, 50), text: t.slice(0, 100)});
  });
  out.titleCands = titleCands.slice(0, 10);

  // 弹层根容器 outerHTML 取样：找包含 video 且带 modal 特征的祖先
  let modalRoot = null;
  for (const v of vids) {
    let n = v.parentElement;
    for (let i = 0; i < 10 && n && n.tagName !== 'BODY'; i++) {
      const cls = (n.className || '').toString();
      const id = n.id || '';
      if (/modal|dialog|layer|detail|player/i.test(cls + ' ' + id)) { modalRoot = n; break; }
      n = n.parentElement;
    }
    if (modalRoot) break;
  }
  out.modalRoot = modalRoot
    ? {tag: modalRoot.tagName, cls: (modalRoot.className || '').toString().slice(0, 100),
       id: modalRoot.id || '', html: modalRoot.outerHTML.slice(0, 2500)}
    : null;

  return out;
}"""


async def sw_preview(sw):
    try:
        return await sw.evaluate(
            "async () => {"
            "  const tabs = await chrome.tabs.query({});"
            "  for (const t of tabs) {"
            "    if (!t.url || !t.url.startsWith('https://www.douyin.com')) continue;"
            "    try {"
            "      const s = await globalThis.__dlk.getStateForTab(t.id);"
            "      if (s) return s;"
            "    } catch (_) {}"
            "  }"
            "  return null;"
            "}"
        )
    except Exception as e:
        return {"error": str(e)[:120]}


async def main():
    from playwright.async_api import async_playwright
    res = {}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_modal_"),
            channel="msedge", headless=False,
            args=[
                f"--disable-extensions-except={EXT_DIR}",
                f"--load-extension={EXT_DIR}",
            ],
        )
        sw = None
        for _ in range(40):
            if ctx.service_workers:
                sw = ctx.service_workers[0]
                break
            await asyncio.sleep(0.5)
        res["sw"] = bool(sw)

        page = await ctx.new_page()
        await page.goto("https://www.douyin.com/", wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(10000)
        try:
            await page.evaluate(
                "() => { document.querySelectorAll('[id^=\"login-full-panel\"],"
                " [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]')"
                " .forEach(el => el.remove()); }"
            )
        except Exception:
            pass

        # 点第一张可见作品卡：坐标点击（避免被遮挡）
        pos = await page.evaluate(
            "() => {"
            "  const cards = [...document.querySelectorAll('[data-aweme-id], a[href*=\"/video/\"]')];"
            "  for (const c of cards) {"
            "    const r = c.getBoundingClientRect();"
            "    if (r.width > 80 && r.height > 80 && c.offsetParent !== null)"
            "      return {x: r.x + r.width/2, y: r.y + r.height/2,"
            "              id: c.getAttribute('data-aweme-id') || ''};"
            "  }"
            "  return null;"
            "}"
        )
        res["clickTarget"] = pos
        if pos:
            await page.mouse.click(pos["x"], pos["y"])
            await page.wait_for_timeout(7000)

        try:
            res["dom"] = await page.evaluate(MODAL_JS)
        except Exception as e:
            res["domError"] = str(e)[:200]

        if sw:
            res["swState"] = await sw_preview(sw)

        await page.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
