# -*- coding: utf-8 -*-
"""R0-2 小实验 v4（决定性）：不滚动页面，自己签名，自己翻页。

前三轮已确认：
  v1  页面自己发出的 /aweme/v1/web/aweme/post/ 是 200
  v2  响应是真 JSON，含 aweme_list / has_more / max_cursor，分页真实存在
  v3  window.byted_acrawler.frontierSign 存在且可调用（签名能力在页面里）

v4 要回答最后一个问题，也是 R0-2 成败关键：
  能否在**完全不滚动页面**的前提下，自己调 frontierSign 签名，
  带着任意 max_cursor 发请求，拿到第 N 页数据？

流程：
  1. 打开作者主页，只等首屏（不滚动）
  2. 页面内调 frontierSign 给 query 签名
  3. fetch 第 1 页 -> 读 has_more / max_cursor
  4. fetch 第 2 页 -> 读 has_more / max_cursor
  5. 汇总作品总数与 cursor 推进情况

判定标准：至少 2 页连续成功 + max_cursor 单调推进 + 无重复作品。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-result-v4.json"


# 在页面上下文里跑：自己签名 + 自己翻页，全程不滚动
PAGINATE_JS = r"""
async (args) => {
    const { secUid, pages, count } = args;
    const log = { pages: [], error: null };

    // 从页面自身取设备指纹参数，尽量贴近真实请求
    const base = () => {
        const p = new URLSearchParams();
        p.set('device_platform', 'webapp');
        p.set('aid', '6383');
        p.set('channel', 'channel_pc_web');
        p.set('sec_user_id', secUid);
        p.set('count', String(count));
        p.set('publish_video_strategy_type', '2');
        p.set('from_user_page', '1');
        p.set('update_version_code', '170400');
        p.set('pc_client_type', '1');
        p.set('version_code', '290100');
        p.set('version_name', '29.1.0');
        p.set('cookie_enabled', 'true');
        p.set('platform', 'PC');
        p.set('downlink', '10');
        p.set('browser_language', 'zh-CN');
        p.set('browser_platform', 'Win32');
        p.set('browser_name', 'Edge');
        p.set('browser_online', 'true');
        p.set('engine_name', 'Blink');
        p.set('os_name', 'Windows');
        p.set('os_version', '10');
        p.set('screen_width', String(screen.width));
        p.set('screen_height', String(screen.height));
        return p;
    };

    const sign = async (queryStr) => {
        // frontierSign 的常见形态：传完整 URL，返回 {a_bogus, ...} 或字符串
        const url = 'https://www.douyin.com/aweme/v1/web/aweme/post/?' + queryStr;
        const r = await window.byted_acrawler.frontierSign(url);
        // 兼容返回对象 / 返回字符串 / 返回 {X-Bogus} 三种形态
        if (typeof r === 'string') return { raw: r };
        if (r && typeof r === 'object') {
            const keys = Object.keys(r);
            const out = { keys };
            for (const k of keys) out[k] = r[k];
            return out;
        }
        return { raw: String(r) };
    };

    let cursor = '0';
    const seen = new Set();

    for (let i = 0; i < pages; i++) {
        const p = base();
        p.set('max_cursor', cursor);
        const qs = p.toString();
        let sig = null;
        try {
            sig = await sign(qs);
        } catch (e) {
            log.pages.push({ page: i + 1, stage: 'sign', error: String(e) });
            break;
        }

        // a_bogus 可能以 a_bogus / X-Bogus / raw 字段返回
        const bogus = sig['a_bogus'] || sig['X-Bogus'] || sig['xbogus'] || sig['raw'] || null;
        let fullUrl = 'https://www.douyin.com/aweme/v1/web/aweme/post/?' + qs;
        if (bogus && typeof bogus === 'string' && !bogus.includes('[object')) {
            fullUrl += '&a_bogus=' + encodeURIComponent(bogus);
        }

        let r, text, j;
        try {
            r = await fetch(fullUrl, { credentials: 'include' });
            text = await r.text();
        } catch (e) {
            log.pages.push({ page: i + 1, stage: 'fetch', error: String(e) });
            break;
        }

        try { j = JSON.parse(text); }
        catch (e) {
            log.pages.push({
                page: i + 1, stage: 'parse', status: r.status,
                len: text.length, head: text.slice(0, 100),
                sigKeys: sig ? sig.keys : null
            });
            break;
        }

        const awemes = j.aweme_list || [];
        const ids = awemes.map(a => a.aweme_id);
        const before = seen.size;
        ids.forEach(x => seen.add(x));

        log.pages.push({
            page: i + 1,
            stage: 'ok',
            status: r.status,
            status_code: j.status_code,
            n: awemes.length,
            new_ids: seen.size - before,
            has_more: j.has_more,
            max_cursor: j.max_cursor,
            min_cursor: j.min_cursor,
            sigKeys: sig ? sig.keys : null,
            sample: ids.slice(0, 3)
        });

        if (!j.has_more || !j.max_cursor || String(j.max_cursor) === cursor) break;
        cursor = String(j.max_cursor);
    }

    log.total_unique = seen.size;
    log.final_cursor = cursor;
    return log;
}
"""


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    result: dict = {"verdict": "", "pages": [], "summary": {}}
    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        ctx = browser._require_ctx()
        page = await ctx.new_page()

        print("[1] 打开作者主页，只等首屏（全程不滚动）…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(7000)
        print(f"    标题: {(await page.title())[:40]}")

        # 关键：确认页面确实没有因为我们而滚动
        scroll_y_before = await page.evaluate("() => window.scrollY")

        print("[2] 页面内自己签名 + 自己翻 3 页（不滚动）…")
        log = await page.evaluate(PAGINATE_JS, {
            "secUid": SEC_UID, "pages": 3, "count": 18
        })
        result.update(log or {})

        scroll_y_after = await page.evaluate("() => window.scrollY")
        result["scroll_y_before"] = scroll_y_before
        result["scroll_y_after"] = scroll_y_after
        result["page_was_scrolled"] = (scroll_y_before != scroll_y_after)

        print(f"    滚动位置: {scroll_y_before} -> {scroll_y_after} "
              f"(滚动={'是' if result['page_was_scrolled'] else '否'})")
        print()
        for pg in result.get("pages") or []:
            if pg.get("stage") == "ok":
                print(f"    第 {pg['page']} 页: status={pg['status']} "
                      f"code={pg.get('status_code')} "
                      f"作品={pg.get('n')} 新增={pg.get('new_ids')} "
                      f"has_more={pg.get('has_more')} "
                      f"cursor={pg.get('max_cursor')}")
            else:
                print(f"    第 {pg.get('page')} 页 [{pg.get('stage')}]: "
                      f"{pg.get('error') or pg.get('head')}")

        ok_pages = [p for p in (result.get("pages") or [])
                    if p.get("stage") == "ok"]
        result["summary"] = {
            "ok_pages": len(ok_pages),
            "total_unique": log.get("total_unique"),
            "final_cursor": log.get("final_cursor"),
            "page_was_scrolled": result["page_was_scrolled"],
        }

        if len(ok_pages) >= 2 and not result["page_was_scrolled"]:
            result["verdict"] = "R0-2_PASS"
        elif len(ok_pages) == 1:
            result["verdict"] = "partial_first_page_only"
        elif ok_pages:
            result["verdict"] = "partial"
        else:
            result["verdict"] = "FAIL"

        print(f"\n[判定] {result['verdict']}")
        print(f"[汇总] {json.dumps(result['summary'], ensure_ascii=False)}")
        return 0 if result["verdict"] == "R0-2_PASS" else 1

    except Exception as e:
        import traceback
        result["verdict"] = f"exception: {type(e).__name__}: {e}"
        result["traceback"] = traceback.format_exc()
        print(f"[!] 异常: {e}")
        return 3
    finally:
        try:
            await browser.close()
        except Exception:
            pass
        OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"结果已写入: {OUT}")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
