# 一次性诊断探针脚本

2026-10-24 调研 MDA 集成与音乐源音质时留下的探针。**不是产品代码**，不参与运行、
不被 `downloadkit/` 导入、也没有测试覆盖。保留的理由是「当时怎么试出来的」有据可查。

需要复现某个结论时，按时间顺序大致是：

| 脚本 | 探什么 | 结论摘要 |
|---|---|---|
| `probe_mda_anonymous.py` | MDA 匿名调用的可用性 | 网易云/QQ 均 `unavailable`，咪咕要授权 |
| `probe_mda_subprocess.py` | 子进程调用 MDA 的可行性 | 可行，构成 `platforms/mda.py` 的原型 |
| `probe_why_no_login.py` | 为什么登录后仍 `authenticated: false` | MDA 的 `_music_u()` 只读响应体，而 cookie 在 `session.cookies` |
| `probe_netease_cookie*.py` (3 个) | 网易云凭据的三种取法 | 逐步定位到正确取法，最终落到 `scripts/mda_login.py` |
| `probe_netease_authed.py` | 登录后能否拿到完整音频 | 免费账号仍是 `unavailable`/`trial`，只有 VIP 才有真 320k |
| `probe_quality_tier.py` | 各源实际码率（ffprobe 精确测 stream.bit_rate） | 7 个样本码率集合只有 `[128]` |
| `probe_qq_lib.py` | QQ 音乐库直连 | 20s 超时，匿名不可用 |
| `login_and_save_netease.py` / `save_netease_credential.py` | 手动保存 MUSIC_U 到 DPAPI | 调试用，正式路径已由 `netease_login.py` 取代 |

**核心结论（仍有效，见 docs/PLAN-MDA集成与音质统一.md）**：没有 VIP 账号时，
「版本一致」与「真 320k」互斥 —— 走官方直链能保版本但只有 128k，
要 320k 只能插值、音质是假的。

如果这些脚本以后再没用上，可以直接整目录删除，不影响任何功能。
