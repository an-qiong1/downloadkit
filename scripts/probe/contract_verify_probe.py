# -*- coding: utf-8 -*-
"""M3 数据契约验证：merge_motion_photo 是否真正透传到服务端 + retry/批量是否复用。

纯契约验证——在 SW 上下文临时替换 fetch 捕获请求体，不发真实下载。
P1 submitDownload 透传：body.options.merge_motion_photo === true
P2 registerTask 存 options：登记的任务带 options（供重试复用）
P3 retryTask 复用：重试时请求体仍带 merge_motion_photo === true（证明不是硬编码丢失）
P4 queueDownloadAll 批量：清单提交也带 merge_motion_photo === true
"""
import asyncio
import json
import tempfile
from pathlib import Path

EXT_DIR = Path(__file__).resolve().parents[2] / "extension"
OUT = Path(__file__).resolve().parent / "contract_verify_probe.json"

WORK_URL = "https://www.douyin.com/video/7712737964660477224"


def step(result, s):
    result["steps"].append(s)
    print(f"[{s['step']}] ok={s['ok']} {s.get('detail','')}", flush=True)


async def main():
    from playwright.async_api import async_playwright
    result = {"ok": False, "steps": []}

    async with async_playwright() as p:
        ctx = await p.chromium.launch_persistent_context(
            tempfile.mkdtemp(prefix="dlk_contract_"),
            channel="msedge", headless=False,
            args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"],
        )
        sw = None
        for _ in range(40):
            if ctx.service_workers:
                sw = ctx.service_workers[0]
                break
            await asyncio.sleep(0.5)
        if not sw:
            result["steps"].append({"step": "sw", "ok": False, "detail": "SW 未启动"})
            await ctx.close()
            OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
            return

        # P1：替换 fetch，捕获 submitDownload 请求体
        p1 = await sw.evaluate("""({url}) => {
          const orig = globalThis.fetch;
          let captured = null;
          globalThis.fetch = async (u, init) => {
            if (String(u).includes('/api/agent/download')) {
              captured = JSON.parse(init.body);
              return { ok: true, status: 200, json: async () => ({
                task_id: 'contract-p1', kind: 'video', status: 'queued' }) };
            }
            return orig(u, init);
          };
          return globalThis.__dlk.submitDownload(url, { skip_existing: true, merge_motion_photo: true })
            .then(() => {
              globalThis.fetch = orig;
              return { captured };
            })
            .catch(e => { globalThis.fetch = orig; return { error: String(e) }; });
        }""", {"url": WORK_URL})
        step(result, {"step": "P1_submit_merge", "ok": bool(p1 and p1.get("captured")),
                      "detail": json.dumps((p1 or {}).get("captured"), ensure_ascii=False)})
        if p1 and p1.get("captured"):
            opts = p1["captured"].get("options", {})
            step(result, {"step": "P1_flag_true", "ok": opts.get("merge_motion_photo") is True,
                          "detail": f"merge_motion_photo={opts.get('merge_motion_photo')}"})

        # P2：registerTask 存 options
        p2 = await sw.evaluate("""() => {
          return globalThis.__dlk.registerTask('contract-t2', {
            input: 'https://www.douyin.com/video/7712737964660477224',
            kind: 'video',
            options: { skip_existing: true, merge_motion_photo: true },
          }).then(() => globalThis.__dlk.listTasks()).then(all => {
            const t = all.find(x => x.taskId === 'contract-t2');
            return t ? t.options : null;
          });
        }""")
        step(result, {"step": "P2_store_options", "ok": bool(p2 and p2.get("merge_motion_photo") is True),
                      "detail": json.dumps(p2, ensure_ascii=False)})

        # P3：retryTask 复用存下的 options（替换 fetch 捕获重试请求体）
        p3 = await sw.evaluate("""({url}) => {
          const orig = globalThis.fetch;
          let captured = null;
          globalThis.fetch = async (u, init) => {
            if (String(u).includes('/api/agent/download')) {
              captured = JSON.parse(init.body);
              return { ok: true, status: 200, json: async () => ({
                task_id: 'contract-p3', kind: 'video', status: 'queued' }) };
            }
            return orig(u, init);
          };
          return globalThis.__dlk.retryTask('contract-t2')
            .then(() => { globalThis.fetch = orig; return { captured }; })
            .catch(e => { globalThis.fetch = orig; return { error: String(e) }; });
        }""", {"url": WORK_URL})
        step(result, {"step": "P3_retry_reuse", "ok": bool(p3 and p3.get("captured") and
                          p3["captured"].get("options", {}).get("merge_motion_photo") is True),
                      "detail": json.dumps((p3 or {}).get("captured"), ensure_ascii=False)})

        # P4：queueDownloadAll 批量带参（用独立 URL，避开 P3 重试注册的同 input 跳过）
        p4 = await sw.evaluate("""({url}) => {
          return globalThis.__dlk.queueClear()
            .then(() => globalThis.__dlk.queueAdd({
              awemeId: '771234567890123', url: url,
              kind: 'video', title: 'contract p4 测试',
            }));
        }""", {"url": "https://www.douyin.com/video/771234567890123"})
        p4b = await sw.evaluate("""({}) => {
          const orig = globalThis.fetch;
          let captured = null;
          globalThis.fetch = async (u, init) => {
            if (String(u).includes('/api/agent/download')) {
              captured = JSON.parse(init.body);
              return { ok: true, status: 200, json: async () => ({
                task_id: 'contract-p4', kind: 'video', status: 'queued' }) };
            }
            return orig(u, init);
          };
          return globalThis.__dlk.queueDownloadAll()
            .then(r => { globalThis.fetch = orig; return { captured, r }; })
            .catch(e => { globalThis.fetch = orig; return { error: String(e) }; });
        }""", {})
        step(result, {"step": "P4_queue_batch", "ok": bool(p4b and p4b.get("captured") and
                           p4b["captured"].get("options", {}).get("merge_motion_photo") is True),
                      "detail": json.dumps((p4b or {}).get("captured"), ensure_ascii=False)})

        await ctx.close()

    result["ok"] = bool(result["steps"]) and all(s["ok"] for s in result["steps"])
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())