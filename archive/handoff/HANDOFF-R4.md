> 归档状态：已完成的交接文档；其中工程红线/坑已提炼进根目录 DEVELOPMENT-INDEX.md（2026-12-06 整理），现行入口见 [DEVELOPMENT-INDEX.md](../../DEVELOPMENT-INDEX.md)。

# 交接文档：DownloadKit 抖音插件与音乐主线（R0–R3 完成，下一步 R4）

> 交接时间：2026-12-03
> 仓库：`C:\我的仓库\工作空间\项目\downloadkit`

---

## 一、一句话状态

**R0（技术验证）、R3（批量下载服务端）已完成并全部实测通过；下一步做 R4 的 `POST /api/agent/download`，把已有链路暴露成 HTTP 接口。**

---

## 二、环境事实（开新窗口先核对这些）

| 项 | 值 |
|---|---|
| 分支 / HEAD | `master` @ `39db75de` |
| 工作区 | **干净**（0 改动 / 0 未跟踪） |
| 全量测试 | **1670 passed / 6 skipped / 0 failed**（约 85 秒） |
| Python | `.venv/Scripts/python.exe`（不是系统 python） |
| 计划文件 | [`PLAN-抖音插件与音乐主线.md`](../PLAN-抖音插件与音乐主线.md) v1.2 |
| 抖音登录态 | 有效（`sessionid`/`sid_tt`/`uid_tt` 齐全，81 个抖音 cookie） |
| 浏览器 profile | `%LOCALAPPDATA%\DownloadKit\browser_profile` |
| 服务状态 | 未运行（跑真机实验前必须确认，否则两个 Playwright 抢同一 profile） |

**跑真机实验前必查**：
```bash
tasklist | grep -i downloadkit   # 应为空
```

---

## 三、本轮完成的东西（全部实测过，不是纸上设计）

### 3.1 新增 6 个模块

| 模块 | 行数 | 职责 |
|---|---|---|
| [`creator_collector.py`](../downloadkit/creator_collector.py) | 548 | 作者作品采集（route 拦截） |
| [`work_index.py`](../downloadkit/work_index.py) | 423 | 全局去重索引（SQLite） |
| [`capacity_check.py`](../downloadkit/capacity_check.py) | 389 | 批量前容量预检 |
| [`batch_download.py`](../downloadkit/batch_download.py) | 413 | 批量编排（去重/认领/裁剪/预检） |
| [`batch_runner.py`](../downloadkit/batch_runner.py) | 324 | 批量执行（占位/下载/汇总） |
| [`batch_adapter.py`](../downloadkit/batch_adapter.py) | 147 | 接真实下载链 + 作者目录安全 |

### 3.2 新增 159 个测试

`test_creator_collector`(28) `test_work_index`(30) `test_capacity_check`(27)
`test_batch_download`(32) `test_batch_runner`(19) `test_batch_adapter`(23)

### 3.3 R0-2 七轮实验的核心结论（**这是本主线最关键的技术事实**）

写在 [`scripts/probe/R0-2-实验报告.md`](../scripts/probe/R0-2-实验报告.md)。

**结论：抖音签名体系已换代，不能主动驱动分页。**

| 能做的 | 做不到的 |
|---|---|
| 页面上下文里接口返回真 JSON（`aweme_list`/`has_more`/`max_cursor`） | 改 `max_cursor` 翻页 → `403 Sign Invalid` |
| 不滚动时首屏自动加载 1–2 页 | 自己调 `frontierSign` 签名 → 参数名对不上 |
| `page.route` 拦截页面自己的请求拿到完整数据 | 找 `a_bogus` 生成入口 → 新 secsdk 无对外接口 |

**采用方案 A**（用户已拍板）：route 拦截页面自身请求收数，滚动只作「触发页面发请求」的驱动器，完整性判据是 `has_more=0` 而非滚动次数。

**已实测数据**：样本作者 24 个作品，不滚动拿到 24/24，与主页显示「作品 24」一致。

### 3.4 端到端已跑通

```
采集 24 个 → plan 待下 23 + 认领旧文件 1 → 执行成功 23/跳过 1/失败 0（对账 PASS）
→ 第二次 plan：0 个待下（不会重下）
```

---

## 四、下一步任务：R4 统一接口（用户已选 A）

### 4.1 要做的事

在 `server.py` 加三个路由（按 R4-1 计划）：

```python
POST /api/agent/download              # 自动识别单作品/作者主页/歌曲/歌单
GET  /api/agent/tasks/{task_id}       # 进度与最终结果
POST /api/agent/tasks/{task_id}/cancel
```

**请求体**（计划规定）：
```json
{
  "input": "链接或抖音分享文本",
  "kind": "auto",
  "options": {"skip_existing": true, "place_music": false}
}
```

### 4.2 现成的东西可以直接用（不要重写）

**输入识别**（`downloadkit/douyin_browser.py`）：
- `extract_sec_uid(url)` — 取作者 ID
- `extract_aweme_id(url_or_text)` — 取作品 ID，**能吃整段分享文案**
- `parse_creator_url(url, browser=None)` — 任意抖音链接 → sec_uid，自动处理短链
- `parse_video_url(url_or_text, browser=None)` — 任意链接/分享文案 → aweme_id，自动处理短链

**下载链路**：
- 单作品：`video_service.parse_url()` + `video_service.download_parsed()`
- 作者批量：`CreatorCollector` → `plan_batch()` → `BatchRunner.run(make_download_one(...))`

**结果契约**：`BatchResult` 已对齐 PLAN 2.3，含 `reconcile()` 对账与 `write_manifest()`

### 4.3 实施要点（踩过的坑，别再踩）

1. **`server.py` 有 79 个路由、3287 行**，改动要小，业务逻辑放独立模块，路由只做分发。这与计划 1.2 的要求一致。

2. **任务状态要持久化**。现有 `_downloads` 是纯内存字典，服务重启就丢。计划 R2-2 明确要求「任务状态持久化：单作品任务随服务重启后仍可查询」。要么落盘，要么明确记录这个限制。

3. **批量任务必须能暂停/取消**。`BatchRunner` 已有 `pause()`/`resume()`/`cancel()`，但要**把 runner 实例存起来**才能从 API 调到。

4. **`input` 是分享文案不是纯链接**。真实分享文本长这样：
   ```
   7.66 eod:/ 12/12 j@C.Uy :8pm 在华强北买游戏机… https://v.douyin.com/tv07a9Sl1Gk/
   ```
   直接喂 `parse_video_url()`，不要自己写正则抠链接。

5. **AI 结果不要塞全部路径**。PLAN 2.3 明确：大批量结果写 JSONL/CSV，接口只返回汇总 + 失败明细 + 清单路径。

### 4.4 验收标准（PLAN R4-4）

- [ ] 发一个抖音作品链接 → 返回真实视频路径
- [ ] 发一个作者主页 → 返回批量统计与保存目录
- [ ] 重复发送同一链接 → 去重结果正确
- [ ] 服务先关闭再调用 → 自动启动或明确失败，**不能假报成功**

---

## 五、必须遵守的工程约定（本轮踩出来的）

### 5.1 行尾（重要，踩过两次）

仓库有 `.gitattributes`（`* text=auto eol=lf`）。**任何脚本写文件必须显式 LF**：

```python
❌ open(p, 'w', encoding='utf-8')      # Windows 会写成 CRLF
❌ Path.write_text(...)                # 同上
✅ open(p, 'w', encoding='utf-8', newline='\n')
✅ open(p, 'wb').write(text.encode('utf-8'))
```

收尾跑一次复查：
```bash
python -c "import subprocess;[print(f) for f in subprocess.run(['git','ls-files'],capture_output=True).stdout.decode().split() if not f.startswith(('_vendor/','dist/')) and open(f,'rb').read().count(b'\r\n') and not f.endswith(('.bat','.cmd','.ps1'))]"
```

### 5.2 提交纪律

- 每完成一块跑全量测试再提交
- 逐文件 `git add`，**禁止 `git add -A`**（本轮用过两次，都确认过没混入无关文件）
- 提交信息写清「为什么这么改」，不只写「改了什么」

### 5.3 Windows 特有

- **终端 GBK 打不出 emoji**，脚本 `print()` 含 emoji 会 `UnicodeEncodeError` 中断流程。要么写文件再读，要么 `desc.encode('ascii','backslashreplace')`
- **`git status` 会显示假 modified**（stat 缓存），用 `git diff --quiet`（退出码 0 = 无差异）或比对 blob hash 判断
- **SQLite 连接未释放时删 DB 会 PermissionError**，临时库留着别删

### 5.4 真机实验

- 跑前确认 DownloadKit 服务**未运行**
- 实验脚本放 `scripts/probe/`，结果 JSON 也要落盘
- **结果文件含 `msToken`/`a_bogus` 等短期凭据，入库前必须脱敏**（本轮 7 个文件已脱敏，复检零泄露）

---

## 六、计划文件怎么看

[`PLAN-抖音插件与音乐主线.md`](../PLAN-抖音插件与音乐主线.md)：

- **0.3 对「全部作品」的硬定义** — 已按 R0-2 实测修正过
- **R0-2 节** — 七轮实验结论 + 方案 A 选型理由（**读这节能理解为什么这么设计**）
- **R3 节** — 15 项已完成，每项都写了「已实现」的具体内容
- **进度记录表** — 按时间顺序记了每一块的实测数据

**R3 剩余 11 项全部是插件侧（R1 桥接后才能做）**，纯服务端已无待办。

---

## 七、风险与已知缺口

| 项 | 说明 |
|---|---|
| 老文件重下 | `history.db` 0 条记录、54 个本地文件名反解不出 aweme_id，无源可迁。首次批量时盘上老文件会被当没下过重下一次（有 `legacy_lookup` 兜住能认领的，认领不到的会重下） |
| 采集依赖登录态 | 登录过期时 `CreatorCollector` 返回 `incomplete/blocked_403`，不会谎报成功 |
| 签名体系可能再变 | 抖音若再改 secsdk，route 拦截方案仍可用（它不依赖主动签名），但请求形态变了要跟着调 |
| 未做真实下载验证 | **这是最需要先补的**：`batch_adapter` 的 `download_one` 只做了单元测试（注入替身），**从没真跑过一次完整下载**。R4 联调第一件事就是用真实作品跑一次，确认 `fetch_content` → `download_content` → 产物路径这条链在生产参数下没问题 |

---

## 八、快速上手命令

```bash
cd C:/我的仓库/工作空间/项目/downloadkit

# 全量测试（约 85 秒）
.venv/Scripts/python.exe -m pytest -q

# 只看本轮新增模块的测试（约 2 秒）
.venv/Scripts/python.exe -m pytest tests/test_batch_download.py tests/test_batch_runner.py tests/test_batch_adapter.py tests/test_work_index.py tests/test_capacity_check.py tests/test_creator_collector.py -q

# 真机采集验证（需服务未运行）
.venv/Scripts/python.exe scripts/probe/r3_collector_verify.py

# 端到端编排验证（采集→计划→执行，假下载）
.venv/Scripts/python.exe scripts/probe/r3_e2e_verify.py
```

---

## 九、给接手者的三条建议

1. **先读 `PLAN-抖音插件与音乐主线.md` 的 R0-2 节**。那里解释了为什么采集是 route 拦截而不是接口翻页——不了解会想「为什么不用 max_cursor 直接翻」，然后白试半天。

2. **R4 的接口不要重写下载逻辑**。`CreatorCollector`→`plan_batch`→`BatchRunner` 这条链已经实测通过，接口只负责：识别输入 → 选链路 → 起后台任务 → 返回 task_id。

3. **批量任务一定要保存 runner 实例**。`BatchRunner` 的 pause/cancel 是实例方法，不存起来 API 就调不到，"取消"会变成假的。
