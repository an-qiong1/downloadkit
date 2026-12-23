# -*- coding: utf-8 -*-
"""R0-2 小实验 v2：读页面自己发出的作者作品分页响应体。

v1 的教训：
  页面自己发出的 2 条 /aweme/v1/web/aweme/post/ 请求都是 200，
  且第二条 max_cursor=1763017004000（非 0）—— 页面自己在翻页。
  但 v1 里我主动构造 fetch 时把 max_cursor 设成 9999999999999999999，
  a_bogus 签名是针对原 query 算的，改了值就失效，返回了 HTML 页面。

v2 改为：不主动构造请求，只**观察页面自己的请求-响应**，
  把响应体解析出来，确认：
    a) 响应是 JSON（不是 HTML 挑战页）
    b) 有 aweme_list 作品数组
    c) 有 has_more / max_cursor 字段（分页能否受控的依据）

这是判断「接口路线是否可行」的最直接证据。不构造、不伪造、不猜测。
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
HOME = f"https://www.douyin.com/user/{SEC_UID}"
OUT = Path(__file__).resolve().parent / "R0-2-result-v2.json"

POST_API = "/aweme/v1/web/aweme/post/"


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser

    result: dict = {
        "sec_uid": SEC_UID,
        "responses": [],
        "verdict": "",
    }

    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()
        ctx = browser._require_ctx()
        page = await ctx.new_page()

        captured: list[dict] = []

        async def on_response(resp):
            if POST_API not in resp.url:
                return
            entry = {
                "url": resp.url,
                "status": resp.status,
                "page_host": resp.url.split("/")[2],
            }
            # 尝试解析响应体
            try:
                body = await resp.body()
                entry["body_len"] = len(body)
                try:
                    j = json.loads(body.decode("utf-8"))
                    entry["is_json"] = True
                    entry["status_code"] = j.get("status_code")
                    awemes = j.get("aweme_list") or []
                    entry["aweme_count"] = len(awemes)
                    entry["has_more"] = j.get("has_more")
                    entry["max_cursor"] = j.get("max_cursor")
                    entry["min_cursor"] = j.get("min_cursor")
                    # 取前 3 个作品的 ID 与描述，证明是真实作品数据
                    entry["sample"] = [
                        {
                            "aweme_id": a.get("aweme_id"),
                            "desc": (a.get("desc") or "")[:40],
                            "type": ("note" if a.get("image_post_info")
                                     else "video"),
                        }
                        for a in awemes[:3]
                    ]
                except Exception as e:
                    entry["is_json"] = False
                    entry["parse_error"] = f"{type(e).__name__}: {e}"
                    entry["head"] = body[:100].decode("utf-8", "replace")
            except Exception as e:
                entry["body_error"] = f"{type(e).__name__}: {e}"
            captured.append(entry)

        page.on("response", lambda r: asyncio.create_task(on_response(r)))

        print(f"[1] 打开作者主页…")
        await page.goto(HOME, wait_until="domcontentloaded", timeout=90000)
        await page.wait_for_timeout(6000)

        print("[2] 触发页面自身翻页（滚动，仅为了观察它自己的请求）…")
        for i in range(3):
            await page.evaluate("() => window.scrollBy(0, 3000)")
            await page.wait_for_timeout(3500)
            print(f"    第 {i+1} 次滚动后，已捕获 {len(captured)} 条响应")

        print(f"\n[3] 分析 {len(captured)} 条响应：")
        for i, e in enumerate(captured, 1):
            print(f"  --- 响应 {i} ---")
            print(f"    host={e.get('page_host')} status={e.get('status')} "
                  f"len={e.get('body_len')} is_json={e.get('is_json')}")
            if e.get("is_json"):
                print(f"    status_code={e.get('status_code')} "
                      f"作品数={e.get('aweme_count')} "
                      f"has_more={e.get('has_more')} "
                      f"max_cursor={e.get('max_cursor')}")
                for s in e.get("sample", []):
                    # 作品描述常带 emoji，Windows 终端 GBK 打不出会抛
                    # UnicodeEncodeError 打断整个实验。这里做 ASCII 兜底，
                    # 不影响写盘（JSON 文件仍是完整 UTF-8）。
                    desc = s.get("desc") or ""
                    try:
                        desc.encode(sys.stdout.encoding or "utf-8")
                    except (UnicodeEncodeError, LookupError):
                        desc = desc.encode("ascii", "backslashreplace").decode("ascii")
                    print(f"      · [{s['type']}] {s['aweme_id']} {desc}")
            elif e.get("head"):
                print(f"    head={e['head'][:80]}")

        result["responses"] = captured

        # 判定
        jsons = [e for e in captured if e.get("is_json")]
        with_list = [e for e in jsons if (e.get("aweme_count") or 0) > 0]
        has_more_seen = [e for e in jsons if e.get("has_more") is not None]
        cursors = [e.get("max_cursor") for e in jsons
                   if e.get("max_cursor") is not None]

        if with_list and has_more_seen:
            result["verdict"] = "success"
        elif jsons:
            result["verdict"] = "json_but_no_list"
        elif captured:
            result["verdict"] = "no_json"
        else:
            result["verdict"] = "no_requests"

        result["summary"] = {
            "total_responses": len(captured),
            "json_responses": len(jsons),
            "responses_with_aweme_list": len(with_list),
            "distinct_cursors": sorted(set(cursors)),
            "has_more_values": sorted({e.get("has_more") for e in has_more_seen}),
        }
        print(f"\n[判定] {result['verdict']}")
        print(f"[汇总] {json.dumps(result['summary'], ensure_ascii=False)}")
        return 0 if result["verdict"] == "success" else 1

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
