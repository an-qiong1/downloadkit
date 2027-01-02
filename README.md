# DownloadKit

多平台资源下载工具：音乐、视频、图文一站下载，带 Web 界面 + 命令行两种用法。

> 📌 **两套版本号别搞混**：软件本体版本看 `pyproject.toml`（0.9.9），浏览器插件版本看 `extension/manifest.json`（0.5.x），两者各自独立升级；插件最新版本号以 `manifest.json` 为准。

**三套部署形态**（同一仓库，互不通用，详见 [ARCHITECTURE.md](ARCHITECTURE.md)）：

- 🪟 **Windows 桌面版（主线）**：`server.py` + 手写静态 Web UI + 打包 exe，功能最全
- 🐳 **单容器 Docker**：同一套代码，容器里跑
- 🧩 **浏览器插件（Edge/Chrome，配合桌面版）**：页面识别/悬停/批量提交，下载仍由桌面版完成，见下文「方案三」

> 👉 **只是想用，不想看代码？** 直接看 → **[新手使用说明（图文）](docs/使用说明.md)**
> 双击 exe、扫码登录、订阅创作者，全程带截图，不用装 Python、不用敲命令。

## 功能

**下载能力**

- **音乐下载**：网易云、QQ 音乐、酷狗、酷我、汽水等多源，**六级回退（VIP 直链另计）**（平台直链 → gequbao → kuwo → kugou → soda → yt-dlp 兜底；VIP 官方直链单独走，不计入六级；itzo/migu 已作死源移除），MP3 带 ID3 标签；单曲 / 搜索选曲 / 歌单批量
  > 注：QQ 音乐单曲链接暂不支持解析，请用搜索选曲；歌单/搜索正常。
- **视频下载**：抖音（无水印）、B站、YouTube、X（Twitter）、小红书，外加 generic 兜底（任意网页/直链）
- **资源解析**：`L0 直链 → L1 yt-dlp 静态解析 → L2 浏览器嗅探` 三层降级；多行输入批量解析、播放页选集展开、多流勾选、解析期 Referer 透传
- **探测能力**：书签 HTML 导入 → 批量并发探测 → 勾选批量下载，按剧名建子目录；已并入资源解析页，不再有独立 Tab
- **创作者订阅**：抖音创作者自动检查更新，水位线防重复；下载范围 `only_new / backfill_n / all`；定时双模式（间隔 / 每天时刻 + 抖动）；卡片显示上次检查状态
- **实况照片**：Google Motion Photo 生成，兼容小米/OPPO/三星等设备相册

**管理能力**

- **下载队列**：暂停/恢复/重试/取消、同源断点续传（换源重下）、进度显示、队列持久化（重启后自动恢复未完成任务，可在「设置 → 启动行为」切换为恢复为暂停状态）、一键重试全部失败、完成项点行直接打开文件
- **文件管理**：分类目录浏览、勾选删除、打开目录（全链路路径安全校验）
- **下载历史**：SQLite 持久化，搜索与清理
- **我的歌单**：收藏歌单，一键批量下载
- **自动更新**：打包版在「设置 → 关于 → 软件更新」检查新版本、下载校验后重启替换（旧版备份为 `.old`）；启动时默认延迟自动检查，可在「启动行为」关闭；源码模式仅提示/打开发布页，不改仓库文件
- **剪贴板感知**：复制抖音/B站/YouTube/小红书/网易云/QQ音乐/酷狗/汽水歌单等链接后，桌面右下角轻提示「立即下载 / 忽略」，确认后才解析；无关文本不提示、不落盘

**体验与环境**

- **抖音扫码登录**：登录态持久化，扫码只需一次；浏览器优先系统 Edge，Playwright Chromium 兜底
- **代理三态**：关闭 / 跟随系统 / 手动，可按平台覆盖（YouTube / X / B站 / 抖音 / 小红书），带测试连接
- **桌面集成**：系统托盘常驻、开机自启、关闭窗口最小化到托盘（订阅检查不中断）、托盘菜单快捷项
- **媒体工具 ffmpeg 内置**：完整版随包携带 ffmpeg/ffprobe，合并/转码开箱即用，无需额外配置
- **设置导出/导入**、解答页（FAQ + 报错对照 + 全文搜索）、窗口内一键改下载目录

## 使用方式

### 方案一：Windows 桌面（推荐）

**直接用打包版**：双击 `dist` 目录下的 `downloadkit_v<版本号>.exe`（当前为 `downloadkit_v0.9.9.exe`，无需 Python）。重新打包：

```powershell
powershell -File build\build-release.ps1
# 只出完整版：ffmpeg/ffprobe 随包内置，开箱即用
```

**从源码跑**：

```bash
git clone https://github.com/an-qiong1/downloadkit.git
cd downloadkit

# 建虚拟环境 + 装依赖（可选 extra 见下表）
python -m venv .venv
.venv\Scripts\pip install -e ".[media,browser,douyin,desktop,dev]"

# 起桌面窗口（WebView2 原生窗口 + 托盘 + 单实例；也可双击 start.bat）
python run.py

# 只想要浏览器访问、不起窗口（无 pywebview 也能跑）
python server.py
```

`python run.py` 会自动开窗口并打开 `http://127.0.0.1:8765`（端口被占会顺延到 8800 内的空闲端口）；
`python server.py` 只起 Web 后端，浏览器自己访问上面的地址即可。
装完环境可以跑一次 `检查环境.bat` 自检（Python 版本、fastapi、pywebview、playwright 内核、WebView2）。

### 方案二：单容器 Docker

同一套 `server.py` + 静态前端，自带资源限制与健康检查，下载目录 bind mount 到 `./downloads`：

```bash
docker compose up -d --build
```

访问 `http://<host>:8765`。

### 方案三：浏览器插件（Edge / Chrome，配合桌面版）

插件与桌面版各自独立升级，插件版本以 `extension/manifest.json` 为准（当前 `0.5.2`）。

**直接用打包版**：`dist\DownloadKit_Plugin_v0.5.2_portable.zip`（插件源码 + `bridge_host.exe` + 安装脚本，已排除签名私钥）。解压后双击 `install.bat`（复制插件到 `%LOCALAPPDATA%\DownloadKit\extension`、注册 native host，HKCU 无需管理员），再打开 `edge://extensions` 开启「开发人员模式」→「加载解压缩的扩展」，选择该 `extension` 目录；已装旧版且加载目录相同时直接在旧卡片点「重新加载」。重新打包：

```powershell
powershell -File build\build-plugin.ps1
```

插件默认通过 native messaging host（`com.downloadkit.bridge`，注册在 HKCU 的 Chrome / Edge `NativeMessagingHosts`）自动拉起后台服务；安装脚本会自动寻找同父目录下的便携桌面版 `DownloadKit_v*\downloadkit_v*.exe`、桌面安装版默认位置或源码根，也可以用 `-DesktopExe` 指定桌面程序。

**桌面版内置一键准备（推荐）**：新版桌面版自 v0.9.0 起内置插件素材（`extension/` + `native-host/dist/bridge_host.exe`，已排除 `key.pem` / `key_pub.*`）。打开「设置 → 浏览器插件」，点「一键准备/更新插件」会自动释放插件到 `%LOCALAPPDATA%\DownloadKit\extension`、安装 host、写 `com.downloadkit.bridge.json` 与 `launcher.json` 并注册 HKCU Chrome/Edge，同时复制插件路径、尝试打开扩展管理页并显示最后手动步骤；也可用卡片上的按钮单独复制路径、打开插件目录或打开 `edge://extensions` / `chrome://extensions`。浏览器不允许程序静默加载或重载本地 MV3 扩展，最后一步仍需在扩展管理页开启「开发人员模式」后点「加载解压缩的扩展」或「重新加载」。

### 可选依赖

```bash
pip install -e ".[media]"    # 实况照片（Pillow + moviepy）
pip install -e ".[browser]"  # 浏览器解析（playwright）
pip install -e ".[douyin]"   # 抖音签名（PyExecJS + gmssl）
pip install -e ".[desktop]"  # 桌面窗口与托盘（pywebview + pystray）
pip install -e ".[dev]"      # 测试（pytest）
```

| 功能 | 必需依赖 | 可选依赖 |
|------|----------|----------|
| 音乐下载 | ✅ | - |
| 视频解析/下载 | ✅ | `playwright`（L2 浏览器嗅探、抖音扫码登录） |
| 实况照片 | - | `Pillow`, `moviepy` |
| 桌面窗口 / 托盘 | - | `pywebview`, `pystray` |

B站视频合并需要 `ffmpeg`：打包版已内置，开箱即用；源码运行需系统 PATH 中有 ffmpeg，或用「设置 → 关于」的媒体工具兜底下载。

## CLI

入口：`downloadkit`（`pip install -e .` 后）或 `python -m downloadkit.cli`，Windows 下也可用根目录的 `music-dl.cmd`。

| `search <关键词>` | 跨平台搜歌并选曲下载，`-n` 条数、`-s 16 / 1,3 / 1-3` 非交互直选 |
| `playlist <歌单链接>` | 歌单解析 + 批量下载（QQ音乐 / 网易云） |
| `download <歌曲链接>` | 按链接直接下单曲 |
| `douyin <链接或分享文本>` | 抖音无水印下载，`-o` 输出根目录 |
| `parse <链接>` | **只解析不下载**：抖音/B站/YouTube/X/小红书/任意网页，`--json` 机器可读、`-e` 展开选集、`--referer`、`--name` |
| `video <链接>` | 解析 + 下载，`-q best/1080/720/480/360`、`-o` 输出目录、`-e` + `-n 1,3/1-5/a` 批量选集 |
| `queue …` | 队列管理（需服务在跑）：`list [all/active/done/failed]`、`pause/resume/cancel/retry <id>`、`retry-failed`、`rm <id>`、`open <id>` |
| `subscribe …` | 订阅管理（需服务在跑）：`list`、`add <sec_uid> [-n 名称]`、`rm <creator>`、`scope <creator> [all|history|digg]`、`poller on|off|set <mode>` |
| `files …` | 文件管理（需服务在跑）：`ls [目录]`、`rm <路径...>`、`open <路径>` |
| `sniff <url>` | 资源嗅探（真实浏览器深度抓取），`-t/--timeout L2 预算`、`--json` |
| `bookmarks import <文件>` | 导入浏览器书签 HTML，批量解析出全部可下载链接，`--urls` 去重一行一个管道友好、`-n/--limit` 截断 |
| `settings get [键]` | 设置管理（需服务在跑）：不跟键全量列出、跟键只回值；`set <key> <值>` 改配置；`proxy-test [代理地址] [--url 目标]` 测代理或直连通不通 |
| `collections …` | 收藏歌单管理（需服务在跑）：`list`、`show <ID> [-n 曲目数]`、`add <链接> [-n 名称]`、`rename <ID> <名>`、`rm <ID...>`、`refresh <ID...>` |

```bash
# 搜歌并直接下第 16 首
downloadkit search "晴天" -s 16

# 解析成 JSON 交给其它脚本用
downloadkit parse "https://www.bilibili.com/video/BV..." --json

# 按清晰度下载，产物落到 ./out
downloadkit video "https://youtu.be/xxx" -q 1080 -o ./out

# 展开选集，只下第 1、3 集
downloadkit video "https://www.douyin.com/video/xxx" -e -n 1,3
```

CLI 输出默认压掉 INFO 日志保证管道干净，需要细节时加 `-v`。

`queue` / `subscribe` / `files` / `sniff` / `bookmarks` / `settings` / `collections` 这些命令读写的是**正在运行的服务**（队列/订阅/收藏都在它的内存或 SQLite 里，浏览器的 cookie 更是进程内单例），所以要先起服务；地址默认 `http://127.0.0.1:8765`，换地址用全局 `--server` 或环境变量 `DOWNLOADKIT_SERVER`。

```bash
downloadkit queue list failed          # 看失败了哪些
downloadkit queue retry-failed         # 一键重试全部失败
downloadkit queue open <task_id>       # 打开产物文件并移出列表
```

## 下载原理

1. 音乐搜索走网易云 / QQ 音乐官方接口；下载按**六级回退**逐级尝试（平台直链 → gequbao → kuwo → kugou → soda → yt-dlp），VIP 官方直链另计；itzo/migu 已作死源移除
2. 视频按平台分发到 `downloadkit/video_service.py`（`detect_platform` → `parse_url` → `download_parsed`），UI 与 CLI 共用同一套逻辑
3. 通用网页走三层降级：直链识别 → yt-dlp 静态解析 → 浏览器嗅探（DrissionPage + Edge，可过 WAF）
4. 断点续传只对**同一来源 URL** 生效，换源一律重下，避免拼接出坏文件

## 项目结构

```
downloadkit/              # 核心 Python 包
├── cli/                  # CLI 入口包（click + rich；兼容 API 仍为 downloadkit.cli）
│   ├── __init__.py       #   包级兼容代理（名字转发到实际实现模块）
│   ├── _core.py          #   main 入口、共享依赖与 run_async
│   ├── _music.py / _video.py / _douyin.py / _render.py   # 音乐、视频与下载渲染
│   ├── _queue.py / _subscribe.py / _files.py / _sniff.py # 队列、订阅、文件、嗅探
│   └── _bookmarks.py / _settings.py / _collections.py / _history.py  # 其他命令域
├── video_service.py      # 视频平台分发共享层（server 与 CLI 共用）
├── searcher.py           # 聚合搜索
├── downloader.py         # 下载引擎（六级回退、同源断点续传）
├── download_queue.py     # 下载队列
├── playlist.py           # 歌单解析
├── platforms/            # 音乐平台适配（netease, qqmusic, gequbao, kuwo, kugou, soda, mda；itzo/migu 已移出回退链）
├── douyin.py / douyin_browser.py  # 抖音解析（包：API/浏览器/图文/实况）与订阅抓取
├── bilibili.py / youtube.py / x_video.py / xiaohongshu.py / generic_video.py
├── subscription.py       # 创作者订阅（水位线、下载范围）
├── subscription_service.py  # 订阅业务（预览、单查、补下、登录态隔离）
├── poller.py             # 定时检查（间隔 / 每天时刻 + 抖动 + 退避）
├── download_queue.py / queue_persistence.py  # 下载队列、失败自动补下、队列持久化
├── updater.py / ffmpeg_manager.py            # 自动更新、ffmpeg 解析与兜底
├── clipboard_monitor.py  # 剪贴板感知（复制链接后轻提示）
├── explorer.py           # 在资源管理器打开/定位（订阅页「打开作者文件夹」）
├── plugin_installer.py   # 桌面版一键准备浏览器插件 / native host
├── motion_photo.py       # 实况照片生成
├── history.py            # 下载历史（SQLite）
├── file_manager.py       # 路径安全
├── proxy.py              # 代理三态与平台覆盖
├── browser_cookie.py     # Cookie 管理
├── routes/               # FastAPI 分域路由（19 个域模块 / 132 条路由；server.py 仅保留中间件/挂载/静态兜底，约 640 行）
└── static/               # Web 前端（手写 HTML/CSS/JS，主线用）
server.py                 # Web 后端入口（FastAPI）
run.py                    # 桌面启动（WebView2 窗口 + 托盘 + 单实例）
extension/                # 浏览器插件（MV3，抖音识别/下载，v0.5.2）
native-host/              # native messaging host 源码与构建脚本
build/                    # 打包与验收脚本（build-release.ps1、build-plugin.ps1、plugin/ 安装模板、test-exe-*）
tests/                    # 测试用例（基线见 docs/测试报告/ 下最近一次报告）
docs/                     # 现行文档：使用说明、UI 规范与截图、测试报告
DEVELOPMENT-INDEX.md      # 现行开发入口（状态 / 目标与待办 / 红线 / 文档导航）
archive/                  # 历史计划/交接/报告/过程记录/探针（仅追溯，按 2026-12 等分组）
ARCHITECTURE.md           # 架构与部署形态判别
DEVELOPMENT.md            # 开发环境、加平台、发版流程
CHANGELOG.md              # 更新日志
```

## 配置

### 下载目录

默认下载根目录为 `~/Downloads/DownloadKit`，分类文件夹（`music` / `videos` / `images` / `animated`）
都收在这个总文件夹里。旧版默认值（`./downloads`、`~/Downloads`）会在启动时自动迁移：
配置值一次跳到最新默认，磁盘上已有的旧分类目录一次性搬进总文件夹（同名不覆盖，搬不动的留原地）。

修改方式：

1. **界面**：设置 → 下载目录（改总目录时，没单独自定义过的分类目录会跟着改；4 个分类目录收在「高级」折叠里）
2. **配置文件**：`~/.downloadkit/config.toml`
3. **环境变量**：`MUSIC_DL_DIR=/path/to/downloads`（Docker 场景，此时不做迁移）
4. **设置页导出/导入**：配置可备份成 JSON 再导入

### 代理设置

程序自动检测系统代理；界面里可切 `关闭 / 跟随系统 / 手动`，手动支持按平台覆盖并「测试连接」。

```bash
# 或用环境变量
export HTTP_PROXY=http://127.0.0.1:7890
export HTTPS_PROXY=http://127.0.0.1:7890
```

### Cookie 配置

部分平台（如抖音）需要登录态：

1. **推荐**：设置页 → 抖音扫码登录（登录态持久化，只需一次）
2. 或在浏览器登录后导出 Cookie（JSON），放到 `~/.downloadkit/cookies/`

## 安全特性

### 路径安全

所有文件接口都经过安全验证，防止路径遍历攻击：

- 自动检测 `../`、`%2e%2e` 等遍历模式
- 限制文件操作在下载目录内
- 阻止绝对路径访问

### CORS 配置

默认只允许本地访问：

```python
allow_origins = ["http://127.0.0.1:8765", "http://localhost:8765"]
```

如需局域网访问，请修改 `server.py` 中的 CORS 配置。

## 测试

```bash
# 全量（以 docs/测试报告/ 下最近一次带日期报告为准）
$env:PYTHONIOENCODING='utf-8'; .\.venv\Scripts\python.exe -m pytest tests -q

# 指定用例
pytest tests/test_boundary.py -v

# 覆盖率
pytest --cov=downloadkit
```

打包版验收（发版前固定跑）：

```powershell
powershell -File build\build-release.ps1   # 重打包
build\test-exe.ps1                          # API 冒烟
python build\test-exe-tray.py               # 托盘 33 项
python build\test-exe-douyin.py             # 抖音 9 项
```

## 文档索引

**唯一现行入口：[DEVELOPMENT-INDEX.md](DEVELOPMENT-INDEX.md)**（当前状态、目标与待办、常驻红线、全部文档导航都在这里；开发前先读它）。

现行必读：

| 文档 | 内容 |
|------|------|
| [DEVELOPMENT-INDEX.md](DEVELOPMENT-INDEX.md) | 开发总纲：当前状态 + 目标与待办 + 常驻红线 + 文档导航 |
| [docs/使用说明.md](docs/使用说明.md) | 新手图文教程（exe、扫码登录、订阅） |
| [docs/UI规范-2026-12-17.md](docs/UI规范-2026-12-17.md) | UI 规范（token、骨架、组件、响应式），附真机截图 |
| [docs/测试报告/](docs/测试报告/) | 历次全量测试输出，签收以最近日期为准 |
| [ARCHITECTURE.md](ARCHITECTURE.md) | 分层架构、部署形态判别、功能落差 |
| [DEVELOPMENT.md](DEVELOPMENT.md) | 环境搭建、加新平台、调试与发版 |
| [CHANGELOG.md](CHANGELOG.md) | 更新日志（最可信的现行事实来源） |
| [CONTRIBUTING.md](CONTRIBUTING.md) | CLI 退出码约定（0/1/2），非贡献流程 |

历史计划/交接/报告/过程记录/探针统一收在 [archive/](archive/)（`2026-12/`、`planning/`、`handoff/`、`reports/`、`rejected/`、`logs/`、`misc/`、`probe/`，各份仅作追溯，不作现行依据）。

## 常见问题

### Q: 启动后浏览器没有自动打开？

A: 手动访问 `http://127.0.0.1:8765`（被占用时看 `downloadkit.log` 里的实际端口）。

### Q: 下载失败怎么办？

A:
1. 检查网络连接，或在设置页试一下代理「测试连接」
2. 确认该平台是否需要登录/Cookie（抖音建议直接扫码登录）
3. 设置 → 解答页里有 FAQ 与报错对照表

### Q: 支持哪些视频平台？

A: 抖音/TikTok、B站、YouTube、X（Twitter）、小红书，以及任意网页（generic + 浏览器嗅探兜底）。

### Q: 下载的文件保存在哪里？

A: 默认在 `~/Downloads/DownloadKit`，按类型分：`music/` `videos/` `images/` `animated/`。

### Q: 如何批量下载？

A:
- 资源解析页：多行输入框，一行一条链接，回车批量解析入队（书签批量探测也在这里）
- 书签导入：导入浏览器书签 HTML，按文件夹勾选批量探测下载
- CLI：`video -e -n 1-5` 展开选集批量，或写脚本循环调用

### Q: 如何更新到最新版本？

A:
```bash
git pull
.venv\Scripts\pip install -e .
```
exe 用户重新执行 `build\build-release.ps1` 打包即可。

## 故障排除

### 编码错误

Windows 控制台如遇中文乱码/编码报错：

```powershell
$env:PYTHONIOENCODING='utf-8'
```

### 依赖安装失败

```bash
python -m pip install --upgrade pip
pip install -e . -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### FFmpeg 相关错误

打包版已内置 ffmpeg/ffprobe，正常不会出现此问题。源码运行时若报「未找到 ffmpeg」，装到系统 PATH 即可：

```bash
scoop install ffmpeg    # Windows
brew install ffmpeg     # macOS
sudo apt install ffmpeg # Ubuntu/Debian
```

若内置 ffmpeg 被手动删除，也可在「设置 → 关于 → 软件更新」旁的媒体工具入口按需下载。

## 开发指南

详细流程见 [DEVELOPMENT.md](DEVELOPMENT.md)，要点：

- **加新平台**：`downloadkit/platforms/` 新建适配器 → `platforms/__init__.py` 注册 → `server.py` 加路由 → 补测试
- **代码风格**：中文注释、PEP 8、类型提示、文档字符串
- **提交规范**：`feat:` / `fix:` / `docs:` / `test:` / `refactor:`；中文提交信息用 `git commit -F 文件` 写入，避免编码损坏

## 许可证

MIT License

## 贡献

欢迎提交 Issue 和 Pull Request！

## 更新日志

完整记录见 [CHANGELOG.md](CHANGELOG.md)（Unreleased 按日期记，最可信）。近期摘要：

### v0.9.9 (2027-01-02)

- 账号歌单详情页与收藏歌单弹窗界面适配：吸顶工具栏、歌内搜索、两行式曲目行、lucide 试听/单曲下载按钮、时长 mm:ss、正在播放高亮
- 下载链路重写：收藏歌单「下载全部」与单曲下载直连 `/api/download` 进队列（不再切面板模拟点击）；修复队列取消后单曲下载按钮永久转圈

### v0.9.8 (2027-01-01)

- 文件页新增「查找重复」：只读扫描下载目录（大小 → 首尾快速指纹 → 完整 SHA-256），按组报告内容完全相同的重复文件（可释放空间）与同名但内容不同文件；只报告不删除，支持复制报告

### v0.9.7 (2027-01-01)

- 下载歌曲自动补全元数据：修复网易云大封面（7MB）被体积上限丢弃、QQ 音乐详情接口失效、酷我/汽水无封面歌词；跨平台精确匹配（网易云/QQ，必要时 MDA 兜底）
- 歌词除内嵌 ID3 外同步生成同名 `.lrc`；文件页「已完成」新增「补全元数据」按钮，可对已有歌曲一键补齐（选中文件或扫描缺失项）

### v0.9.6 (2026-12-31)

- 修复网易云扫码登录成功后二维码不消失（前端停轮询收起二维码；后端终态清临时 PNG 且不再报 `qr_ready`；子进程提前退出兜底失败）
- 超长错配拦截补齐续传 416 分支（`_stream_download` 已下完文件也做时长校验，命中删产物并让位下一级源）
- 版本号 0.9.5 → 0.9.6，收纳 0.9.3–0.9.5 全部改动（咪咕/歌曲客音源、酷狗登录态 VIP 取流、扫码不出码修复等），重打完整版 exe/便携 zip

### v0.9.5 (2026-12-31)

- 修复酷狗/网易云「扫码登录」点击后不出二维码（前端缺定时轮询，首次查询时二维码还没生成就再也不查了）
- 修复酷狗歌单读取失败无提示；歌单接口支持概念版扫码 token 的双通道（概念版优先、标准版回落）
- 版本号 0.9.4 → 0.9.5，重打完整版 exe/便携 zip

### v0.9.4 (2026-12-31)

- 新增酷狗登录态 VIP 官方取流（`/v5/url`，标准版 + 概念版双通道，歌单原始 FileHash 优先直链）
- 修复无 ID3 头 MP3 漏打标签；修复账号歌单「下载选中」无反应（下标/键错位）与大歌单入队卡死（逐首落盘 O(n²)）
- 纳入 0.9.3 全部内容（咪咕复活、歌曲客备源、X 平台解析等），版本号 0.9.3 → 0.9.4，重打完整版 exe/便携 zip

### v0.9.3 (2026-12-31)

- 音乐源扩充：咪咕源复活（search_all.do + listen-url 带 App 头，PQ 128k 整曲）；新增歌曲客（gequke）歌曲宝同级备源（换链落酷我 CDN），下载链 7 级 → 8 级
- 视频解析支持 X（Twitter）并补齐 YouTube/X 登录态 Cookie；回退无边框标题栏为系统原生标题栏
- 软件版本号 0.9.2 → 0.9.3，重打完整版 exe/便携 zip

### v0.9.2 (2026-12-31)

- 方案 A「去 Web 味」：无边框自定义标题栏（可拖拽/最小化/最大化/关闭/边缘缩放）、系统字体栈、桌面壳禁用网页右键菜单；端口残留进程清理、托盘「彻底退出」、httptools 加速
- 移除资源管理器右键菜单（前后端 + 本机 HKCU 注册表清理）；剪贴板感知保留
- 订阅登录态分平台隔离 + 精准补跑；失败任务白名单自动补下（最多 2 次）；多源检索单源 3.8s 超时 + 故障源冷却
- 测试日志隔离（P3-3）；自动更新 300s 缓存 / 429 退避 / SHA256 重试与降级提示
- 软件版本号 0.9.1 → 0.9.2，重打完整版 exe/便携 zip 并发布 GitHub Release v0.9.2

### v0.9.1 (2026-12-21)

- 审查修复 19 个 bug（订阅基线/backfill、自动更新校验与替换、队列取消、系统右键清理、前端缓存戳等）
- M1–M4 落地：队列持久化、自动更新、剪贴板感知 + 系统右键、ffmpeg 随包内置（只发完整版）
- 浏览器插件 v0.5.2 + 一键准备；插件真机闭环验通（B站/抖音真视频）

### v0.9.0 (2026-12-08 ~ 12-16)

- 软件主界面全量 MD3 化、设置页重做；网易云 VIP 直链 320k；双平台账号歌单
- 抖音作品统一归档到作者目录；「文件」页平铺按下载时间倒序；`server.py` 拆分为 15 个域路由
- CLI 拆为包；音乐六级回退；视频/图文/实况下载与订阅检查
