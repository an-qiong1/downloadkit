# 方案 A：pywebview「去 Web 味」微调计划

> 目标：在不换架构、不学新语言前提下，让 DownloadKit 桌面版体感更接近原生 Windows 软件。
> 预计工时：8–12 小时（分 4 个独立小任务，可逐个验收）

---

## 任务清单（按 ROI 排序）

### T1. 端口复用 + 僵尸进程兜底清理（立竿见影，解决「端口关不掉」）
- [x] `find_available_port()` 加 `SO_REUSEADDR`（实际：uvicorn `bind_socket` 已固定 `setsockopt(SO_REUSEADDR)`，run.py 加注释说明，未改此函数）
- [x] `uvicorn.Config` 传 `socket_options=[(SOL_SOCKET, SO_REUSEADDR, 1)]`（uvicorn 0.54 的 Config 没有 `socket_options` 参数，`bind_socket` 已内置 SO_REUSEADDR）
- [x] 新增 `_force_kill_port(port)` 用 `psutil` 杀掉同名进程占用的监听端口（只杀 DownloadKit*.exe / python run.py，其他程序不动）
- [x] `pyproject.toml` desktop extra 加 `psutil>=5.9`
- [x] 验收：强杀进程后再启动，端口秒复用，无「Address already in use」（2027-01-01 用户真机验收通过）

### T2. 托盘菜单加「彻底退出」，明确区分「隐藏」与「退出」
- [x] `_start_tray()` 的 `pystray.Menu` 新增 `MenuItem("彻底退出", _quit)`（把原「退出」改名为「彻底退出」，不重复放两项）
- [x] `_quit()` 已有 `really_quit=True + window.destroy()`，复用即可
- [x] `_on_closing()` 逻辑不变：托盘模式下关闭=隐藏；用户想退出必须点托盘「彻底退出」
- [x] 验收：托盘图标右键菜单有「彻底退出」，点击后进程彻底消失、端口释放（2027-01-01 用户真机验收通过）

### T3. 前端「去 Web 味」三件套
- [x] **系统字体栈**：`css/main.css` 根变量 `--font-sys` 强制 `Microsoft YaHei UI` / `Segoe UI` / `system-ui`（实际改的是 `--font`：Segoe UI → Microsoft YaHei UI → system-ui）
- [x] **禁用默认右键菜单**：`document.addEventListener('contextmenu', e => e.preventDefault())`，输入框/歌词区 `stopPropagation()` 放行原生菜单（只在桌面壳生效；输入框/textarea/contenteditable/`[data-native-menu]` 放行；当前没有歌词区）
- [x] **（已回退）无边框 + 自定义标题栏**：
  - 原实现：`run.py` `create_window(frameless=True, easy_drag=False)` + 标题栏 `.pywebview-drag-region` + `_apply_frameless_resize` Win32 子类化；`index.html` 自定义标题栏三按钮；`pywebview.api` 注入 `_WindowApi`
  - **2026-12-31 回退（0.9.3）**：WebView2 铺满客户区，winforms `frameless=True` 下无法拖边缩放（顶层收不到边缘 `WM_NCHITTEST`），且标题栏按钮 hover 布局塌陷 → 已删 `_WindowApi` / `_apply_frameless_resize` / `.dk-titlebar`，恢复系统原生标题栏；系统字体与桌面壳禁默认右键两件保留
- [x] 验收：字体像系统原生、右键不再出网页菜单、窗口可拖拽/最大化/最小化/关闭沿用系统原生（2027-01-01 用户真机验收通过）

### T4. 启动加速
- [x] `pyproject.toml` desktop extra 加 `httptools>=0.6`
- [x] `uvicorn.Config(http="httptools", loop="asyncio", lifespan="on")`（没装 httptools 时回落 `auto`；另把监听轮询间隔 0.2s 改 0.05s）
- [x] `webview.WebView.preload()` 在 `webview.start()` 前调用（预热 WebView2 进程）（本机 pywebview 6.2.1 没有 preload API，做成有则调用、无则跳过并记日志）
- [x] 验收：冷启动从 ~3s 降到 ~1.5s（主观体感「点击即开」）（2027-01-01 用户真机验收通过）

---

## 依赖变更汇总

```toml
# pyproject.toml [project.optional-dependencies] desktop
desktop = [
    "pywebview>=5.0",
    "pystray>=0.19",
    "Pillow>=10.0",
    "psutil>=5.9",      # T1 僵尸进程清理
    "httptools>=0.6",   # T4 uvicorn 加速
]
```

---

## 文件改动范围（最小集）

| 文件 | 涉及任务 |
|---|---|
| `run.py` | T1、T2、T4（端口选取、uvicorn 配置、托盘菜单、预热） |
| `pyproject.toml` | T1、T4（新增依赖） |
| `downloadkit/static/css/main.css` | T3（字体栈） |
| `downloadkit/static/index.html` | T3（自定义标题栏结构） |
| `downloadkit/static/js/app.js` | T3（标题栏按钮绑定、右键菜单拦截） |

---

## 验收标准（Definition of Done）

1. **端口零残留**：任务管理器强杀后立即重启，无需等待 2 分钟
2. **退出可控**：托盘右键有「彻底退出」，点击后进程树干净消失
3. **视觉原生**：字体、右键菜单、标题栏、拖拽行为均与系统原生应用一致
4. **启动提速**：冷启动主观「点击即开」，日志 `webview.start()` 返回 < 1.5s

---

## 后续展望（方案 B：Tauri 重写）

若方案 A 验收后仍不满意，再评估 Tauri 迁移：
- 前端构建产物复用（Vite → `dist/`），仅后端换 Rust
- 平台适配层两条路：① 核心算法移植 Rust crate ② `sidecar` 打包 Python 子进程 JSON-RPC 通信
- 预计投入：2–3 周学习期 + 40–60 小时迁移体力活
- 触发条件：方案 A 完成后，仍有「启动慢/内存占用高/无法实现某原生特性」等硬性痛点

---

## 执行顺序建议

```
T1 → T2 → T3 → T4
```
每个任务独立可跑、独立可验收，做完一个 `git commit` 推进。

---

*创建时间：2026-12-31*
*状态：代码与测试已完成（2026-12-31，T1–T4 分别提交 a6ba8d67 / b1441ad8 / 16f95f4c / 3262f912）；其中 **T3 的无边框 + 自定义标题栏已在 0.9.3 回退**（恢复系统原生标题栏，保留系统字体与禁默认右键）；其余验收项已于 2027-01-01 由用户用 0.9.7 打包版真机验收通过（端口复用、托盘「彻底退出」、系统字体/禁默认右键、冷启动体感均正常）；已纳入 [DEVELOPMENT-INDEX.md](../DEVELOPMENT-INDEX.md) §4*