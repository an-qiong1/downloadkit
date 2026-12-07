# HANDOFF：软件主界面优化（2026-12-06 收工）

> **【已归档 2026-12-07】** 软件 UI 优化已于 2026-12-07 由用户确认收工。本文记录的是阶段 1-3 的历史交接，其中「待办」里的截图/README 更新由后续窗口按新界面另行处理；现行状态见 `DEVELOPMENT-INDEX.md`，最新变更见 `CHANGELOG.md`。

> 给下一个窗口/接手人：本文 + [PLAN-软件主界面优化-2026-12-06.md](../planning/PLAN-软件主界面优化-2026-12-06.md) + [DEVELOPMENT-INDEX.md](../../DEVELOPMENT-INDEX.md) 三份看完即可开工。
> 当前 HEAD：`59d78191`（校验脚本纳入 resource.js + PF5 特征串），工作树干净。今天（2026-12-06）共 41 笔提交
> （`feat/fix(ui)` 24 + `perf(ui)` 5 + `docs` 9 + `chore(build)` 3；本文档自身的后续提交不计入）。

## 一、背景与决策链（按时间）

1. **文档整理**：用户要求清理项目里 27 份过时 PLAN/HANDOFF。结果：新增唯一现行入口 `DEVELOPMENT-INDEX.md`（当前状态 + 18 条常驻红线 + 导航），20 份历史文档 `git mv` 进 `archive/`（planning/handoff/reports/rejected 四组，每份头部有归档标记）。提交 `958376c9`。
2. **解冻软件 UI**：此前产品决策「软件 UI 冻结」，2026-12-06 用户拍板解冻，`downloadkit/static/` 进入优化阶段。
3. **基线重置**：用户嫌当时工作树里 4 个未提交 UI 文件「改的一坨」，要求以打包版为基础重开。关键取证：exe（10:19 打包）内嵌 static ≠ git HEAD ≠ 工作树，三方不同。用 PyInstaller `CArchiveReader` 从 `dist/DownloadKit/downloadkit.exe` 抽出内嵌 static，逐字节恢复 20 个文件（其中 3 个与 HEAD 不同：main.css / index.html / app.js）。提交 `2826930c`。**当前界面基线 = 10:19 打包版**。
4. **开发模式约束（用户明确）**：① 本阶段**只改 UI**，用户满意前不做其他适配；② 要**随时预览**效果；③ 后面「一个接一个全部改完不用问」。

## 二、预览机制（接手先懂这个）

- **8800 = 开发预览**：`scripts/dev_preview_server.py`（只读服务 `downloadkit/static/`，no-cache，无业务 API），后台 job 常驻（本次会话 job id `bash-0ba6bc033a1e4795`，PID 35764）。改 static 文件 → 刷新 `http://127.0.0.1:8800` 即生效。
- **8765 = 打包 exe**（PID 51432，内嵌 static 副本，不受仓库改动影响）。它的 `/health` 返回 404 属正常（打包版无此路由），`/` 和 `/api/*` 都 200。
- 8800 预览里 `/api/*` 全部 404 是**设计如此**（不加载业务 API），console 报错不算 bug。要看真实数据（登录态/队列/下载）得去 8765 或重新打包。
- 服务掉了就用同一脚本重启，端口保持 8800。

## 三、已完成（21 笔 UI 提交，全部逐项预览验证）

### 计划内 10 项

| 项 | 内容 | 提交 |
|---|---|---|
| S1 | 状态消息→MD3 banner（info/success/warning/error 四态，色底+左色条+图标+入场动效；纯 CSS 零 JS 改动，兼容 `.error` 类、`kind` 类、`style.color` 三种旧写法） | `3a676646` |
| S2 | 空状态→虚线卡片+圆形图标底+可跳转按钮（去下载/去解析链接/清空搜索；复用 `window.__switchTab` + 聚焦输入框） | `1fff458c` |
| S3 | 新增 `.btn-tonal` 档；登录按钮、列表项下载/检查按钮降级 tonal；同屏 filled primary 唯一 | `21657b92` |
| S4 | tab 切换动效（`.panel-enter` 一次性 class + reflow 重触发 + animationend 清理）、列表项交错淡入、进度条时长 token 化 | `2139709a` |
| L1 | 设置页三平台登录收进 `<details class="account-card">`+ 动态摘要（MutationObserver 读三个 status 文本，登录脚本零改动） | `a222542b` |
| L2 | 订阅页常驻频率徽标 `#sub-freq-badge`（renderPoller 里更新）；取证发现「三套并存」在 exe 基线里已简化，故做克制版 | `4c80559c` |
| L3 | bulk-bar / playlist-preview 浮出动效 token 化滑入（取证发现原本已按需显隐，只升级动效） | `3fb6c478` |
| N1 | **评估后保留资源解析 tab**：首页 `extractUrl` 只取第一个 URL，不支持多行链接/抖音口令，砍 tab 会丢核心能力；只修正首页 placeholder 误导文案 | `8d04f861` |
| N2 | 歌单「后台下载」降 tonal（与「全部下载」语义重叠但实现不同，不能删，只降视觉层级） | `a242c468` |
| N3 | 队列统计→带色点 chip 数据块 + 进行中总进度条（`#queue-overall`，按 completed/total 计算，queue.js 加了一段 UI 逻辑） | `09178cf7` |

### 用户验收中追加的 11 笔修复（含续做的动效/交互 6 笔）

| 内容 | 提交 |
|---|---|
| 订阅/设置页与其他页布局不一致：去 `.card` 阴影、去 `max-width` 居中收窄（换 `.panel-fill`），副作用修正（`.f-row` 输入框固定 160px） | `ccf3bc8a` |
| 主题切换按钮竖椭圆：根因是 `.icon-btn` 被定义三次且裸选择器互相打架（28px 宽 × 44px min-height + radius:50%）。修法：行内小按钮样式限定到 `.file-row/.queue-item-actions/.remote-path-*` 容器，圆角统一 8px；顺带发现 `.file-actions` 是死选择器 | `8cac3cab` |
| 高级设置折叠未适配 MD3：升级为卡片折叠（边框外壳+CSS chevron+悬停层+展开淡入），与账号卡片同款；`dir-preview` token 化 | `4e0e178a` |
| 残留虚线清理：折叠内分隔线虚线→实线；订阅空列表内联样式→复用 `.empty-state`。**有意保留的虚线**：空状态卡片边框（占位语义）、`.help-link` 虚下划线（次级链接语义） | `2435a6a7` |
| 订阅页「本次检查策略」裸内联 summary→`.adv-sub-summary` 统一样式（全站 4 个折叠现已一致） | `49ee9b4f` |
| 订阅页「本次检查策略」**展开面板**也 token 化（裸内联→`.adv-sub-panel`），补全上一笔只改了 summary 的遗漏 | `dec494b5` |
| toast 改悬停暂停 / 点击关闭 / 分类型时长（错误 8s 留得下完整失败原因），错误条升 assertive alert | `cb8c1173` |
| 队列进度条（行 + 总进度）过渡 400ms 缓动→200ms 线性，匹配 500ms 轮询节奏不再发黏 | `19055601` |
| 补 `prefers-reduced-motion`：关装饰动画但保留 spinner/pulseBar 等功能性指示，且不破坏 `.panel-enter` 的 animationend 清理 | `2882c6ff` |
| 已完成文件列表加内容指纹 `_filesRenderKey`，未变化跳过整表重绘（消除每首歌下完时的列表闪动） | `570e1039` |
| 文件删除按钮（单删 + 批量删）请求期 `disabled` 加锁，防连点重复提交 | `58f227ff` |

## 三·补、性能优化（2026-12-06 续，面向上千首歌）

> 起因：用户明确「会下载上千首歌」。先派只读子代理 `perf-audit` 出带行号瓶颈清单，
> 再按「收益大 + 可在 8800 用数字证明」筛出 4 笔落地。**所有耗时都是 playwright 在
> 8800 灌 1000 条真实调用量出来的，不是估算。**

| 项 | 根因与证据 | 改法 | 实测（1000 行） | 提交 |
|---|---|---|---|---|
| PF1 | `lucide.createIcons()` 默认 `root=document`（`vendor/lucide.min.js` 内 `root:c=document`），且替换出的 `<svg>` 仍带 `data-lucide` → **每次调用重建全文档 2000+ 图标**，却被挂在勾选/工具栏/每行状态跃迁上 | 全部收窄到刚写入的容器：`createIcons({root: listEl/box/deleteBtn/row.actions/...})` | 工具栏重建 41.7ms → **0.52ms（约80×）**；卡片 svg 2000、残留空 `<i>` 0（无空心圆回归） | `7850d023` |
| PF2 | 批量下载是「每首歌一次 `document.querySelector('.dl-btn[data-id=..]')`」→ O(n×文档) | 加 `findDlBtn(id)`：渲染时建 id→按钮索引，O(1) 查表，带 `isConnected` 回退 | 18.4ms → **1.1ms（16.7×）**；列表缩短后旧 id 正确返回 null | `5826b175` |
| PF3 | `.song-card` 自带 `animation: cardIn 0.4s` 覆盖了列表规则的 `list-item-in 0.2s`（特异度同、源顺序更后），1000 张卡各跑 400ms scale+位移；且 `nth-child(n+5)` 一律 delay 120ms + fill:both → 全部卡在前 120ms 透明 | 删 `.song-card` 自带动画与孤儿 `cardIn`；第 25 项起 `animation:none`；顺带删死规则 `#sub-list > .sub-card`（订阅卡是裸 `div[data-sec]`，从不命中） | 渲染 129ms → 57ms（动画部分） | `4329bdbf` |
| PF4 | 长列表无渲染裁剪（全仓 grep `content-visibility`/`IntersectionObserver` 零命中），屏幕外上千行照样参与布局绘制 | 给 `.song-card`/`.queue-item`/`.file-row`/`.pl-song` 加 `content-visibility:auto` + `contain-intrinsic-size`（占位值按实测内容盒：60/68/38/38px） | PF3+PF4 合计 **119.9ms → 47.2ms（2.5×）**；容器高 36724px 不塌、子元素零溢出裁剪 | `ad72ce66` |
| PF5 | 探测列表每秒轮询（`resource.js:999` 1s 一次）：`renderProbeResults` 每秒全文档 `createIcons`（重建 2000+ 图标）+ 整表重画把用户勾选/选流抹回默认 | 收窄 `createIcons({root:box})`（探测行本身无图标，只汇总按钮 1 个）+ 重画前记录勾选/选流、重画后按 url 守卫还原 + `startProbe` 重置快照 | 每秒 41.47ms → 0.3ms（138×）；搭真实书签 DOM + 覆盖 api 走生产链路端到端验证：取消的勾选、改过的选流重画后保留，汇总按钮图标仍渲染成 svg | `73327d74` |

**刻意没做（需真机后端才能验，别在 8800 瞎改）**：
- `resource.js` 其余 19 处 `createIcons`（深度嗅探/图片预览/书签导入等**低频点击**路径）未收窄——
  一次点一下省不了几毫秒，root 选错反有漏渲染风险，且 8800 无后端无法端到端验。
  **探测轮询这条最高频路径已由 PF5 收掉**（`73327d74`）。
- `renderResults` / `renderList` / 探测列表的**增量渲染改造**（学 `queue.js:325-372` 的
  `_queueRows` + `sig` 字段级 diff）：这是根治，但要动渲染逻辑，涉及焦点/滚动位置/勾选态回归，
  必须用户在 8765 真机配合验收，单独开一轮。
- 每任务一条 1500ms 轮询链合并成共享定时器（`music.js:390`、`resource.js:717`）：
  会改变「调哪些端点、什么频率」，属 API 使用面变更，超出只改 UI 的红线，需先确认。

**踩坑记录**：
- 「把 `document.querySelector` 换成 `container.querySelector`」在千行下**几乎无收益**
  （实测 19.5ms vs 全文档 19.1ms）——按钮本就全在容器内，扫描量没变。必须建索引才有效。
- `content-visibility` 隐含 paint containment，会裁掉溢出本盒的子元素；加之前先确认盒内
  无 `position:absolute` 的溢出装饰（本次已 grep + 浏览器逐元素边界审计，零溢出）。
- `contain-intrinsic-size` 要填**内容盒**高度。本项目 `box-sizing:border-box`，
  Chrome 的 `computed.height` 直接返回 border-box，需自行减 padding+border，别照抄 outer。
- CSS 里 JS 依赖 `animationend` 的动画（`.panel-enter`）不能写 `animation:none`，
  否则事件不派发、监听器不回收；用近零时长。

## 四、技术坑与决策记录（别再踩）

1. **`.icon-btn` 三处定义**：工具栏（44px 触控、透明无边框）与行内小按钮（28px）原本都裸写类名互相污染。现在行内那套已限定容器作用域；新增行内按钮时记得放进 `.file-row` / `.queue-item-actions` 等容器，或显式加作用域。
2. **tab 切换动画**：`display:none↔block` 不会重触发 CSS animation，必须 JS 加一次性 class（`.panel-enter`）+ `void panel.offsetWidth` reflow + animationend 清理。
3. **改 JS 必跑 `node --check`**（本阶段涉及 app.js / queue.js / music.js / resource.js / subscriptions.js）。
4. **登录摘要 / 频率徽标 / 总进度条都是纯 UI 层监听**（MutationObserver / renderPoller 尾部追加），没动任何业务逻辑。
5. **CRLF 警告**：git 提交时 `in the working copy ... CRLF will be replaced by LF` 是仓库 `.gitattributes` 规范化，属正常。
6. **红线不变**：禁 `git add -A`（逐文件 add）；本阶段禁改 `server.py`/`run.py`/`extension/`/`docs/`/任何业务 `.py`（唯一例外 `scripts/dev_preview_server.py` 预览工具）；提交按 `feat(ui)/fix(ui): ...` 一笔一项。
7. **真机 ≠ probe**：UI 效果最终要用户在 8765 打包版或重新打包后确认；8800 只能看静态呈现。

## 五、待办（按优先级）

1. **用户验收**：刷新 `http://127.0.0.1:8800` 整体过一遍；有不满意继续逐项改（模式同前：改→刷新→确认→提交）。
2. **阶段 4（进行中）**：
   - ✅ 已重新打包 exe 三次：13:34（含 UI 6 笔）、14:20（含 UI + 性能 PF1-PF4 共 10 笔）、**16:06（追加 PF5 探测轮询，当前产物）**。`build/build-release.ps1` → `dist/downloadkit.exe` 114.79MB / `dist/DownloadKit-portable.zip` 188MB。校验方式：`scripts/verify_exe_static.py` 用 PyInstaller CArchiveReader 抽出内嵌 static，与磁盘逐字节比对（index.html / main.css / utils.js / files.js / music.js / collections.js / queue.js 共 7 个文件全一致），另加 15 个特征串断言（content-visibility / TOAST_MS / findDlBtn / createIcons({root:…}) 等）全命中。启动新 exe 实测 8765 后端正常（`/api/queue/status` 返回真数据，区别于 8800 的 404），并在打包版上复测千行：renderResults 1000 首 ≈57ms、`content-visibility:auto` 生效、卡片图标 2000 个全渲染为 svg 无空心圆、`updateFilesToolbar` 0.38ms、`findDlBtn` 千次 1.7ms。测试用的假数据已随页面刷新清空，未调用任何下载函数，真实队列保持 0 任务。
   - ⏳ 待做：更新 `docs/使用说明.md` 截图（与 UI 已不符）、README 功能描述——**建议随性能优化一并收尾**，避免中间态反复重截。打包前记得退出运行中的 exe。
3. **UI 之外的适配**（满意后另开计划）：服务端/插件均未被本阶段触碰，无需回归；但若用户后续要求「真实数据预览」，可把 8800 换成源码全量服务（改 `server.py` 端口需先获用户同意，因超出只改 UI 红线）。
4. 插件侧遗留（与本阶段无关，记录在案）：插件真机手动验收（见 DEVELOPMENT-INDEX.md）。

## 六、新窗口上手三步

1. 读本文 + `PLAN-软件主界面优化-2026-12-06.md` + `DEVELOPMENT-INDEX.md` 第 3 节红线。
2. 确认 8800 活着：`curl http://127.0.0.1:8800/__preview_health`；掉了就跑 `.venv/Scripts/python.exe scripts/dev_preview_server.py`（后台）。
3. 按用户反馈继续改 `downloadkit/static/`；每笔提交前 `node --check` 改过的 JS + 用户预览确认。
