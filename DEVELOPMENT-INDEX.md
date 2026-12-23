# DownloadKit 开发总纲（现行入口）

> 整理日期：2026-12-08。本文是本项目**唯一的现行开发入口**：当前状态、文档导航、常驻红线都在这里。
> 历史计划/交接/报告已移入 [archive/](archive/)，每份头部有归档状态标记，仅作追溯，不再当现行依据。

## 1. 当前状态（2026-12-08）

| 项 | 现状 |
|---|---|
| 软件主界面 | `downloadkit/static/`（手写 HTML/CSS/JS，主线 UI）。**2026-12-07 用户确认 UI 收工**：订阅卡/设置页/侧边栏全量 MD3 化，选集弹窗（盗版影视遗留）已删；UI 阶段文档已归档至 [archive/planning](archive/planning/) 与 [archive/handoff](archive/handoff/)。最新变更见 `CHANGELOG.md` |
| 软件 | v0.9.1（`pyproject.toml` / cli / index.html / installer 口径）；服务端 `server.py` FastAPI，入口 `run.py`（WebView2 窗口 + 托盘 + 单实例）。0.9.1 为审查修复版（19 个 bug），此前 0.9.0 含双平台账号歌单、网易云 VIP 320k 直链、逐首试听与 Windows 交互对齐（详见 `CHANGELOG.md`） |
| 浏览器插件 | v0.5.2（`extension/manifest.json`）；扩展 ID `mnggeflphfhnlfjaolkjegmnokcbgeij`（三处一致，**不改**）；0.5.2 新增 native host `hello` 握手（开机引导/连接状态识别）；抖音页面识别/悬停/批量保留；通用网页仅有限识别/媒体嗅探；agent 端点仅支持抖音，music/generic 未支持时给出明确提示；native host 在 `native-host/` |
| 测试基线 | 以 `docs/测试报告/` 下最近一次带日期的全量报告为准（最近：2026-12-23 验收整改，见 `docs/测试报告/全量测试-2026-12-23-验收整改.txt`）；只动插件走 `scripts/probe/*` + 三套 JS `node --check` |
| 插件真机闭环 | **2026-12-18 已端到端验通**：真实 Edge 加载真实插件 v0.5.1，B 站与抖音各走完「页面识别 → 提交 → 后端任务 → 磁盘产物」，探针 `archive/probe/plugin_e2e_loop_probe.py` / `archive/probe/plugin_douyin_e2e_probe.py`；抖音真视频首次验通。Edge MV3 无法静默重载，用户自己 Edge 档仍需手动点一次「重新加载」 |
| 下载引擎 | 沿用 yt-dlp，不自研；音乐走六级回退（VIP 直链另计）（平台直链→gequbao→kuwo→kugou→soda→yt-dlp），itzo/migu 已作死源移除 |
| 网易云 MUSIC_U | 源码已改读环境变量 `DLK_MUSIC_U`；旧 token 仍在 Git 历史/公开 GitHub，用户拍板「历史先不管」，**AI 不擅自重写历史**；建议用户本人重新扫码作废旧 token |
| 抖音作品归档 | 2026-12-18 统一：一个作者一个目录 `<下载根>/<作者目录>/{videos,images,animated}/`（复用 `batch_adapter.safe_author_dir`，昵称优先，空昵称回落 `author_<sec_uid前12>`）；单作品 / 批量 / 订阅 / CLI 全链路一致，显式 `out_dir` / `-o` 仍优先。历史 `阿延/`、`author_MS4wLjABAAAA/` 已由 `scripts/migrate_author_dirs.py`（默认 dry-run）并入 `王真乐/` 并同步 `aweme_index`；索引外 65 个扁平文件按用户决策分别归 `王真乐/`（9）与 `未分类/`（56），备份子目录与 `_batch_*.jsonl` 原位保留。`/api/files` 的「文件」页扫描作者目录 / `未分类` 目录；产物大小回填按新路径定位；「文件」页按作者目录分组折叠展示（2026-12-19） |

### 产品定位（v1.3 决策，2026-12-06 修订）

- 插件 = 猫爪生态位：只做页面识别/悬停/批量，**不内置下载引擎**。
- 软件 = 歌单下载器：导入链接解析下载 + 歌单管理 + 本地曲库 + 下载管理界面；**仅自用**。
- 视频解析使用率低，仅保留「实况图/实况照片」差异化。
- ~~近期重心全放插件，软件 UI 冻结~~ → **2026-12-06 解冻软件 UI**，本轮重心为软件主界面优化；插件已完成 M5–M8 重构，进入维护 + 收尾真机验收。

## 2. 文档导航

### 现行（必读）

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 项目总览、安装/配置/FAQ、三套部署 |
| [DEVELOPMENT-INDEX.md](DEVELOPMENT-INDEX.md)（本文） | 当前状态 + 红线 + 文档导航 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 四层架构 + 三套部署判别（部分历史数字过时，以本文为准） |
| [DEVELOPMENT.md](DEVELOPMENT.md) | 环境搭建、加平台、调试、发版（发版流程以 exe 打包为准） |
| [CHANGELOG.md](CHANGELOG.md) | 更新日志（最可信的现行事实来源，Unreleased 按日期记） |
| [docs/使用说明.md](docs/使用说明.md) | 新手图文教程。截图已于 2026-12-12 真机重截（4 张，与现行 8765 界面逐一对应） |
| [docs/拆分server路由-交接文档-2026-12-09.md](docs/拆分server路由-交接文档-2026-12-09.md) | **已完成**：server.py 按域拆分（3967→515 行，15 个域全部拆完，零 `@app` 路由，仅剩中间件/挂载/钩子/静态兜底）；含拆分模式、fastapi 0.141 坑位与踩坑复盘 |
| [docs/交接文档-Windows交互与一致性优化-2026-12-08.md](docs/交接文档-Windows交互与一致性优化-2026-12-08.md) | 自用一致性优化 6 项清单 + Windows 交互改动全记录（拆 server.py 项已推进，见上行） |
| [docs/音乐源扩展与批量下载-交接文档-2026-10-17.md](docs/音乐源扩展与批量下载-交接文档-2026-10-17.md) | 音乐源链、死源冷却等历史结论（当时为八级，现为六级回退；含未结 TODO） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 实为 CLI 退出码约定（0/1/2），非贡献流程 |

### 归档（仅追溯，切勿当现行）

| 分组 | 内容 |
|---|---|
| [archive/planning/](archive/planning/) | 8 份历史计划：PLAN.md、抖音插件与音乐主线（v1.3 决策原文）、下一阶段、功能性方向评估、资源嗅探、插件界面重构、第五轮测试计划、软件主界面优化（2026-12-07 归档） |
| [archive/handoff/](archive/handoff/) | 7 份交接：MDA 集成、R4、四轮审查、插件阶段、插件界面重构、真机测试 4 问题、软件 UI 优化（2026-12-07 归档）—— **常驻红线已提炼到本文第 3 节** |
| [archive/reports/](archive/reports/) | 4 份一次性报告：TESTING、性能优化、抖音路线验证、T3 实测 |
| [archive/rejected/](archive/rejected/) | 3 份被否决方向：NAS media-fetch 设计/计划、MDA 集成方案 |

## 3. 常驻红线（从归档交接文档提炼，全部现行）

### 工程提交

1. 禁 `git add -A` / `git add .`；逐文件 `git add` 本次改过的路径；code / probe / docs 分笔提交。
2. 混有非本会话遗留改动时，只提交本次改过的文件，其余留给用户。
3. 改服务端任意 `.py` → 全量 pytest（`pytest tests/ -q --ignore=tests/test_e2e_full_flow.py --ignore=tests/test_server_entry.py`），跑前退出 exe。
4. 只动 `extension/` → 跑对应 `scripts/probe/*` + `background.js`/`content.js`/`popup.js` 三套 `node --check`。
   P2-5 探针留存策略：`scripts/probe/` 下一次性探针归档到 `archive/probe/` 并登记用途；长期保留白名单 = `contract_verify_probe.py`、`pause_resume_probe.py`、`concurrency_fix_probe.py`、`vip_e2e_probe.py`、`home_playing_recognize_probe.py`、`flicker_probe.py`、`ui_merged_probe.py`、`queue_batch_probe.py`、`from_page_upgrade_probe.py`、`round2_fix_probe.py`、`recognition_signals_probe.py`、`switch_no_regress_probe.py`（**2026-12-23 已收敛**：仅白名单 12 个 + README 留在 `scripts/probe/`，其余 146 个一次性探针/取证文件归档到 `archive/probe/` 并登记，见其 README；大产物 `dist_previous_*` 已于 2026-12-12 移出仓库至 `C:\我的仓库\工作空间\项目\downloadkit_历史产物存档\`，可整块搬回）。
5. **probe 绿 ≠ 功能可用**：probe 入口（`/video/{id}` 直接 goto）与用户真实路径（首页精选→点卡片→弹层→全屏）不一致；真机测试只有用户能跑，交付说清结论来自 probe 还是真机；每步单独真机复测，不攒批交付。
6. Windows 中文文件显式 `encoding='utf-8'`；`PYTHONIOENCODING=utf-8`；禁 PowerShell `Out-File`/`>` 写中文 md；写文件显式 LF；终端 GBK 打不出 emoji 不算失败（把结果写进 UTF-8 文件再读）。
7. `git status` 假 modified 用 `git diff --quiet` 判；SQLite 连接未释放时删库会 PermissionError；临时脚本/probe 产物用完即删，但**已跟踪的 probe JSON 是历史证据别误删**。
8. 提交信息：软件 `feat/fix/chore(downloadkit): ...`，插件 `feat/fix(chrome-ext): ...`，文档 `docs: ...`，测试脚本 `test/probe: ...`。

### 插件口径（仍有效部分）

9. 悬停入列：`DWELL_MS=2000`（停 2 秒入列），矩形每 250ms 实时重取 + `RECT_PAD=8`，判定收口在 `content.js`；播放页/弹层不自动入列，只给手动按钮。
10. 主页主播放器与卡片内预览都用 `xgplayer`，**不能用 `xgplayer` 排除预览**；可靠区分信号是卡片容器特征类。
11. 扩展 ID 三处一致不改；改 manifest 后用户须在 `edge://extensions` 点「重新加载」；真实端口写 `~/.downloadkit/service.json`（8765→8800 顺延），bridge 读该文件 + 健康探测。
12. native host manifest 由 `make_manifest.py` 生成别手写；host 必须是 PyInstaller 真 exe（bat 在 CREATE_NO_WINDOW 下起不来）；冻结后 `__file__` 在 `_MEIPASS`，找项目根用 `sys.executable`；拉起命令绝不漏 `run.py`。**注册表隔离（2026-12-23 验收 P1-1）**：验收脚本/测试在真实 Windows 注册表上演练 `prepare_plugin` 时必须隔离 HKCU——设环境变量 `DOWNLOADKIT_REGISTRY_BASE=Software\DownloadKitAcceptance\Sandbox` 或传 `registry_base=`，写/读会落到该子键下，不碰真实 `NativeMessagingHosts` 项；演练结束清理沙箱子键与 `%TEMP%\dlk_launch_accept_*`。同理测试夹具隔离用户目录必须同时设 `HOME` 与 `USERPROFILE`（Windows 的 `Path.home()` 优先读 `USERPROFILE`）。
13. 服务不可用且带 `imageUrls` 时图文走 `chrome.downloads` 直下兜底，视频无直链必须靠服务。
14. 抖音签名体系已换代，不能主动驱动分页：走 route 拦截页面自身请求，`has_more=0` 判完整性；登录过期返回 `incomplete/blocked_403`，不谎报成功。
15. **插件以抖音为主，通用网页有限支持（2026-12-06 起口径收敛）**：插件注入 `<all_urls>` 做抖音页面识别与媒体嗅探；`generic-adapter.js` 仅提取 og/JSON-LD/DOM 语义供展示，通用网页不做跨站通用下载承诺。音乐/通用页面走服务端现有 `/api/song-info` 与 `/api/video` 路由；`/api/agent/tasks/` 端点当前仅实现 `douyin_work`/`douyin_creator`，music/generic 等未支持类型返回明确提示（不静默失败）。任务轮询按登记时的 `options.pollPath` 选 `/api/download/`、`/api/video/`、`/api/agent/tasks/` 之一。前端工具端直角 MD3。

### 音乐/下载口径

15. 320k 口径（2026-12-08 变更）：网易云**已登录**时走 VIP 官方直链（MDA `vip_download()` 不带 `--anonymous`），默认 `mp3_320`，实测 ffprobe 真 320000；未登录/其它平台仍拿不到真 320k。版本一致与 320k 互斥；转码 320k 必须 ffprobe 实测标注，不谎报。`music.vip_enabled` 默认 true。
16. MDA（GPL-3.0）只能子进程调用，不得移植代码；未安装/未登录优雅降级。「去 MDA」旧决策已被 VIP 直链推翻 —— 主线现在是「VIP 级走 MDA 子进程、普通级走自研源链」（见 `CHANGELOG.md` 2026-12-08）。
17. 时长不能单独判版本（不同录音差可达 ±92s），须配合专辑+版本标记；MDA `auth_status` 不可靠，直接测 `stream()`。

### 双版本号口径

18. 插件 v0.5.2 = `extension/manifest.json` + popup footer；软件 v0.9.1 = `pyproject.toml` / cli / index.html / installer。两套独立，别混。

### 软件 UI 口径（2026-12-07 收工）

19. **UI 已全量 MD3 化**，统一走 `downloadkit/static/css/main.css` 的 token 体系：字号用 `--md-font-*`（不能套简写的用 `--md-fs-*`），形状/间距/动效/层级一律 token；改控件优先「渐进增强」——原生 `<select>`/`<input>` 留 DOM 当数据源（视觉隐藏），前面挂 chip 组 / 数字 stepper，写回原生并派发 `change`，业务逻辑零改动。
20. **视频下载统一走浏览器插件**：客户端资源解析页只保留单条链接解析（抖音/B站/YouTube/小红书），盗版影视站的「展开选集」弹窗及 `/api/video/episodes` 端点已删；`episodes.py` 与 CLI `-e/--episodes` 属独立能力，保留。
21. 预览机制：`scripts/dev_preview_server.py` 起在 `127.0.0.1:8800`（只读 static、无业务 API），改 UI 刷新即看；**8800 无后端**，登录态/队列等报错属正常，真实数据看 8765 或重新打包 exe。UI 效果最终须在打包版真机确认。

### 无构建前端：全局函数命名与加载顺序（2026-12-09 约定）

22. `downloadkit/static/` 是无构建的手写前端：每个 JS 都是普通 `<script>`，文件内的 `function`/`var` 全是**页面级全局变量**，跨文件直接互调。两条硬约定：
    - **新增全局函数一律加 `ui` / `dk` 前缀**（如 `uiContextMenu`、`uiConfirm`、`dkOpenPath`），避免和别的模块撞名；曾因 `refreshQueue` 这类通用名被迫改名。局部逻辑用 IIFE 或块内 `var` 收住，别往全局丢。
    - **加载顺序即依赖顺序**：`index.html` 底部脚本按 utils → unified → music → resource → files → queue → settings → 各登录 → audio-player → subscriptions → collections → help → app 依次加载；被依赖的工具（`$` / `$$` / `api` / `toast` / `uiContextMenu`）必须在 `utils.js` 里先定义，调用方只能出现在其后的脚本。新增脚本要插在依赖之后、依赖它的脚本之前，并同步 bump `?v=` 缓存戳。
    - 跨文件引用某个全局函数前，先在 `utils.js`/`index.html` 确认它已定义且加载顺序在前；不确定的通用名先搜全仓再定，宁可加前缀也别覆盖。`node --check` 只查语法，撞名/顺序错只有真机加载才暴露。
