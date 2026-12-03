# DownloadKit 插件阶段交接（新窗口从这里接）

> 2026-12-03 16:0x 由上一窗口交接。**产品决策已拍板**，下一步重心全在插件（抖音解析），软件/服务端本阶段不动。

---

## 一、产品决策（用户本窗口拍板，已锁）

1. **插件与软件正式拆成两个独立产品方向**
   - **插件 = 猫爪生态位**：只做页面识别（悬停/批量/历史），不内置下载引擎；识别后把请求交给本机 DownloadKit 服务下载。
   - **软件 = 歌单下载器**：导入链接解析下载 + **歌单管理 + 本地曲库**（核心），带下载管理界面；**仅自用/个人**，UI 优先级放低。
2. **软件下载引擎不自研**：沿用开源引擎（yt-dlp），进度/断点续传/多线程白送，只补「脸」（下载管理面板）。
3. **视频解析使用率低**：只保留「实况图/实况照片」差异化——市场普遍只能分拆下图+视频，能合并下并直接看的少见。
4. **近期重心全放插件（抖音解析）**，软件 UI/歌单/AI 管理歌单等全部搁置到插件稳定后。

---

## 二、插件现状（已落地、已提交、全部机器验证通过）

仓库：`C:\我的仓库\工作空间\项目\downloadkit`（分支 master，HEAD=`3d0fce1a`，工作树干净）

| 能力 | 实现 | 验证 |
|---|---|---|
| 首页精选卡片 hover 识别 | `content.js` `parseWorkFromElement` 三形态：`a[href]` / `[data-aweme-id]` / div href 兜底；标题优先 `img[alt]` | `scripts/probe/fix_verify.py` 5/5 绿 |
| 作者主页识别 + 昵称显示 | `getState` 响应补 `creator`；`getStateForTab` 合并 fresh+缓存 | 同上（作者「阿延」昵称+secUid ✅） |
| 下载按钮有反馈 | 无预览/无作者时给可见提示，不静默 | 同上 |
| 单作品/作者批量下载 | background `submitDownload` → 服务端任务 → 轮询 | 真机下载 done ✅ |
| 悬停防抖 | 同作品 800ms 不重复广播 | 语法 + 真机 |
| 任务登记 + 后台轮询 + 系统通知 | `storage` 持久化最近 20 条 + `alarms` 0.5min 轮询 + 终态 `notifications` 横幅 | `scripts/probe/verify_v2.py` 4/4 绿 |
| 最近下载区 / 失败重试 | popup「最近下载」区，failed/cancelled 显示「重试」 | 同上 |
| 弹层(modal)识别（视频/图文） | `detectModalKind` 首 video src 性质判据：blob/真实流→video，ies-music/.mp3→note；大图仅无视频时兜底（≥2 判 note）；拿不准返 null 由定时器补判 | `verify_coverage.py` 5/5 绿 + `modal_download_probe.py` 真下载 ✅ |
| 预览清单（悬停自动攒，购物车） | background `dlkQueue`（awemeId 去重、上限 50）+ queueAutoAdd/Add/Remove/Clear/List/DownloadAll；**悬停停 3 秒才自动入列**（矩形坐标判定、防误触；单作品页/弹层直接入列），popup 没开也攒；清单区（移除/清空/全部下载），提交后自动轮询到终态 | `queue_flow_probe.py` 全链路绿 + `dwell_probe.py` 快速划过不入列/停够才入列 + `dwell_stability_probe.py` 连续悬停 4 卡无漏加 ✅ |
| 清单项下载状态标注 | 每项按 URL 对照任务表显示 未下载/下载中/已下过 ✓/下载失败 四态彩色徽标；「全部下载 (N)」按待下数显示，全下过则禁用 | `scripts/probe/queue_status_probe.py` 四态/按钮计数/全下禁用全绿 ✅ |

**git 提交线**（自 `0e9b535c` 起）：
- `a62f4827` fix(extension)：首页卡片 hover 识别 + 作者名 + 按钮反馈
- `353a35db` docs：PLAN R2-5b 修复轮
- `815c41bf` probe：首页卡片 DOM 取证 + hover 复现 + 修复轮验证
- `f00da360` feat(extension)：批量体验升级（系统通知/重试/进度恢复/防抖）
- `aa8d5c78` probe：v2 验证脚本
- `3d0fce1a` docs：PLAN R2-6
- `05d0a003` docs：PLAN v1.3 产品决策
- `176a302c` docs：插件阶段交接文档
- `3c78bd9a` fix(extension)：弹层(modal)识别判据（R2-7b 终版：首 video src 性质为主）
- `f51bb5ae` probe：弹层真下载 + 产物核验（modal_download_probe.py）
- `153489f0` docs：PLAN R2-7b
- `70244544` feat(extension)：预览入待下载清单（购物车攒批下载）
- `0e30b901` probe：待下载清单全链路验证（去重/跨kind/全下/产物核对）
- `f3a9edd1` docs：PLAN R2-8 章节+进度条、HANDOFF 交接更新
- `25c05b29` feat(extension)：清单项标注下载状态+全部下载按待下数显示
- `491103c2` probe：清单项下载状态显示验证
- `1c745b44` docs：PLAN R2-9 状态标注章节+进度条、HANDOFF 更新
- `88269d6f` feat(extension)：悬停预览自动入列（清单自动攒批）
- `7ede218a` probe：悬停自动入列验证
- `c4e53f4d` docs：PLAN R2-10 章节+进度条、HANDOFF 更新
- `81445fdd` chore(extension)：版本升 v0.1.1 标注悬停自动入列版（便于确认重载生效）
- `c119588e` feat(extension)：悬停停留3秒才入列（防误触）
- `c09e1073` probe：悬停停留防误触验证
- `1350a492` docs：PLAN R2-11 停留确认章节+进度条、HANDOFF 更新
- **（本轮优化，未提交，工作树有）** R2-12 悬停入列稳定性修复：根因 mouseout/elementFromPoint 在抖音浮层动画下抖动误判划走。改为矩形坐标判定（content 记卡片矩形、鼠标物理坐标在矩形内停够 3 秒才发 hoverdwell 入列），删 background 旧计时、判定收口 content，popup 收到 hoverdwell 实时刷新。新图标落地、版本升 v0.1.3。`dwell_probe.py` + `dwell_stability_probe.py/.json` 验证全绿。待三笔提交：code（background.js/content.js/popup.html/manifest.json + 图标）+ probe（dwell_stability_probe.py/.json）+ docs（PLAN/HANDOFF）

---

## 三、下一步：插件抖音解析（新窗口任务建议顺序）

1. **识别覆盖面扩展**（当前已覆盖：首页精选 `/jingxuan` div 卡片、作者页、单作品页、**弹层 modal（视频/图文）**）
   - 搜索页 `/search/`、关注页 `/follow`、视频页内推荐、直播页——先用 `scripts/probe/home_dom_diag.py` 同款 DOM 取证脚本摸清卡片结构，再改 `parseWorkFromElement`
   - 实况照片 `kind=live_photo` 的弹层判据未专项取证（当前按 video 处理，服务端会再校正）
2. **实况图/视频差异化**（产品卖点）：确认服务端「实况照片合并下载直接能看」链路，插件侧展示 kind=live_photo 的合并产物
3. **稳定性打磨**：多作者轮流 hover 不串、快速滚动防抖、识别不到时引导话术更准
4. ~~弹层下载链路验证~~ **本窗口已完成**：R2-7b 弹层预览识别打通 + `modal_download_probe.py` 弹层真下载闭环（视频/图文各下出一个真产物）+ R2-8 待下载清单购物车攒批；搜索/关注页需登录（`verify_coverage.py` 明确不覆盖）
5. 已有待办（PLAN 里 todo 未勾的）：R2-3「预览 A 后预览 B 下载不能错下 A」**本轮已实测绿**、R2-2「临时流地址过期后端重新解析」、R3-1 采集不完整提示、R3「服务令牌防线下移」

---

## 四、关键技术细节（新窗口必读，踩坑实录）

- **首页卡片形态**：`https://www.douyin.com/` 301 → `/jingxuan`，卡片是 `<div class="discover-video-card-item" id=awemeId data-aweme-id=awemeId>` 内嵌 `<div class="waterfall-videoCardContainer" href="//www.douyin.com/video/<id>">`（div 带 href 属性，非 `<a>`）；标题完整在 `img[alt]`（如「奶龙落子无悔🛸想赢也不怕输 @暴暴龙Bombloong…」）。**旧逻辑只认 `a[href]` → 首页永远 null（已修）**
- **作者页卡片**：`<li><div><a href>` 形态，`parseWorkFromElement` 分支 A 处理
- **多态 URL**：`/video/{id}` 与 `/note/{id}`；`kind` 影响服务端解析与「图文/视频」展示
- **popup 数据流**：content 每 2s 广播 `pageState`（带 `preview`/`creator`）→ background `tabStates`（Map，只留 50，size>50 逐 oldest 淘汰）→ 也主动 `sendMessage({type:"tabStateChanged"})` 给已打开 popup 实时刷新。popup 打开时走 `getTabState`（fresh 与缓存 merge，`{...cache,...fresh}`）
- **服务端契约**：
  - `POST /api/agent/download` `{input,kind:"auto",options:{skip_existing,place_music}}` → `{task_id,kind,status:queued}`
  - `GET /api/agent/tasks/{id}` → `{status,progress,summary,errors,paths,output_dirs,manifest}`
  - `POST /api/agent/tasks/{id}/cancel`；`/openapi.json` 健康探测
  - 端口 8765~8800 顺延；`~/.downloadkit/service.json` 原子写；`LocalOnlyMiddleware` 兜底
- **BatchRunner 已支持 pause/resume/cancel**（服务端内部），但 API 只开了 cancel——做「暂停/继续」界面时要补接口（小活）
- **插件联调环境**：Playwright `launch_persistent_context(channel="msedge", headless=False, args=[--disable-extensions-except, --load-extension])` + 独立临时 profile；SW `evaluate` 返回的是 dict，**用 `.get()` 不用属性访问**；**hover 前必须先移除登录弹窗**（`document.querySelectorAll('[id^="login-full-panel"], [class*="login-cover"], .login-guide, [class*="LoginPanel"]').forEach(el=>el.remove())`），否则 Locator.hover 30s 超时
- **验证脚本**：`scripts/probe/fix_verify.py`（页面识别 5 步）、`verify_v2.py`（批量升级 4 步）、`home_dom_diag.py`（DOM 取证）、`home_hover_repro.py`（hover 复现）——新增结构直接照抄

---

## 五、工程红线（延续）

- `PYTHONIOENCODING=utf-8` 跑 Python；PS 5.1 无 BOM UTF-8 中文脚本按 cp936 乱码
- **禁 `git add -A`，分文件提交**：功能一个 commit、probe 脚本/JSON 一个 commit、PLAN 一个 commit
- 改 `run.py` 必须全量 pytest（可靠全量=`pytest tests/ -q --ignore=tests/test_e2e_full_flow.py --ignore=tests/test_server_entry.py` → 1663 passed 6 skipped）
- `taskkill /IM downloadkit.exe /F`（单斜杠）清理服务进程
- 用户是 vibe-coding 小白：大白话、颜文字（禁 emoji）、直给精简；交付后按「先检查状况 → 讨论下一步」来跟琼对话

---

## 六、服务状态

- 下载服务正跑在 `127.0.0.1:8765`（本轮由 `run.py` 后台拉起，listen pid `23656`）。本轮 R2-8 待下载清单全链路验证（`queue_flow_probe.py` 真下 3 作品）已用它跑绿。新窗口继续插件开发需要它时直接复用；不用时 `taskkill /F /PID 23656`（或 `taskkill /IM downloadkit.exe /F` 单斜杠）清理。重新拉起：`.venv/Scripts/python.exe run.py`（端口 8765，顺延 8765~8800）。