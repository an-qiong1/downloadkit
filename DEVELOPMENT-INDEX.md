# DownloadKit 开发总纲（现行入口）

> 整理日期：2026-12-31。本文是本项目**唯一的现行开发入口**：当前状态、目标与待办、文档导航、常驻红线都在这里。
> 历史计划/交接/报告/过程记录统一收进 [archive/](archive/)（2026-12 的过程文档在 `archive/2026-12/`），仅作追溯，不作现行依据；`docs/` 只留现行文档。

## 1. 当前状态（2026-12-31）

| 项 | 现状 |
|---|---|
| 软件主界面 | `downloadkit/static/`（手写 HTML/CSS/JS，主线 UI）。2026-12-07 用户确认 UI 收工；12-18~19 完成设置页结构重做、一屏一个标题、首屏示例引导、失败胶囊换行、弹窗样式统一、芯片触控区 32px、文件页改平铺按时间倒序。规范见 [docs/UI规范-2026-12-17.md](docs/UI规范-2026-12-17.md)（带真机截图） |
| 软件 | **v0.9.9**（`pyproject.toml` / `__init__.py` / cli / index.html / installer 五处同步，`test_version_sync.py` 守护）。2026-12-31 基于 12-27 三阶段 + 更新整改 + 移除右键菜单 + 方案 A「去 Web 味」重新打包（`dist/downloadkit_v0.9.2.exe` / 便携 zip / sha256 / BUILD_INFO）；GitHub Release `v0.9.2` 当时只建了 Draft（缺主 exe/zip 资产，后于 2027-01-01 删除，Latest 现为 `v0.9.8`）。12-31 晚 0.9.3：咪咕源复活 + 歌曲客备源 + X 平台解析 + 无边框回退，重打包 `dist/downloadkit_v0.9.3.exe`；21:20 0.9.4 纳入酷狗登录态 VIP 取流 + ID3/「下载选中」修复，重打包 `dist/downloadkit_v0.9.4.exe`；21:40 0.9.5 修扫码登录不出二维码（补定时轮询）+ 歌单失败提示/概念版通道兼容，重打包 `dist/downloadkit_v0.9.5.exe`；夜间 0.9.6 纳入网易云扫码登录成功后二维码不消失（前后端双兜底）+ 超长错配拦截补齐 `_stream_download` 416 续传分支，重打包 `dist/downloadkit_v0.9.6.exe`；本次 0.9.3–0.9.6 全部改动已 git 提交；2027-01-01 0.9.7 新增下载/已有歌曲自动补全元数据（封面+歌词+同名 .lrc）与文件页「补全元数据」按钮，已重新打包 `dist/downloadkit_v0.9.7.exe`（主套件 2724 passed / 6 skipped + e2e 38 passed）；2027-01-01 0.9.8 新增文件页「查找重复」只读扫描（大小→快速指纹→完整 SHA-256，只报告不删除），重新打包 `dist/downloadkit_v0.9.8.exe`（主套件 2734 passed / 6 skipped + e2e 38 passed）；2027-01-02 0.9.9 歌单界面适配（P0 账号歌单详情页 + P1 收藏弹窗：吸顶工具栏/歌内搜索/两行式曲目行/试听+单曲下载按钮）+ 下载链路重写（下载全部与单曲直连 `/api/download` 入队，修 cancelled 按钮卡转圈），重新打包 `dist/downloadkit_v0.9.9.exe`（主套件 2734 passed / 6 skipped + e2e 38 passed） |
| 浏览器插件 | v0.5.2（`extension/manifest.json`）；扩展 ID `mnggeflphfhnlfjaolkjegmnokcbgeij`（三处一致，**不改**）；含 native host `hello` 握手；抖音页面识别/悬停/批量，通用网页仅有限识别/媒体嗅探；agent 端点仅支持抖音；native host 在 `native-host/`；分发包 `dist/DownloadKit_Plugin_v0.5.2_portable.zip` |
| 测试基线 | 最近实测：**2027-01-02 0.9.9 主套件 2734 passed / 6 skipped**（149s，按红线 `--ignore=tests/test_e2e_full_flow.py --ignore=tests/test_server_entry.py`；`test_e2e_full_flow.py` 单独 **38 passed**（109s））；报告 `docs/测试报告/全量测试-2027-01-02-0.9.9*.txt`；历史全量报告在 `docs/测试报告/` |
| 队列 / 更新 / 系统集成 | 12-20~21 M1–M4 已落地：队列持久化（`queue_persistence.py`，`~/.downloadkit/queue_state.json`）、自动更新（`updater.py` + 300s 缓存 / 403·429 退避 / SHA256 重试与降级提示）、剪贴板感知（`clipboard_monitor.py`；资源管理器右键菜单已于 2026-12-31 移除）、ffmpeg 随包内置（只发完整版） |
| 订阅 / 搜索 / 自动补下 | 12-27 三阶段开发完成并已提交（2026-12-31 统一验证）：① 订阅登录态分平台隔离 + 登录后只补跑被挡创作者；② 失败任务白名单自动补下（最多 2 次，歌单批次同样复用）；③ 多源检索单源 3.8s 超时 + 故障源 60s 冷却。设计与实施记录见 [archive/2026-12/下一步开发计划-2026-12-27.md](archive/2026-12/下一步开发计划-2026-12-27.md) |
| 插件真机闭环 | 2026-12-18 已端到端验通（真实 Edge + 插件 v0.5.1 探针）：B 站与抖音各走完「页面识别 → 提交 → 后端任务 → 磁盘产物」；抖音真视频首次验通。用户自己 Edge 档仍需手动「重新加载」（MV3 硬限制） |
| 下载引擎 | 沿用 yt-dlp，不自研；视频平台解析：抖音 / B站 / YouTube / X（2026-12-31 新增 `x_video.py`，host 精确匹配 x.com/twitter.com，`cookie.youtube_path`/`cookie.x_path` 支持登录态） / 小红书 / generic；音乐回退链（平台直链→gequbao→gequke→kuwo→kugou→migu→soda→yt-dlp；VIP 登录态直链另计，`platforms/kugou.py` 的登录态 `/v5/url` 双通道也在链内）：2026-12-31 新增 gequke（歌曲客，`platforms/gequke.py`）、migu 换新接口复活（search_all.do + listen-url）；itzo 仍为死源（文件仍在 `platforms/`，不在回退链）。音乐落盘后统一过试听/超长错配判据（`_looks_like_preview_async` / `_looks_like_overlong_async`），VIP / 流式 / 416 续传 / yt-dlp 四个入口均已拦 |
| 网易云 MUSIC_U | 源码读环境变量 `DLK_MUSIC_U`；旧 token 已于 2026-12-19 由用户重新扫码覆盖，安全事项关闭；AI 不重写 Git 历史 |
| 抖音作品归档 | 一个作者一个目录 `<下载根>/<作者目录>/{videos,images,animated}/`；`resolve_author_root_smart()` 改名后认领旧目录（`find_claimed_author_dir`），不新建目录；历史目录已由 `scripts/migrate_author_dirs.py` 并入 `王真乐/`，索引外 65 个文件归位；「文件」页已改为平铺按下载时间倒序（12-19，不再按作者分组） |

### 产品定位（v1.3 决策，2026-12-06 修订）

- 插件 = 猫爪生态位：只做页面识别/悬停/批量，**不内置下载引擎**。
- 软件 = 歌单下载器：导入链接解析下载 + 歌单管理 + 本地曲库 + 下载管理界面；**仅自用**。
- 视频解析使用率低，仅保留「实况图/实况照片」差异化。
- 软件 UI 已于 2026-12-06 解冻并完成优化，第 5 步「日常循环」机制生效：用户真机使用反馈 → 批量修 → 测试 → 真机复验 → 提交。

## 2. 文档导航

### 现行（必读）

| 文档 | 内容 |
|---|---|
| [README.md](README.md) | 项目总览、安装/配置/FAQ、三套部署 |
| [DEVELOPMENT-INDEX.md](DEVELOPMENT-INDEX.md)（本文） | 当前状态 + 目标与待办 + 红线 + 文档导航 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 四层架构 + 部署判别（部分历史数字过时，以本文为准） |
| [DEVELOPMENT.md](DEVELOPMENT.md) | 环境搭建、加平台、调试、发版（发版流程以 exe 打包为准） |
| [CHANGELOG.md](CHANGELOG.md) | 更新日志（最可信的现行事实来源，Unreleased 按日期记） |
| [docs/使用说明.md](docs/使用说明.md) | 新手图文教程（截图 2026-12-12 真机重截） |
| [docs/UI规范-2026-12-17.md](docs/UI规范-2026-12-17.md) | UI 规范（token/骨架/组件/响应式/检查清单），附 `docs/ui-guide/images/` 真机截图 |
| [docs/UI盘点清单-2026-12-16.md](docs/UI盘点清单-2026-12-16.md) | 用户勾选的盘点快照（历史，**不作待办**） |
| [docs/PLAN_NATIVE_FEEL_A.md](docs/PLAN_NATIVE_FEEL_A.md) | 方案 A：pywebview「去 Web 味」微调计划（T1–T4 已完成并随 0.9.2 打包，真机验收见 §4 1.5） |
| [docs/测试报告/](docs/测试报告/) | 历次全量测试输出；签收口径以最近日期为准（当前：`全量测试-2026-12-31-方案A*.txt`） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | 实为 CLI 退出码约定（0/1/2），非贡献流程 |

### 归档（仅追溯，切勿当现行）

| 分组 | 内容 |
|---|---|
| [archive/2026-12/](archive/2026-12/) | 12 月过程文档 10 份：交接（12-08/12-09）、验收整改（12-12 报告、12-23 清单与报告）、12-18 统一归档计划、12-19 现状清单、12-20/12-27 下一步计划、12-27 整改记录 |
| [archive/planning/](archive/planning/) | 9 份历史计划：PLAN.md 等、优化建议-2026-12-19（多项已完成）、PLAN-软件主界面优化-2026-12-06 等 |
| [archive/handoff/](archive/handoff/) | 10 份交接：MDA、R4、四轮审查、插件阶段、UI 优化、打磨路线.txt（12-17 第 0-4 步收尾记录）、音乐源扩展交接文档（2026-10-17）等 |
| [archive/reports/](archive/reports/) | 7 份一次性报告：TESTING、性能优化、抖音路线验证、T3 实测、验收复验（12-12 两轮）等 |
| [archive/rejected/](archive/rejected/) | 3 份被否决方向：NAS media-fetch 设计/计划、MDA 集成方案 |
| [archive/build-logs/](archive/build-logs/) | 12-16 构建日志 5 份 |
| [archive/misc/](archive/misc/) | 排版预览 html、`抖音.txt` 链接草稿 |
| [archive/probe/](archive/probe/) | 一次性探针/取证（12-23 收敛，146 个；白名单 12 个留在 `scripts/probe/`） |

## 3. 常驻红线（全部现行）

### 工程提交

1. 禁 `git add -A` / `git add .`；逐文件 `git add` 本次改过的路径；code / probe / docs 分笔提交。
2. 混有非本会话遗留改动时，只提交本次改过的文件，其余留给用户。
3. 改服务端任意 `.py` → 全量 pytest（`pytest tests/ -q --ignore=tests/test_e2e_full_flow.py --ignore=tests/test_server_entry.py`），跑前退出 exe。
4. 只动 `extension/` → 跑对应 `scripts/probe/*` + `background.js`/`content.js`/`popup.js` 三套 `node --check`。
   P2-5 探针留存策略：`scripts/probe/` 下一次性探针归档到 `archive/probe/` 并登记用途；长期保留白名单 = `contract_verify_probe.py`、`pause_resume_probe.py`、`concurrency_fix_probe.py`、`vip_e2e_probe.py`、`home_playing_recognize_probe.py`、`flicker_probe.py`、`ui_merged_probe.py`、`queue_batch_probe.py`、`from_page_upgrade_probe.py`、`round2_fix_probe.py`、`recognition_signals_probe.py`、`switch_no_regress_probe.py`（2026-12-23 已收敛：仅白名单 12 个 + README 留在 `scripts/probe/`，其余 146 个一次性探针/取证归档到 `archive/probe/` 并登记；大产物 `dist_previous_*` 已于 2026-12-12 移出仓库至 `C:\我的仓库\工作空间\项目\downloadkit_历史产物存档\`）。
5. **probe 绿 ≠ 功能可用**：probe 入口（`/video/{id}` 直接 goto）与用户真实路径（首页精选→点卡片→弹层→全屏）不一致；真机测试只有用户能跑，交付说清结论来自 probe 还是真机；每步单独真机复测，不攒批交付。
6. Windows 中文文件显式 `encoding='utf-8'`；`PYTHONIOENCODING=utf-8`；禁 PowerShell `Out-File`/`>` 写中文 md；写文件显式 LF；终端 GBK 打不出 emoji 不算失败（把结果写进 UTF-8 文件再读）。
7. `git status` 假 modified 用 `git diff --quiet` 判；SQLite 连接未释放时删库会 PermissionError；临时脚本/probe 产物用完即删，但**已跟踪的 probe JSON 是历史证据别误删**。
8. 提交信息：软件 `feat/fix/chore(downloadkit): ...`，插件 `feat/fix(chrome-ext): ...`，文档 `docs: ...`，测试脚本 `test/probe: ...`。
9. **测试隔离**（12-23/12-27）：测试不得写真实用户环境——日志走 `tests/conftest.py` 的 `_isolate_run_log`（`run._log_path` 收口 `tmp_path`）；演练 `prepare_plugin` 等注册表逻辑必须用 `DOWNLOADKIT_REGISTRY_BASE` 沙箱子键或 `registry_base=`，不碰真实 `NativeMessagingHosts`；隔离用户目录同时设 `HOME` 与 `USERPROFILE`（Windows `Path.home()` 优先读后者）。
10. **修改 `downloadkit/static/` 任何 CSS/JS 后同步 bump `index.html` 对应 `?v=` 缓存戳**（改 JS 后 `node --check`；CS 改动跑 `tests/test_style_tokens.py` 等定向）。
11. **发版只发完整版**：不再分精简版/完整版，ffmpeg/ffprobe 随包内置（2026-12-21 拍板）。

### 插件口径（仍有效部分）

12. 悬停入列：`DWELL_MS=2000`（停 2 秒入列），矩形每 250ms 实时重取 + `RECT_PAD=8`，判定收口在 `content.js`；播放页/弹层不自动入列，只给手动按钮。
13. 主页主播放器与卡片内预览都用 `xgplayer`，**不能用 `xgplayer` 排除预览**；可靠区分信号是卡片容器特征类。
14. 扩展 ID 三处一致不改；改 manifest 后用户须在 `edge://extensions` 点「重新加载」；真实端口写 `~/.downloadkit/service.json`（8765→8800 顺延），bridge 读该文件 + 健康探测。
15. native host manifest 由 `make_manifest.py` 生成别手写；host 必须是 PyInstaller 真 exe（bat 在 CREATE_NO_WINDOW 下起不来）；冻结后 `__file__` 在 `_MEIPASS`，找项目根用 `sys.executable`；拉起命令绝不漏 `run.py`。
16. 服务不可用且带 `imageUrls` 时图文走 `chrome.downloads` 直下兜底，视频无直链必须靠服务。
17. 抖音签名体系已换代，不能主动驱动分页：走 route 拦截页面自身请求，`has_more=0` 判完整性；登录过期返回 `incomplete/blocked_403`，不谎报成功。
18. **插件以抖音为主，通用网页有限支持（2026-12-06 起口径收敛）**：插件注入 `<all_urls>` 做抖音页面识别与媒体嗅探；`generic-adapter.js` 仅提取 og/JSON-LD/DOM 语义供展示，通用网页不做跨站通用下载承诺。音乐/通用页面走服务端现有 `/api/song-info` 与 `/api/video` 路由；`/api/agent/tasks/` 端点当前仅实现 `douyin_work`/`douyin_creator`，music/generic 等未支持类型返回明确提示（不静默失败）。任务轮询按登记时的 `options.pollPath` 选 `/api/download/`、`/api/video/`、`/api/agent/tasks/` 之一。前端工具端直角 MD3。

### 音乐/下载口径

19. 320k 口径（2026-12-08 变更）：网易云**已登录**时走 VIP 官方直链（MDA `vip_download()` 不带 `--anonymous`），默认 `mp3_320`，实测 ffprobe 真 320000；未登录/其它平台仍拿不到真 320k。版本一致与 320k 互斥；转码 320k 必须 ffprobe 实测标注，不谎报。`music.vip_enabled` 默认 true。
20. MDA（GPL-3.0）只能子进程调用，不得移植代码；未安装/未登录优雅降级。「去 MDA」旧决策已被 VIP 直链推翻 —— 主线是「VIP 级走 MDA 子进程、普通级走自研源链」。
21. 时长不能单独判版本（不同录音差可达 ±92s），须配合专辑+版本标记；MDA `auth_status` 不可靠，直接测 `stream()`。
22. 自动补下只重试**临时性错误**（白名单 `classify_download_error()`）；永久错误（登录失效、会员/试听限制、无效链接、解析不到、不支持格式）不自动重试；不得并行化下载回退链（保持平台→gequbao→kuwo→kugou→soda→yt-dlp 串行）。

### 双版本号口径

23. 插件 v0.5.2 = `extension/manifest.json` + popup footer；软件 v0.9.9 = `pyproject.toml` / `__init__.py` / cli / index.html / installer。两套独立，别混；改版本号跑 `tests/test_version_sync.py`。

### 软件 UI 口径（2026-12-07 收工）

24. **UI 已全量 MD3 化**，统一走 `downloadkit/static/css/main.css` 的 token 体系：字号用 `--md-font-*`（不能套简写的用 `--md-fs-*`），形状/间距/动效/层级一律 token；改控件优先「渐进增强」——原生 `<select>`/`<input>` 留 DOM 当数据源（视觉隐藏），前面挂 chip 组 / 数字 stepper，写回原生并派发 `change`，业务逻辑零改动。订阅页私有样式早已并入 `main.css`（`subscriptions.css` 已删）。
25. **视频下载统一走浏览器插件**：客户端资源解析页只保留单条链接解析（抖音/B站/YouTube/小红书），盗版影视站「展开选集」弹窗与 `/api/video/episodes` 端点已删；`episodes.py` 与 CLI `-e/--episodes` 属独立能力，保留。
26. 预览机制：`scripts/dev_preview_server.py` 起在 `127.0.0.1:8800`（只读 static、无业务 API），改 UI 刷新即看；**8800 无后端**，登录态/队列等报错属正常，真实数据看 8765 或重新打包 exe。UI 效果最终须在打包版真机确认。

### 无构建前端：全局函数命名与加载顺序（2026-12-09 约定）

27. `downloadkit/static/` 是无构建的手写前端：每个 JS 都是普通 `<script>`，文件内的 `function`/`var` 全是**页面级全局变量**，跨文件直接互调。两条硬约定：
    - **新增全局函数一律加 `ui` / `dk` 前缀**（如 `uiContextMenu`、`uiConfirm`、`dkOpenPath`），避免和别的模块撞名。局部逻辑用 IIFE 或块内 `var` 收住，别往全局丢。
    - **加载顺序即依赖顺序**：`index.html` 底部脚本按 utils → unified → music → resource → files → queue → settings → 各登录 → audio-player → subscriptions → collections → help → app 依次加载；被依赖的工具（`$` / `$$` / `api` / `toast` / `uiContextMenu`）必须在 `utils.js` 里先定义，调用方只能出现在其后的脚本。新增脚本要插在依赖之后、依赖它的脚本之前，并同步 bump `?v=` 缓存戳。
    - 跨文件引用某个全局函数前，先在 `utils.js`/`index.html` 确认它已定义且加载顺序在前；不确定的通用名先搜全仓再定，宁可加前缀也别覆盖。`node --check` 只查语法，撞名/顺序错只有真机加载才暴露。

## 4. 当前目标与待办（2026-12-31 对齐，唯一目标来源）

> 历史目标已收口：`archive/planning/优化建议-2026-12-19.md`、`archive/handoff/打磨路线.txt`、`archive/2026-12/` 各计划与整改记录里的条目**不再逐一追认**，统一以下表为准。

### 进行中（P0：下一轮开工先做）

| # | 事项 | 现状 / 下一步 |
|---|---|---|
| — | **无**（0.9.9 已打包 `dist/downloadkit_v0.9.9.exe` 并 git 提交，2027-01-02；含歌单界面适配 P0/P1 + 下载链路重写；GitHub Release 待发） | §4 待办清空（1.1/1.3/1.4/1.5 全部收口）；下轮开工先看 §4「已完成收口」与 §5 边界 |

### P1：方案 A「去 Web 味」（2027-01-01 用户真机验收通过，全部收口；计划见 [docs/PLAN_NATIVE_FEEL_A.md](docs/PLAN_NATIVE_FEEL_A.md)）

> 2026-12-31 纳入总纲并当日实施完成：T1–T4 各自单独 commit，原文档勾选已同步；全量 2628 + e2e 38 通过（报告 `全量测试-2026-12-31-方案A*.txt`）。**T3 的无边框 + 自定义标题栏已在 0.9.3 回退**（恢复系统原生标题栏，保留系统字体与桌面壳禁默认右键）。2027-01-01 用户用 0.9.7 打包版真机确认：托盘「彻底退出」、系统字体、右键、端口复用、冷启动均正常。

| 任务 | 内容 | 主要文件 | 状态 |
|---|---|---|---|
| T1 | 端口残留进程兜底清理（`_force_kill_port`、`psutil`；uvicorn 已内置 SO_REUSEADDR） | `run.py`、`pyproject.toml` | 已完成 `a6ba8d67` |
| T2 | 托盘菜单「退出」改为「彻底退出」，区分隐藏与退出 | `run.py` | 已完成 `b1441ad8` |
| T3 | 系统字体栈、桌面壳禁默认右键菜单（无边框 + 自定义标题栏、Win32 边缘缩放已在 0.9.3 回退） | `main.css`、`app.js` | 已完成 `16f95f4c`，无边框部分已回退 |
| T4 | 启动加速（`httptools`、`loop/lifespan` 显式配置、`_preload_webview` 可选预热、监听轮询 0.05s） | `run.py`、`pyproject.toml` | 已完成 |

- 方案 B（Tauri 重写）仅在方案 A 真机验收后仍有硬痛点时再评估，不排期。
- 坑：pywebview 6.2.1 没有 `WebView.preload()` API（做成有则调用、无则跳过）；winforms 的 `frameless=True` 在 WebView2 下无法拖边缩放（子窗口吃掉边缘 `WM_NCHITTEST`，2026-12-31 已回退系统原生标题栏，`_WindowApi`/`_apply_frameless_resize` 已删）；订阅作品链接要按 kind 走 `/note/`（图文/实况）或 `/video/`，实况只留 `animated` 合并文件。

### 待办（需真机/外部条件，择机）

| # | 事项 | 依赖 / 说明 |
|---|---|---|
| — | **无**（1.1 / 1.3 / 1.4 / 1.5 已全部收口，见下） | 无挂账待办；新需求另行立项 |

### 已完成收口（不再当待办）

- 2027-01-02 **歌单界面适配 P0/P1 + 下载链路重写**（0.9.9）：账号歌单详情页吸顶工具栏/歌内搜索/song-card 风格曲目行；收藏歌单弹窗加宽 + ap-row 行（试听+单曲下载）+ 歌内搜索；「下载全部」与单曲下载直连 `/api/download` 入队（并发 5，不再切音乐页模拟点击）；修 music.js 队列取消后单曲下载按钮卡转圈（cancelled 终态解锁 + 未知终态兜底）
- 2027-01-01 **1.4 重复文件只读扫描**（优化建议 7）：新增 `downloadkit/duplicate_scan.py` + `GET /api/files/duplicates` + 文件页「查找重复」按钮与报告弹窗（大小 → 首尾 256KB+大小快速指纹 → 完整 SHA-256；同名但内容不同单独列出；只报告不删除，支持复制报告）；`tests/test_duplicate_scan.py` 10 项通过，真实下载目录 92 文件 14ms 无重复；随 0.9.8 打包发布
- 2027-01-01 **1.1 大歌单 / 真实弱网真机压测通过**（用户真机验收，无问题）
- 2027-01-01 **1.3 用户自己 Edge 档插件确认通过**：已重新加载本地扩展到 v0.5.2 并确认 native host 被浏览器唤起自动拉起桌面软件路径正常
- 2027-01-01 **1.5 方案 A 真机验收通过**（0.9.7 打包版）：托盘「彻底退出」、系统字体、正文/输入框右键、强杀后端口复用、冷启动体感均正常；方案 A 全部收口
- 2027-01-01 0.9.7 收尾发布：主套件 2724 passed / 6 skipped + e2e 38 passed，打包 `dist/downloadkit_v0.9.7.exe`，GitHub Release `v0.9.7` 发布并设为 Latest
- 2026-12-31 **网易云扫码登录成功后二维码不消失**（原待办 1.2，12-19 曾暂缓）：前端 `netease-login.js` 已登录分支/刷新分支停轮询 + 收起二维码；后端 `netease_login.py` 终态统一 `_clear_qr()`（清 `qr_image`、删临时 PNG、`qr_ready`/`qr_image_path` 终态失效）+ `_run_flow` EOF 兜底收口为 failed；无头 Chromium 三场景验证通过（已随 0.9.6 打包，见 CHANGELOG [0.9.6]）
- 2026-12-31 **超长错配拦截补齐**：VIP / 流式 / yt-dlp 之外再补 `_stream_download` 416 续传分支（命中删产物 + 让位下一级源）；`tests/test_overlong_guard.py` 7 项通过（已随 0.9.6 打包，见 CHANGELOG [0.9.6]）
- 2026-12-31 0.9.3–0.9.6 打包并提交：gequke 备源 + migu 复活、酷狗登录态 VIP 取流 + ID3/「下载选中」修复、扫码登录不出二维码 + 歌单失败提示 + 概念版通道兼容、网易云扫码成功后二维码不消失、超长拦截 416 分支（最终产物 `dist/downloadkit_v0.9.6.exe`）

- 2026-12-31 0.9.2 重打包发版：版本号 0.9.1→0.9.2（五处 + settings 兜底 + run.py 动态提示），全量主套件 2628 passed / 6 skipped + e2e 38 passed；旧 0.9.1 产物移入 `downloadkit_历史产物存档/dist_previous_0.9.1_20261231`；发布 GitHub Release `v0.9.2`
- 打磨路线第 0–5 步（12-17 第 0–4 步收尾，第 5 步日常循环已进入）
- 优化建议-2026-12-19：安全收尾（旧 token 已重新扫码覆盖）、拆超大单文件（cli/douyin/douyin_browser 均已拆包）、登录态失效预警与自动重试（12-27 升级为分平台隔离 + 精准补跑）、设置项生效徽标修正、多源检索并发（12-27 补超时与冷却）。第 5 条「打包瘦身」于 12-21 改为只发完整版，原双版本方案作废
- 2026-12-31 方案 A「去 Web 味」T1–T4 代码与测试（系统字体、禁默认右键、端口残留清理、托盘「彻底退出」、httptools 加速；无边框自定义标题栏已回退），全量 2628 + e2e 38 通过；2027-01-01 真机验收通过（见 1.5）
- 2026-12-31 移除资源管理器右键菜单整条链路（`shell_integration.py` 删除、`open_in_explorer` 迁 `explorer.py`、`/api/shell/*` 与 `/api/clipboard/read` 删除、`--open-path/--download-clipboard` 删除、设置开关删除、本机 HKCU 四键清理）；剪贴板感知保留
- 2026-12-31 12-27 批次统一验证并提交：全量主套件 2671 passed / 6 skipped + e2e 38 passed（合计 2709 passed / 6 skipped），报告 `docs/测试报告/全量测试-2026-12-31-三阶段收口*.txt`
- 2026-12-23 验收整改 P1-1 / P2-1 / P2-2 / P3-1 / P3-2（甲方复验通过）及 P3-3、更新限流/校验和（12-27 完成，2026-12-31 统一验证通过）
- 2026-12-20/21 M1–M4（队列持久化、自动更新、剪贴板+右键、ffmpeg 完整版随包）与 M5 验收
- 2026-12-27 三阶段功能开发（订阅登录态分平台隔离、失败自动补下、多源检索超时冷却）——已完成并提交（2026-12-31）

### 明确不做 / 已作废（边界，勿再提）

- 资源管理器右键菜单（2026-12-31 用户拍板整条移除，前后端与本机注册表已清，不再恢复）
- 精简版/完整版双版本发布（2026-12-21 用户拍板只发完整版）
- 插件上架 Chrome Web Store / Edge Add-ons（M6，暂缓，不注册账号不产生费用）
- NAS 多容器版（2026-12-09 已删）、NAS media-fetch、MDA 集成方案（`archive/rejected/`）
- 「去 MDA」旧决策（被 VIP 官方直链推翻）
- 重写 Git 历史清理旧网易云 token（用户拍板不管，且 token 已作废）
- 作者改名后重命名已建作者目录 / 兜底目录 `author_<...>` 改名（会破坏作品索引旧路径）
- 不接管浏览器普通文件下载；不做手机发链接到电脑、下载后流水线、订阅追更中心、媒体库整理、其他新平台（12-20 计划边界）
