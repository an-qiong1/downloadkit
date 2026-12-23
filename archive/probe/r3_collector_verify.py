# -*- coding: utf-8 -*-
"""真机验证 CreatorCollector：对真实作者跑一次完整采集。

验收要点（R3 完成标准的前半）：
  · 不解析 DOM，靠 route 拦截收数
  · 拿到全部作品，has_more=0 判完整
  · 作品数与主页显示一致（或不一致时给警告）
  · 类型判定正确（图文有 /note/，视频有 /video/）
  · 无重复 aweme_id
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

SEC_UID = "MS4wLjABAAAAWjt8mmZeUH_Ld7yruwVQ5jX71jwX_9bRIt6y-BxfU7k"
OUT = Path(__file__).resolve().parent / "R3-collector-result.json"


async def main() -> int:
    from downloadkit.douyin_browser import DouyinBrowser
    from downloadkit.creator_collector import CreatorCollector

    browser = DouyinBrowser(headless=True)
    try:
        await browser.start()

        def on_page(pages, collected):
            print(f"      回调: 页={pages} 已收={collected}")

        c = CreatorCollector(browser, on_page=on_page)

        print("[1] 开始采集…")
        result = await c.collect(SEC_UID)

        print(f"\n[2] 结果:")
        print(f"    status      = {result.status}")
        print(f"    complete    = {result.complete}")
        print(f"    nickname    = {result.nickname}")
        print(f"    作品数      = {result.collected_count}")
        print(f"    页数        = {result.page_count}")
        print(f"    错误        = {result.error_code} {result.error}")
        print(f"    警告        = {result.warnings}")
        print(f"    游标        = {result.cursors_seen}")

        # 逐页诊断
        print(f"\n[3] 逐页:")
        for i, p in enumerate(result.pages, 1):
            print(f"    第{i}页 cursor={p.get('cursor')} n={p.get('n')} "
                  f"新增={p.get('new')} has_more={p.get('has_more')}")

        # 类型分布 + 重复检查
        kinds: dict[str, int] = {}
        for w in result.works:
            kinds[w.kind] = kinds.get(w.kind, 0) + 1
        print(f"\n[4] 类型分布: {kinds}")

        ids = [w.aweme_id for w in result.works]
        print(f"    唯一ID数={len(set(ids))} 总数={len(ids)} "
              f"重复={'有' if len(set(ids)) != len(ids) else '无'}")

        # URL 规则抽查
        print(f"\n[5] URL 生成抽查:")
        for w in result.works[:5]:
            print(f"    [{w.kind:10s}] {w.url}")
        bad = [w for w in result.works
               if w.kind in ("note", "live_photo") and "/note/" not in w.url]
        bad += [w for w in result.works
                if w.kind == "video" and "/video/" not in w.url]
        print(f"    URL 规则错误: {len(bad)} 个")

        dump = result.to_dict()
        # 同时落一份带辅助字段的完整清单（容量预检要用 duration_ms）
        dump["_persist"] = [w.to_persist_dict() for w in result.works]
        dump["_diag"] = {
            "pages": result.pages,
            "kinds": kinds,
            "duplicate_ids": len(ids) - len(set(ids)),
            "url_rule_errors": len(bad),
        }
        OUT.write_text(json.dumps(dump, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(f"\n结果已写入 {OUT}")
        return 0
    finally:
        try:
            await browser.close()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
