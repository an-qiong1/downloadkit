# DownloadKit 架构文档

## 概述

DownloadKit 是一个多平台资源下载工具，采用前后端分离架构，支持音乐、视频、实况照片等多种资源的下载。

## 系统架构

```
┌─────────────────────────────────────────────────────────────┐
│                      用户界面层                              │
├─────────────────────────────────────────────────────────────┤
│  Web UI (index.html + CSS + JS模块)                         │
│  CLI (cli/ 包)                                              │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                      服务层                                  │
├─────────────────────────────────────────────────────────────┤
│  FastAPI后端 (server.py)                                    │
│  ├── 音乐API                                                │
│  ├── 视频API                                                │
│  ├── 文件管理API                                            │
│  └── 下载队列API                                            │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                      业务逻辑层                              │
├─────────────────────────────────────────────────────────────┤
│  searcher.py (聚合搜索)                                     │
│  downloader.py (下载引擎)                                   │
│  playlist.py (歌单解析)                                     │
│  download_queue.py (下载队列)                               │
│  history.py (下载历史)                                      │
│  motion_photo.py (实况照片)                                 │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                      平台适配层                              │
├─────────────────────────────────────────────────────────────┤
│  platforms/                                                 │
│  ├── base.py (抽象基类)                                     │
│  ├── matching.py (共享匹配原语：分级候选判定)               │
│  ├── netease.py (网易云音乐)                                │
│  ├── qqmusic.py (QQ音乐)                                   │
│  ├── kuwo.py (酷我下载源) / kuwo_platform.py (搜索适配)      │
│  ├── kugou.py (酷狗下载源)                                  │
│  ├── soda.py (汽水下载源) / soda_platform.py (搜索适配)      │
│  └── gequbao.py (歌曲宝下载源)                              │
│                                                             │
│  视频平台:                                                  │
│  ├── douyin.py (抖音)                                       │
│  ├── bilibili.py (B站)                                     │
│  ├── youtube.py (YouTube)                                  │
│  ├── x_video.py (X / Twitter)                              │
│  ├── ytdlp_auth.py (yt-dlp 代理/Cookie 公共选项)            │
│  └── xiaohongshu.py (小红书)                               │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│                      基础设施层                              │
├─────────────────────────────────────────────────────────────┤
│  utils.py (工具函数)                                        │
│  logger.py (日志管理)                                       │
│  file_manager.py (文件安全)                                 │
│  proxy.py (代理配置)                                        │
│  browser_cookie.py (浏览器Cookie)                           │
│  exceptions.py (自定义异常)                                 │
└─────────────────────────────────────────────────────────────┘
```

## 模块职责

### 用户界面层

#### Web UI
- **index.html**: 主页面结构（237行）
- **css/main.css**: 样式定义（1438行）
- **js/**: JavaScript模块
  - `utils.js`: 工具函数（$, $$, api, toast等）
  - `music.js`: 音乐搜索/下载模块
  - `resource.js`: 资源解析模块
  - `files.js`: 文件管理模块
  - `queue.js`: 下载队列模块
  - `app.js**: 初始化和侧边栏

#### CLI
- `cli/` 包（`python -m downloadkit.cli` 或 `downloadkit.cli` 导入，API 不变）：命令行入口（click + rich）
  - `_core.py`：`main` 命令组与共享依赖；`__init__.py` 把包级属性读写转发到实际实现模块
  - 其余按命令域拆成 `_music` / `_video` / `_douyin` / `_queue` / `_subscribe` / `_files` / `_sniff` / `_bookmarks` / `_settings` / `_collections` / `_history` / `_render` 子模块
  - `search` / `playlist` / `download` / `douyin`：音乐与视频下载
  - `parse` / `video`：视频平台解析 + 下载（抽共享层 `video_service.py`）
  - `queue …`：队列管理（走 HTTP，服务在跑）
  - `subscribe …`：订阅管理（走 HTTP，服务在跑）
  - `files …`：文件管理（走 HTTP，服务在跑）
  - `sniff <url>`：真实浏览器深度资源嗅探（L2）
  - `bookmarks import <文件>`：批量导入书签 HTML 并解析出链接
  - `settings get/set/proxy-test`：设置读取、写入、代理连通性测试（走 HTTP）
  - `collections …`：收藏歌单 CRUD（走 HTTP，服务端缓存在 `~/.downloadkit/collections.db`）

### 服务层

#### FastAPI后端 (server.py)
- 提供RESTful API
- 处理前端请求
- 管理下载任务

### 业务逻辑层

#### searcher.py
- 聚合多个平台的搜索结果
- 按平台优先级和匹配度排序

#### downloader.py
- 下载引擎
- 支持同源断点续传（换源重下；队列为内存态，重启需重新添加）
- 六级回退策略（VIP 直链另计）

#### playlist.py
- 歌单链接解析
- 支持网易云/QQ音乐

#### download_queue.py
- 下载队列管理
- 并发控制
- 暂停/恢复/取消

#### history.py
- SQLite 持久化存储下载记录
- `DownloadHistory` 模块提供 `get_records` / `search_records` / `delete_record` / `clear_history` / `get_total_count` 等读写能力
- HTTP 层（`server.py`）已暴露 5 个 `/api/history/*` 读取端点（v0.6.0 起），前端有历史 UI，CLI 有 `history list/count/rm` 命令

#### motion_photo.py
- Google Motion Photo生成
- Apple Live Photo转换

### 平台适配层

#### 音乐平台
- `base.py`: 抽象基类定义
- `matching.py`: **共享匹配原语**（2026-10-24 新增）。四个下载源共用的
  标题归一化、版本标记识别、歌手校验，以及「分级候选」判定
  （TIER_EXACT / TIER_TITLE / TIER_ARTIST / TIER_LOOSE）。
  各源在自己的模块里实现"怎么取候选"，判定规则统一放这里，
  避免四份 `_find_xxx_strict` 各自漂移。
- `netease.py`: 网易云音乐API
- `qqmusic.py`: QQ音乐API
- `kuwo.py` / `kuwo_platform.py`: 酷我下载源 / 搜索层适配
- `kugou.py`: 酷狗下载源
- `soda.py` / `soda_platform.py`: 汽水下载源 / 搜索层适配
  （汽水的直链是分段试听，分享页带 `previewStart/previewEnd` 与整曲
  `duration`，两者都要透传给下载层做试听判定）
- `gequbao.py`: 歌曲宝下载源

> 2026-10-19 起 `itzo.py`（域名下线）与 `migu.py`（接口返回 HTML）
> 已从下载链移除；2026-10-24 实测咪咕搜索接口虽恢复 200，但
> `songData` 为空（10 种 channel 全试），暂不接回。

#### 视频平台
- `douyin.py`: 抖音解析（1180行）
  - 官方API解析
  - 第三方API解析
  - 浏览器解析（Playwright）
- `bilibili.py`: B站解析
  - DASH格式分离
  - FFmpeg合并
- `youtube.py`: YouTube解析（基于yt-dlp，支持 `cookie.youtube_path`）
- `x_video.py`: X（Twitter）帖子视频解析下载（基于yt-dlp，支持 `cookie.x_path`）
- `ytdlp_auth.py`: yt-dlp 公共鉴权（按平台代理 + Cookie 文件转换 + 中文报错）
- `xiaohongshu.py`: 小红书解析

### 基础设施层

#### utils.py
- `sanitize_filename()`: 文件名清理
- `get_download_dir()`: 获取下载目录
- `download_file()`: 通用下载函数
- `check_download_status()`: 检查暂停/取消状态

#### logger.py
- 统一日志配置
- 控制台/文件输出

#### file_manager.py
- 路径安全验证
- 防止路径遍历攻击

#### proxy.py
- 代理配置检测
- 环境变量/系统代理

#### browser_cookie.py
- 浏览器Cookie获取
- 支持Chrome/Firefox/Edge

#### exceptions.py
- `PauseException`: 暂停异常
- `CancelException`: 取消异常

## 数据流

### 音乐下载流程
```
用户输入 → searcher.py搜索 → 选择歌曲 → downloader.py下载
                                          ↓
                                  platforms/*获取URL
                                          ↓
                                  utils.download_file()
                                          ↓
                                  保存到downloads/music/
```

### 视频下载流程
```
用户输入链接 → 平台检测 → 对应平台解析 → 获取下载URL
                                          ↓
                                  utils.download_file()
                                          ↓
                                  保存到downloads/videos/
```

## 安全设计

### 路径安全
- 所有文件接口经过`file_manager.py`验证
- 防止`../`、`%2e%2e`等路径遍历攻击
- 限制文件操作在下载目录内

### CORS配置
- 默认只允许本地访问
- 防止跨域请求

### 异常处理
- 自定义异常类型
- 统一错误处理

## 测试策略

### 单元测试
- 路径安全测试（34个）
- 下载队列测试（12个）
- 搜索模块测试（6个）
- 歌单解析测试（7个）
- 下载模块测试（5个）

### 测试命令
```bash
# 运行所有测试
pytest -q

# 运行特定测试
pytest tests/test_boundary.py -v
```

## 依赖管理

### 核心依赖
- httpx: HTTP客户端
- fastapi: Web框架
- uvicorn: ASGI服务器
- pydantic: 数据验证
- click: CLI框架
- rich: 终端美化

### 可选依赖
- media: Pillow, moviepy（实况照片）
- browser: playwright（浏览器解析）
- douyin: biliup（抖音签名）
- dev: pytest, pytest-asyncio, pytest-httpx

## 部署

### 两套部署方案

项目只有**两套部署形态**，共用同一份代码：

| 方案 | 入口 | 前端 | 后端 | 依赖声明 |
|---|---|---|---|---|
| **Windows 桌面版（主线）** | `run.py` / `start.bat` | `downloadkit/static/`（手写 HTML/JS） | `server.py` → `downloadkit/routes/`（19 个域模块、132 条路由；server.py 约 640 行） | `pyproject.toml`（下限约束） |
| **单容器 Docker** | `docker-compose.yml` → `Dockerfile` | 同上 | 同上 | 同上 |

历史上的 NAS 多容器版（`backend/` FastAPI+Celery+Redis / `frontend/` React+AntD，原 media-fetch 项目）
已于 **2026-12-09** 整栈删除——它长期落后主线、测试覆盖为 0，改动要两边同步，维护成本大于收益。
需要追溯时看 Git 历史（合并点 `2106062`，2026-07-12）与 `archive/rejected/`。

### 开发环境
```bash
pip install -e ".[dev]"
python run.py
```

### 生产环境
```bash
pip install -e .
python run.py --host 0.0.0.0 --port 8765
```

## 扩展指南

### 添加新平台
1. 在`downloadkit/platforms/`创建新文件
2. 实现`BasePlatform`接口
3. 在`downloadkit/platforms/__init__.py`注册
4. 在`server.py`添加路由

### 添加新功能
1. 在`downloadkit/`创建新模块
2. 在`server.py`添加API端点
3. 在前端添加UI组件
4. 编写测试用例
