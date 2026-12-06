> 归档状态：已完成的交接文档；其中工程红线/坑已提炼进根目录 DEVELOPMENT-INDEX.md（2026-12-06 整理），现行入口见 [DEVELOPMENT-INDEX.md](../../DEVELOPMENT-INDEX.md)。

# DownloadKit 插件阶段交接（新窗口从这里接）

> 2026-12-04 00:18 由上一窗口交接（上下文过长收尾）。**产品决策已拍板**，下一步重心全在插件（抖音解析），软件/服务端本阶段不动。
> **新窗口第一件事**：见「三、下一步」最顶部——用户刚提的悬停入列两个体验问题（3 秒偏长 / 有时超 3 秒才加），优先级最高。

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

仓库：`C:\我的仓库\工作空间\项目\downloadkit`（分支 master，HEAD=`da6953e3`，工作树干净）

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
| **①插件独立（A主）**：服务后台拉起 | native host（`native-host/bridge_host.py`→PyInstaller 打包 exe）经 Native Messaging 被扩展调用，`pythonw run.py --headless` 静默拉起后台服务；HKCU 注册 Chrome+Edge host；扩展 ID 固定 `mnggeflphfhnlfjaolkjegmnokcbgeij`；服务不可用/在跑都能正确返回 | `probe-native.py` 7/7 绿（冷启动→ensureService→8765 就绪） |
| **①插件独立（B兜底）**：服务不可用时浏览器直下 | content 提取图文大图直链随 pageState 上报；background `submitDownload` 服务拉起失败且带 imageUrls 时走 `chrome.downloads` 直下（`direct:true`）；popup 直接收尾不走轮询 | `probe-fallback.py` 7/7 绿（隐藏 host exe 模拟不可用→直下成功） |
| **②待下载清单缩略图** | content 提取封面（img[alt]→video poster→douyinpic/byteimg 大图兜底）生成 40px 缩略图，加载失败自动隐藏 | 真机验证 ✅ |
| **③移除提示文字** | popup「停留3秒自动加入」「预览清单」等提示全部移除，UI 只留必要操作 | 全局 grep 无残留 ✅ |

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
- `58b12fbb` fix(extension)：悬停入列改矩形坐标判定（修复偶发加不上）+ 新图标落地
- `8959223d` probe：悬停入列稳定性验证（连续4卡带微动全入列无漏加）
- `da6953e3` docs：PLAN R2-12 稳定性修复章节+进度条、HANDOFF 更新
- `e119fa20` feat(extension)：插件独立（①A native host 自动拉起后台服务）+ 清单缩略图（②）+ 移除提示文字（③）
- `7af3f167` feat(extension)：B兜底（服务不可用时图文浏览器直下）
- `a5537f39` probe：native host 自动拉起 E2E + B 兜底直下 E2E

---

## 三、下一步：插件抖音解析（新窗口任务建议顺序）

### ★ 已结案：2026-12-04 00:18 交接的两个悬停体验问题（e119fa20 已完成）

> 原话：「三秒有点长了，而且感觉有些不止三秒才添加上」。两个问题均已处理，见 e119fa20：
> - **待办 A（停留 3 秒太慢）→ 已改为 2 秒**：`content.js` `setupPreviewTracking()` 现用 `DWELL_MS=2000`（content.js 第 503 行附近）。配套文案同步：popup 提示文字全部移除（③），header 精简为「待下载」，footer 版本 v0.3.0。
> - **待办 B（有时超过 3 秒才加）→ 根因已加固**：矩形判定从「缓存矩形」改为**每 250ms 实时重取**（`freshRectOf`）+ **8px 容差**（`RECT_PAD=8`），抗抖音卡片浮层/滚动导致的矩形漂移（旧逻辑缓存旧矩形和鼠标坐标对不上会反复清空重来，正是用户体感的「明显不止 3 秒」）。轮询从 500ms 加密到 250ms 降耗时抖动。
> - 未做专项「入列耗时计时 probe」，如后续用户仍反馈偶发延迟，再按旧待办 B 思路写计时 probe 复测。

**下一步方向**（新窗口可从这挑）：
   - 搜索页 `/search/`、关注页 `/follow`、视频页内推荐、直播页——先用 `scripts/probe/home_dom_diag.py` 同款 DOM 取证脚本摸清卡片结构，再改 `parseWorkFromElement`
   - 实况照片 `kind=live_photo` 的弹层判据未专项取证（当前按 video 处理，服务端会再校正）
2. **实况图/视频差异化**（产品卖点）：确认服务端「实况照片合并下载直接能看」链路，插件侧展示 kind=live_photo 的合并产物
3. **稳定性打磨**：多作者轮流 hover 不串、快速滚动防抖、识别不到时引导话术更准
4. ~~弹层下载链路验证~~ **已完成**：R2-7b 弹层预览识别打通 + `modal_download_probe.py` 弹层真下载闭环（视频/图文各下出一个真产物）+ R2-8 待下载清单购物车攒批；搜索/关注页需登录（`verify_coverage.py` 明确不覆盖）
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
- **native host 自动拉起（①A，新窗口必读）**：扩展固定 ID `mnggeflphfhnlfjaolkjegmnokcbgeij`（公式：sha256(SPKI DER) 字节 i//2 的 nibble，偶 i 取高 nibble、奇 i 取低 nibble，映射 `abcdefghijklmnop` 前 32 字符）。host 注册在 `HKCU\Software\Google\Chrome\NativeMessagingHosts\com.downloadkit.bridge`（Edge 同理），manifest `allowed_origins` 必须含 `chrome-extension://<上ID>/`，manifest `path` 指向 `native-host\dist\bridge_host.exe`。**host 必须是真 exe**（PyInstaller onefile 打 `native-host/bridge_host.py`，`build_host.bat`），bat 在 CREATE_NO_WINDOW 下启动不了。**PyInstaller onefile 冻结后 `__file__` 在 _MEIPASS 临时目录**，找项目根要用 `sys.executable`（exe 在 `<root>/native-host/dist/` → 根 = parent×3）。bridge_host 拉起逻辑：`package.json` 不存在或 exe 模式直接 `[exe] --headless`，否则 `[pythonw] run.py --headless`（**绝不漏 `run.py`**——只传 `--headless` 会被 python 当脚本路径瞬间退出）；`createflags=CREATE_NEW_PROCESS_GROUP|DETACHED_PROCESS|CREATE_NO_WINDOW` + `start_new_session=True` + 全 DEVNULL，轮询 8765 最多 30s。`pythonw run.py --headless` 服务就绪约 1s。单实例 mutex `Local\DownloadKit_SingleInstance_v1` 下 headless 重复启动静默退出 0。
- **B 兜底（①B）**：服务不可用（host 未装/拉起失败）时，图文作品的 `imageUrls` 直链（content 从弹层 DOM 提取的 douyinpic/byteimg 大图）走 `chrome.downloads.download` 直下（`background.js downloadImagesDirect`），返回 `direct:true` 同构结果；popup 遇 `direct` 直接收尾不轮询。视频无直链必须靠服务。两条探针：`probe-native.py`（冷启动→ensureService→8765 就绪 7/7）、`probe-fallback.py`（改名 host exe 模拟不可用→直下 7/7）。
- **插件联调环境**：Playwright `launch_persistent_context(channel="msedge", headless=False, args=[--disable-extensions-except, --load-extension])` + 独立临时 profile；SW `evaluate` 返回的是 dict，**用 `.get()` 不用属性访问**；**hover 前必须先移除登录弹窗**（`document.querySelectorAll('[id^="login-full-panel"], [class*="login-cover"], .login-guide, [class*="LoginPanel"]').forEach(el=>el.remove())`），否则 Locator.hover 30s 超时
- **验证脚本**：`scripts/probe/fix_verify.py`（页面识别 5 步）、`verify_v2.py`（批量升级 4 步）、`home_dom_diag.py`（DOM 取证）、`home_hover_repro.py`（hover 复现）——新增结构直接照抄
- **悬停入列链路（R2-10~12，新窗口改停留务必读懂）**：`content.js` 的 `setupPreviewTracking()` 用 `mousemove` 记鼠标坐标、`mouseover` 记候选作品+卡片矩形（`cardRectOf`），**250ms** `setInterval` 判断「鼠标物理坐标仍在矩形内且停够 **2 秒**」→ `broadcastState("hoverdwell")` → background 收到 `reason=hoverdwell` 直接 `queueAutoAdd` 入列。矩形**每轮实时重取**（`freshRectOf`）+ **8px 容差**（`RECT_PAD=8`）抗浮层/滚动漂移。判定已全部收口在 content，background 不做停留计时。单作品页/弹层（auto/init/modal-meta）直接入列；preview/tick 只更新最近预览显示不入列。清单持久化在 `chrome.storage.local` 的 `dlkQueue`。改停留时长/排查"超 2 秒"都改 content.js 这一处。
- **hover probe 踩坑**：隐藏 SEO `<a>` 的 `getBoundingClientRect` 全 0，必须取可见卡坐标（CARDS_JS 已过滤 `r.width>60 && offsetParent!==null`）；反复 `page.evaluate` 会让抖音页面崩溃，一次取坐标连续 hover 才稳；视口外卡片坐标 `mouse.move` 不触发 hover，probe 必须先按 `y < window.innerHeight` 过滤。

---

## 五、工程红线（延续）

- `PYTHONIOENCODING=utf-8` 跑 Python；PS 5.1 无 BOM UTF-8 中文脚本按 cp936 乱码
- **禁 `git add -A`，分文件提交**：功能一个 commit、probe 脚本/JSON 一个 commit、PLAN 一个 commit
- 改 `run.py` 必须全量 pytest（可靠全量=`pytest tests/ -q --ignore=tests/test_e2e_full_flow.py --ignore=tests/test_server_entry.py` → 1663 passed 6 skipped）
- `taskkill /IM downloadkit.exe /F`（单斜杠）清理服务进程
- 用户是 vibe-coding 小白：大白话、颜文字（禁 emoji）、直给精简；交付后按「先检查状况 → 讨论下一步」来跟琼对话

---

## 六、服务状态

- 下载服务当前未运行（探针测试结束后已清理，8765 空闲）。需要时 `.venv/Scripts/python.exe run.py --headless` 后台拉起，或让扩展自动拉起（native host 已注册）。清理：`taskkill /F /PID <pid>` 或 `taskkill /IM downloadkit.exe /F`（单斜杠）。
- 交接时刻 HEAD=`a5537f39`（`e119fa20` 插件独立 + `7af3f167` B兜底 + `a5537f39` 探针），工作树仅剩图标/构建产物待定脏文件。插件当前版本 v0.3.0，用户 reload 后底部应显示「DownloadKit 下载助手 v0.3.0」。