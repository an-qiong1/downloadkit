# -*- coding: utf-8 -*-
"""图文(note) 弹层取证：
  N1 直接开 /note/<id> 作品页 → 内容脚本识别 kind=note（回归项）
  N2 直接开 /jingxuan?modal_id=<note id> → 观察弹层 DOM（是否无 video、有无图片轮播），
     并确认当前插件直接打开 modal 链接时预览为空（待修缺口）。
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
NOTE_ID = "7546940404206849343"
OUT = Path(__file__).resolve().parent / "note_modal_probe.json"

CLEAN = (
    "() => { document.querySelectorAll('[id^=\"login-full-panel\"],"
    " [class*=\"login-cover\"], .login-guide, [class*=\"LoginPanel\"]')"
    " .forEach(el => el.remove()); }"
)

MODAL_DOM_JS = """() => {
  const out = {};
  out.url = location.href;
  out.mode = /modal_id/.test(location.search) ? 'modal' : 'no-modal';
  out.videoCount = document.querySelectorAll('video').length;
  const vids = [...document.querySelectorAll('video')];
  out.videoReady = vids.map(v => v.readyState);
  out.imgCount = document.querySelectorAll('img[src*=douyinpic], img[src*=byteimg]').length;

  const e2e = [];
  document.querySelectorAll('[data-e2e]').forEach(el => {
    const v = el.getAttribute('data-e2e');
    if (v && !e2e.includes(v)) e2e.push(v);
  });
  out.e2eTags = e2e.slice(0, 40);

  // 弹层里的标题候选
  const titleCands = [];
  document.querySelectorAll('[data-e2e="video-desc"], .title.cursorPointer, [class*="title"]').forEach(el => {
    const t = (el.textContent || '').trim();
    if (t && t.length > 2 && t.length < 120) titleCands.push({text: t.slice(0, 100),
      cls: (el.className || '').toString().slice(0, 40)});
  });
  out.titleCands = titleCands.slice(0, 8);

  // 弹层根
  let root = null;
  for (const v of vids) {
    let n = v.parentElement;
    for (let i = 0; i < 8 && n && n.tagName !== 'BODY'; i++) {
      const c = (n.className || '').toString();
      if (/modal|player|detail/i.test(c)) { root = n; break; }
      n = n.parentElement;
    }
    if (root) break;
  }
  out.modalRootCls = root ? (root.className || '').toString().slice(0, 80) : null;
  out.modalHtmlSample = root ? root.outerHTML.slice(0, 1200) : '';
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
    res = {"noteId": NOTE_ID}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_note_"),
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

        # N1 直接开 note 作品页
        page = await ctx.new_page()
        await page.goto(f"https://www.douyin.com/note/{NOTE_ID}",
                        wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(9000)
        try:
            await page.evaluate(CLEAN)
        except Exception:
            pass
        res["n1_notePage"] = {
            "url": page.url,
            "swState": await sw_preview(sw) if sw else None,
        }
        await page.close()

        # N2 直接开 modal 链接（图文作品）
        page2 = await ctx.new_page()
        await page2.goto(f"https://www.douyin.com/jingxuan?modal_id={NOTE_ID}",
                         wait_until="domcontentloaded", timeout=45000)
        await page2.wait_for_timeout(9000)
        try:
            await page2.evaluate(CLEAN)
        except Exception:
            pass
        res["n2_modalDirect"] = {
            "dom": await page2.evaluate(MODAL_DOM_JS),
            "swState": await sw_preview(sw) if sw else None,
        }
        await page2.close()
        await ctx.close()

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2, default=str), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
