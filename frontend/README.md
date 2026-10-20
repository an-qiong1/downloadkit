# frontend/ —— NAS 版前端（未运行，暂不改动）

> **状态标注（2026-10-19）**：这里是 NAS 多容器版的前端（React 18 + Ant Design 5，
> 见 `docker-compose.nas.yml` / `docker-compose.prod.yml`），配套后端是 `backend/`
> （FastAPI + Celery + Redis）。**它不在 Windows 桌面版里运行**，本次细节微调
> （设计风格、文字截断、设置精简）都改的是 `downloadkit/static/` 那套原生界面，
> 与本目录无关。保留待以后做 NAS 版时再处理。

## 与主线（Windows 版）的关系

| | Windows 桌面版（在用） | NAS 版（本目录） |
| --- | --- | --- |
| 前端 | `downloadkit/static/`（原生 HTML/CSS/JS） | `frontend/src/`（React + AntD） |
| 后端 | `server.py`（FastAPI，单文件） | `backend/app/`（FastAPI + Celery + Redis） |
| 入口 | `run.py` / `dist\downloadkit.exe` | `docker-compose.nas.yml` |
| 功能面 | 音乐 / 资源 / 影视 / 订阅 / 收藏 / 设置 | 长期落后主线 |

## 已知待办（等 NAS 版重启时再做）

功能与视觉都比主线落后一大截，真要接着做，至少要处理：

1. **设置页**：`src/pages/Settings.tsx` 只有 41 行，把值写进
   `localStorage['media_fetch_settings']` 而不是后端 —— 等于没保存。
   主线已支持 `/api/settings/get` + `/api/settings/update`（config.toml 持久化），
   这里应当接到 `backend/` 对应的配置端点上，并按主线「首屏 4 项 + 高级折叠」的
   精简结构重排。
2. **下载目录**：默认值写死成 `'D:\\Dowland\\media-fetch\\media'`（还拼错了
   Dowland），且 NAS 场景下应当是容器内路径 / 卷挂载点，不该让用户手填 Windows 路径。
3. **文字截断**：`TaskManager.tsx` 标题列只有 `ellipsis: true`，缺 hover 全文；
   主线这次统一加了 `title` 提示，React 侧同理。
4. **设计风格**：没配 `ConfigProvider` 主题 token，仍是 AntD 默认蓝；主线色盘见
   `downloadkit/static/css/main.css` 的 `:root`（Vercel 极简：#171717 主色、
   #fafafa 背景、圆角/阴影 token）。以后对齐时把主线 token 映射成 AntD token。
5. **菜单与路由**：`App.tsx` 里「下载中心」和「批量下载」是两个入口，
   主线已经把它们合进一个「资源解析」输入框（单行解析 / 多行批量），
   Sider 也没有折叠态与移动端适配。

> 动手前先确认 `backend/` 的 API 面（`/api/playlists`、`/api/downloads` 等）
> 与主线 `server.py` 的差异 —— 两边的字段名和状态枚举目前并不一致。
