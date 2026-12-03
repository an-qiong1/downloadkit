# DownloadKit 抖音插件与音乐主线开发计划

> 建立：2026-12-02 ｜ 当前版本：v1.3（2026-12-03）｜ 状态：需求已锁定，待实施  
> 适用范围：Windows 桌面版主线（`run.py` → `server.py` → `downloadkit/`）  
> 优先级：音乐 + 抖音 > AI 调用 > 其他平台与通用网页视频  
> 执行方式：按阶段交付、逐阶段实测；R0 只给关键技术设门，不让作者采集阻塞无关模块。

### 版本变更记录

| 版本 | 日期 | 改了什么 |
|---|---|---|
| v1.0 | 2026-12-02 | 计划建立：需求、交互、技术门槛、接口、阶段与验收 |
| v1.1 | 2026-12-02 | 审核修订：R0 拆门禁（只阻塞相关阶段）、采集适配器双实现、去重索引与历史分离、任务状态持久化、真实环境验收 |
| v1.2 | 2026-12-03 | 对着仓库实码复核后修正事实：① R5 现状前置纠正（MDA 全仓仅 3 处调用，网易云/QQ 原生能力与试听拦截已存在）；② R4-2 澄清服务状态文件需新建；③ R3 补容量预检与 MV3 存储上限；④ WorkRef 的 url 模板区分视频/图文；⑤ 风险表「服务令牌」补进待办；⑥ R1 补单实例复用分支 |
| v1.3 | 2026-12-03 | 产品决策（用户拍板）：① 插件与软件正式拆为两个独立产品方向——**插件=猫爪生态位**（只做页面识别/悬停/批量，不做下载引擎），**软件=歌单下载器**（导入链接解析下载 + 歌单管理 + 本地曲库，带下载管理界面）；② 软件下载引擎**不自研**，沿用开源引擎（yt-dlp），进度/断点续传/多线程白送，只补「脸」；③ 软件定位**仅自用/个人**，UI 优先级放低；④ 软件核心目标转向**歌单管理 + 多歌单/本地曲库 AI 管理**；⑤ 视频解析使用率低，仅保留「实况图/实况照片」（市场普遍只能分拆下图+视频，能合并下并直接看的少见，做差异化）；⑥ 近期重心**全放插件（抖音解析）**，其余搁置 |

---

## 0. 已锁定的需求，不再改交互方向

### 0.1 产品定位

DownloadKit 首先是一个**音乐 + 抖音下载器**，其次才是其他资源下载工具。

- 核心：歌曲搜索/歌单下载、抖音单作品下载、抖音作者全部作品下载。
- 核心：用户给 DSH 发链接后，DSH 能调用 DownloadKit 下载并返回真实产物路径。
- 附带：B站、YouTube、小红书、普通网页视频、影视选集等，暂停扩张。
- 平台：只继续投入 Windows；Docker/NAS 冻结，稳定后清理。

### 0.2 插件交互，严格按以下行为实现

1. 所有操作集中在浏览器工具栏的 **DownloadKit 插件菜单**。
2. **不在抖音网页里注入下载按钮，不改变抖音原有页面布局。**
3. **不自动滚动作者主页，不模拟用户滑动。**
4. 用户在作者主页点击插件图标，菜单自动识别作者并读取全部作品，随后一次点击即可批量下载。
5. 用户鼠标预览某个作品后，点击插件图标，菜单显示该作品及“下载这个作品”。
6. 鼠标从作品移到插件图标后，最近预览记录仍然存在，不能因 hover 结束而丢失。
7. 作者批量和最近预览单下是菜单里的两个独立区域，互不覆盖。
8. 关闭插件菜单不能中断后台识别或下载任务。

### 0.3 对“全部作品”的硬定义

“全部作品”指当前登录账号通过该作者作品接口能够看到的完整列表，不是：

- 当前首屏已经渲染的作品；
- 固定滚动若干次得到的作品；
- 接口失败后返回的部分列表。

首屏 DOM 不可能天然包含全部作品，因此必须使用**作者作品数据接口**取数。接口未完整结束时，菜单只能显示“已收集 N 个，尚未完成”，不能显示“全部完成”。

> **2026-12-03 实测修正**：原文写「接口后台自动翻页」，隐含「接口可主动驱动」的假设。R0-2 实验已证伪 ——
> 签名绑定整条 query，改 `max_cursor` 一律 403 `Sign Invalid`，**主动翻页做不到**。
>
> 修正后的取数方式：**用 `page.route` 拦截页面自己发出的请求收集 JSON**，滚动只作为「触发页面自己发请求」的驱动器。
> 完整性判据仍是 `has_more=false`（而非滚动次数），所以本节「不能靠固定滚动几次冒充全部」的实质要求依然成立。
> 详见 [R0-2 实验报告](scripts/probe/R0-2-实验报告.md) 与 R0-2 的「R3 实现选型」。

作者主页展示的投稿数只作异常参考，**不能作为唯一完整性判据**：私密、删除、审核、类型筛选和平台计数延迟都可能造成差异。正常收到 `has_more=false` 后可以判完整，但数量有差异时必须留下警告和采集清单；不能因为数字对不上就无限翻页，也不能忽略差异直接宣称与主页计数一致。

---

## 1. 总体架构

```text
┌──────────────────────────────────────────────┐
│ Edge 浏览器（首版），Chrome 后续兼容          │
│                                              │
│ 内容脚本                                     │
│  ├─ 识别作者主页 / 单作品页                   │
│  ├─ 记录最近预览作品，不向页面注入可见 UI      │
│  └─ 提供当前页面上下文                        │
│                                              │
│ 插件后台 Service Worker                      │
│  ├─ 保存菜单关闭后的识别状态                   │
│  ├─ 作者作品接口自动翻页 / 调用本地采集服务     │
│  └─ 与 Windows Native Messaging 桥通信         │
│                                              │
│ 插件菜单 popup                               │
│  ├─ 最近预览：[下载这个作品]                  │
│  ├─ 当前作者：[下载作者全部作品]               │
│  └─ 下载进度 / 打开 DownloadKit               │
└──────────────────┬───────────────────────────┘
                   │ Native Messaging
                   ▼
┌──────────────────────────────────────────────┐
│ DownloadKit Windows 服务                     │
│                                              │
│ 插件桥接 → 统一业务服务 → 下载队列            │
│                      ├─ 抖音单作品下载        │
│                      ├─ 作者清单与批量下载     │
│                      ├─ 全局作品去重索引        │
│                      ├─ 音乐搜索/歌单下载       │
│                      └─ AI 统一任务接口         │
│                                              │
│ 产物校验、命名、标签、历史、失败原因、真实路径 │
└──────────────────────────────────────────────┘
```

### 1.1 职责边界

- **浏览器是插件会话的持有者**：优先在页面会话上下文中读取作者数据，Cookie 不必为了采集而复制到 Python。
- **Windows 服务是下载任务的唯一持有者**：作品解析、地址刷新、队列、去重、校验、标签、落盘和最终任务状态都归后端。
- **采集传输可以有两种适配器**：在线插件使用 `ExtensionSessionCollector`；DSH 无插件调用使用 `WindowsPageSessionCollector`。二者必须实现同一游标、完整性和 `WorkRef` 契约。
- **AI 与插件共用批量和下载服务**，但不要求强行共用同一种浏览器传输方式；共享的是采集结果、去重、任务编排与下载，不是复制一套相互冲突的会话。
- **MV3 Service Worker 不是可靠常驻进程**：每页采集后持久化检查点，长任务以下载后端和可恢复任务记录为准，不能只放 JS 内存。
- **保留现有抖音浏览器下载器**：单作品解析、图文/实况照片和订阅仍复用；插件不是推倒重写。

### 1.2 建议新增目录/模块

```text
extension/                         # MV3 插件，Edge 优先
├── manifest.json
├── background.js                 # 后台状态、分页任务、Native Messaging
├── content.js                    # 页面识别、最近预览采集
├── page-hook.js                  # 仅在接口方案需要时读取页面会话数据
├── popup.html / popup.js / popup.css
└── icons/

downloadkit/
├── plugin_bridge.py              # Native Messaging 帧、服务发现、请求转发
├── douyin_creator_api.py         # 统一游标/完整性契约与页面会话采集适配器
├── creator_batch_service.py      # 检查点、批量入队、结果汇总
├── work_index.py                 # aweme_id 全局去重索引与原子占位
├── agent_service.py              # AI/脚本统一任务编排
├── music_pipeline.py             # 复用现有 platforms 的自研下载/校验编排
└── platforms/                    # 在现有适配器内替换 MDA，不另建平行平台树

server.py                          # 只接路由，业务逻辑放上述模块
scripts/                           # 开发期桥接注册、验收、AI 调用脚本
build/                             # 打包、安装、真实环境验收
```

文件名是规划边界，实施时若已有同类模块则优先合并，不制造重复层。

---

## 2. 统一数据契约

### 2.1 作品引用 `WorkRef`

插件、后端和 AI 统一使用作品 ID，不靠标题或临时媒体 URL 识别作品。

```json
{
  "aweme_id": "作品 ID",
  "url": "https://www.douyin.com/video/作品ID",
  "kind": "video | note | live_photo | unknown",
  "title": "标题",
  "cover": "封面地址",
  "author_sec_uid": "作者稳定 ID",
  "author_name": "作者昵称",
  "create_time": "可选，接口提供才填"
}
```

`url` 必须按 `kind` 生成，不能一律套 `video` 模板：图文/轮播作品的真实地址是 `/note/{aweme_id}`（现有 `douyin.py` 的 `resolve_note` 分支就依赖这一点），实况照片同样是 `/note/`。若统一写成 `/video/{id}`，后端会先按视频解析、落地页被重定向回 `/note/` 才纠正（`douyin.py` 的 `type_mismatch` 回退路径），批量场景下每条都白跑一次请求。规则：

- `kind=video` → `https://www.douyin.com/video/{aweme_id}`
- `kind=note` / `live_photo` → `https://www.douyin.com/note/{aweme_id}`
- `kind=unknown` → 留空，只提交 `aweme_id` 交后端判定，不要猜

临时播放地址只用于当次下载，不能长期保存为作品身份。排队后地址过期时，后端必须按 `aweme_id` 重新解析。

### 2.2 作者采集任务 `CreatorCollection`

```json
{
  "job_id": "采集任务 ID",
  "sec_uid": "作者稳定 ID",
  "nickname": "作者昵称",
  "status": "collecting | complete | incomplete | failed | cancelled",
  "expected_count": 0,
  "collected_count": 0,
  "page_count": 0,
  "complete": false,
  "works": [],
  "error_code": "",
  "error": ""
}
```

`complete=true` 的唯一条件：接口明确 `has_more=false` 且游标正常结束。重复游标、空页异常、请求失败、风控、超时都不能算完整。

### 2.3 AI/插件统一任务结果

```json
{
  "task_id": "统一任务 ID",
  "kind": "douyin_work | douyin_creator | music_playlist | music_song",
  "status": "running | done | partial | failed | cancelled",
  "total": 0,
  "succeeded": 0,
  "skipped": 0,
  "failed": 0,
  "needs_confirmation": 0,
  "paths": [],
  "output_dirs": [],
  "manifest_path": "完整逐项结果的 JSONL/CSV 路径",
  "items": [],
  "error": ""
}
```

每个子项保留 `status / paths / error`。`total` 必须能由各终态数量对账；`partial` 表示至少一项成功/跳过、同时仍有失败或待确认。大批量结果写 JSONL/CSV 清单并支持分页读取，AI 默认拿汇总、失败项和清单位置，不把几千条成功路径塞进一条消息。进程退出码不能代替业务结果，包装脚本必须验证返回路径真实存在。

---

## 3. R0：基线收口与技术硬门槛

> 目标：验证“不滚动也能完整抓作者作品”，同时不让这个难点阻塞预览单下和桥接。

### R0-1 当前工作区收口

- [ ] 记录当前分支、未提交文件和全量测试基线。
- [x] **基线实测（2026-12-03）**：`master` @ `7e0267f1`，21 个已修改 + 27 个未跟踪；`pytest` 全量起始为 **1510 passed / 1 failed / 6 skipped**。唯一失败项 `tests/test_douyin_naming.py::test_four_naming_sites_use_builder` 是断言未跟上 11-28 的 `MOTIONFIX20261128_IMAGES` 分支（`douyin.py` 实况作品额外多一处静态图去重候选），非代码 bug。**已修**：断言 5→6 并补注释，当前基线 **1511 passed / 6 skipped / 0 failed**。
- [x] 给仓库加 `.gitattributes` 统一行尾。已加：`* text=auto eol=lf`，`.bat/.cmd/.ps1` 保 CRLF，二进制不转。**效果已实测**：ARCHITECTURE.md 的 diff 从 648 行降为 24 行、CHANGELOG.md 从 1435 行降为 163 行，与 `--ignore-all-space` 结果一致，行尾噪声消除。
- [x] 清掉中间产物。已做：修掉 `.gitignore` 两处失效规则 —— `build/bin/          # 注释` 因 gitignore 不支持行内注释而整行失效（`build/bin/` 从未被忽略），`*.bak` 匹配不到 `douyin.py.bak-20261128` 这类 `*.bak-日期`。补 `*.bak-*` 与 `*.orig` 后，`git check-ignore` 三条规则全部命中，未跟踪由 27 项降至 25 项。
- [x] 存量 CRLF 文件转 LF。已做（2026-12-03）：全仓普查出 **81 个含 CRLF 的文本文件**（远不止最初以为的 4 个 md，还包括 `server.py`、`douyin.py`、整个 `static/js` 与 `tests/`）。实际转换 **74 个纯 CRLF 文件**，4 个按规则保留 CRLF（`start.bat`、`检查环境.bat`、`music-dl.cmd`、`build/build-release.ps1` —— cmd/PS 解析依赖 CRLF），`_vendor/` 与 `.min.js/.min.css` 压缩资源未动。每个文件转换前后都断言「去掉 `\r` 后字节完全一致」，192 个 py 文件语法检查全过，**全量 1511 passed / 6 skipped / 0 failed**，与转换前一致。
- [x] 混合行尾文件单独处理。`downloadkit/youtube.py`（CRLF 261 / LF 4）与 `scripts/probe.py`（CRLF 1 / LF 21，带 BOM）逐行核实过 `\r` 全部位于行末、不是字符串字面量内容，再统一转 LF。**结论：仓库内已无混合行尾文件**。
- [ ] 把现有 MDA、网易云登录及其他未提交改动按功能拆分、明确保留/暂存，避免与插件改造混成一批。
- [ ] 确认后续每阶段可独立审查和回退，不在脏工作区里连续叠加主线功能。

**执行顺序**：先修失败测试、加行尾规范、清 bak（半天内可完成），再做功能拆分。否则拆分时噪声会搅乱 diff，拆不干净。

> **行尾写入陷阱（2026-12-03 踩过，务必遵守）**
>
> 加了 `.gitattributes` 之后，**任何脚本写文件都必须显式指定 LF**，否则会破坏刚统一的行尾规范：
>
> - ❌ `open(p, 'w', encoding='utf-8')` —— Windows 上默认把 `\n` 转成 `\r\n`
> - ❌ `Path.write_text(...)` —— 同上
> - ✅ `open(p, 'w', encoding='utf-8', newline='\n')`
> - ✅ `open(p, 'wb').write(text.encode('utf-8'))`
> - ✅ `json.dump` 时同样要 `newline='\n'`
>
> 实测踩坑：用 Python 脚本重排进度表时写成 CRLF，把这份计划文件弄成 595 个 CRLF；
> 探针脚本 `Path.write_text` 落盘的 11 个 JSON 结果文件也是 CRLF。
> 已全部转回 LF，并在 `grep` 复查中确认全仓 0 个 CRLF。
> 以后凡是「脚本批量改写仓库内文本」，收尾都要跑一遍 CRLF 复查。

### R0-2 作者接口分页验证（只阻塞 R3）——**已实测，结论见下**

> **实验结果（2026-12-03，七轮真实环境实验，详见 [R0-2-实验报告](scripts/probe/R0-2-实验报告.md)）**
>
> **好消息**：页面上下文内接口完全可用，返回真 JSON。
> **坏消息**：签名体系已换代，无法主动驱动翻页。
>
> | 轮次 | 验证 | 结果 |
> |---|---|---|
> | v1 | 页面上下文发请求 | **200**，`/aweme/v1/web/aweme/post/` |
> | v2 | 响应是否真数据 | **真 JSON**，`status_code=0`，含 `aweme_list`/`has_more`/`max_cursor` |
> | v3 | 页面有无签名函数 | `byted_acrawler.frontierSign` 存在可调 |
> | v4 | 用它自己签名翻页 | **403 Sign Invalid**（返回 `X-Bogus`，参数名拼错） |
> | v5 | 修正参数名 / 找 a_bogus | **仍 403**，新 secsdk 无直接调用入口 |
> | v6 | 复用旧 URL 只改 cursor | **403** —— 签名绑定整条 query，改任何参数即失效 |
> | v7 | 不滚动能拿多少 | **24/24 全拿到**，主页显示「作品 24」，`has_more=0`，`scrollY=0` |
>
> **关键实测数据**：页面首屏会**自动**加载 1–2 页（本例 18+6=24），等待 15 秒不会继续增长；之后必须滚动才触发后续请求。
>
> **签名现状**（与 09-26 已不同）：页面改用新 secsdk —— `localStorage` 有 `security-sdk/s_sdk_sign_data_key/web_protect`，window 有 `securitySDK.pageSignatureRenewal`，真实请求带 `a_bogus` + `x-secsdk-web-signature` + `verifyFp` + `msToken`，但**没有可调用的 a_bogus 生成入口**，签名由 SDK 在请求瞬间内部完成。
>
> **对 R3 的含义**：原设想「不滚动 + 接口自动翻页拿全部」**不成立**。只剩两个可行形态，见下方「R3 实现选型」。

- [x] 在真实登录 Edge 会话中确认作者列表请求的实际接口、参数、游标、`has_more` 和作品字段。**已完成**：接口 `/aweme/v1/web/aweme/post/`，参数含 `sec_user_id` / `max_cursor` / `count` / `publish_video_strategy_type` / `from_user_page` / 全套设备指纹 + `a_bogus` / `x-secsdk-web-signature`；字段含 `aweme_list` / `has_more` / `max_cursor` / `min_cursor`。
- [x] **优先验证页面会话上下文中的后台分页请求**。**已证可用但不可主动驱动**：页面自己发的请求 200 且数据完整；主动构造一律 403。
- [x] 明确区分两种实现：Python 侧自造签名（09-26 已证 403，不试）vs 页面上下文发起请求（**本期已测：能发，但不能改参数**）。
- [x] 给这条路设时间盒。**已用 1 轮实验收敛**，未超出预算。
- [x] 不把"纯 httpx + 自写 a_bogus"当首选再试一遍。**确认不做**。
- [ ] 为 DSH 无插件场景验证同一页面会话采集适配器能在 Windows 管理的 Chromium 中运行。
- [ ] **按选型结果改写 R3 的实现方式**（见下方选型，待决策后落定）。

#### R3 实现选型（基于实测，需拍板）

| 方案 | 做法 | 优点 | 代价 |
|---|---|---|---|
| **A（推荐）** | 允许滚动，但**用 route 拦截页面自己请求收 JSON**，不解析 DOM | 字段完整可靠；不碰签名；完整性判据是 `has_more=0` 而非滚动次数；现有订阅滚动逻辑可复用 | 需要滚动（违背原「不滚动」字面要求，但满足「拿全部」实质目标） |
| **B** | 完全不滚动，只拿首屏自动加载的 1–2 页 | 完全符合原要求 | 作品多的作者拿不全，必须明示「只拿到前 N 个」 |
| ~~C~~ | 自己造签名 | — | 实测 403，且签名体系在变，维护成本极高。**已排除** |

选 A 的实质理由：**「不滚动」原本是为了「不模拟用户操作、不改变页面布局」**。用 route 拦截收数时，滚动只是触发页面自己发请求的驱动器，数据完整性由接口 `has_more` 保证 —— 这符合 0.3 的实质精神（不能靠「固定滚动几次冒充全部」），因为完整性判据不再依赖滚动次数。

验收样本 → 追加一条后完整列表如下：

- 一个作品数远超首屏自动加载量（>50）的作者，验证方案 A 能拿到全量、方案 B 会明确标注「只拿到 N 个」。
- 一个作品数超过 3 页的作者。
- 一个只有少量作品的作者。
- 一个有置顶作品的作者，验证置顶不重复、顺序不乱。
- 一个主页投稿数与接口可见数不同的样本（若实际存在），验证能正常结束但保留差异警告。
- 一次主动断网/限流，验证结果只能标记 `incomplete/failed`，不能误标 `complete`。

### R0-3 预览识别验证（只阻塞 R2）

- [ ] 作者主页 hover 后能稳定取得该卡片对应的 `aweme_id`，不是仅取得正在播放的临时流地址。
- [ ] 视频、图文/实况作品能区分类型；无法识别类型时交后端再判，不静默丢作品。
- [ ] 鼠标移到插件图标、预览结束后，菜单仍能读到最近预览。

**执行关系**：R0-1 是总前置；R0-3 通过后即可推进 R1/R2，R0-2 只决定 R3 能否进入批量实现。默认仍按交付顺序串行，但不再让最难的作者接口把其他工作全部堵死。

---

## 4. R1：插件菜单与 Windows 本地桥接

### R1-1 MV3 插件骨架

- [x] 首版仅声明必要的抖音域名权限，不申请与功能无关的全站权限。**已完成（2026-12-03）**：`manifest.json` 只声明 `douyin.com` + `127.0.0.1/localhost`（本地服务），无全站权限。
- [ ] 固定扩展开发/发布 key 或登记稳定扩展 ID，避免重新加载插件后 Native Host 白名单失效。
- [x] 菜单展示四种状态：最近预览、当前作者、单作品页、不支持页面。**已完成**：`popup.html/js` 按「当前作者主页 / 最近预览 / 空态」三区渲染，单作品页归入预览（`content.js` `identifyPage`）。
- [x] 后台保存每标签页状态；菜单关闭后任务继续，标签页关闭时清理，SPA 导航不能误删最近预览。**已完成**：`background.js` `tabStates` Map + `tabs.onRemoved` 清理；`content.js` 每 2s 广播 `pageState`。
- [x] 菜单只读状态，不在 `popup` 生命周期里执行不可恢复的长任务。**已完成**：下载任务全部提交到服务端任务队列，popup 只轮询。
- [ ] 每页采集后把游标、作品 ID 和状态写入持久化检查点；Service Worker 被浏览器终止或浏览器重启后可恢复。
- [x] **检查点存储方案先定下来**：…三选一并在实现前写进注释。**已定（2026-12-03）**：采用「完整清单留在 Windows 服务侧（作者批量任务结果落服务端任务注册表）+ 扩展只存轻量游标与最近状态」，不申请 `unlimitedStorage`（首版不需要）。实现注释已写进 `background.js` 头部。
- [x] 单实例边界：`run.py` 已有 `CreateMutexW` 单实例锁，第二个进程会直接退出。桥接启动时若服务已在跑必须**复用**现有实例（读端口后连），不能拉起第二个进程。**已确认**：`main()` 第 0 步 acquire_single_instance 即此锁；插件先 `findService` 探测，服务在跑时直接复用端口。

界面规范门禁：开始 popup 视觉设计前，先确认使用场景对应的谷歌设计规范；桥接和内容识别不依赖视觉选择，可先开发。

### R1-2 Native Messaging 桥

> **过渡方案（2026-12-03 已落地）**：桥本体未做前，插件首版用 **MV3 `host_permissions` 直连本地服务**（`http://127.0.0.1:8765~8800` 逐端口探测 `/openapi.json`）。可行依据：扩展受管上下文 + `host_permissions` 白名单下对 `127.0.0.1` 的 fetch 不触发 CORS（本次真实验证 7/7 步通过）；服务端仍由 `LocalOnlyMiddleware`（Host 头校验 + nosniff）兜底。**缺口**：此方案无插件 ID 白名单、无服务令牌，安全性弱于桥；这两道防线是桥本体落地时必补的（见下 R1-2 各项）。功能对用户无感，替换桥时仅改 `background.js` 的 `findService`/调用层。

- [ ] 实现标准 4 字节长度前缀消息帧，处理半包、粘包、非法长度和进程退出。
- [ ] Native Host manifest 只允许指定插件 ID，不开放任意网页调用。
- [ ] 复用 `server.py` 已有的 `LocalOnlyMiddleware` 和 `nosniff` 防护；不新建一套互相冲突的本地服务安全模型。Native Host 的插件 ID 白名单是浏览器边界，本地服务边界仍由现有中间件承担。
- [ ] **补上计划里漏掉的那道防线**：现有 `LocalOnlyMiddleware` 只校验 `Host` 头，没有 Origin 校验、没有令牌（全仓 84 个路由无鉴权）。风险表写了「服务令牌」，但待办里没有对应项 —— 必须补：桥接与本地服务之间用一次性令牌/共享密钥握手，令牌只存内存或 DPAPI，不写日志、不进前端。
- [ ] 桥接只转发业务命令和已脱敏元数据；Cookie 不写日志。除非 R0 实测确认下载链必须透传会话，否则优先在浏览器或 Windows 已管理浏览器内部完成，不把完整 Cookie 复制进消息。
- [ ] 服务未运行时给出明确状态；能从已安装位置启动 DownloadKit 并等待健康检查。**注意：当前仓库没有服务状态文件**（`run.py` 端口 8765 被占就顺延到 8800，端口和 pid 都不落盘），所以要先把「写 pid/端口/启动时间的状态文件」建出来，桥才有可靠的东西可读，不能默认它已存在。
- [ ] 开发版使用源码入口，打包版使用 exe 子命令/桥接入口，二者行为一致。

### R1-3 安装与诊断

- [ ] 开发期一键注册/注销 Native Host，注册表路径和 manifest 路径可回读验证。
- [ ] 插件菜单显示“已连接 / 服务未启动 / 桥接未注册 / 版本不兼容”。
- [ ] 提供诊断日志，但默认脱敏 Cookie、令牌、完整签名 URL。

**R1 完成标准**：Edge 加载插件后，菜单能识别服务并完成一次无业务副作用的 ping/pong；重启浏览器和 DownloadKit 后仍能连接。

---

## 5. R2：最近预览与单作品下载

### R2-1 最近预览状态

- [x] 内容脚本只添加事件监听，不插入可见按钮、不改变抖音布局。**已完成（2026-12-03）**：`content.js` 只挂 `mouseover` 事件委托 + 定时 `pageState` 广播，零 DOM 注入。
- [x] 优先从作品卡片的标准链接/结构化数据提取 `aweme_id`；媒体流只作辅助证据。**已完成**：`parseWorkFromElement` 从卡片 `<a href>` 提取 `/video/{id}` 或 `/note/{id}`，不用媒体流。
- [x] 按标签页保存最近一次预览；新预览覆盖旧预览，直到标签页关闭或用户手动清除。**已完成**：content 侧 `lastPreview` + background 侧 `tabStates` 双保险。
- [x] SPA 导航、打开菜单、移出作品都不清除记录；同时保存来源页 URL/作者，菜单明确展示“预览来自：某作者主页”，避免跨页混淆。**已完成**：`pageState` 带 `fromPage`/`authorSecUid`；preview 在单作品页自动设为当前作品。
- [x] 保存标题、封面、作品类型、作者和标准链接，菜单不依赖预览仍在播放。**已完成**：`WorkRef` 结构含 `url`/`kind`/`title`/`awemeId`，菜单展示 kind 映射 + id。

**R2-5 内容脚本真实页面验证（2026-12-03 第二轮补验）**：`scripts/probe/ext_content_verify.py` 在真实 Edge 加载扩展后实测：
- 作者主页：`page.type=creator` + `secUid` 与目标作者完全一致（识别不依赖登录，DOM 昵称在无登录临时 profile 下为空属预期降级）；
- 作者页滚动+悬停真实作品卡片 → 采集到真实 `awemeId`+`kind=note` 并广播进 `tabStates`；
- 单作品页：识别为 `work`，停留自动预览的 `awemeId` 与作品 ID 一致；
- 全部经 SW `getStateForTab` 取得（popup 渲染数据源），四步全绿。

**R2-5b 修复轮实机验证（2026-12-03 第三轮，用户实测报 3 问题后）**：`scripts/probe/fix_verify.py` 实机加载扩展后五项全绿：
- **修复首页精选卡片 hover 识别**（用户「光标在哪就识别到哪个」失效的根因）：`https://www.douyin.com/` 实际落到 `/jingxuan`，首页作品卡片是 **div + href 属性 + `data-aweme-id`** 形态（非 `<a>`），旧 `parseWorkFromElement` 只认 `closest("a[href]")` 所以永远 null。修复：新增 `[data-aweme-id]` 形态解析 + div href 兜底，标题优先取 `img[alt]`（首页卡片标题完整可读）。实测 hover 首页第一卡 → `preview={awemeId,kind:video,title:完整标题}` ✅；
- **修复 popup 作者名不显示**（用户「进入主页不能识别创作者名字」根因）：content `getState` 响应漏 `creator` 字段 → background `getStateForTab` 优先取 fresh 把带 creator 的定时广播缓存覆盖掉，popup 永远显示「未知作者」。修复：getState 响应补 `creator={secUid,...extractCreatorInfo()}`，getStateForTab 合并 fresh+缓存。实测昵称「阿延」+ secUid 正确 ✅；
- **修复下载按钮无反馈**（用户「点击下载没反应」）：原按钮缺状态时静默 return。修复：无预览时提示「还没有预览到作品，请先把鼠标移到某个作品卡片上」，非作者页时提示「未识别到作者主页…」，不静默；popup 增加 `tabStateChanged` 监听，悬停/切页时实时刷新预览区。
- 回归：作者页卡片 hover ✅、单作品下载（首页 hover 到的作品 URL 直接提交）→ `done` ✅；服务发现 ✅。

### R2-2 菜单单作品下载

- [x] 点击“下载这个作品”后，通过桥接调用统一下载服务。**已完成（2026-12-03，桥接前的直连过渡版）**：`popup.js` 经 background `submitDownload` 调 `POST /api/agent/download`（`input=作品标准链接`），轮询 `GET /api/agent/tasks/{id}`。
- [x] 菜单立即返回任务 ID 与状态，不等待整个下载完成才响应。**已完成**：提交即返回 task_id，popup 2.5s 轮询。
- [x] 显示排队、下载中、完成、失败；完成后可打开文件所在目录。**已完成**：`renderProgress` + `formatResult`（含保存路径）。
- [x] 同一 `aweme_id` 已成功下载时默认跳过并返回原路径；提供明确的“重新下载”入口，不静默制造副本。**已完成**：`skip_existing` 默认 true；实测定两次提交作者批量 → 第二次全跳过（summary「22 已下载、2 旧文件已认领」）。
- [ ] 去重判断必须原子占位：同作品同时从插件、AI、订阅或批量入口进入时，只有一个任务真正下载，其余拿到同一任务/原路径，不能并发出多份。
- [ ] 任务状态持久化：单作品任务随服务重启后仍可查询，正在下载/已暂停状态不能因为内存任务字典丢失而变成“无任务”。
- [x] 图文/实况照片沿用现有分类与 Motion Photo 处理，不只下载封面后宣称成功。**已完成**：R4 修复的图文 fallback 已进 exe——本次扩展验证单作品图文真实落盘 `…自拍 2026-11-17_1.webp`（非只封面）。

### R2-3 实测

- [x] 作者主页预览 A → 打开菜单下载 A。**已完成（2026-12-03 扩展真机验证）**：`ext_verify.py` SW 提交作者主页 URL → 服务端 `kind=douyin_creator` → done（summary「共 22 个已下载、2 个旧文件已认领」）。
- [ ] 预览 A 后预览 B → 菜单下载 B，不能错下 A。
- [x] 预览后等待、打开/关闭菜单 → 仍能下载正确作品。**已完成**：状态由 content 常驻内存 + background tabStates 保存，菜单开关不清除。
- [x] 重复下载 → 返回已有路径，不新增重复文件。**已完成**：作者批量二跑全跳过（22 已下 / 2 认领）；单作品二跑返回原路径。
- [ ] 临时流地址过期 → 后端重新解析后仍能下载。

**R2-6 批量下载体验升级（前端，2026-12-03，用户拍板方向二 + 系统通知）**：验证脚本 `scripts/probe/verify_v2.py` 四步全绿（任务登记持久化 / alarms 闹钟 / 通知权限 / 重列可恢复）：
- [x] **关掉弹窗再打开仍能看到任务进度**：`background.js` 新增任务登记（`chrome.storage.local` 持久化最近 20 条）+ 0.5 分钟 `alarms` 后台轮询未完成任务，popup 新增「最近下载」区展示进行中进度/终态状态；重开弹窗即可恢复。
- [x] **下载完成弹系统通知**：manifest 加 `notifications`/`alarms` 权限；轮询到达终态（done/failed/…）发 `chrome.notifications` 横幅（「下载完成 / 下载未完成」，点开图标看保存位置）。真机验证通知权限 `true`。
- [x] **失败项一键重试**：popup「最近下载」区对 failed/cancelled 任务显示「重试」按钮，后台用原 input 重新提交（`skip_existing` 自动跳过已成功的）。
- [x] **完成时显示保存目录**：`formatResult` 优先展示 `outputDirs`（批量/单作品都有），再 fallback `paths`。
- [x] **悬停防抖**：`content.js` 同一作品 800ms 内不重复广播，快速扫过卡片不刷屏。
- 说明：服务端任务状态本身持久化（`agent_tasks.json`），扩展登记只是轻量索引，「打开文件夹」需服务端加接口 + 重建 exe，留待后续。

**R2-7 弹层(modal)识别补齐（2026-12-03，上轮限流中断的后续接续）**：
- [x] **视频弹层 `modal_id` 识别**：首页/推荐页点作品后 URL 变 `/jingxuan?modal_id=<id>`，`parseModalWork()` 从 query 取 id；`syncAutoPreview()` 在 URL 作品键变化时把预览切到当前作品。
- [x] **图文(note)弹层 kind 判据修复**：两轮 DOM 取证发现图文弹层首个 `<video>` 是 **BGM mp3**（`ies-music` src），被旧判据误判为 video。**终版判据=首 video src 性质**（blob/真实流→video，ies-music/.mp3→note），大图数只在无视频时兜底（≥2 才敢判 note）；**拿不准返回 null**，由 refreshModalMeta 下轮补判，绝不武断（初版「大图>0→note」兜底在视频弹层首帧未 ready 时误杀过，见真下载回归）。
- [x] **弹层标题正确提取**：`extractWorkDomTitle()` 作用域收进 `[data-e2e="modal-video-container"]`，避免取背景推荐卡标题；剥离「展开」后缀。实测取到「say： 海~」。
- [x] **modal URL 按 kind 修正**：旧代码弹层 URL 一律拼 `/video/<id>`，图文会错下成视频；改为 `kind==note → /note/`。
- [x] **`refreshModalMeta()` 接线**：定义但从未被调用的死代码 → 接入 2s 定时器 + 首帧 3s 延迟校正，弹层晚渲染时补 kind/标题/URL；且只拿确定值覆盖（detectModalKind 返回 null 时不覆盖）。
- [x] **弹层真下载链路闭环（`modal_download_probe.py`）**：M1 视频弹层 → `/video/<id>` kind=video 任务 done，产物 `videos/奶龙….mp4` 11.2MB ✅；M2 图文弹层 → `/note/<id>` kind=note 任务 done，产物 `images/🐡 say： “海~”….webp` 229KB ✅（服务端 `/note/` 走 resolve_note 轮播取图，链路真实可用）。**回归暴露并修掉初版判据的 video→note 误判回归**（见上）。
- 验证：`note_modal_probe.py` N2 kind=note/标题/URL 全对；`modal_dom_diag.py` 视频弹层无回归；`modal_kind_probe*` 两轮容器内结构取证；`verify_coverage.py` **5/5 绿**（视频页推荐流 hover 识别 / 预览 A→B 切换 / 提交 B 下载防错下 A / 首页 hover 回归）。
- 未尽：搜索页 `/search/`、关注页 `/follow`（需登录渲染作品区，probe 未覆盖）、直播页卡片结构；实况照片 `kind=live_photo` 的弹层判据未专项取证（当前按 video 处理，服务端会再校正）。

**R2-8 预览入待下载清单（2026-12-03，用户拍板：交互改为购物车模式）**：
- [x] **清单存储（background.js）**：新增 `dlkQueue`（`chrome.storage.local` 持久化），按作品 `awemeId` 去重（同 id 重复加入 = 覆盖保留最新预览，不产生重复行），上限 50 条。`__dlk` 新暴露 `queueAdd/queueRemove/queueClear/queueList/queueDownloadAll`（Q 系列消息，popup 走消息路由调用）。
- [x] **popup 购物车 UI**：预览区新增「加入待下载」按钮（已在清单 → 置灰显示「已在清单 ✓」）；新增「待下载清单」区块 = 作品列表（标题/类型徽标/移除 ✕）+ 顶部「全部下载(N)」+「清空」。清单存内存态 `queueItems` 随消息同步，重开弹窗从 storage 恢复。**注：手动「加入待下载」按钮在 R2-10 改为悬停自动入列（用户反馈「还是只显示一个」）**；清单区其余能力延续。
- [x] **全部下载（queueDownloadAll）**：遍历清单，跳过任务表里已在跑/已完成的同 URL 项，逐个 `submitDownload`（`skip_existing:true` 防重复产物），单条失败不阻塞整批；返回本次提交的任务 id 列表给 popup 展示。提交后自动轮询刷新任务列表到这批全部终态。
- [x] **全链路自动验证（`queue_flow_probe.py`）**：视频页推荐流真实 hover 卡A/卡B → preview 识别 → 分别入列；重复加入 A → 去重生效（清单仍 2 条）；note 作品入列（跨 kind）→ 清单 3 条；`queueList` 字段（awemeId/kind/title/url）全 ✅；`queueDownloadAll` 提交 3 任务 → 全部 done → 产物核对：蛋仔派对 mp4 55.8MB、雪糕末日 mp4 194MB、say 海~ webp 229KB **全部真实落盘** ✅
- [ ] 未尽：清单跨弹窗失效前的防误清（当前清空即时生效）。

**R2-9 清单项下载状态标注（2026-12-03，优化轮）**：
- [x] **每条清单显示下载状态**：按 URL 对照「最近下载」任务表，标注 `未下载` / `下载中` / `已下过 ✓` / `下载失败` 四态，不同颜色徽标；初始化时先读任务表再渲染清单，任务表变化（全下后轮询）实时刷新状态。
- [x] **「全部下载」按钮按待下数量显示**：文案变 `全部下载 (N)`（N=未下载+下载失败数），全部下过则变「都下过了」并禁用，一眼看清还剩几个。
- [x] 验证：`queue_status_probe.py` 纯前端渲染验证四态标签/按钮计数/全下过禁用全绿。

**R2-10 预览自动入列（2026-12-03，用户反馈「预览还是只显示一个」→ 改为悬停即攒）**：
- 背景：R2-8 做的是「当前预览只显示一个作品 + 手动点加入」，用户实际想要的是**悬停过哪些作品就自动攒成一串列表**。本轮把交互从手动改为自动。
- [x] **悬停即自动入列**：background 在每次 `pageState` 上报（content 每 2s + hover 触发）时调 `queueAutoAdd`，按 `awemeId` 去重（已在清单则跳过、不改 addedAt，避免 2s 刷新反复重排）。popup 没打开也在后台攒。
- [x] **popup 实时刷新**：收到 `tabStateChanged` 且预览作品 id 变化时重新拉清单，悬停一个就立刻出现在列表；「当前预览」区的「加入待下载」按钮改为只读提示「✓ 已自动加入清单」，清单区标题改「预览清单（悬停自动加入）」。
- [x] 验证：`queue_auto_probe.py` 真机连续悬停三张不同推荐卡 → 清单自动攒到 3 条（全程未开 popup）✅；`queueAutoAdd` 同 id 去重 ✅。诊断踩坑：隐藏 SEO `<a>` 的 `getBoundingClientRect` 全 0，必须取可见卡坐标；反复 `page.evaluate` 会让抖音页面崩溃，一次取坐标连续 hover 才稳。
- 保留：手动移除单条 / 清空 / 全部下载 能力不变（R2-8/R2-9 成果延续）。

**R2-11 悬停停留确认防误触（2026-12-03，用户反馈「有点容易误触」）**：
- [x] **停留 3 秒才入列**：悬停作品后不立即入列，background 起 3 秒计时；期间划到别的作品就取消重来，只有真正停住 3 秒才攒进清单。关键设计：`reason="preview"`（鼠标刚停到新作品）才启动/重置计时；每 2s 的 `tick` 广播不参与入列（否则残留预览会被 tick 反复入列）；content 新增 `mouseout` 监听，鼠标离开卡片发 `reason="hoverleave"` 让 background 取消计时（但不清 lastPreview，「最近预览」仍显示最后看过的作品）。
- [x] **单作品页/弹层不等**：打开作品页/弹层（`reason=auto/init/modal-meta`）属明确要看，直接入列不等 3 秒。
- [x] **界面提示同步**：文案改「停留3秒自动加入」、清单标题「预览清单（停留3秒自动加入）」；版本号升 v0.1.2（便于用户 reload 后确认生效）。
- [x] 验证：`dwell_probe.py` 真机——快速划过两张卡清单仍为空、停 3.5 秒才入列、再停另一张卡也入列 ✅。
- 踩坑：初版只在 background 做计时、划走不取消，导致快速划过仍入列；根因是 tick 广播残留预览 + 划走无信号，补 `mouseout`→`hoverleave` 取消 + tick 不入列后解决。**注：该 `mouseout` 方案在 R2-12 因「偶发加不上」被替换为矩形坐标判定**。

**R2-12 悬停入列稳定性修复（2026-12-04，用户反馈「有时停很久都加不上」）**：
- 背景：R2-11 用 `mouseout` 取消计时 + `elementFromPoint` 判定停留，抖音卡片浮层/动画会让 DOM 命中抖动，偶发把「停着」误判成「划走」，导致停很久也加不上。
- [x] **改为矩形坐标判定**：content 在 mouseover 时记录候选卡片的屏幕矩形（`cardRectOf`），每 500ms 只看鼠标物理坐标是否还在该矩形内且停够 3 秒；不再依赖 `mouseout`/`elementFromPoint`，不受浮层 DOM 抖动干扰。同一卡片内微动只刷新矩形、不动计时起点。
- [x] **入列信号简化**：content 确认停够后发 `reason="hoverdwell"`，background 收到直接入列；删掉 background 侧旧的 `scheduleQueueAdd`/`dwellTimers` 计时逻辑（判定统一收口到 content）。单作品页/弹层（auto/init/modal-meta）仍直接入列；preview/tick 只更新显示不入列。
- [x] **popup 实时刷新**：收到 hoverdwell 广播立刻刷新清单，弹窗开着时也能看到新入列。
- [x] **新图标落地**：另一对话设计的新图标（icon16/48/128.png + icon.svg + downloadkit.ico）已在磁盘、manifest 已指向，一并提交入库；版本升 v0.1.3 便于确认重载。
- [x] 验证：`dwell_probe.py` 快速划过不入列/停够才入列绿；`dwell_stability_probe.py` 连续悬停 4 张视口内卡（每张带卡片内微动）全部入列无漏加 ✅。踩坑：视口外卡片的坐标 `mouse.move` 不触发 hover，probe 必须先按 y 过滤视口内卡片。

**R2 完成标准**：至少 20 次预览识别零错配；其中 5 个不同作品真实下载零错配。产物真实存在且可播放，并发重复点击和跨入口重复下载不产生第二份。

---

## 6. R3：作者全部作品后台识别与一键批量下载

### R3-1 作者采集服务

- [x] 从 `/user/{sec_uid}` 识别作者，校验采集结果与当前作者一致，防止跨页串数据。**识别已完成并真实验证（2026-12-03）**：`content.js` 从 URL 提取 `sec_uid`（真实作者主页实测 `page.type=creator` + secUid 与目标作者一致，`ext_content_verify.py` D1），DOM 昵称在无登录临时 profile 下可为空属预期降级；「校验采集结果与当前作者一致」（菜单→服务端对照）随 R1 桥接补。
- [x] **实现统一采集适配器**。**已实现 Windows 侧**：`downloadkit/creator_collector.py` 的 `CreatorCollector`（方案 A：route 拦截页面自身请求）。`ExtensionSessionCollector`（在线插件）待 R1 桥接就绪后再做，两者共用本模块的 `WorkRef` / `CreatorCollection` 契约。
- [x] 使用 `cursor + has_more` 自动翻页，按 `aweme_id` 去重保序。**实现方式已按实测调整**：不用 `cursor` 主动翻页（签名绑定 query，改不了），改为「页面自己翻 → route 拦截收数」；完整性判据仍是 `has_more`，去重保序按 `aweme_id`。
- [x] 识别重复游标、异常空页、接口结构变化、限流和风控；区分"本轮未继续"与"数据完整结束"。**已实现**：403 → `incomplete/blocked_403`；非 JSON 响应（Argus 拦截页）→ 同上；连续 3 轮无新增 → `incomplete` 并留 warnings；只有 `has_more=0` 才 `complete=True`。
- [x] **不破坏现有订阅采集**。已遵守：`douyin_browser.py` 零改动（`git status` 确认），`fetch_creator` 滚动语义不动，新采集器是独立新增模块。
- [ ] 每页采集后写入持久化检查点（插件侧用浏览器存储、服务侧用任务记录），支持 Service Worker 终止、浏览器重启和 DownloadKit 重启后恢复。插件侧存储上限见 R1-1「检查点存储方案」。
- [ ] 限速、指数退避、取消和断点续采；大批量作者不一次性把完整清单反复塞给 popup。
- [ ] 菜单打开即开始识别；后台继续执行，重新打开菜单可恢复进度。
- [ ] 只有 `complete=true` 才允许显示"全部识别完成"；部分结果必须单独标记。作者主页展示的投稿数只作差异警告，不作为唯一判据。**判定逻辑已实现**（`expected_count` 差异只进 warnings），菜单展示待 R1。

### R3-2 全局作品去重索引

- [x] 新增以 `aweme_id` 为稳定主键的本地下载索引，记录状态、产物路径、时间和来源任务。**已实现**：`downloadkit/work_index.py`（SQLite，WAL + busy_timeout），状态机 `pending/downloading/done/failed/missing`。
- [x] 与"下载历史展示"分离：用户清空历史不能导致全部作品重新下载。**已实现并有测试钉住**（`test_index_independent_of_history`：清空 history 后索引不受影响、`filter_new` 仍返回空）。三套现有去重的关系已写进模块文档：`_existing_target` 是落盘兜底、`seen_works` 归订阅且语义不动、`history` 只是展示层，本索引是**批量下载的唯一去重判据**。主键只用 `aweme_id` 不带 `sec_uid`——同一作品从作者主页/单作品链接/订阅三条路进来算同一个。
- [x] 入队、成功、失败、文件被移动/删除分别处理；路径失效时标记需重下，不死守旧路径。**已实现**：`verify_paths()` 发现文件丢失就降级为 `missing`，下次入队重下；部分丢失时返回还活着的路径但整体仍判需重下。
- [x] 原子"查询-占位-入队"：并发入口先占位再进入队列，冲突时复用同一任务；取消/失败清理占位的时机必须明确，不能留下假"已下载"。**已实现**：`BEGIN IMMEDIATE` + 唯一主键。实测 50 线程抢同一作品恰好 1 个抢到、不同 ID 全部抢到。`release()` 在取消时置 `failed`（可重试）而非删除记录。
- [x] 为历史数据补一次性迁移，并验证升级不把旧成功记录误判为需重下。**已实测确认不需要迁移**（2026-12-03 查证）：① `history.db` 里实际 **0 条记录**（此前已清空）；② 即便有记录也**无法回填**——`history` 表存的是 `url`，不是 `aweme_id`；③ 本地已有 **54 个文件**，命名是「标题 日期.ext」，文件名里**反解不出 aweme_id**（旧命名 `douyin_<id>` 的 0 个）。结论：无源可迁。代价是「升级前就在盘上的老文件，首次批量时会被当成没下过而重下一次」——这是唯一残留影响，量级是 54 个文件，用户可手动删重复。**不做文件名猜测式回填**：靠标题+日期模糊匹配去猜 aweme_id 会猜错，猜错就变成「该下的没下、不该跳的跳了」，比重新下一次更糟。
- [ ] 作者批量、单作品、订阅和 AI 共用同一去重判断。**索引能力已就绪**，但接入各入口待 R3-3 / R4 落地。

### R3-3 一键批量入队

- [x] 菜单显示作者、已识别数量、完成状态；一次点击"下载作者全部作品"提交整个采集任务。**已完成（2026-12-03 直连过渡版）**：popup「当前作者主页」区显示昵称+sec_uid，「下载全部作品」一键提交到 `POST /api/agent/download`（`kind=auto` → 服务端识别为 `douyin_creator` 批量链路），轮询展示进度/摘要/保存目录。真实验证：SW 提交作者主页 → done（22 已下 / 2 认领）。
- [ ] 默认只下载完整清单；若允许下载部分结果，按钮必须明确写"下载已识别的 N 个"，不能混淆。**逻辑已就绪**：采集不完整时 `plan.warnings` 会带「采集未完成…本批只能下载已识别的 N 个」，UI 待接。
- [x] **入队前做容量预检**（本期最关键的新增项）。**已实现**：`downloadkit/capacity_check.py`。用真实文件校准参数（ffprobe 实测视频 109–127KB/s、stat 实测图 0.30MB/实况 0.95MB），对真实 24 个作品验证估算/实测 = **1.49**（合理区间 0.7–1.5），走兜底项 0。超额时返回 `needs_confirmation` 并列出「预计 X GB / 剩余 Y GB / 差 Z GB」。查不到剩余空间时**一律拒绝**，不在「不知道还剩多少」的情况下写盘。
- [x] 预检里同时给出可选项。**已实现**：三档而非「全下或不下」—— ① 只下最近 N 个（自动算出能装几个）② 最近 30/90 天区间 ③ 跳过已下载。
- [x] 批量任务可暂停、继续、取消、重试失败，单个失败不阻断其余作品。**已实现**：`batch_runner.BatchRunner` 支持批次级 pause/resume/cancel，且会把信号**转发给正在跑的子任务**（否则「点了暂停还在下」）；单个失败不阻断其余，失败项记进索引可重试。重试已失败的整批由调用方重新 `plan_batch` 即可（索引里 failed 会被重新筛出）。
- [x] 抖音下载保持保守并发与退避，不能因批量瞬间触发高并发请求。**已实现**：串行执行 + 子任务间隔 `DEFAULT_ITEM_INTERVAL=1.2s`（抖音对密集请求敏感）。
- [x] 默认输出到 `videos/<作者昵称>/` …**已完整实现**：① 旧文件兜底 `legacy_lookup()`（命名规则已与 `douyin.py:build_download_base` 逐字节验证，真实盘 51/51 认领）；② 作者目录安全 `batch_adapter.safe_author_dir()`，12 组恶意输入实测全部挡住路径穿越/绝对路径/超长/尾部点；③ 真实接线 `make_download_one()` 每次按 aweme_id 重新解析（临时地址 5–15 秒就过期）。目录层级 `<下载根>/<作者名>/<分类>/文件`，分类仍在前不混层。
- [x] 返回总数、新下载、已跳过、失败、产物目录、清单文件路径和逐项失败原因。**已实现**：`BatchResult` 字段对齐 PLAN 2.3，含 `reconcile()` 校验 total 可由各终态对账；`write_manifest()` 支持 JSONL/CSV，AI 只拿汇总与失败明细。

### R3-4 与订阅系统的关系

- [ ] 插件“下载全部”与订阅“只下新作品/补下历史”共用作品清单与下载器。
- [ ] 插件批量不强迫用户创建订阅，也不自动开启定时轮询。
- [ ] 订阅后续可切换到后台分页采集器，但本期先保证旧订阅行为不回归。

**R3 完成标准**：对一个超过 3 页的作者，不滚动页面即可完整识别；一次点击后批量入队；第二次执行全部正确跳过；中断后续跑不重复；部分采集绝不冒充全部。

---

## 7. R4：DSH/AI 统一调用

> 目标：用户发链接，DSH 一次调用、等待结果、返回真实路径，不手工拼多步命令。

### R4-1 统一任务接口

建议新增：

- `POST /api/agent/download`：自动识别单作品、作者主页、歌曲、歌单。
- `GET /api/agent/tasks/{task_id}`：进度与最终结果。
- `POST /api/agent/tasks/{task_id}/cancel`：取消未完成任务。

请求至少包含：

```json
{
  "input": "链接或抖音分享文本",
  "kind": "auto",
  "options": {
    "skip_existing": true,
    "place_music": false
  }
}
```

内部只负责编排，实际下载仍调用现有 `video_service`、作者批量服务和音乐下载链。现有 UI/API 保持兼容。

### R4-2 服务定位与启动

- [x] **先建服务状态文件**（当前仓库没有）：`run.py` 端口 8765 被占会顺延到 8800，端口与 pid 都不落盘。新增 `<config>/service.json`（写 pid、实际端口、启动时间、版本、健康检查 URL），启动时写、退出时删；桥接、DSH 脚本、托盘都读它，不要再各自扫端口。**已完成（2026-12-03）**：`run.py` 新增 `_write_service_state`（原子写：tmp + `os.replace`）与 `_remove_service_state`，端口选定后写、退出清理（第 2.5 / 9 步）；4 项单测 `tests/test_service_state.py` 全过；已打进新版 exe 并用真机启动验证（`{"pid":…,"port":8765,"url":"…","started_at":…}` 正确落盘）。
- [ ] 包装脚本按“服务状态文件 → 默认端口 → 已安装 exe”顺序定位（状态文件是第一优先，缺了才回落）。
- [ ] 服务未运行时可靠启动并等待健康检查；启动失败给原始错误，不继续轮询假任务。
- [ ] 启动前先探测单实例锁：已有实例在跑就复用其状态文件里的端口直连，不拉起第二个进程（`run.py` 的 `CreateMutexW` 会让第二个进程直接退出）。
- [ ] DSH 不另起未受管的 Playwright/Edge 实例；作者采集走与服务共享的 `WindowsPageSessionCollector`，避免与服务争抢浏览器 profile。
- [ ] 明确作者任务的两条采集路径：插件在线时可复用其结果/检查点；无插件时由 Windows 管理浏览器运行同一采集适配器。两者都没有登录态或接口不可用时，返回明确 `needs_login/incomplete`，不用假“0 个作品”表示成功。
- [ ] 长任务使用后台执行与结果文件，支持会话中断后按任务 ID 继续查询。

### R4-3 更新现有技能入口

- [ ] `dlk-url-download`：作者主页不再提示“只能给作品链接”，改走作者批量任务。
- [ ] 单作品继续返回 `DLK_DONE` 风格结果，增加 `skipped/partial/items`。
- [ ] `dlk-music-download`：新增歌单链接入口，复用 `playlist.parse_playlist` 与批量下载/校验链。
- [ ] 歌单默认只下载到指定目录，不自动投放曲库；只有用户明确要求落库时才执行投放和备份。
- [ ] 高置信度歌曲自动下载；错版本、试听、低置信度进入 `needs_confirmation`，不为了凑数乱下。

### R4-4 真实验收

- [ ] 发一个抖音作品链接 → 返回真实视频路径。
- [ ] 发一个作者主页 → 返回批量统计与保存目录。
- [ ] 发网易云/QQ 歌单链接 → 返回逐首结果与失败/待确认清单。
- [ ] 重复发送同一链接 → 去重结果正确。
- [ ] 服务先关闭再调用 → 自动启动或明确失败，不能假报成功。

---

## 8. R5：音乐下载去 MDA，自研完整链路

### R5-1 先拆清现有依赖

### R5-1 先拆清现有依赖（2026-12-03 对着实码复核过）

先纠正三个会误导工作量的判断，避免按错误前提估工期：

- [x] **MDA 调用面比原估计小得多**：全仓只有 3 处真实调用 —— `enricher.py:93`（歌词优先 MDA，仅对 netease/qq 的 song_id 尝试，失败静默回退原生）、`netease_login.py:87/130/146`（`account` 查询、`MDARuntime.detect()`、扫码子进程）。下载链 `downloader.py` 里**零 MDA**。
- [x] **网易云/QQ 的搜索、详情、歌词、歌单早已是 DownloadKit 自己实现的**：`platforms/netease.py` 与 `platforms/qqmusic.py` 各有 `search / get_song_detail / get_lyrics / get_playlist` 四个方法，走 `music.163.com/api/*`、QQ 官方端点。R5-2 里「由 DownloadKit 自己实现」对这四项是**已完成**，不是待做。
- [x] **试听拦截、码率标注、标签回读也已存在**：`downloader.py` 的 P0-2 字节阈值 + 时长比例双重判据（含汽水 30/60 秒试听的分支）、`matching.py` 的 `verify_recording` 分级匹配（标题/歌手/专辑/版本标记/时长五要素）、`tagger.py` 写标签后回读。这些不该再列成 R5 的新工作。
- [ ] 真正待解决的只剩三件：① **网易云/QQ 官方直链签名**（现为 `music.163.com/song/media/outer/url` 外链重定向 + 第三方聚合源，拿不到 320k）；② **登录态自管**（现状强依赖 MDA 的 venv 跑 `scripts/mda_login.py`，`pyncm`/`qrcode` 在 DLK 的 `.venv` 里**没装，也明确不打算装**，所以「去 MDA」必须先决定这两个依赖怎么办：装进 DLK、还是用纯 HTTP 自己实现扫码轮询）；③ **歌词优先级倒扳**（现状是 MDA 优先、原生兜底，去掉 MDA 就是原生唯一）。
- [ ] 给现有行为补契约测试：搜索、候选排序、歌词、封面、版本拒绝、失败回退。注意 `matching.py` 与 `test_matching.py`、`test_enricher.py`、`test_mda_lrc.py`、`test_netease_login.py` 目前都还是**未跟踪文件**（未提交），先提交再改。
- [ ] 新引擎通过功能开关并行验证，未对齐前不直接切断现有可用链路。

### R5-2 自研平台与元数据

- [ ] 网易云、QQ 的搜索、歌曲详情、歌单、歌词、封面：**先逐项实测标注「已可用 / 需补签名 / 不可用」三档**，只对需要补的动手。不要把已有的 `search / get_song_detail / get_lyrics / get_playlist` 重写一遍。
- [ ] 补齐官方直链签名能力（pyncm 等价物），这是拿到版本确定性的关键，也是唯一真正需要从零写的部分。
- [ ] 登录态、扫码和凭据保存归 DownloadKit 自己管理，Windows 使用 DPAPI。**明确 `pyncm`/`qrcode` 的去留**：要么作为可选依赖装进 DLK，要么用 `httpx` 自己实现 unikey 轮询 + 二维码生成，不两头都挂在 MDA 的 venv 上。
- [ ] 保留现有匿名音源并统一适配器契约，不再调用第三方音乐下载程序。
- [ ] 独立实现，不复制 MDA 的 GPL 源码；通用基础库 `httpx/mutagen/ffmpeg/ffprobe` 正常使用。

### R5-3 下载与质量校验

- [ ] 统一搜索 → 版本匹配 → 音源回退 → 下载 → 完整解码 → ffprobe → 标签链路。（链路已存在，此处是把 MDA 那一层拿掉后的重新串联）
- [ ] 标题、歌手、专辑、版本标记、时长联合判断；Live/伴奏/翻唱/Remix 不错下。（`matching.py` 已实现，补测试与边界即可）
- [ ] 试听、过短、低码率、无法解码、标签错配分别给出状态。（`downloader.py` 已实现试听拦截，确认状态是否已透出到 UI/AI 结果）
- [ ] 音乐链路不再使用 MDA，也不再使用 yt-dlp 兜底。注意 `downloader.py` Step 6 现在是 yt-dlp 兜底，去掉它要确认失败率不上升。
- [ ] 真实 128k 明确标注，禁止转码后冒充原生 320k。
- [ ] 封面、歌词、标题、歌手、专辑写入后重新读取核验， nonempty 不等于正确。

### R5-4 删除旧依赖的验收门槛

- [ ] 临时把 MDA 安装目录改名/隔离，搜索、歌单、下载、歌词、封面、版本核对全部仍能运行。
- [ ] 自动化测试不再 import 或调用 MDA。删除范围仅三处：`enricher.py` 的 MDA 歌词优先、`netease_login.py` 的 `MDARuntime`/`call_mda`、`platforms/mda.py` 本身。
- [ ] 完成对齐后才删除 `platforms/mda.py`、相关设置和文档中的 MDA 依赖说明。同时把 `docs/PLAN-MDA集成与音质统一.md` 标作废（该文档主张「接入 MDA」，与本阶段方向相反，已加废稿标注）。
- [ ] 现有曲库原件不因引擎切换被自动覆盖。

---

## 9. R6：Windows 交付与 Docker 收缩

### R6-1 Windows 安装与升级

- [ ] 安装包注册 Native Messaging Host，升级不丢配置和去重索引。
- [ ] 提供“检查插件连接/修复桥接”入口。
- [ ] 首版 Edge 使用开发者模式加载插件时，安装器只能辅助打开扩展页并定位插件目录，不能承诺浏览器允许完全静默安装。
- [ ] 正式发布再评估 Edge Add-ons 打包上架；Chrome 兼容不阻塞 Edge 首版。
- [ ] 内置/可靠定位 ffmpeg，打包后验证抖音、实况照片和音乐校验链路。

### R6-2 Docker/NAS 退出

- [ ] 立即标记 Docker/NAS 停止维护，不再同步新功能。
- [ ] 保留最后支持 Docker 的 Git 标签或归档分支。
- [ ] Windows 新主线稳定发布后，再删除 Docker 配置、NAS 专用 `backend/`、`frontend/` 与相应文档。
- [ ] 不误删 Windows 主线使用的 `server.py`、`downloadkit/static/` 和 Python 包。

---

## 10. 测试策略

### 10.1 自动化测试

| 层 | 必测内容 |
|---|---|
| 插件纯逻辑 | 作者 URL 识别、预览状态切换、菜单状态、去重、游标结束条件 |
| Native Bridge | 消息帧、半包/粘包、插件 ID 限制、服务发现、异常断开、敏感字段脱敏 |
| 作者采集 | 多页、置顶去重、重复游标、异常空页、限流、取消、续采、完整性判定 |
| 批量下载 | 全局去重、历史清空后仍去重、失败重试、取消、部分失败汇总 |
| AI 接口 | 自动识别、任务查询、真实路径、退出码、服务未启动、长任务恢复 |
| 音乐 | 版本匹配、试听拦截、完整解码、码率、ID3/歌词/封面、无 MDA 运行 |
| 回归 | 现有抖音单作品、图文/实况、订阅、音乐搜索与队列不回归 |

### 10.2 真实环境验收

- 使用真实 Edge + 已登录抖音 + 真实 Windows 服务，不用替身浏览器代替最终验收。
- 自动化单测可用替身，但至少保留一条完全真实的插件 → 桥接 → 服务 → 下载链。
- 测试下载写独立临时目录，不碰用户曲库，不随意改动既有下载目录基线。
- 打包 exe 后重新验证，不能只验证源码运行。
- 插件控制台、Native Bridge 日志、服务日志三方对齐任务 ID。
- 所有完成文件验证存在、非空、可读取；视频可 ffprobe，音乐可解码。

---

## 11. 主要风险与对应措施

| 风险 | 处理 |
|---|---|
| 作者接口 403/签名变化 | R0 先验证页面会话后台分页；不通过就不进入大规模 UI 开发 |
| 风控导致只抓到一部分 | 标记 `incomplete`，保留断点，绝不报“全部完成” |
| 预览 hover 消失 | 每标签页保存最近预览，直到新预览或页面状态失效 |
| 抖音 DOM 改版 | 标准作品链接优先、结构化数据辅助、媒体流兜底；不在按钮文案上识别作品 |
| 视频地址过期 | 后端按 aweme_id 重新解析，不长期复用临时 URL |
| 大批量触发限流/卡死 | 保守并发、退避、取消、续跑、逐项失败，不一次开大量浏览器 |
| 清空历史后重复下载 | 独立全局作品索引，下载历史只负责展示 |
| popup 被关闭 | 状态与长任务放后台/Windows 服务，popup 只做视图 |
| 本地接口被网页滥用 | Native Messaging + 指定插件 ID + **服务令牌**（对应 R1-2 的令牌握手待办；现状 `LocalOnlyMiddleware` 只校验 Host，无 Origin、无令牌，84 个路由无鉴权） |
| AI 只看到退出码 | 统一 JSON + 路径存在校验 + 逐项业务状态 |
| 音乐自研中途能力倒退 | 契约测试、并行开关、隔离 MDA 验收后再删除 |
| 当前工作区改动混杂 | R0 先收口基线，按阶段独立提交和回退 |
| 批量下载撑爆磁盘 | R3-3 入队前 `shutil.disk_usage` 预检 + 体积估算 + `needs_confirmation` 二次确认 |
| 检查点撑爆 MV3 存储 | R1-1 先定存储方案（unlimitedStorage / IndexedDB / 游标+N 条增量） |
| 新采集器改坏现有订阅 | 新采集器独立新增，不改造 `fetch_creator` 的滚动语义；订阅回归列入验收 |

---

## 12. 总体验收清单

只有以下全部通过，才称这条主线完成：

- [ ] 插件没有在抖音网页注入可见下载按钮。
- [ ] 作者主页没有发生自动滚动。
- [ ] 点击插件图标后，菜单能自动后台识别作者全部作品。
- [ ] 一次点击“下载作者全部作品”即可入队，重复执行不会重复下载。
- [ ] 批量入队前能正确报出预计体积与剩余空间，超额时先要求确认，不静默写满磁盘。
- [ ] 预览作品后，菜单能识别同一作品并单独下载，连续测试零错配。
- [ ] 关闭菜单、重启浏览器、重启 DownloadKit 后状态与任务行为可解释、可恢复。
- [ ] DSH 发单作品、作者主页、歌单链接均能下载并返回真实路径与逐项结果。
- [ ] 音乐在完全隔离 MDA 后仍能完成搜索、歌单、下载、校验、歌词和封面。
- [ ] Windows 打包版完整通过；Edge 插件与 exe 联调通过。
- [ ] 现有抖音单作品、图文/实况、订阅及音乐核心回归通过。
- [ ] Docker/NAS 不再进入后续开发范围，旧版本有归档可追溯。

---

## 13. 实施纪律

1. 顺序固定：**R0 技术验证 → R1 桥接 → R2 单下 → R3 作者批量 → R4 AI → R5 音乐自研 → R6 收尾**。
2. R0 不通过，不提前写一堆最终无法使用的作者菜单。
3. 每个阶段先补测试再改功能，完成后跑相关测试 + 全量测试 + 真实场景验收。
4. 每阶段独立提交；不混入无关 UI、NAS 或附带平台改动。
5. 真实站点失败如实记录错误码、采集页数和数量，不用“网络问题”一概而论。
6. 未经用户明确要求，不自动投放曲库、不覆盖原文件、不永久删除旧文件。
7. 本文件是后续实施入口；每完成一项更新复选框，并在下方追加进度记录。

## 进度记录

| 日期 | 阶段 | 结果 |
|---|---|---|
| 2026-12-02 | 计划建立 | 需求、交互、技术门槛、接口、阶段与验收已锁定；尚未实施 |
| 2026-12-03 | v1.2 实码复核修订 | 对着仓库逐个核实并修正：R5 现状前置（MDA 全仓仅 3 处调用；网易云/QQ 原生搜索/详情/歌词/歌单已存在；试听拦截与 verify_recording 已实现）→ R5 工作量大幅下调；R4-2 澄清服务状态文件不存在、需新建；R3-3 补容量预检与二次确认；R3-1 补 MV3 存储上限、补「不破坏订阅滚动采集」；R1-2 补服务令牌待办；R1-1 补单实例复用；WorkRef 的 url 按 kind 区分 `/video/` 与 `/note/`；基线实测 1510 passed / 1 failed（断言未跟上 MOTIONFIX 分支）并写入 R0-1 |
| 2026-12-03 | R0-1 前置清理已完成 | ① 修 `test_four_naming_sites_use_builder` 断言 5→6 + 注释，全量 **1511 passed / 6 skipped / 0 failed**；② 新增 `.gitattributes`（`text=auto eol=lf`），diff 噪声实测消除（ARCHITECTURE 648→24 行、CHANGELOG 1435→163 行）；③ 修 `.gitignore` 两处失效规则（行内注释失效的 `build/bin/`、匹配不到日期后缀的 `*.bak`），补 `*.bak-*`/`*.orig`，未跟踪 27→25；④ 存量行尾转换：全仓实为 **81 个含 CRLF 文本文件**（不止 4 个 md），转换 74 个为 LF、4 个 bat/cmd/ps1 按规则保留、2 个混合行尾核实后一并转，`_vendor/` 与压缩资源未动 |
| 2026-12-03 | R0-2 实验完成（结论推翻原假设） | 七轮真实环境实验收敛（[报告](scripts/probe/R0-2-实验报告.md)）。**可用**：页面上下文内 `/aweme/v1/web/aweme/post/` 返回真 JSON，含 `aweme_list`/`has_more`/`max_cursor`；不滚动时页面首屏自动加载 1–2 页，样本作者 24/24 全拿到且与主页显示「作品 24」一致。**不可用**：无法主动驱动翻页 —— v4 用 `frontierSign` 返回 `X-Bogus` 拼错参数名 403；v5 新 secsdk 无 a_bogus 生成入口；v6 复用旧 URL 只改 cursor 仍 403（签名绑定整条 query）。**对 R3 的影响**：原「不滚动 + 接口自动翻页」不成立，改为「route 拦截页面自己请求收 JSON，滚动只作驱动器」 |
| 2026-12-03 | R3-1 采集器实现并真机验证（方案 A） | 用户拍板选 A。新增 `downloadkit/creator_collector.py`（`CreatorCollector` / `WorkRef` / `CreatorCollection`），route 拦截取数，不碰签名。真机跑通：`status=complete`、24 作品、2 页、游标 `['0','1763017004000']`、`has_more=0` 收尾、唯一 ID 24/24 零重复、URL 规则错误 0。类型判定基于 24 个真实作品取证：`image_post_info` 全 False 已废弃不可用，改判 `images` 数组 + `live_photo_type`/`video.play_addr`，得 `{live_photo:6, note:8, video:10}`，与官方字段交叉一致。`douyin_browser.py` 零改动，订阅链路无回归。新增 28 例单测 |
| 2026-12-03 | R3-2 全局去重索引实现 | 新增 `downloadkit/work_index.py`（SQLite/WAL）。状态机 5 态，`verify_paths()` 处理文件丢失降级重下，`BEGIN IMMEDIATE` 做原子占位。实测 50 线程抢同一作品恰好 1 个抢到。端到端用真实 24 作品跑五轮全 PASS：①首次 21 成 3 败 ②再次执行只重试失败 3 个 ③全部完成后 0 待下 ④删 1 文件只重下那 1 个 ⑤并发双击只 1 个下载。30 例单测。**迁移经查证不需要**：history.db 实为 0 条记录、表里只有 url 无 aweme_id、54 个本地文件名反解不出 ID，无源可迁，代价仅「老文件首次批量会重下一遍」 |
| 2026-12-03 | R3-3 容量预检实现 | 新增 `downloadkit/capacity_check.py`。参数用本机真实文件校准（初版凭感觉写 350KB/s、400KB/图、3MB/实况，实测全部高估 2–3 倍，已改为 150KB/s、460KB、1.5MB）。真实 24 作品验证估算/实测 **1.49**（合理区间内），兜底项 0。**修掉一个实测出来的设计错误**：固定 2GB 系统余量会把「剩 1GB、需下 60MB」判成不足，改为自适应 `max(200MB, min(2GB, 剩余×10%))`。查不到剩余空间一律拒绝。超额给三档建议。27 例单测（注入磁盘替身），全量 **1566 passed / 6 skipped / 0 failed** |
| 2026-12-03 | R3-3 批量编排实现 | 新增 `downloadkit/batch_download.py`。**重点解决计划提示的目录变更风险**：`legacy_lookup()` 在入队前把旧扁平目录里已有的文件认领进索引，避免改布局导致整批重下；先验证 `expected_basename()` 与 `douyin.py:build_download_base` **逐字节一致**（8 组边界用例），再测真实盘 51 个文件 **认领 51/51、虚构作品零误命中**。编排顺序：去重→认领→裁剪→上限→容量预检。修掉一处语义混淆（`skip_existing=False` 时 done 该进来、但 downloading/pending 仍须挡住，两处判断原先不一致）。`BatchResult` 含 `reconcile()` 对账、清单支持 JSONL/CSV。32 例单测，全量 **1628 passed / 6 skipped / 0 failed** |
| 2026-12-03 | R3-3 执行器与真实接线 | 新增 `batch_runner.py`（批次执行）+ `batch_adapter.py`（接真实下载链）。**暂停/取消传播**：批次标志挡后续 + 转发给正在跑的子任务，两者都做才不会「点了暂停还在下」；用 FakeQueue 测住转发确实发生。**统计口径重写**：初版绕，`reconcile` 必然对不平，改为恒等式 `total == done+failed+skipped+cancelled` 并自检。**作者目录安全**：`safe_author_dir()` 实测 12 组恶意输入（`../../etc`、`C:\Windows`、超长、尾部点）全部挡住。**每次按 aweme_id 重新解析**，不复用缓存地址（5–15 秒过期）。端到端实测：采集 24 → 待下 23 + 认领旧文件 1 → 成功 23/跳过 1/失败 0 对账 PASS → 第二次 plan 0 个待下。19+23 例单测，全量 **1670 passed / 6 skipped / 0 failed** |
| 2026-12-03 | R2-7 弹层(modal)识别修复（上轮中断后续） | 上轮窗口在攻「图文(note)弹层预览为空」时被限流中断，工作树留了 `content.js` 未提交改动 + 新一轮 probe。本轮继续：① 两轮 DOM 取证钉死判据——**图文弹层首 `<video>` 是 BGM mp3**（`ies-music` src，ready=4）且容器内多张大图（5+），视频弹层首 video 是当前作品真实视频流（blob:）且大图≤2；② 修 `detectModalKind`（BGM+大图→note，真实视频流→video）；③ 修 `extractWorkDomTitle`（作用域收进弹层容器，避免取背景卡标题）+ 剥离「展开」后缀；④ 修 modal URL 写死 `/video/` 的 bug（图文错下成视频）；⑤ `refreshModalMeta` 定义但从未接线 → 接入 2s 定时器 + 首帧 3s 延迟校正。验证：note 弹层 kind=note/标题「say： 海~」/URL 指向 `/note/` ✅；视频弹层分段回归绿 ✅；覆盖验证 5/5（视频页 hover 识别/预览切换/下载 B 防错下/首页 hover 回归）✅ |
| 2026-12-03 | R2-7b 弹层真下载闭环 + 判据修正（R2-7 收尾） | ① 写 `modal_download_probe.py` 把弹层预览→真下载链路打通：**M1 视频弹层 kind=video 任务 done，产物 `videos/奶龙….mp4` 11.2MB 真实存在**；**M2 图文弹层 kind=note 任务 done，产物 `images/🐡 say： “海~”….webp` 229KB 真实存在**（服务端 `/note/` 走 resolve_note 轮播取图，端到端可用）。② **回归暴露初版判据 bug**：视频弹层首帧 video 未 ready 时被旧「大图>0→note」兜底误判成 note、URL 打错 `/note/`；改为**首 video src 性质为主判据**（blob/真实流→video，ies-music/.mp3→note），大图只在无视频时兜底（≥2 才判 note），**拿不准返回 null** 由 refreshModalMeta 下轮补判。③ 修 probe 挖产物路径（服务端放顶层 `paths` 而非 summary）。修正后 M1/M2 复验全对 + 整体覆盖 5/5 绿；`verify_modal_prod.py` 从服务端拉原始路径核对产物存在性（全角引号文件名用命令行硬编码会丢字，必须走服务端原始 JSON） |
| 2026-12-03 | R2-8 预览入待下载清单（购物车模式，用户拍板） | 交互从「单预览+单下载」升级为**攒批下载**：background 新增 `dlkQueue`（按 `awemeId` 去重、上限 50）+ `queueAdd/Remove/Clear/List/DownloadAll`；popup 新增「加入待下载」按钮 + 待下载清单区（标题/类型徽标/移除/清空/全部下载），入列后按钮置灰「已在清单 ✓」，全部下载提交后自动轮询任务列表到终态。`queue_flow_probe.py` 全链路验证绿：真实 hover 卡A/卡B 入列、重复加 A 去重（清单仍 2 条）、note 跨 kind 入列（清单 3 条）、`queueDownloadAll` 3 任务全 done、产物核对（蛋仔派对 mp4 55.8MB / 雪糕末日 mp4 194MB / say 海~ webp 229KB 真实落盘）✅ |
| 2026-12-03 | R2-9 清单项下载状态标注（优化轮） | 清单每项按 URL 对照任务表显示 `未下载`/`下载中`/`已下过 ✓`/`下载失败` 四态彩色徽标；初始化先读任务表再渲染、任务变化实时刷新；「全部下载」按钮按待下数变 `全部下载 (N)`，全下过则「都下过了」并禁用。`queue_status_probe.py` 前端渲染验证四态标签/按钮计数/全下禁用全绿 |
| 2026-12-03 | R2-10 预览自动入列（用户反馈「还是只显示一个」） | 交互从「手动点加入」改为**悬停即攒**：background 在 pageState 上报时调 `queueAutoAdd`（按 awemeId 去重、不改 addedAt 防 2s 反复重排），popup 没开也在后台攒；popup 收到 tabStateChanged 且预览 id 变化时实时刷新清单，「加入待下载」按钮改为只读提示「✓ 已自动加入清单」，清单标题改「预览清单（悬停自动加入）」。`queue_auto_probe.py` 真机连续悬停三张推荐卡 → 清单自动攒到 3 条（全程未开 popup）✅ |
| 2026-12-03 | R2-11 悬停停留确认防误触（用户反馈「有点容易误触」） | 悬停作品改 3 秒停留才入列：`reason=preview` 启动计时、划到别的作品取消重来；content 加 `mouseout`→`hoverleave` 取消计时（不清 lastPreview），tick 广播不入列；单作品页/弹层打开直接入列不等。文案改「停留3秒自动加入」、版本升 v0.1.2。`dwell_probe.py` 真机：快速划过清单为空、停 3.5 秒才入列、再停另一张也入列 ✅ |
| 2026-12-04 | R2-12 悬停入列稳定性修复（用户反馈「有时停很久加不上」） | 根因：`mouseout`/`elementFromPoint` 在抖音浮层动画下抖动误判「划走」。改为矩形坐标判定——content 记卡片屏幕矩形、鼠标物理坐标在矩形内停够 3 秒才发 `hoverdwell` 入列；删 background 旧计时逻辑、判定收口到 content；popup 收到 hoverdwell 实时刷新。新图标落地、版本升 v0.1.3。`dwell_stability_probe.py` 连续悬停 4 张视口内卡（带微动）全入列无漏加 ✅ |
