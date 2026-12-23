# scripts/probe/ 长期回归探针（白名单 12 个）

2026-12-23 验收整改（红线 4 / P3-2）：本目录只保留以下 **12 个长期回归探针**；
其余一次性取证脚本与结果（JSON / PNG / TXT）已归档到 `archive/probe/`
（见 `archive/probe/README.md` 的分组登记与完整清单），不再放在这里。

| 探针 | 验证内容 |
|---|---|
| `contract_verify_probe.py` | 插件冻结契约（页面识别 / 批量 / 动效 / 弹层）端到端核对 |
| `pause_resume_probe.py` | A4/A5 暂停/继续接口与弹窗按钮门控 |
| `concurrency_fix_probe.py` | 并发与批量任务竞态修复静态核对 |
| `vip_e2e_probe.py` | VIP 音乐源端到端下载（需登录态，无登录态自动跳过） |
| `home_playing_recognize_probe.py` | 首页「正在播放」识别逻辑（Node + DOM mock） |
| `flicker_probe.py` | 首页卡片悬停 / 刷新的闪烁与时序（Playwright） |
| `ui_merged_probe.py` | 合并后 UI 布局 / 弹层 / 空态走查（Playwright） |
| `queue_batch_probe.py` | 队列 `pauseTask` / `resumeTask` 与批量升级入口 |
| `from_page_upgrade_probe.py` | 从视频页升级到创作者主页批量采集 |
| `round2_fix_probe.py` | 第二轮修复回归（插件 + 后端接口契约） |
| `recognition_signals_probe.py` | 识别信号提取（DOM 信号 / 兜底策略） |
| `switch_no_regress_probe.py` | 切换识别策略不回退（无信号页面不误判） |

运行方式：在仓库根目录执行 `python scripts\probe\<name>.py`；需要 Playwright 的探针
使用 `.venv` 并执行过 `playwright install chromium`。结果默认写到同目录同名 `.json`
（未跟踪，按需查看）。归档说明见 `archive/probe/README.md`。