# 更新日志

所有重要更改都会记录在此文件中。

格式基于 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.0.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

## [Unreleased]

## [0.9.9] - 2027-01-02

### 歌单界面适配（P0 账号歌单详情页 + P1 收藏歌单详情弹窗）

- 账号歌单详情页（P0）：头部两行化——第一行返回 + 歌单名 + 平台徽标；第二行**吸顶工具栏**（歌内搜索框 + 选本页/只选曲库缺的/清空 + 下载选中）；曲目行对齐音乐页 song-card 风格（标题/歌手·专辑两行式、复选框 hover 显隐、lucide 圆形试听按钮、时长 `mm:ss`、正在播放行高亮「· 正在播放」）；「继续加载」带进度「已显示 x / 总数」；Esc 在搜索框先清词再退页
- 收藏歌单详情弹窗（P1）：弹窗加宽 720px（`.modal-box-wide`）；曲目行复用 `ap-row` 两行式（对齐账号详情页），补 lucide 圆形**试听**与**单曲下载**按钮；超过 8 首显示歌内搜索框（title/artist/album 过滤）；开着试听条时弹窗最大高度自动收 72px 防页脚被盖
- 缓存戳 `main.css` → `20270101c`、`collections.js` / `music.js` → `20270102a`

### 下载链路修复

- **收藏歌单「下载全部」**：废弃「切到音乐页渲染卡片 + setTimeout 每 500ms 模拟点击」老链路；改为直连 `POST /api/download` 进下载队列（5 路并发提交），按钮显示「提交中 x/total」，完成后 toast「已提交 ok/total」并切到下载队列页看进度；单首提交失败计数提示可重试
- **弹窗内单曲下载**：`/api/download` 直连入队，按钮短暂打勾反馈（2 秒后还原），不切面板不劫持页面
- **音乐页单曲下载按钮**（`music.js`）：修复任务被队列取消（`cancelled`）后按钮永久转圈禁用的 bug——`updateDlBtn` 增加 cancelled 分支解锁按钮并标「已取消」、`pollDownload` 识别 cancelled 终态并 toast；未知终态增加兜底解锁

### 发版

- 版本号 `0.9.8 → 0.9.9`（pyproject / `__init__` / cli / index.html / installer.iss + settings 兜底；`installer.iss` 的 `Source` 同步指 `downloadkit_v0.9.9.exe`）
- 全量主套件 **2734 passed / 6 skipped**（148.70s）+ `test_e2e_full_flow.py` **38 passed**（109.16s）；报告 `docs/测试报告/全量测试-2027-01-02-0.9.9*.txt`
- 重打 `dist/downloadkit_v0.9.9.exe`（122.56 MB）/ `dist/DownloadKit_v0.9.9_portable.zip`（195.78 MB）/ sha256 / SHA256SUMS / BUILD_INFO（commit `5631d1ea`）；旧 0.9.8 产物归档至 `downloadkit_历史产物存档/dist_previous_0.9.8_20270102/`
- 冒烟：启动 exe 后 `/api/version` 返回 0.9.9 @ `5631d1ea`、`/health` ok、`/api/files/duplicates` 与 `/api/collections` 均 200，首页静态缓存戳为 `main.css?v=20270101c` / `music.js?v=20270102a` / `collections.js?v=20270102a`（新页面已进包）；测后已停进程并清 `dist/downloadkit.log`
- GitHub Release 暂未发布（用户要求先本地验收打包版）

## [0.9.8] - 2027-01-01

### 新增：文件页重复文件只读扫描（待办 1.4 / 优化建议 7）

- 新增 `downloadkit/duplicate_scan.py`：三层判定，尽量少读盘——① 大小唯一的文件直接跳过；② 同大小文件取「首 256KB + 尾 256KB + 文件大小」做快速指纹（sha256）过滤；③ 快速指纹命中才做完整 SHA-256 确认逐字节一致
- 另把「同名但内容不同」单独归组（常见于不同平台/音质同名文件），提示人工核对，不计入可释放空间；同名且内容完全相同的只进重复组、不重复统计
- 只读扫描：不写入、不删除、不修改任何文件，跳过 `.`/`_` 开头的目录与文件、非媒体文件
- 新增 `GET /api/files/duplicates`（`routes/files.py`，`asyncio.to_thread` 执行不堵事件循环），返回扫描数、耗时、重复组（每组文件按时间排序，最早的作「建议保留」）、同名组与汇总（组数 / 多余副本数 / 可释放字节）
- 文件页工具栏新增「查找重复」按钮（`index.html` + `files.js`）：扫描完成后弹窗展示报告，支持「复制报告」；弹窗不提供删除入口（只报告、不自动删）
- 样式 `main.css` 新增 `.dup-report-*` 弹窗（全部用主题变量与间距 token）；缓存戳 `main.css` / `files.js` → `20270101a`
- 测试：新增 `tests/test_duplicate_scan.py`（10 项：跨目录同内容、同大小不同内容、同名不同内容、同名+同内容不重复计数、非媒体/隐藏目录忽略、只读前后快照一致、空/不存在目录、路由返回报告、路由注册顺序、前端接线）；`tests/test_native_feel.py` 缓存戳断言同步
- 真实下载目录只读实测：92 个文件、14ms、未发现重复
- 主测试套件 **2734 passed / 6 skipped**（137.52s）+ `test_e2e_full_flow.py` **38 passed**（101.27s），报告 `docs/测试报告/全量测试-2027-01-01-0.9.8*.txt`
- 版本号 `0.9.7 → 0.9.8`（pyproject / `__init__` / cli / index.html / installer.iss + settings 兜底；`installer.iss` 的 `Source` 同步指 `downloadkit_v0.9.8.exe`）

### 发版：0.9.8 打包（2027-01-01）

- 重打 `dist/downloadkit_v0.9.8.exe`（122.56 MB）/ `dist/DownloadKit_v0.9.8_portable.zip`（195.78 MB）/ sha256 / SHA256SUMS / BUILD_INFO（commit `bb828125`）；旧 0.9.7 产物归档至 `downloadkit_历史产物存档/dist_previous_0.9.7_20270101/`
- 冒烟：启动 exe 后 `/api/version` 返回 0.9.8 @ `bb828125`、`/health` ok、`GET /api/files/duplicates` 返回只读报告（真实下载目录 92 文件 / 15ms / 无重复），确认 `duplicate_scan` 已收进包
- GitHub Release `v0.9.8` 已发布（5 个资产：exe / exe.sha256 / portable zip / zip.sha256 / SHA256SUMS.txt）并设为 Latest

## [0.9.7] - 2027-01-01

### 新增：下载歌曲自动补全元数据（封面 + 歌词 + .lrc）（2026-12-31）

- **封面修复**：网易云封面原图可达 7MB，超过 `tagger.py` 旧的 5MB 上限被静默丢弃 → 封面 URL 统一加 `?param=600y600`（约 250KB），体积上限放宽到 12MB，并校验图片魔数（200 的 HTML 错误页不再被塞进 APIC）
- **QQ 音乐详情接口修复**：`musicu` 的 `uinner_get_song_detail` 返回 `code=500001` 导致专辑/封面/年份全丢 → 改用可用的旧版 `fcg_play_single_song` 接口（`_parse_song_detail`）
- **跨平台补全**：`enricher.py` 以原 `SongInfo` 为底只补缺失字段（不再冲掉搜索阶段已有封面）；酷我/汽水等无详情/歌词的平台，按歌名+歌手到网易云 / QQ 音乐搜索，只接受 `pick_best(TIER_EXACT)` 完全一致的录音；仍搜不到且本机装有 MDA 时用 `match` 跨源兜底（`qq`→`qqmusic` 映射）
- **外挂歌词**：`tagger.write_tags` 除内嵌 USLT 外，在 MP3 同目录写同名 `.lrc`（播放器/车机/歌词匹配工具通用）；重打标签前清理旧 APIC/USLT，不堆叠多份
- **「已完成」页一键补全**：新增 `metadata_fill.py` 与 `POST /api/files/fill-metadata` / `GET /api/files/fill-metadata/{job_id}` 后台任务；文件页工具栏加「补全元数据」按钮（选中文件优先，未选中扫描缺失的 MP3）；封面+歌词已嵌入只缺 `.lrc` 时本地直接生成，不联网
- **测试**：新增 `tests/test_metadata_fix.py`、`tests/test_metadata_fill.py`，扩充 `tests/test_tagger.py`；平台/匹配/路由/前端基线测试通过
- 版本号 `0.9.6 → 0.9.7`（pyproject / `__init__` / cli / index.html / installer.iss + settings 兜底）

### 发版：0.9.7 打包（2027-01-01）

- 主测试套件 **2724 passed / 6 skipped**（145s）+ `test_e2e_full_flow.py` **38 passed**（103s），报告 `docs/测试报告/全量测试-2027-01-01-0.9.7*.txt`
- `build/installer/downloadkit.iss` 的 `Source` 同步指向 `downloadkit_v0.9.7.exe`（此前 AppVersion 已改 0.9.7 但 Source 仍指 0.9.6，安装包会装错 exe）
- 重打 `dist/downloadkit_v0.9.7.exe`（122.56 MB）/ `dist/DownloadKit_v0.9.7_portable.zip`（195.77 MB）/ sha256 / SHA256SUMS / BUILD_INFO（commit `df9ff021`）；旧 0.9.6 产物归档至 `downloadkit_历史产物存档/dist_previous_0.9.6_20270101/`
- 冒烟：启动 exe 后 `/api/version` 返回 0.9.7 @ `df9ff021`、`/health` ok、`POST /api/files/fill-metadata` 正常加载（200）
- GitHub Release `v0.9.7` 已发布（5 个资产：exe / exe.sha256 / portable zip / zip.sha256 / SHA256SUMS.txt）并设为 Latest

## [0.9.6] - 2026-12-31

### 发版：0.9.6 打包（2026-12-31）

- 版本号 `0.9.5 → 0.9.6`：`pyproject.toml` / `downloadkit/__init__.py` / `downloadkit/cli/_core.py` / `static/index.html` / `build/installer/downloadkit.iss` 五处同步 + `routes/settings.py` 兜底；重打 `dist/downloadkit_v0.9.6.exe` / `dist/DownloadKit_v0.9.6_portable.zip`
- 本版纳入 0.9.3–0.9.5 全部改动（音源扩充、酷狗登录态 VIP 取流、扫码登录修复等）以及下方两节网易云二维码消失修复、超长错配拦截 416 分支补齐

### 修复：网易云扫码登录成功后二维码不消失（2026-12-31）

- **前端** `static/js/netease-login.js`：轮询到 `login_running && logged_in`（判定已登录但流程未收尾）时立即 `stopPolling()` + `showQr(false)`，不等收尾事件；`refresh()` 在非运行态也 `stopPolling()` + `showQr(false)`，刷新/切页后不再残留旧码。缓存戳 → `20261231c`
- **后端** `netease_login.py`：终态（成功 / 失败 / 超时 / 取消 / 子进程提前 EOF）统一 `_clear_qr()`——置空 `qr_image` 并删除临时 PNG；`snapshot().qr_ready` 只在运行中才可能为 true，`qr_image_path()` 在终态一律返回 None（`/login/qr-image` 404）。`_run_flow` 补 EOF 兜底：子进程没发终态就退出时状态收口为 `failed`（"登录流程已中断"），不再永远停在 `waiting`/`login_running=true`
- **验证**：无头 Chromium 三场景（成功后收尾 / 已登录未收尾 / 超时）实测二维码出现 → 消失、`img src` 清空、轮询停止；`tests/test_netease_login.py` 新增 QR 清理、EOF 兜底、前端 JS 断言共 5 项

### 修复：超长错配拦截补齐续传 416 分支（2026-12-31）

- `downloader.py` `_stream_download` 的 416（服务器称"已下完"）分支此前只查试听片段、不查超长：循环/合集类超长产物会被当完整文件收下。现补 `_looks_like_overlong_async`（命中即删产物、记失败原因、让位下一级源）；同分支试听命中由 `_drop_empty_artifact`（只删 0 字节）改为真正 `unlink` + 清 `_partial_source`，避免试听片断残留
- **测试**：`tests/test_overlong_guard.py` 新增 2 项（416 超长拒收并删文件 / 416 正常时长照常接收），该文件共 7 项

## [0.9.5] - 2026-12-31

### 发版：0.9.5 修复酷狗扫码登录不出二维码（2026-12-31）

- 版本号 `0.9.4 → 0.9.5`：五处同步 + `routes/settings.py` 兜底；重打 `dist/downloadkit_v0.9.5.exe` / `DownloadKit_v0.9.5_portable.zip`

### 修复：酷狗/网易云扫码登录点「扫码登录」后二维码不出现（2026-12-31）

- **根因**：`static/js/kugou-login.js` / `netease-login.js` 只有 `pollTimer` 变量和 `stopPolling()`，**从头到尾没有 `setInterval(poll, ...)`**；点登录后只 `poll()` 一次。后端 `/login/start` 异步出码（先设备注册再取出码，1~3 秒），首次 poll 时 `qr_ready` 还是 false，之后再没查询 → 二维码永远不显示，状态也不刷新
- **修复**：两处 `startLogin` 先 `stopPolling()` 再 `pollTimer = setInterval(poll, POLL_MS)`（2000ms）后 `poll()`；`refresh()` 发现 `login_running` 同样恢复定时器（页面刷新/重进也能接上）。缓存戳 `kugou-login.js` / `netease-login.js` → `20261231a`
- **验证**：Playwright 无头 Chromium 按真实时序回放（start 立即返回 qr_ready=false，1.5s 后变 true）→ 点登录后 status 轮询 4 次、`/qr-image` 成功加载、登录框显示、按钮变「取消登录」；`node --check` 通过

### 修复：酷狗歌单识别失败无提示 + 概念版 token 歌单通道兼容（2026-12-31）

- **前端提示**：`collections.js` 账号歌单读取失败时直接显示后端原因（如「酷狗登录态失效或被风控，请重新扫码登录。」），不再只显示笼统的「读取失败」；缓存戳 → `20261231b`
- **酷狗歌单双通道**：扫码登录已改走概念版渠道（`login_appid=3116`），`get_account_playlists` / `_fetch_playlist_tracks` / `_android_post` 支持 `channel="concept"`（appid=3116 / clientver=11430 / 概念版签名盐）；`_playlist_channels()` 按账号登录渠道排顺序（概念版账号先 concept 再 standard，老账号先 standard 再 concept），命中后固定通道
- **测试**：`tests/test_kugou_login.py` mock 签名补 `channel=None`；`test_kugou_login` / `test_kugou_vip_url` / `test_downloader` / `test_engine_health` / `test_platforms` / `test_native_feel` / `test_version_sync` / `test_account_*` 共 180 passed

## [0.9.4] - 2026-12-31

### 发版：0.9.4 重新打包（2026-12-31）

- 版本号 `0.9.3 → 0.9.4`：`pyproject.toml` / `downloadkit/__init__.py` / `downloadkit/cli/_core.py` / `static/index.html` / `build/installer/downloadkit.iss` 五处同步，`routes/settings.py` 兜底常量同步；`tests/test_version_sync.py` 守护
- 重新打包 `build/build-release.ps1`：产出 `dist/downloadkit_v0.9.4.exe`、`dist/DownloadKit_v0.9.4_portable.zip`、`.sha256`、`SHA256SUMS.txt`、`BUILD_INFO.json`
- 本版把另一窗口的未发版改动正式纳入：**酷狗登录态 VIP 取流通道**、**ID3 漏打标签修复**、**账号歌单「下载选中」无反应修复**，以及 0.9.3 的音乐源扩充与 X 平台解析等全部内容

### 新增：酷狗登录态 VIP 官方取流（2026-12-31）

- **`platforms/kugou.py` 新增 `/v5/url` 登录态通道**：匿名接口（trackercdn / getSongInfo）对 VIP/付费曲返回 `status=2`，改为带登录态 token/userid 走 `gateway.kugou.com/v5/url`（标准版 appid=1005 与概念版 `busi_type=concept` 两条通道都试，按 `login_appid` 决定先后；概念版 token 不通用标准版参数，免费曲走标准版、概念版 VIP 曲走概念版）；签名 3080 = `md5(salt + sorted k=v + salt)`，key = `md5(hash + KEY_SALT + appid + mid + userid)`；音质按 320 → 128 回落
- **`search_and_get_url` 支持 `song_hash`**：歌单里给了原始 FileHash 时先用它走 VIP 直链（原唱正品比搜索匹配更准），失败再回落搜索 + 匿名链
- **测试**：新增 `tests/test_kugou_vip_url.py`

### 修复：ID3 漏打标签 + 账号歌单「下载选中」无反应（2026-12-31）

- **`tagger.py` 无 ID3 头 MP3 写标签失败**：`MP3(path, ID3=ID3)` 对裸 MP3 不抛异常而是 `tags=None`，只在异常分支 `add_tags()` 会让写帧时 `AttributeError`（6 首漏打标签的根因）；改为 `if audio.tags is None: audio.add_tags()`；新增 `tests/test_tagger.py`
- **`static/js/collections.js`「下载选中」静默无反应**：`missing_indices` 是下标数组而选中集合存的是 `selKey(s, i)`，原代码把下标直接塞进 Set 导致 `syncChecks` 全不勾、`downloadSelected` 筛不出曲目；改为按 `acct.songs[i]` 转成 selKey 再加入，筛空时给出中文提示不再静默 return
- **`routes/account.py` 大歌单入队卡死**：逐首入队时传 `persist=False`，循环后统一 `download_queue.persist_now()`，避免每加一首全量重写状态文件（O(n²) 卡事件循环，前端表现为提交后一直没反应）；清掉重复的一行局部 import
- **测试**：`tests/test_account_batch_enqueue.py` / `test_account_player.py` 补对应断言

## [0.9.3] - 2026-12-31

### 发版：0.9.3 重新打包（2026-12-31）

- 版本号 `0.9.2 → 0.9.3`：`pyproject.toml` / `downloadkit/__init__.py` / `downloadkit/cli/_core.py` / `static/index.html` / `build/installer/downloadkit.iss` 五处同步，`routes/settings.py` 兜底常量同步；`tests/test_version_sync.py` 守护
- 重新打包 `build/build-release.ps1`：产出 `dist/downloadkit_v0.9.3.exe`、`dist/DownloadKit_v0.9.3_portable.zip`、`.sha256`、`SHA256SUMS.txt`、`BUILD_INFO.json`
- 本版内容：音乐源扩充（咪咕复活 + 歌曲客备源）+ 下方 12-31 未发版改动（X 平台解析、YouTube Cookie、无边框回退、酷狗 VIP 通道等）

### 新增：音乐下载源扩充——咪咕复活 + 歌曲客备源（2026-12-31）

- **新增歌曲客源 `downloadkit/platforms/gequke.py`**：歌曲宝同级备源。流程 `GET /search?s=<kw>` 解析表格行（`/song/<id>` + 标题 + 歌手）→ `GET /song/<id>` 取 `play_id` / `mp3_type` / `appData` 后置校验 → `POST /api/music`（表单 `id=<play_id>&type=<mp3_type>`，必须带 `X-Requested-With: Http` + `X-Custom-Header: Key` + `Origin`/`Referer`，缺了 403）换酷我 CDN 直链；匹配沿用 `matching.rank_candidates` 只收 TIER_EXACT / TIER_ARTIST，候选换链失败（`code=100`）顺延下一条（最多 2 条）；aac 链由 `_ensure_mp3` 转 mp3。插在 `gequbao` 之后、`kuwo` 之前，`resolve_play_url` 同步加入
- **咪咕源复活 `downloadkit/platforms/migu.py`**：旧接口 `scr_search_tag` 已成 SPA 壳；改用 `pd.musicapp.migu.cn/MIGUM2.0/v1.0/content/search_all.do` 搜索 + `c.musicapp.migu.cn/MIGUM2.0/v2.1/content/listen-url` 取直链，必须带 App 头 `Android_migu/7.41.13` + `channel: 0146832` + `version: 7.41.13`（缺了返回 299996）。无登录态只有 PQ 档（128k mp3 整曲 3.5–5MB），HQ/SQ 回 `cannotCode=440006`（需会员）；搜索走 `matching.pick_best`（TIER_EXACT/ARTIST），保留源失效冷却。插在 `kugou` 之后、`soda` 之前，`resolve_play_url` 同步加入
- **调研结论（未接入）**：musicdl（PolyForm 非商用，不搬代码）、music-lib（AGPL）仅参考接口；第三方中转接口今日实测不可用（栖杰 Meting `type=url` 返回空体、`type=search` 返回 `[]`；海棠 `kw.php` 要求 id、`wy.php` 空、`qq.php` 超时）；2t58 403、fangpiw/gequhai 403、xmfwav 音频 CDN 不可达；汽水整曲签名（sodam）需本机装汽水客户端 + node，暂缓
- **测试**：新增 `tests/test_gequke.py`（7 项：解析/择优/后置校验/候选顺延）；`test_platforms.py` 新增咪咕择优 4 项；`test_engine_health.py` 改 `test_migu_wired_into_chain` + `test_gequke_wired_into_chain`；`tests/conftest.py` 全局 autouse 默认把 `migu_search` / `gequke_search` 置 None（防止旧用例真联网）

### 新增：视频解析支持 X（Twitter），YouTube 补齐登录态 Cookie（2026-12-31）

- **新增 X 平台解析下载**：`downloadkit/x_video.py`（基于 yt-dlp twitter extractor，支持 `x.com` / `twitter.com` 单条帖文 `/status/<id>`；progressive mp4 无需 ffmpeg 合并；多视频帖文取第一条）；`video_service.detect_platform`、`/api/video/parse`、`/api/video/download`、批量解析/下载与 CLI `parse`/`video` 全链路接入 `platform='x'`
- **域名判定防误伤**：X 平台必须按 hostname 匹配（`x.com` 是 `netflix.com` 的子串，旧式 `in` 判断会误判）；`detect_platform` 与前端 `resource.js` 的 `detectPlatform` 同步用 host 精确/子域规则
- **YouTube 鉴权硬化**：`youtube.py` 解析与下载统一走 `downloadkit/ytdlp_auth.py`（按平台代理 + `config.cookie.youtube_path` Cookie 文件）；Netscape cookies.txt 直接作 `cookiefile`，单行 `name=value`/JSON 自动转临时 Netscape 文件用后清理；「Sign in to confirm you're not a bot」等英文报错翻成中文可操作提示；`extract_video_id` 补 `live/`、`embed/`
- **X 鉴权与报错**：同样支持 `config.cookie.x_path`；帖文无视频、需登录/年龄限制等给出中文提示；代理配置新增 `x` 平台键（`config.toml [proxy].x`）
- **前端**：资源解析页输入框/平台标签支持 X；平台标签 `plat-x` 样式；设置 → 网络代理新增「X」专属代理输入（缓存戳 `resource.js` 20261231a / `settings.js` 20261231b / `main.css` 20261231d）
- **测试**：新增 `tests/test_x_platform.py`（平台识别、X 解析/下载分发、路由、yt-dlp Cookie 与报错翻译）

### 修复：回退无边框标题栏 + 登录文案统一 + 实况/订阅归档修正（2026-12-31 二修）

- **回退无边框自绘标题栏（T3 部分回退）**：`run.py` 删除 `_WindowApi` / `_apply_frameless_resize` 与 `js_api` 注入，`_build_window_kwargs` 恢复 `frameless` 默认（系统原生标题栏）；`index.html` 删除 `.dk-titlebar` 标记，`main.css` 删除 `.dk-titlebar` 样式，`app.js` 桌面壳只保留「禁默认右键菜单」。原因：WebView2 铺满客户区，顶层窗口的 `WM_NCHITTEST` 收不到边缘鼠标，无法拖边缩放；原生标题栏缩放与按钮悬停区域由系统负责。缓存戳 `main.css`/`app.js` → `20261231c`
- **登录状态统一为「已登录」**：`douyin-login.js` / `bilibili-login.js` 的 `loggedInText()` 不再拼昵称（网易云/酷狗 `detail` 为空），toast 改为「当前已登录」；缓存戳 → `20261231a`
- **实况只保留 animated**：删除 `douyin/api.py` 的 MOTIONFIX 实况静态图分支（不再往 images 多下一份）；新增 `_find_existing_other_type()` 跨分类判重：同作品已在 animated/images/videos 其它分类落过盘就直接复用，不再重复下载（防实况↔视频↔图文解析漂移多存副本）
- **类型识别防线**：`_browser.py` 的 `fetch_creator` 收集 `/note/`、`/slides/` 作品到 `CreatorInfo.note_ids`；订阅入队/持久化/恢复传递 `kind`，`_work_link` 对 note 类作品生成 `/note/` 地址；`resolve_stream` 落地页被重定向到图文/实况页时抛错，交回 `resolve_note` 判定为 IMAGE/ANIMATED
- **本机数据整理**：`Downloads/DownloadKit/王真乐` 全部并入 `阿延`（71 个文件移动，0 冲突），`王真乐` 目录删除；按实况清理 22 个 images 静态图副本、2 个 videos 误存 mp4（`douyin_7709345102305678666 2026-11-18.mp4`、`douyin_7719533745909158758 2026-12-15.mp4`）与 `images/_重复副本_20261218`；`work_index.db` 22 行路径从 `王真乐` 改为 `阿延` 并剔除已清理文件；备份在 `Downloads/DownloadKit/_backup_20261231_合并前/`
- **测试**：新增 `tests/test_type_guards.py`（9 项）；更新 `tests/test_native_feel.py` T3（回退断言）、`tests/test_douyin_naming.py`（6→5 处）；全量主套件 **2672 passed / 6 skipped**（257.9s）；重新打包 `dist/downloadkit_v0.9.2.exe`（15:58:16），headless 冒烟启动正常（`/health` ok、日志无 frameless 钩子）

## [0.9.2] - 2026-12-31

### 发版：0.9.2 重新打包并发布（2026-12-31）

- 版本号 `0.9.1 → 0.9.2`：`pyproject.toml` / `downloadkit/__init__.py` / `downloadkit/cli/_core.py` / `static/index.html` / `build/installer/downloadkit.iss`（`AppVersion` 与 `Source` 路径）五处同步；`routes/settings.py` 兜底常量改 0.9.2，`run.py` 旧版实例提示文案改为动态读 `_package_version()`；`tests/test_service_state.py` 改为对照 `pyproject.toml`，不再写死版本号
- 重新打包完整版（`build/build-release.ps1`）：产出 `dist/downloadkit_v0.9.2.exe`、`dist/DownloadKit_v0.9.2_portable.zip`、`.sha256`、`SHA256SUMS.txt` 与三处 `BUILD_INFO.json`；旧 0.9.1 产物移入历史产物存档，清掉 `dist/downloadkit.log` 残留
- 发布 GitHub Release `v0.9.2`（exe / 便携 zip / sha256 资产），自动更新 `releases/latest` 从此有货可拉
- 本版累计内容（相对 0.9.1 包）：12-27 三阶段（订阅登录态分平台隔离、失败任务自动补下、多源检索超时冷却）+ 更新限流缓存 / 校验提示，12-31 移除资源管理器右键菜单、方案 A「去 Web 味」T1–T4
- 文档对齐：DEVELOPMENT-INDEX / README / ARCHITECTURE 的版本号与路由数字（19 个域 / 132 条路由）修正

### 新增：方案 A「去 Web 味」微调 T1–T4（2026-12-31）

- **T1 端口残留清理**：`run.py` 新增 `_is_own_process()` / `_force_kill_port()`，端口被占时用 psutil 找监听 pid，只强杀 `DownloadKit*.exe` 或 `python run.py` 的残留进程（连子进程），其他程序不动；3 秒内没释放则照旧 `find_available_port` 顺延。uvicorn `bind_socket` 本身已 `setsockopt(SO_REUSEADDR)`（且 `uvicorn.Config` 无 `socket_options` 参数），未改 `find_available_port`。`pyproject.toml` desktop extra 新增 `psutil>=5.9`
- **T2 托盘「彻底退出」**：托盘菜单末项文案由「退出」改为「彻底退出」（先 `really_quit=True` 再 `window.destroy()` + `icon.stop()`，并记日志），与「关闭窗口=隐藏到托盘」明确区分；`_on_closing` 逻辑不变
- **T3 前端去 Web 味**：`main.css` 的 `--font` 改为系统字体栈（Segoe UI → Microsoft YaHei UI → system-ui，去掉未随包分发的 Inter）；`index.html` 顶部新增 `.dk-titlebar` 自定义标题栏（logo + `pywebview-drag-region` 拖拽区 + 最小化/最大化/关闭）；`app.js` 末尾新增桌面外壳 IIFE，仅 `pywebview` edgechromium 壳里加 `html.dk-desktop` 并绑定按钮（`minimize` / `toggle_maximize` / `close`，双击标题栏最大化），桌面壳内拦默认右键菜单（输入框/textarea/contenteditable/`[data-native-menu]` 放行）；`run.py` `_build_window_kwargs` 改 `frameless=True, easy_drag=False, js_api=_WindowApi`；`_apply_frameless_resize()` 用 Win32 子类化（WS_THICKFRAME + WM_NCCALCSIZE/WM_NCHITTEST）补回 frameless 下缺失的边缘缩放，最大化按显示器工作区收边；缓存戳 `main.css`/`app.js` → `20261231b`
- **T4 启动加速**：desktop extra 新增 `httptools>=0.6`；`uvicorn.Config` 加 `http=_uvicorn_http_impl()`（有 httptools 用 C 解析器，缺了回落 auto）、`loop="asyncio"`、`lifespan="on"`；监听轮询间隔 0.2s → 0.05s；`_preload_webview()` 在 `webview.start()` 前调用（本机 pywebview 6.2.1 无 preload API，有则调用、无则记日志跳过）
- **测试**：新增 `tests/test_native_feel.py`（17 项覆盖 T1–T4）；headless 冒烟确认窗口创建成功且 `frameless resize hook installed` 无报错
- **验证**：全量主套件 **2628 passed / 6 skipped**（143.28s），`test_e2e_full_flow.py` **38 passed**（111.68s）；改动的 `app.js` `node --check`、`run.py` `py_compile` 通过；报告 `docs/测试报告/全量测试-2026-12-31-方案A*.txt`。**验收项待真机复验**（标题栏视觉/拖拽/边缘缩放/托盘彻底退出/冷启动计时）

### 移除：资源管理器右键菜单（2026-12-31）

- 用户拍板整条移除（前后端 + 本机注册表），剪贴板感知与设置里的「识别剪贴板里的媒体链接」保留
- 删除 `downloadkit/shell_integration.py`（HKCU 四键读写、动作队列）；`open_in_explorer()` 迁到 `downloadkit/explorer.py`，继续供订阅页「打开作者文件夹」使用
- 路由：`routes/clipboard_shell.py` 收敛为 `routes/clipboard.py`，删除 `/api/shell/action|pending|open` 与右键专用 `/api/clipboard/read`；`routes/settings.py` 删保存时写 HKCU 的逻辑；`server.py` 删启动时同步 HKCU；`utils.py` 默认配置删 `system_context_menu`
- `run.py` 删 `--open-path` / `--download-clipboard` 解析、动作转发与启动入队；`_notify_existing_instance_failure()` 去掉 `action_failed` 参数（窗口唤醒与旧版 404 提示保留）
- 前端：`static/js/clipboard-shell.js` 收敛为 `clipboard.js`（仅剪贴板轻提示）；`index.html` 删「资源管理器右键菜单」开关并更新 `settings.js`/`clipboard.js` 缓存戳（20261231a）；`settings.js` 删读取/保存/恢复默认三处引用；`clipboard_monitor.read_current_suggestion()` 一并删除
- 本机清理：删除 HKCU 四个 `DownloadKit` 菜单键（`Software\Classes` 复查无残留）；`~/.downloadkit/config.toml` 写入 `system_context_menu = false` 作保底（旧版 exe 启动时读到会清理而不再写回）
- 测试：删除 `tests/test_shell_integration.py`、`tests/test_clipboard_shell_routes.py`，新增 `tests/test_open_in_explorer.py`（5 项）与 `tests/test_clipboard_routes.py`（11 项）；同步 `test_clipboard_monitor.py` / `test_launch_experience.py` / `test_control_modes.py`（开关 7→6 处）
- **验证**：全量主套件 **2611 passed / 6 skipped**（143.97s），`test_e2e_full_flow.py` **38 passed**（104.59s）；改动的 JS `node --check` 与 Python `py_compile` 通过；报告 `docs/测试报告/全量测试-2026-12-31-移除右键菜单*.txt`

### 订阅登录态分平台隔离 + 失败任务自动补下 + 多源检索超时冷却（2026-12-27）

- **订阅登录态分平台隔离（阶段一）**：`subscription_service.check_all()` 新增 `only_sec_uids` 过滤与每轮最多一次的抖音登录态探测（`_probe_douyin_login`）；抖音登录失效不再中断整轮，B 站 / YouTube 照常检查，被挡的抖音创作者只记录 `login_blocked`（`sec_uid` / `nickname` / `platform`），不污染 `last_checked` / 基线；`poller` 新增 `login_blocked` / `login_blocked_count` / `login_retry_pending`，`on_login_success()` 只补跑被挡创作者，补跑遇登录窗口/锁跳过时保留待补跑标记（最长 60s）；全局预警条与订阅状态区文案同步。
- **失败任务自动补下（阶段二）**：`DownloadTask` 新增 `retry_count` / `next_retry_at` / `last_error_kind`；`classify_download_error()` 白名单只对临时性错误（超时 / 网络 / 429 / 5xx / 流中断 / 未完成分片）自动重试，`AUTO_RETRY_MAX = 2`、延迟 15–30s / 60–90s 带抖动；手动重试清零计数，取消 / 暂停 / 外部任务不自动重试；`downloader` 记录具体失败原因，`queue_persistence` 持久化重试字段；歌单批次收尾自动复用只重跑失败项的重置逻辑（最多 2 轮），前端显示「自动补下中（1/2 次）」「等待自动重试（1/2 次）」。手动 `retry` / `retry-failed` 入口与返回结构不变，仅增量返回自动重试字段。
- **多源检索超时与故障源冷却（阶段三）**：`searcher.search_all()` 单源独立超时 `SEARCH_SOURCE_TIMEOUT_SEC = 3.8s`，超时 / 异常只丢该源结果；进程内源健康状态：连续超时 / 连接失败 2 次进入 60s 冷却，冷却后放一次探测请求，成功即恢复；普通空结果不算故障；debug 日志记录每源耗时 / 结果数 / 冷却状态。返回结构、排序、合并规则与串行下载回退链均不变。
- **测试与验证（2026-12-31 统一收口）**：新增 `tests/test_auto_retry.py`、`tests/test_search_resilience.py`，更新 `tests/test_poller.py`、`tests/test_subscription_check.py`；计划与实施记录见 `archive/2026-12/下一步开发计划-2026-12-27.md`。全量主套件 **2671 passed / 6 skipped**，`test_e2e_full_flow.py` **38 passed**（合计 2709 passed / 6 skipped）；改动的前端 JS `node --check` 通过；已提交。报告见 `docs/测试报告/全量测试-2026-12-31-三阶段收口*.txt`。

### 后续整改：测试日志隔离 + 自动更新限流缓存/校验提示（2026-12-27）

- **P3-3 测试日志隔离**：`tests/conftest.py` 新增 autouse `_isolate_run_log`，把 `run._log_path` 收口到 `tmp_path` 并重置 `_LOG_FILE_HANDLER`；`test_launch_experience.py` 增加回归断言；删除根目录历史 `downloadkit.log`；全量主套件与 e2e 跑完后根目录不再生成日志。
- **自动更新缓存/退避**：`updater.py` 成功检查结果默认缓存 300 秒（按更新 API + 当前版本 + edition 建键），自动/普通调用 TTL 内不重复请求；前端手动调用 `POST /api/update/check` 时传 `force=True` 跳过 TTL，但 403/429 退避窗口仍生效，退避期间有成功缓存则回退缓存并返回 `retry_after`，无缓存则直接报限流错误；状态新增 `from_cache`、`retry_after`、`verification_mode`。
- **SHA256 重试 + UI 提示**：校验和附件遇 403/429/5xx/网络错误最多重试 3 次（0.25s/0.5s），404 不盲目重试；更新卡片新增 `#update-verify`，取不到远端 SHA256 时明示「未获取到 SHA256 校验和：仅校验大小 / PE 头」。
- **顺手加固**：安装前复核 `asset_size`，防止下载后被替换；`start_download` 状态读取收进锁内；前端在退避期缓存提示「更新源限流中，约 X 秒后可重新检查」；更新卡片 JS 缓存戳更新到 `20261227b`。
- **验证**：定向 252 passed；主套件 2635 passed / 6 skipped；e2e 38 passed（合计 2673 passed / 6 skipped）；`py_compile` 与 `node --check update.js` 通过。大歌单/真实弱网真机压测仍待择机执行，详见 `archive/2026-12/整改记录-2026-12-27.md`。（注：「手动检查跳过 TTL」调整与上面三阶段改动已于 2026-12-31 统一复跑：全量主套件 2671 passed / 6 skipped + e2e 38 passed。）

### 验收整改：注册表隔离 + 唤醒失败兜底 + 版本同步（2026-12-23）

- **插件安装/注册表（P1-1）**：`prepare_plugin` / `get_status` 新增可注入的 `registry_base`（或环境变量 `DOWNLOADKIT_REGISTRY_BASE`），验收脚本/测试在真实注册表演练时落到沙箱子键，不再污染真实 `HKCU\Software\{Google\Microsoft}\...\NativeMessagingHosts`；清理了 0.9.1 前验收残留的两项污染并用 0.9.1 打包版重新一键准备；修复 `test_service_state.py` / `test_launch_experience.py` 的 `isolated_home` 只设 `HOME` 未设 `USERPROFILE`（Windows `Path.home()` 优先读后者）导致测试写真实 `~/.downloadkit/service.json` 的隔离缺陷。
- **窗口唤醒 / 右键转发（P2-2）**：启动拿到单实例锁后自动清理僵尸 `service.json`（PID 已退出 / 端口未监听 / 文件损坏）；`service.json` 改为端口真正监听后才写并注册 atexit 清理；旧版实例 404 明确识别为「旧版 DownloadKit 实例（带版本号）不支持 /api/window/focus|/api/shell/action」，不再与「无活跃实例」混淆；HTTP + Win32 置前均失败时弹出可感知提示（区分旧版/超时/无实例），不再静默退出；右键动作未转发成功也会提示。
- **service.json 版本（P3-1）**：`run.py` 的 version 改为从 `downloadkit.__version__` 读取（此前引用不存在的全局变量，值为空串），`downloadkit/__init__.py` 的 `__version__` 纳入 `test_version_sync.py` 校验；新增单测钉死版本号为 0.9.1。
- **插件版本同步（P2-1）**：manifest 0.5.2 同步到 popup 页脚 / README / DEVELOPMENT-INDEX；`test_version_sync.py` 增加插件版本四处一致与 dist 插件 zip 内容校验；重打 `DownloadKit_Plugin_v0.5.2_portable.zip` 并删除 0.5.1 旧包。
- **交付物与文档（P3-2）**：exe 打包写入 PyInstaller version file（文件属性可见 FileVersion/ProductVersion 0.9.1）；清理 dist 中 0.9.0 旧产物 / `.bak` / `downloadkit.log`；`scripts/probe/` 收敛为白名单 12 个 + README，其余 146 个一次性探针/取证归档 `archive/probe/` 并在 README 登记；DEVELOPMENT-INDEX 测试基线改为以最近报告为准，新增 `docs/测试报告/全量测试-2026-12-23-验收整改.txt`。
- **验证**：全量 pytest 主套件 2624 passed / 6 skipped + `test_e2e_full_flow.py` 38 passed，合计 **2662 passed / 6 skipped**；三套 JS `node --check` 通过；Python 编译检查通过。

### 0.9.1：审查修复 19 个 bug（2026-12-21）

- **订阅**：YouTube 订阅建基线后检查必失败（裸频道 ID 拼成 `UCxxx/videos`）已修；backfill「往回补 N 个」对 B站 bvid / YouTube 视频 ID 累计上限失效已修（排序键口径）。
- **自动更新**：SHA256 校验因 GitHub 资产 url 返回 JSON 而恒空（改用 browser_download_url + octet-stream）；升级后版本号停在旧版（替换脚本同步写 BUILD_INFO.json）；托盘/headless 模式自更新必然失败（退出前绕过托盘拦截）；rc/beta 预发布版本无法比较大小；删了更新缓存后 frozen 误报成源码模式。均修复。
- **浏览器/队列**：引擎预检漏查 playwright 包导致「引擎正常」假象（预检补包检查）；取消排队中的 pending 任务仍会被下载（执行前补取消检查）；视频取消/暂停后前端无限轮询（补终态）；大歌单逐首全量写状态文件 O(n²) 卡事件循环（改批量落盘）。
- **系统右键**：旧版残留菜单键清理分支被跳过、删除失败仍报「已关闭」、注册表写失败但配置已落盘导致状态不一致；另修 `_delete_tree` 删除失败时死循环。均修复。
- **前端**：resource/collections/queue/两个登录 js 改了未升缓存戳；更新说明元素被删导致发布说明不显示；切设置页不再刷新登录态；缺 ffprobe 时 `ensureFfmpeg` 不触发下载确认。均修复。
- **验证**：新增 22 项回归测试，全量 pytest 2653 passed / 6 skipped；提交 `2c4a018a`。

### M1–M4 功能落地与 M5 统一验收收口（2026-12-21）

- **范围变更**：用户明确以后只发完整版，不再分精简版/完整版；ffmpeg/ffprobe 随包内置、开箱即用。`build/build-release.ps1` 收敛为无参数 full-only 构建，产物/BUILD_INFO 均标记 `edition=full`、`bundled_ffmpeg=true`；先前 12-20 的 `_lite` 产物作废删除。运行时按需下载代码保留为内置 ffmpeg 缺失时的兜底。
- **M1 下载队列持久化**：新增 `queue_persistence.py`，未完成任务原子写入 `~/.downloadkit/queue_state.json` 并在启动时恢复；downloading 默认续跑、可配置为恢复为暂停，终态不复活；七类入队入口均带可重建 payload。
- **M2 自动更新**：新增 `updater.py` 与 `/api/update/*`；GitHub Releases latest 检查、语义化版本比较、exe 资产选择、SHA256/大小/PE 头校验、备份 `.old` 后替换重启；源码态只提示不打开发布页，不改写仓库。当前远端仓库暂无 Release，界面显示「暂未找到已发布的版本」。
- **M3 剪贴板感知 + 系统右键**：新增 `clipboard_monitor.py`、`shell_integration.py` 与 `/api/clipboard/*`、`/api/shell/*`；复制受支持平台链接后轻提示、确认才解析，普通文本/路径不提示；HKCU 四入口右键菜单可一键开关清理，不写 HKLM。
- **M4 ffmpeg 开箱即用**：`resolve_ffmpeg/resolve_ffprobe` 按随包→手动→缓存→PATH 解析；构建脚本始终随包携带 ffmpeg/ffprobe 并输出 SHA256 校验文件。
- **M5 测试与验收**：新增 5 组共 **583 项**单元测试（队列 79、更新 211、剪贴板/右键 168、ffmpeg/构建 98），全量 pytest **2631 passed / 7 skipped**；真实进程强杀恢复、更新替换脚本、ffmpeg 真实按需下载（119 MB，校验通过）均实测通过；重新构建完整版并验证启动。
- **测试暴露并修复的真实缺陷**：updater 版本号解析/资产版本过滤/校验和归属/状态快照清理；shell_integration 旧版残留 key 误判为已注册、写失败留空壳键；ffmpeg_manager 手动指定目录时 ffprobe 不复用、取消时临时 zip 残留；build-release.ps1 ffprobe 缺失无告警与 BOM 丢失。

### 超大单文件拆分：cli.py → cli/ 包（2026-12-20）

- **cli.py → `downloadkit/cli/` 包**：原 3337 行单文件按命令域拆成 13 个实现模块（`_core` 入口/共享依赖、`_music`、`_video`、`_douyin`、`_queue`、`_subscribe`、`_files`、`_sniff`、`_bookmarks`、`_settings`、`_collections`、`_history`、`_render`），加 `__init__.py` 与 `__main__.py`。
- **API 不变**：`from downloadkit.cli import main` / `import downloadkit.cli as cli` / `python -m downloadkit.cli` 及 15 个顶层命令、全部参数帮助与版本号不变。包级 `_CliModule` 把 `cli._SERVER`、`cli._queue_api`、`cli.parse_playlist` 等属性读写转发到实际持有它的子模块，测试 monkeypatch 语义与旧单文件一致。
- **验证**：`scripts/check_module_names.py` OK；新旧 click 命令树结构相等；定向 489 passed；全量 pytest `2002 passed, 7 skipped`。`tests/test_version_sync.py` 版本声明路径同步到 `downloadkit/cli/_core.py`；README / ARCHITECTURE / DEVELOPMENT 等过时 `cli.py` 描述已更新。

### 订阅作者名显网名 + 改名认领旧目录（2026-12-19）

- **订阅显示网名**：订阅库里 nickname 是「王真乐」，但探针证据显示页面 `<title>` 是「王真乐的抖音」（备注/认证名），而 DOM `h1` / `user-info` / 作品作者全是「阿延」（真实网名）。当前抓取逻辑 `_extract_creator_meta` 用 h1/user-info 抓的是对的「阿延」，库里「王真乐」是历史脏数据。已备份 `subscriptions.db`（`.bak_20261219_180934`）后把该条 nickname 改为「阿延」，真机订阅页现显示「阿延」。新增测试钉死抓取 JS 不取 `document.title`。
- **改名不新建目录（真实隐患）**：原 `resolve_author_root` 目录名纯按 nickname 算，作者改名后新作品落新目录、历史留旧目录，会分裂。新增 `find_claimed_author_dir(sec_uid, base_dir)`（按 sec_uid 从作品索引 aweme_index.paths 取已用作者目录名，跳过分类目录与扁平旧布局）+ `resolve_author_root_smart(sec_uid, nickname, base_dir)`（先认领旧目录，认不到才按昵称算；base_dir 支持注入）。六处落盘调用点（douyin.fetch/download_video、video_service、routes/video 两处、subscription_service、cli、agent_service）全改走 smart，注意参数顺序从 (nickname, sec_uid) 改为 (sec_uid, nickname)。
- 真机验证：传真实 sec_uid + 新昵称「阿延」→ smart 返回已存在的 `王真乐/`（71 个作品），不新建「阿延」；「阿延/」仅残留 2 个历史 `_batch_*.jsonl`（统一归档既定边界，原地保留不动）。
- 测试：新增 `tests/test_author_rename.py`（4 项：改名认领、新作者回退、扁平布局跳过、抓取不取 title）；同步更新 `tests/test_cli_video.py` / `test_agent_service.py` 的 patch 目标。定向 38 passed、全量 pytest `1965 passed / 6 skipped`。

### 文件页去分组：平铺按下载时间排序（2026-12-19）

- **需求**：软件「下载→已完成」列表不要按创作者分组（12-19 早些时候加的分组折叠不合适），改成全部文件平铺、按下载时间(mtime)全局倒序；磁盘上的作者目录保留（资源管理器里照常分类）。
- **改动**：`files.js` 删掉 `fileAuthor` / `_fileGroupCollapsed` / 分组渲染 / 组头折叠绑定，改为 `state.files.slice().sort((a,b)=>b.time-a.time)` 全局倒序后平铺。后端 `/api/files` 是分段拼的（顶层分类→各作者→散文件）并非全局倒序，故前端必须自己重排。作者目录名改在行 meta 里显示（知道属于谁但不分组）。方向键/回车取行从 `.file-group-list:not([hidden]) .file-row` 改回 `.file-row`。`main.css` 删 `.file-group*` 死样式，`.files-list` 收成一张卡片。
- 缓存戳 main.css→20261219f、files.js→20261219b。
- 测试：新增 `tests/test_files_flat_list.py`（5 项）；定向 78 passed、全量 pytest `1961 passed / 6 skipped`。
- 真机截图（真实后端 8765）：115 行、0 分组头，时间严格递减（12/19 14:47 → 12/16 → 12/5），作者名在 meta、类别角标/日期/删除按钮保留。

### 设置项生效方式徽标文案修正（2026-12-19）

- **背景**：复核设置保存逻辑发现界面标记误导——下载目录 / 最大并发标「立即生效」(绿)，但实际要点「保存」才写盘；历史记录条数标「需重启」，但后端 `/api/settings/update` 保存时已调 `download_history.update_max_records()` 热更新，不用重启。唯一真正改了就生效的是开机自启（走单独接口写注册表）。
- **改动**：三处统一改蓝色「保存后生效」(`.eff-save`)；文件重名策略 / 日志级别的「需重启」保留（确实要保存+重启）。删死样式 `.eff-live` / `.eff-next`。
- **逻辑复核**：底部按钮链路本身正确——保存走 `/api/settings/update`（段级更新，不提交 cookie 段故不会抹登录态）；恢复默认只重置 general/proxy 不碰登录态；导出现拉后端真实配置导四段、不含 Cookie 内容；导入确认后覆盖传入段。未加"未保存更改"提示（用户只要文案修正）。
- 缓存戳 main.css→20261219e。
- 测试：新增 `tests/test_effect_labels.py`（4 项）；同步更新 `tests/test_settings_badges.py` 徽标口径。定向 21 passed、全量 pytest `1956 passed / 6 skipped`。
- 真机截图确认：三处蓝色「保存后生效」、两处橙色「需重启」显示正确。

### 设置页结构重做：像成熟软件（2026-12-19）

- **诊断**：四子页截图确认「不像成熟软件」是结构问题叠加——① 内容区宽屏飘在左上、右侧一大片空；② 顶栏「设置」+ 左导航高亮项 + 内容区大 h2 三层标签；③ 保存/导出操作条悬浮在内容中间、下面留空；④ 账号页状态胶囊和按钮挤在一起。
- **改动**：
  - `.settings-layout` 改 `180px + minmax(0,820px)` 两列 + `justify-content:center`，内容收窄居中成稳定一栏
  - 隐藏 `.settings-view-head`（分区标题重复，顶栏+左导航已是层级），DOM 保留零 JS 改动
  - `.settings-content` 改 flex column + `min-height: calc(100vh - 工具栏 - 上下padding)`，`.settings-actions` 用 `margin-top:auto` 贴底：内容短也贴视口底、内容长跟到底
  - `.login-status` 加 `margin-left:auto`，四平台状态胶囊右对齐成一列
- 缓存戳 main.css→20261219d。
- 测试：新增 `tests/test_settings_layout.py`（4 项）；定向 27 passed、全量 pytest `1952 passed / 6 skipped`。
- 真机量测（真实后端 + 1440/390）：四子页无横向溢出，内容列 820px；账号/代理页操作条贴视口底（y≈876/900），通用/关于页跟内容到底；窄屏无溢出、操作条按钮 2 行两列。

### 去拼装感：一屏一个页面标题（2026-12-19）

- **诊断**：逐页真机截图发现拼装感根源不是配色（token 已统一），而是**同一个页面名一屏出现两次**——顶栏 `.page-title`（15px）+ 内容区 `.page-head h1`（24px）。下载页没有内容区大标题，看着最顺。
- **改动**：以下载页为模板，删掉音乐/资源/订阅/收藏四页内容区的大 h1；订阅页 `#sub-stats`（检查全部更新按钮所在）从 `sub-page-head` 里取出改为独立统计条；顶栏 `.page-title` 从 `title-sm`(15px) 提到 `title`(18px)，成为唯一页面标识。设置页分区标题（通用/网络代理）、收藏页 JS 分区标题（收藏歌单/账号歌单）保留，它们是分区不是重复页面名。
- 缓存戳 main.css→20261219c。
- 测试：新增 `tests/test_single_page_title.py`（4 项钉死标题唯一契约）；定向 29 passed、全量 pytest `1948 passed / 6 skipped`。
- 真机逐页截图（真实后端 8765）确认六页标题层级一致、各页功能正常。收藏页空态需点 nav 触发 init（探针直接 `__switchTab` 不触发，非 bug）。

### 首屏示例引导 + 失败胶囊换行 + 资源页规则收敛（2026-12-19）

- **B1 首屏示例引导**：音乐页搜索框下加 `#music-examples`（晴天 / 孤勇者 / 周杰伦），资源页加 `#resource-examples`（抖音作品 / B站视频，真实公开链接）。chip 可点，点了填入输入框——音乐页填入即搜索，资源页填入后用户点箭头解析（与手动粘贴同路径）。这是「打开只有一个框、不知道能干嘛」的一键上手入口，不是重复说明文字。
- **B2 失败胶囊换行**：`.login-status.is-error` 改 `white-space: normal` + `overflow-wrap: anywhere` + `text-overflow: clip`，长失败文案（如「检查失败: 无法连接后端…」）窄屏整段换行、不截断；正常态仍单行省略。
- **B3 资源页规则收敛**：删掉与 placeholder 重复的 `.resource-hint` 灰字，多行规则并入引导区 `.quick-examples-tip`（「每行一个链接，自动批量解析」）。
- 样式走 token、chip 触控区 32px；缓存戳 main.css→20261219b、music.js/resource.js→20261219a。
- 测试：新增 `tests/test_quick_examples.py`（6 项静态钉死）；定向 25 passed、全量 pytest `1944 passed / 6 skipped`。
- 真机验收（Edge + 静态预览 8800，只验 DOM/样式/填入，不触发真实下载）：3+2 个 chip 填入正常、chip 高 32px；超长失败文案 1280 宽单行 22px、390 宽折两行 38px、不溢出无省略号；resource-hint 已删。
- 新增 `archive/2026-12/现状清单-2026-12-19.md`：P0 把散在 5 份文档里的遗留项对磁盘逐条核对，收敛成单一现状依据，标清已修 / 真没做 / 需用户真机配合 / 建议别做。

### 抖音作品统一归档：作者目录落盘 + 历史目录迁移（2026-12-18 晚，测试补记 2026-12-19）

- **一个作者一个目录**：`downloadkit/batch_adapter.py` 新增 `resolve_author_root(nickname, sec_uid)`（复用 `safe_author_dir`，昵称优先、空昵称回落 `author_<sec_uid前12>`、非法字符清洗与 60 字封顶不变）。`downloadkit/video_service.py` 的 `download_parsed()` 抖音分支在 `out_dir is None` 时传入作者根目录，产物落 `<下载根>/<作者目录>/{videos,images,animated}/`；显式 `out_dir`（如 CLI `-o`）仍优先。
- **生产调用点统一**：`routes/video.py`（`/api/video/download`、`/api/video/batch-download`）、`subscription_service._enqueue_video`、`cli.py douyin`、`douyin.fetch/download_video` 未显式指定输出时均传作者目录；底层 `douyin.download_content` / `_resolve_out_dir` 默认行为不变。
- **迁移脚本** `scripts/migrate_author_dirs.py`：默认 dry-run，`--apply` 才执行；`--download-root` / `--db` / `--subscriptions-db` / `--backup-dir` 可覆盖；先用 SQLite backup API 备份 `work_index.db` 与 `subscriptions.db`；同名冲突不覆盖并报告；每移动一个文件同步改写 `aweme_index.paths`（换行分隔多路径）；只删空目录；结束跑 `WorkIndex.verify_all_done()`。本次已执行：`阿延/{videos,images,animated}` 与 `author_MS4wLjABAAAA/videos` 共 54 个文件 / 53.88 MB 并入 `王真乐/`，更新 22 条索引，生成备份 `work_index.db.bak_20261218_192256`、`subscriptions.db.bak_20261218_192256`。
- **索引外 65 个扁平文件按用户决策归位**（清单/记录存 `工作空间/temp/统一归档-*.txt`）：2 个 `douyin_<id>` 反查作者归 `王真乐/videos/`；6 个与王真乐已有文件字节一致的重复副本归 `王真乐/images/_重复副本_20261218/`；1 个匹配失败索引记录标题的归 `王真乐/images/`；其余 56 个无作者线索归 `未分类/{videos 3, images 41, animated 12}/`。移动前后总文件数/字节一致（124 个 / 90,835,443 B）。
- **未动**：`animated/_替换前备份_20261118_1555/` 2 个备份 jpg 原位保留；`阿延/animated/` 2 个、`author_MS4wLjABAAAA/videos/` 1 个 `_batch_*.jsonl` 批发清单原位保留；顶层 `videos/`、`images/`、`music/` 已空。
- **「文件」页与产物定位**：`routes/files.py` 的 `_scan_files_sync` 在原有顶层扁平扫描后，追加扫描顶层作者目录/`未分类` 下 `<分类>/` 媒体文件（返回相对路径 `<顶层目录>/<分类>/<文件名>`，跳过隐藏/`_` 前缀与 `_batch_*.jsonl` 等非媒体文件）；`routes/video.py` 新增 `_locate_result_file` 兼容新旧路径，回填任务 `file_size`/`downloaded_size` 与下载历史 `total_size`。
- **测试**：新增 `tests/test_author_archive.py`（13 项：`resolve_author_root`、空/危险昵称、`download_parsed` 作者目录/空昵称回落/显式 `out_dir` 优先、`_scan_files_sync`、`_locate_result_file`、迁移 dry-run/apply/冲突/幂等；负控去掉 `download_parsed` 作者目录逻辑时 3 项相关测试失败）。全量 pytest 1936 passed / 6 skipped / 0 failed（89.34s；5 条均为 on_event / httpx 弃用告警）
- **真机验收（2026-12-19，真实后端 127.0.0.1:8765 + 真实 headless Edge）**：资源解析页粘贴 `https://www.douyin.com/video/7712737964660477224` → 解析 → 点下载 → 按钮「已下载」；产物落新作者目录 `@暴暴龙Bombloong/videos/`（11,268,474 B）；`/api/files` 与「文件」页 UI 均查到该文件；任务 `file_size`/`downloaded_size` 回填 11,268,474。记录：`工作空间/temp/统一归档-真机验收-2026-12-19.json`。
- **「文件」页按作者分组（2026-12-19，可选加分项已落地）**：`downloadkit/static/js/files.js` 按 `path` 第一层（作者目录）聚合，顶层媒体分类目录与根目录散文件归「未分类」；组间按组内最新文件 mtime 倒序、未分类垫底，组内维持 mtime 倒序。组头点击折叠，chevron 靠 `.collapsed` 类旋转，折叠态刷新后保留；方向键导航自动跳过折叠组里的行。样式复用已有 `.file-group` 系列，`main.css` 只补 5 条折叠交互规则；后端 `/api/files` 契约与 CLI 不动。真机（真实后端 8765）实测 4 组：@暴暴龙Bombloong 1 / 林亦LYi 1 / 王真乐 57 / 未分类 56，共 115 行；折叠、chevron 旋转、刷新保持、全选计数（115）均通过。全量 pytest 1973 passed / 7 skipped / 0 failed。
- **边界**：作者改名不改已建目录名；`author_MS4wLjABAAAA` 兜底命名规则未改。

### 日常循环第一批：legacy 弹窗样式统一 + chip 触控区 + 中间宽度走查（2026-12-18 晚）

- **legacy 两套弹窗样式统一（第 3 步遗留）**：收藏页弹窗（`.modal-overlay` / `.modal-box` / `.modal-title` / `.modal-footer`）与全局确认弹窗（`.ui-modal-mask` / `.ui-modal` / …）此前是两套并存的 CSS 壳 —— 行为早已统一（Esc 关闭、遮罩关闭、焦点陷阱、焦点归还），但样式是两样：legacy 弹窗按钮是方角裸 `.btn`，uiConfirm 是胶囊 `.ui-modal-btn`，同一个软件里两种弹窗长相。本轮把 legacy 的壳类名并入 `.ui-modal-*` 规则组（一条规则两处用）并删掉重复规则，legacy 按钮改用 `.ui-modal-btn` / `.ui-modal-ok`；`.modal-footer` 保留一条独立规则只放 `margin-top`。
  - 真机验收（真实后端 + 真实浏览器，真实点侧栏进收藏页再开弹窗）：遮罩 `ui-modal-fade` 入场、盒子 `ui-modal-pop` 入场、盒宽 460px、取消按钮圆角 999px 高 44px、主按钮 primary 配色白字；亮色对比度 14.21 / 7.50 / 7.54、暗色 14.21 / 7.50 / 7.54，全部 ≥4.5:1；点取消后弹窗真的关闭。
  - 缓存戳 bump：`main.css` 20261217r→20261218a、`collections.js` 20261217o→20261218a。
- **chip 触控区 30px → 32px**：真机逐个量 `.seg-chip` 的 computed 高度，发现 MD3 filter chip 标准是 32px，但算下来只有 30px（12px 行高 + 6px×2 padding + 2px 边框）。订阅页 12 处 + 设置页 7 处共 19 个可点元素触控区偏小（鼠标点无碍、触摸屏上低于建议值）。`.seg-chip` 补 `min-height: 32px`，只补最小高度不改行高字号，视觉比例不变；真机复验设置页 7 个 chip 高度实测全为 32px。
- **中间宽度 521–699px 真机走查（补文档遗留的空白）**：新增 `scripts/probe/midwidth_probe.py`，六主页面 × 390/560/640/699/1280 五档宽度取真实 DOM 指标，30 项全过、**无横向溢出、无文字截断**。探针顺带覆盖「文字截断」与「触控区过小」两类检查 —— 正是它找出了上面的 chip 问题。
- 回归：`tests/test_modal_chip_unify.py`（4 项），并做负控（临时删掉 `min-height` 后行为级断言必红）。全量 pytest 1922 passed / 6 skipped。
- 核实后有意不动：抖音单作品链路产物落 `videos\` 根目录、作者批量链路落 `videos\<作者名>\`，是两条链路的历史不一致（改它会让作品索引旧路径失效且可能产生重复文件）；「`.preview-video-info` / `.preview-video-placeholder` 在 CSS 无规则」经核实是文档过时（JS 与 CSS 两边都无此类名）。

### 插件真机闭环验收 + B 站文件大小修复（2026-12-18 晚）

- **首次真机端到端验通插件→桌面软件全链路**：新增探针 `scripts/probe/plugin_e2e_loop_probe.py`（B 站）与 `scripts/probe/plugin_douyin_e2e_probe.py`（抖音），均用真实 Edge（channel=msedge）加载仓库 `extension/` 真实 MV3，走真实网页 → content script 上报 → 真实 background 消息提交 → 真实后端任务 → 磁盘产物校验，全程非 mock。
  - B 站：识别 `platform=bilibili` / `siteType=video`，用真实状态喂 popup 自己的 `renderState` 确认 secVideo 面板、平台标签「哔哩哔哩」、时长 1:17、模式提示与可点下载按钮；提交后后端 done，产物 7538269 字节。
  - 抖音：真实登录态（ROWAN）下识别 `kind=video` 的历史作品，提交 `agent_douyin_work_*` 后 done，产物 3262772 字节 —— **抖音「真视频」首次真机验通**（此前只验过图文与实况照片）。
  - 软件端可见性同时确认：闭环任务在 `/api/queue/status` 为 completed 行，`/api/files` 能查到产物。
- **修复真实缺陷：B 站 DASH 合并后队列文件大小只有真实值的 1/7**。B 站是「视频轨 + 音频轨」两段下载，`download_file` 最后一次 `update_progress` 上报的是**音频轨**大小；两轨合并成单个 mp4 后无人回填，队列里 `file_size` 停在 1089714 而真实产物是 7538269 字节。`downloadkit/routes/video.py` 视频任务完成后按落盘产物实测大小回填 `task.file_size` / `task.downloaded_size`（各平台通用），且回填必须发生在写 `_downloads` 之前否则接口仍返回旧值。
  - 回归：`tests/test_video_filesize_refill.py`（源码级 + 行为级 2 项），并做负控 —— 临时禁用回填后行为级用例必红，证明测试不是空钉子。
  - 注意：修复在源码里，验证须用 `.venv\Scripts\python.exe server.py` 起后端；打包版 exe 不含该改动。
- 边界：Edge 的 MV3 无法静默重载，用户自己 Edge 档仍需手动点一次「重新加载」；本次闭环用探针独立拉起的 Edge 实例，不替代用户档确认。native host 被浏览器唤起拉起桌面软件的路径未验。抖音单作品链路的作者归档子目录未生效（产物落 `videos\` 根目录而非作者子目录），本轮未修。

### 浏览器插件一键准备 + 浏览器引导（2026-12-18）

- 设置页「关于」新增「浏览器插件」卡片：展示内置/已安装版本、Native Host 与 HKCU Chrome/Edge 注册状态、可用浏览器与插件目录；提供「一键准备/更新插件」「复制插件路径」「打开插件目录」「刷新状态」「打开 Edge 扩展页」「打开 Chrome 扩展页」按钮，并在卡片内固定展示最后手动确认步骤（开发人员模式 → 加载解压缩的扩展 / 重新加载）。
- 新增 `downloadkit/plugin_installer.py`：内置资源定位（源码根或 PyInstaller `_MEIPASS`）、逐文件释放 `extension/` 到 `%LOCALAPPDATA%\DownloadKit\extension`（跳过隐藏文件与 `key.pem`/`key_pub.*`，并清理目标残留私钥）、安装 `bridge_host.exe`、写合法 JSON 的 `com.downloadkit.bridge.json`（`allowed_origins` 精确为 `chrome-extension://mnggeflphfhnlfjaolkjegmnokcbgeij/`）与 `launcher.json`（冻结态指向当前运行 exe，源码态在本机无有效配置时写项目根）、写并回读校验 HKCU Chrome/Edge `NativeMessagingHosts`；另提供打开插件目录与定位 Edge/Chrome 打开扩展页（不尝试静默加载扩展）。
- 新增 `downloadkit/routes/plugin.py`：`GET /api/plugin/status`、`POST /api/plugin/prepare`、`POST /api/plugin/open-dir`、`POST /api/plugin/open-extensions`，在 `server.py` 中注册于静态 `StaticFiles` 兜底之前。
- `build/pyinstaller/downloadkit.spec` 将 `extension/`（过滤私钥与隐藏文件）与 `native-host/dist/bridge_host.exe` 作为数据随桌面版打包；`build/build-release.ps1` 清理步骤改为只删本次要重建的桌面版产物，不再整目录删除 `dist/`（保留插件分发包）。
- 新增 `downloadkit/static/css/plugin.css`（引用 main.css 现有 token）与 `index.html` 引用；`settings.js` 接入插件状态加载、一键准备、复制路径（含剪贴板 fallback）与打开目录/扩展页，缓存戳 bump 为 `20261218a`。
- 新增 `tests/test_plugin_installer.py`（11 项：隔离假 winreg/假包安装、无私钥与残留清理、manifest/JSON/launcher 校验、frozen 定位、打开扩展页 `CREATE_NO_WINDOW`、spec 契约、UI 静态契约）与 `tests/test_server_routes.py` 插件路由不被静态挂载吞掉的回归。
- 边界：浏览器不允许程序静默加载/重载本地 MV3 扩展；一键准备只做到文件/注册表就绪 + 复制路径 + 打开扩展页，最后一步仍须用户在 `edge://extensions` 或 `chrome://extensions` 手动确认。

### 浏览器插件分发包与安装脚本（2026-12-18）

- 新增 `build/build-plugin.ps1`：按 `extension/manifest.json` 版本打包 `dist/DownloadKit_Plugin_v<ver>/` 与 `dist/DownloadKit_Plugin_v<ver>_portable.zip`（extension + native-host + `install.bat/ps1` + 安装说明 + `PLUGIN_INFO.json`）；只重建插件产物，不清理 `dist` 桌面版；排除 `extension/key.pem`、`key_pub.*`，并在打包后校验 zip 无私钥、扩展 ID 一致、manifest 版本一致。
- 新增 `build/plugin/install.ps1` / `install.bat`：不依赖仓库 `.venv`，逐文件复制插件到 `%LOCALAPPDATA%\DownloadKit\extension`（修复覆盖旧版时 `Copy-Item -Recurse` 会嵌套 `icons\icons` 的问题）、复制 `bridge_host.exe` 到 `%LOCALAPPDATA%\DownloadKit\native-host\dist\`、生成 JSON 合法的 native host 清单并写 HKCU（Chrome + Edge）；自动定位桌面版 / 源码根写入 `launcher.json`，支持 `-DesktopExe`、`-InstallRoot`、`-SkipRegistry`。
- `native-host/bridge_host.py`：启动器选择扩展为「`launcher.json`/环境变量桌面 exe → 源码 `.venv + run.py` → `dist/downloadkit*.exe`（含版本号命名）→ 安装版默认路径」；重建 `bridge_host.exe`（7,869,993 字节，SHA256 `b9114fc06ebafe742a35c6a836e0e23be7dcd37060f22545e95fec95505a97fb`）。
- 本机更新：`%LOCALAPPDATA%\DownloadKit\extension` 由 v0.1.0 更新到 v0.5.1（11 个文件与包内逐字节一致，无私钥）；native host 改注册到 `%LOCALAPPDATA%\DownloadKit\native-host\com.downloadkit.bridge.json`（Chrome + Edge HKCU），`launcher.json` 指向 `dist\DownloadKit_v0.9.0\downloadkit_v0.9.0.exe`。Edge 仍需在 `edge://extensions` 手动点「重新加载」。
- 产物：`dist/DownloadKit_Plugin_v0.5.1_portable.zip`（7,727,819 字节，16 条目，SHA256 `aae096c5aa0d344752166c0487a08897653aa4ad4dd01ba9af55cabe5a010c6b`）。
- 新增 `tests/test_plugin_package.py`（4 项契约 / 启动器优先级测试）。

### v0.9.0 重打包 + 验收脚本进程名修复（2026-12-10）

- 用当前工作区代码重打包便携版：`dist/downloadkit_v0.9.0.exe`（114.8 MB）、`dist/DownloadKit_v0.9.0_portable.zip`（188 MB，zipfile.testzip 无损），旧产物备份到 `dist_previous_20261210_0940/`。
- 修复三套打包版验收脚本的进程名匹配：产物自 v0.9.0 改名 `downloadkit_v0.9.0.exe` 后，脚本里 `Get-Process -Name downloadkit` 是精确匹配、永远查不到带版本号的进程，导致 `exe_pids()` 恒空、端口等待 90 秒超时、测试假阴性且残留进程杀不掉。三脚本统一改成 `downloadkit*`（`build/test-exe-douyin.py`、`build/test-exe-tray.py`、`build/test-exe.ps1`）。
- 顺带修正托盘脚本陈旧日志断言：`close_to_tray 已启用` 源码里根本不存在，真实文案是 `托盘已启动`（run.py:829）。
- 修复后三套验收全绿：API 冒烟全过、托盘 **33/33**、抖音 **9/9**（playwright 在 exe 内抓取成功、登录态/订阅读到、download=false 无误下载）。失败重跑曾出现窗口枚举顺序不稳导致的假阴性，干净环境下复跑即恢复。

### 删除 NAS 多容器版（2026-12-09）

- `backend/`（FastAPI + Celery + Redis，45 个文件）与 `frontend/`（React + AntD，27 个文件）整栈删除，`docker-compose.nas.yml` / `docker-compose.prod.yml` 一并移除；`tests/test_backend_task_cleanup.py` 随之删除（被测代码已不存在，那条后台任务清理的修法在主线 `downloadkit/routes/_state.py` 里保持）。
- 仓库只剩 **Windows 桌面版** 与 **单容器 Docker** 两套形态，统一走 `server.py` → `downloadkit/routes/`。全局搜索不再需要绕开 `backend/`；`tests/test_no_window_coverage.py` 的扫描范围、`.gitignore` 的 node/`backend` 条目、README / ARCHITECTURE / DEVELOPMENT 的部署说明同步收口。历史提交仍在 Git 里可追溯。测试基线随之 1884 → **1839 passed / 7 skipped**（删掉 7 个 backend 专属测试）。

### server.py 按域拆分（2026-12-09，已完成）

- 建立 `downloadkit/routes/` 路由包，**全部 15 个域拆完**（history / collections / subscriptions / login / cookies / settings / agent / account / files / queue / bilibili_login / system / music / video / playlist + `_state` 共享状态），每域一笔提交、每笔全量测试绿。`server.py` 3967 → **515 行**（减 3452，只剩 13%），全部路由经 `include_router` 挂载，函数与模型全部 re-export 保持 `server.api_xxx` 兼容；路由总数展开后 110 条不变。
- `_downloads` / `_files_lock` / `_BACKGROUND_TASKS` / `_track_task` / `_prune_downloads` 抽到 `downloadkit/routes/_state.py`，server 与各路由模块 import 同一实例（已用 `is` 验证），解除队列/视频域的共享状态耦合。
- 固化 fastapi 0.141 延迟展开坑：`include_router` 在 `app.routes` 留下 `_IncludedRouter` 包装，新增 `iter_routes()` 递归展开供路由存在性测试遍历；相关测试已迁移。monkeypatch 路径、源码静态断言测试同步迁到新模块；跨模块 patch 两遍、跨域调用局部 import 避免循环。
- 拆分顺序、每域踩的坑（延迟展开的 `iter_routes` 遍历、`include_router` 重复挂载、monkeypatch 改指新模块、共享状态不要重新赋值）与 13 个被漏测掩盖的真 `NameError` 复盘见 `archive/2026-12/拆分server路由-交接文档-2026-12-09.md`。新增静态名扫描守门 `scripts/check_module_names.py` + `tests/test_module_names_clean.py` 进全量测试，以后拆模块漏导入会直接挂。

### 一致性优化：文档对齐 + 日志轮转（2026-12-08）

- **文档对齐**：`DEVELOPMENT-INDEX.md` 软件版本 v0.8.0 → **v0.9.0**（与 `pyproject.toml` / cli / index.html / installer 一致，双版本号口径同步）；测试基线更新为 1883 passed / 6 skipped；整理与当前状态日期推进到 2026-12-08。红线「agent 只实现抖音、music/generic 返回未实现」经核对与 `agent_service.py` 现行代码一致，无需改。`docs/使用说明.md` 截图仍是旧 UI，需主人真机重截（本轮不改）。
- **日志轮转**：`downloadkit.log` 此前只增不减。`run.py` 与 `downloadkit/logger.py` 的文件处理器统一改用 `RotatingFileHandler`（单文件 5MB、保留 5 份，约 25MB 上限）。关键：启动/生命周期日志 `log()` 与应用日志 `attach_app_file_log()` 复用**同一个**轮转处理器——同文件挂两个句柄时，轮转会 rename 文件、旧句柄仍写旧 inode，导致日志写进已改名的备份。实测：超阈值自动切备份、`log()` 与 root 共享句柄、重复 `attach_app_file_log()` 不产生双份。

### v0.9.0 打包（2026-12-08）

- 版本号 0.8.0 → **0.9.0**（pyproject.toml / cli.py / 关于页三处统一）。打包产物改名防与目录重名：`dist/downloadkit_v0.9.0.exe`、`dist/DownloadKit_v0.9.0_portable.zip`（解压目录 `DownloadKit_v0.9.0`），版本号从 pyproject 读取作为单一来源。
- spec 补 `scripts/mda_account_playlists.py` 进 datas（网易云账号歌单在打包版要读它，漏了会报「缺少脚本」）。自检脚本 `test-exe.ps1`/`test-exe-douyin.py`/`test-exe-tray.py` 改为动态找 `downloadkit_v*.exe`，不再写死旧名。
- 踩坑：PowerShell 5.1 下 `build-release.ps1` 的 UTF-8 BOM 被 edit 抹掉后中文 here-string 解析崩（乱码 token 报错）；补回 BOM 解决。旧 exe 进程占 8765 锁住文件导致 PyInstaller 覆盖失败，关掉旧进程后成功。
- 打包后实测新 exe：酷狗/网易云登录态、两边账号歌单、账号差集（曲库 2108 键）、试听 token + Range 206 audio/mpeg 全部 200，前端是新版（audio-player.js / 二级页 / v0.9.0 都在）。

### 账号歌单详情改二级页面（2026-12-08）

- 主人反馈弹窗不方便操作，改成「我的歌单」tab 内的**二级视图**：一级列表（收藏歌单 + 账号歌单）→ 点歌单切到详情页（占满面板，带「返回歌单列表」按钮 + Esc 返回），不再用弹窗。手动收藏的歌单详情仍是弹窗（内容少，够用）。
- 播放器底栏是全局的，**返回列表页后继续播放**（实测 Fire 3:48 播着返回仍在播）；切到别的顶层 tab 时若在详情页则自动复位，下次进来回列表页。
- 详情页表头 sticky、曲目斑马纹、底栏出现时给面板留底部空白防遮挡。缓存版本升到 `20261208c`。回归钉加「不得再用 acct-detail-modal 弹窗」断言。

### 账号歌单：逐首试听 + 勾选下载 + 差集预检（2026-12-08）

- **播放器**：新增底部播放条 `static/js/audio-player.js`（播/暂停、上一首/下一首、拖动进度条、整歌单连播、关闭）。后端 `POST /api/music/preview` 解析可试听直链返回 token（**前端只交歌名/歌手/平台，URL 永远后端解析**，不给前端传任意 URL 的口子，防 SSRF），`GET /api/music/preview/{token}` 透传 Range 流支持拖进度条；token 缓存 1800s 避免每拖一下就重解一次直链。
- **验真**：`downloader.resolve_play_url()` 只解析不下载，与下载链同一批源；拿到 URL 后先发小 Range 请求验 Content-Type 必须 `audio/*` —— 实测网易云 outer 外链对无版权曲会 302 到 `music.163.com/404`（返回 200 + text/html 107KB），不看类型会把 404 网页当音频交给 `<audio>`（无声且不报错）。验伪后自动换下一源。
- **勾选下载**：曲目列表分块渲染（150 行/页，实测「我喜欢」2731 首不会一次卡死），每行复选框 + 试听按钮；「选本页/清空」、批量下载按钮。新端点 `POST /api/account/download` 直接复用现有 batch 队列（进度/取消/补下失败项都现成），产物落默认暂存夹（与脚本同一处）。
- **差集口径统一**：抽出 `downloadkit/library_diff.py` 作为唯一判据来源（曲库快照 + 暂存夹已有 + 歌名/歌手归一化），脚本与后端接口共用，防两处规则漂移。`POST /api/account/missing` 只读预检返回缺歌下标，「只选曲库缺的」按钮直接勾。写对照探针 `scripts/probe/probe_diff_parity.py`（176 组 song_key + 真实索引/暂存夹逐键比对，全一致）。
- **测试护栏修复**：`tests/test_e2e_full_flow.py` 的独立 server 子进程 conftest monkeypatch 管不到，会真下载假歌到默认暂存夹 —— 实测污染出 ~9MB×2 假歌文件。修法：给该子进程设 `MUSIC_DL_DIR` 到临时目录并收尾删除，真实暂存夹不再被碰。已清理残留。
- 回归钉 `tests/test_account_player.py`（14 项，离线）：差集口径、验真逻辑、新端点、UI 接线。

### 我的歌单页：显示账号歌单（网易云 + 酷狗，2026-12-08）

- **修「登录了但界面看不到歌单」**：`我的歌单` 页此前只渲染手动粘贴链接的收藏（`/api/collections` 走 sqlite），账号里的歌单完全不显示（网易云同样如此，不止酷狗）。新增「账号歌单」区，登录后自动按平台分组列出（网易云 9 个 / 酷狗 3 个实测通过），点卡片弹窗看曲目（前 300 首）。
- **新接口**：`GET /api/netease/playlists`、`GET /api/netease/playlists/{id}/tracks`（借 MDA venv 子进程读 DPAPI，`netease_login.py` 新增 `netease_account_playlists/netease_playlist_tracks`，并把子进程嵌套结构摊平成与酷狗同构的 `{success,id,name,songs,total}`）；`GET /api/kugou/playlists`（默认改为只列不展开）、`GET /api/kugou/playlists/{id}/tracks`。
- **口径遵守既有约定**：账号歌单区**只读、不放下载按钮** —— 下缺歌仍走 `scripts/*_account_sync.py`（2026-12-06 定的规矩），弹窗里把可直接复制的命令显示出来。不调任何写账号的接口。
- **顺带修酷狗解析真 bug**（真人账号实测暴露）：歌单列表字段是 `data.info[]` + `global_collection_id/name/count/pic`（原按 `data.list/specialid` 解析 → 恒为 0 个）；曲目在 `data.songs[]`；`timelen` 是**毫秒**（原当秒又 *1000 → 3 分半显示成 3400 分钟）；接口有 ~74/2731 条空壳行需丢弃。
- 前端 `collections.js` 加账号歌单区 + `main.css` 加样式，缓存版本升到 `20261208a`。测试加界面接线回归钉与曲目摊平用例。

### 酷狗账号能力：扫码登录 + 查看/同步歌单（2026-12-08）

- **酷狗扫码登录（DLK 自研，不走 MDA）**：`platforms/kugou.py` 新增官方接口签名层（web/android 双盐 MD5、`calculateMid`），实测 `login-user.kugou.com/v2/qrcode` 出码（返回 base64 PNG）与 `get_userinfo_qrcode` 轮询（未扫 status=1）签名被接受。`downloadkit/kugou_login.py` 是状态机（start/status/cancel/logout），token+userid 存 `~/.downloadkit/cookies/kugou.json`（凭据文件，不进 git）。设备注册 `r_register_dev`（AES-CBC + RSA-PKCS1v1.5，纯 pycryptodome）作为尽力增强，拿不到 dfid 用 `-` 兜底。
- **查看我的歌单**：`get_account_playlists()` 走 `gateway.kugou.com/v7/get_all_list`（x-router: cloudlist）+ `pubsongs/v2/get_other_list_file_nofilt` 展开曲目，返回与网易云同步脚本同构的 payload。新接口 `GET /api/kugou/playlists`。
- **UI**：设置 → 账号登录 新增「酷狗」一行（`kugou-login.js`，与网易云那套同构），首屏登录摘要纳入酷狗。
- **同步脚本**：`scripts/kugou_account_sync.py`（`--list / --liked / --all / --pick`），复用 `netease_account_sync.py` 的差集口径（歌名+歌手归一化、`pc_latest.jsonl` 当已有索引、默认 dry-run、`--download` 才下）。
- 测试：`tests/test_kugou_login.py` 39 项（签名 known-answer、分页、错误码归一化、cookie 读写、路由存在），不发真实网络。

### 网易云账号能力：登录同步歌单 + VIP 官方直链（2026-12-08）

- **登录后可直接同步账号歌单**：新增 `scripts/mda_account_playlists.py`（MDA venv 子进程，读 DPAPI 里的 MUSIC_U，走 `GetUserPlaylists` + `GetPlaylistInfo` + `GetTrackDetail`）与 `scripts/netease_account_sync.py`（DLK 侧入口：`--list / --liked / --all / --pick 名字或序号`）。不用粘链接，直接拉「我喜欢的音乐」+ 账号全部歌单，接现有 `playlist_library_sync.py` 同一套差集口径（歌名+歌手归一化、`pc_latest.jsonl` 当已有索引、默认 dry-run、`--download` 才下）。脚本**只读账号**，不调任何写接口。
  - 实测（本机真实账号）：9 个歌单全部拉通；红心歌单名带昵称前缀（「安琼Al喜欢的音乐」），故 `liked` 标记按「喜欢的音乐」子串判，不做全等。
- **VIP 官方直链接入下载链**：`platforms/mda.py` 新增 `MDAPlatform.vip_download()`（**唯一区别是不带 `--anonymous`**，于是 MDA 用登录态签名命中账号权益）；`downloader._run_download_chain` 加 Step 0，仅对 `platform=="netease" && song_id` 且已登录时尝试，默认 `--quality mp3_320`。
  - 实测端到端（`scripts/probe/vip_e2e_probe.py`）：产物 ffprobe `bit_rate=320000`（真 320k，非 128k 插值），封面 + ID3 标签照常写入。无损（`.flac`）刻意不作默认 —— `tagger.py` 只写 MP3 的 ID3，FLAC 会被整段跳过打不上标签。
  - **登录态探测是子进程（2~4s），一首查一次会拖垮整批** → 加 300s TTL 缓存（`_ensure_vip_probe` / `reset_vip_probe_cache`）；`netease_login.py` 登录成功与退出登录时各失效一次，避免「刚扫完码还要等 5 分钟才认」。
  - **VIP 超时会撞坏回退产物**（真 bug，已修 + 加回归钉）：`wait_for` 取消不了 `to_thread` 里的子进程，晚到的线程若直接 rename 到最终路径，会覆盖另一源已写好的文件、并与流式写入交错成拼接坏文件。改为 **VIP 产物只落独立临时目录**，超时即放弃结果、由 `add_done_callback` 收尾删目录；确认拿到才 `replace` 进 `filepath`。试听片段复核沿用 `_looks_like_preview_async`，判为片段就弃用回退。
  - 失败口径：任何异常/超时/未登录一律静默回退原有 6 级链路，行为与改造前完全一致。
  - **闸门顺序**：`vip_enabled()` 先判配置（纯本地读文件）再判登录态（要起 MDA 子进程，2~4s）。反过来写的话，用户把开关关了每首歌还白等一次探测。配置关 → 探测调用数必须为 0，`test_vip_enabled_config_shortcircuits_probe` 钉死。
  - **VIP 源级超时 25s（不是更宽）**：整首只有 `DOWNLOAD_TOTAL_BUDGET_SEC=90s` 总预算且**所有源共享**。给到 70s 的话 VIP 卡住只剩 20s 给后面 6 级（单级就要 12~25s），会让「本来靠第三方能下成功的歌」反而整体失败 —— 净退步。实测正常路径（子进程 import 2~4s + 下 7.5MB ≈ 6s）取 25s 已有 4 倍余量。
- **配置**：`DEFAULT_CONFIG` 新增 `music.vip_enabled`（默认 `true`）。`SettingsUpdateRequest` 只含 `general/proxy/cookie`，保存设置不会抹掉 `music` 段（与当年 `cookie` 段被清空那次事故同理，已核对）。
- **测试**：新增 `tests/conftest.py` autouse 护栏 —— 默认禁用 VIP 级，否则跑一遍 pytest 等于用真实账号往曲库下载一批歌。新增 `tests/test_vip_download.py` 10 例（配置开关 / TTL 缓存只探一次 / 探测异常按未登录 / 登录走 VIP 且不跑第三方 / 未登录链路不变 / 非网易云不试 / 无 song_id 不试 / 抛错静默回退 / 试听片段不入库 / 超时晚到不覆盖回退产物）。

### 打包后复检：订阅下拉 MD3 化 + 真实头像（2026-12-07 晚）

- **下载范围下拉**：原生 `<select>` 在 WebView2 里展开是系统菜单（字体/配色/圆角全不跟随主题），重构成 MD3 menu select（trigger + 浮层菜单，同 chip/stepper 渐进增强口径，业务链路零改动）。外部关闭（点别处/Esc/滚动）全局单次绑定防监听器泄漏；列表底部空间不足时菜单自动向上翻。
- **抖音真实头像**：旧抓取只认 3 个 DOM 选择器取 `img.src`，抖音懒加载/改版即抓空（回退首字）；换全局 DFS 又实测抓到奥运活动装饰图 `bg.png`（比首字还误导）。最终三源兜底（内嵌 SSR JSON → 已渲染 img → 同源资料接口）+ **sec_uid 锚定当前用户** + 抖音图片 CDN 特征过滤（排除 bytednsdoc 官方静态域）。实测王真乐主页返回本人头像 `p3-pc.douyinpic.com/...720x720...jpeg` 并已补抓入库（`~/.downloadkit` 共享库，新 exe 直接可见）。
- `main.css / subscriptions.js` 缓存 bump `20261207b`；新增 `tests/test_sub_menu_avatar.py` 三条防回潮钉；全量 pytest 1794 绿；8766 真后端逐项实测（头像 img 渲染 720px、菜单样式/交互、保存链路、配置未污染）。

### 打包前 UI 复检与收尾（2026-12-07）

- **过时文案修正（11 处）**：设置页三级菜单重构后，解答页 8 处、订阅页 1 处、请求超时提示 1 处仍指「高级设置 / 下载组 / 抖音账号登录」旧路径，另有 3 处「设置首屏」说法过时；全部改为「设置 → 通用 / 账号登录 / 网络代理」新路径，超时提示去掉已删除的「展开选集」。
- **死代码清理**：`details.adv` 高级折叠与 `.adv-block`、账号折叠卡 `.account-card`、书签导入与批量探测整块移除（含隐藏 GHOST 占位 hack）——`resource.js` 减 443 行、`main.css` 减 175 行；`--av-bg/--av-fg` 头像回退变量补定义（原引用未定义，靠 fallback 兜底）。
- **交互补齐**：自定义弹窗（收藏添加/详情、图片灯箱、远程路径弹窗）支持 Esc 关闭（`uiConfirm` 的 capture 处理不受影响）；侧栏六入口补 `tabindex/role/aria-current` 与 Enter/Space 键盘触发；三平台登录状态刷新改 `closest` 委托（修点击图标不触发），并覆盖设置页内切「账号登录」分类。
- **内联样式收编**：订阅页与解答页 8 处内联字号/圆角/颜色收进 `.hint-text / .poller-row / #sub-msg / .help-title` 等 token 规则；`subscriptions.js` 硬编码 rgba 红绿改 `--md-error/success-container`；主题切换与保存按钮的 `createIcons` 收窄到按钮本身（PF1 口径）。
- **缓存版本号**：本轮改动的 8 个文件 `?v=` 统一 bump 到 `20261207a`（升级 exe 后防 WebView2 磁盘缓存吃旧 JS）。
- **测试对齐**：14 个结构契约测试更新到三级菜单新结构（分组顺序/徽标语义/文案/增强控件），全量 pytest 回绿；`scripts/verify_exe_static.py` 的 TARGETS 扩到 `app.js / settings.js / subscriptions.js` 并新增本轮特征串断言。
- **几何/动效 token 收尾**：`main.css` 里与 token 等值的裸值批量换成引用 —— 间距 163 处（4/8/12/16/24/32/48/64px → `--md-space-1..8`）、圆角 10 处（4/8/12/999px → `--md-shape-*`）、时长 11 处（0.2/0.3/0.4s → `--md-motion-*`），共 184 处。**只换等值、视觉零变化**：旧新 CSS 对 248 个元素 × 20 个计算样式（含宽高）做 A/B 对拍，4960 个值全部一致。没有等值 token 的裸值（2/6/10/14/20px、0.15s、`ease`）有意不动 —— 硬塞 8dp 网格等于偷偷改视觉。新增 3 条回归测试钉住「等值裸值不许写回来」。

### 软件 UI 全量 MD3 化（2026-12-07，用户确认收工）

- **订阅创作者卡片**：头像回退（无 URL / 加载失败显示昵称首字 + MD3 容器色），emoji 👤 删除；头像缺失带相机按钮可补抓（新增 `POST /api/subscriptions/{sec}/refresh`，只抓昵称头像、不抓作品不建基线）。卡片改为语义类，全走 token，明暗主题自动跟随。
- **订阅检查控件**：原生 `<select>` 渐进增强为 MD3 chip 组（检查方式/单轮上限/下载范围）与数字 stepper（检查间隔 15~1440 分钟按 15 网格；往回补 N）；「本次检查策略」去掉折叠常驻显示。原生控件留 DOM 当数据源、写回并派发 `change`，业务逻辑零改动。
- **设置页重构为 Windows 风格三级菜单**：左侧分类（通用/账号登录/网络代理/关于）切页，不再一屏塞满 + 多层 details 嵌套；控件 ID 全保留。长说明收进 ⓘ 问号提示（hover/focus 展开）。
- **侧边栏**：取消「功能/管理」分组，六个入口平铺；服务状态胶囊与主题切换按钮从顶栏右上角移到左下角吸底。
- **剩余 MD3 欠账补齐**：歌单卡片去 emoji 🎵 + 内联样式改语义类；133 处硬编码字号全部换成 `--md-fs-*` 字号 token（数值不变）；✓/✗/⚠ 符号改 lucide 图标；实况照片横幅与平台标签的内联 hex 改 token；全选框加 MD3 accent。
- **移除选集弹窗（盗版影视站解析遗留）**：「展开选集」按钮只在 generic 网页链接出现，抖音/B站正常视频用不上；删除两个按钮 + 弹窗 DOM/CSS/逻辑 + `POST /api/video/episodes` 端点。`episodes.py` 与 CLI `-e/--episodes` 是独立能力，保留（15 个测试全过）。视频下载统一走浏览器插件。
- UI 阶段两份文档（PLAN/HANDOFF-软件UI优化）归档至 `archive/`；`DEVELOPMENT-INDEX.md` 更新现状与三条 UI 红线。`docs/使用说明.md` 截图仍是旧版，待用户安排重截。

### 插件全平台识别 + 自动双模式下载（2026-12-06）

> 口径说明（2026-12-12 收敛）：以下为当时记录，现行口径为「抖音为主，通用网页有限支持」；agent 端点仅实现抖音，未支持类型给出明确提示。

- 浏览器插件从「只认抖音」扩为猫爪式全平台：注入 `<all_urls>`，`platform-detect.js` 按域名分流，
  `generic-adapter.js` 从 og/JSON-LD/DOM 提取标题/作者/封面/媒体地址，抖音专用逻辑原样保留。
- `background.js` 新增 webRequest 媒体嗅探（按 tab 归集、5 分钟时效）与全自动路由：
  音乐平台（网易云/酷狗/酷我/QQ音乐）与分片流（m3u8/mpd）或拿不准的 → 自动拉起 DownloadKit；
  完整文件直链 → 浏览器直下；直下失败或文件异常小（视频<100KB、音频<50KB）自动转客户端重下。无开关。
- 任务轮询按登记时 `pollPath` 选 `/api/download/`、`/api/video/`、`/api/agent/tasks/` 三端点，
  不再统一走只支持抖音的 agent 端点。
- popup 新增通用媒体面板：平台标识/封面/标题/识别歌曲信息/模式提示/智能下载按钮。
- **分类型 UI（同日追加）**：popup 按 `siteType` 渲染三套不同面板——视频（封面/标题/作者/时长/清晰度选项）、
  音乐（专辑封面/歌名/歌手/匹配徽标/歌词预览/下载入库）、通用（流列表/批量嗅探）。平台识别扩到
  爱奇艺/优酷/AcFun/西瓜/微博/咪咕等，`platform-detect.js` 暴露 `siteType`。
- **检测兜底**：扩展重载前就开着的旧标签页不会自动注入 content script，popup 打开时
  `background.getStateForTab` 会 `chrome.scripting` 动态注入一次再取状态，避免「完全检测不到」。
- 音乐走 `/api/song-info` 解析 + `/api/download` 入库，复用现有匹配（版本一致性校验）与
  歌词/封面/标签补全链路；不突破 VIP/版权。桌面客户端 SMTC 识别明确不做。

### 修复（2026-12-06 音乐解析与 B 站识别）

- **音乐「未能解析歌曲 ID」根因**：后端 `/api/song-info` 只支持网易云（`music.163.com`）与 QQ 音乐（`y.qq.com`），
  酷狗/酷我/咪咕返回 400「无法识别的单曲链接格式」，插件却把它当成功继续读 `song_id`，于是空 ID 报错。
- **改法**：音乐入库走两步兜底 —— 先试 `song-info` 精确解析（网易云/QQ），失败或该平台不支持时，
  用页面识别到的「歌名 + 歌手」走 `/api/search` 搜匹配。实测酷狗/酷我确实 400、搜索返回 8 条可用候选。
- **防下错版本**：搜索结果首条常是翻唱/衍生版（实测「晴天 (原唱 周杰伦)」- RyaVocal 排在原唱前）。
  新增候选打分 `pickBestSong`：标题完全一致 +3、歌手一致 +2、标题/歌手包含 +1，带
  `原唱/翻唱/cover/live/伴奏/remix/dj` 等标记直接 -5；全部候选都带版本标记则报错不下错。
- **酷狗「没搜到合适版本」根因**：酷狗网页标题用下划线分隔（`歌名_歌手_高音质在线试听_..._酷狗音乐`），
  原标题解析只按 `-` 拆、只去 `- 酷狗音乐` 后缀，歌名歌手都没拆出来，搜索词是带「歌词|歌曲下载」的乱串。
  **改法**：新增 `cleanTitle` 统一去站点后缀与噪音、适配 `_` 与 `-` 两种分隔，再按 `[-_|]` 拆分歌名歌手。
  实测酷狗标题清洗出 `不必恳求 (Live)_刘宇宁`，网易云清洗出 `晴天 - 周杰伦`。
- **B 站「无法识别 BV 号」根因**：插件把嗅探到的 CDN 流地址（`xxx.bilivideo.com/...`）传给
  `parse_bilibili`，而 `extract_bvid` 只认 `BV[a-zA-Z0-9]{10}` 页面链接，流地址提取不到。
- **改法**：有专门解析器的视频站（B站/YouTube/小红书/西瓜/优酷等）一律传**页面地址**（含 BV/VID），
  只有 generic 才传嗅探到的流地址。路由上也对这类平台强制走客户端解析，不走轻量直链。

### 修复（2026-12-06 插件后台崩溃 / 全平台检测不到）

- **根因**：`background.js` 顶层调用 `chrome.webRequest.onResponseReceived` —— 该事件名不存在。
  Service Worker 启动即抛错，整个后台失效 → popup 一直「检测中」、任务提交/查询全部无响应。
- **改法**：改用真实存在的 `chrome.webRequest.onHeadersReceived`（`extraInfoSpec: ["responseHeaders"]` 取 content-type）。
- **配套**：popup 的 `init()` 加容错（checkService / getTabState 失败也继续渲染并给明确提示）；
  版本号升 `0.5.0`，popup footer 同步，供用户确认「是否真的重载了新代码」。
- 影响面：`extension/background.js`、`extension/popup.js`、`extension/popup.html`、`extension/manifest.json`。

### 文档整理（2026-12-06）

- 软件主界面（`downloadkit/static/`）**解冻**，进入优化阶段，计划见 `PLAN-软件主界面优化-2026-12-06.md`。
- 新增 `DEVELOPMENT-INDEX.md` 作为唯一现行开发入口（当前状态 + 常驻红线 + 文档导航）。
- 27 份历史计划/交接/报告/被否决方向文档移入 `archive/` 四组并加归档状态标记；常驻工程红线提炼进总纲。
- 修正 README「五级回退→八级源链」、文档索引；修正 DEVELOPMENT.md `git add .` 与红线冲突、ARCHITECTURE.md history 端点旧说法。（历史口径，当时为八级，后降至六级）

> **插件版本口径（2026-12-05）**：界面重构计划 M5→M8 期间穿插了「批量暂停/继续」等功能，
> `extension/manifest.json` 的实际版本已到 **0.4.4**（popup footer 同步显示 v0.4.4）。
> 计划文档里写的 v0.4.0~v0.4.3 是里程碑规划时的预估版本号，仅作进度标识；
> 以 manifest 的 0.4.4 为唯一实际版本，扩展 ID `mnggeflphfhnlfjaolkjegmnokcbgeij` 与 native host 三处保持不变，不回退版本号。

### 修复（2026-12-05 主页「正在播放」识别）

用户反馈：主页正在播放的视频识别不了；希望把「悬停预览」改成「正在播放」来识别当前在播的视频，
同时鼠标悬停 2 秒加入待下载的口径保持不变。真机复测又指出：悬停预览被识别成「正在播放」，
真正在播的反而识别不到。两处根因与改法如下。

- **根因一（主页让路挡住播放识别）**：`content.js` 的 `syncPlayingPreview()` 入口有「用户刚悬停过
  卡片就 5 秒让路」的守卫（原意是避免作品页/弹层里悬停侧栏卡片时被页面主视频抢回预览）。
  但主页（feed）浏览时鼠标本来就常停在卡片上，这个守卫会把播放识别一直挡住，主页在播视频进不了预览卡。
- **改法一**：把让路守卫收紧为**仅非 feed 页面让路**——`if (page.type !== "feed" && lastHoverAt && ... < 5000) return;`。
  主页（feed）不再让路，直接以「正在播放」为准识别当前视频，`fromPage` 升为 `player`；
  作品页/弹层的悬停让路行为原样保留，不回退。
- **根因二（悬停预览小播放器被当成主视频）**：真机 DOM 取证（`scripts/probe/home_playing_diag.json`、
  `home_main_player_diag.json`、`home_main_chain_diag.json`）显示：主页未悬停时主播放器只是
  `__pre_create_player__` 占位器（`h:0`、无 `src`、无 `video_<id>`）；悬停卡片时卡片内冒出
  预览小播放器（343×193，带 `video_<id>`），`detectPlayingWork()` 把它认成「正在播放」，
  反而把真正在播的主视频挤掉。
- **改法二**：新增 `isCardPreviewVideo()`，`detectPlayingWork()` 跳过预览播放，只认主播放器。
  **⚠️ 关键纠错**：曾误把 `xgplayer` 播放器库 class 当作预览专用信号，但真机取证
  `home_main_chain_diag.json` 证明**主页主播放器真播放时同样用 `xgplayer`**（链为
  `video → XG-VIDEO-CONTAINER → xgplayer(xgplayer-playing) → basePlayerContainer →
  slider-video → playerContainer → video_<id> sliderVideo`，与悬停预览的 `xgplayer` 完全相同），
  用 `xgplayer` 排除会把真播放一起排除、导致「真播放也识别不到」。**真正可靠的区分信号是
  卡片容器特征类**——预览播放器一定在卡片里（`discover-video-card-item` /
  `waterfall-videoCardContainer` / `jingxuanVideoCard` / `isSmallCard`），主播放器不在。
  已移除 `xgplayer` 排除项，只认卡片容器类。
- **文案**：预览卡标题「当前预览」→「正在播放」，与识别口径一致。
- **悬停入列不变**：`DWELL_MS = 2000`（悬停 2 秒入列）不动；悬停入列走独立的 `hoverCandidate`，
  与播放识别互不干扰——悬停 A 时预览卡显示在播的 B，停够 2 秒仍把 A 加入待下载。
- **验证**：`scripts/probe/home_playing_recognize_probe.py`（Node + DOM mock，免登录，H1–H9）：
  主页刚悬停仍识别在播、主页无悬停正常识别、作品页悬停仍让路、主页切作品跟新 id、
  主页无视频不误识别、**卡片内悬停预览不算正在播放**、**主页主播放器正常识别**、
  **主页主播放器（也用 xgplayer、无卡片类）必须识别为正在播放**（锁住 xgplayer 误排除的回归）、
  popup 标题为「正在播放」。既有 `recognition_signals` / `switch_no_regress` / `from_page_upgrade` /
  `player_coverage` / `no_autoqueue` / `player_noqueue` / `ui_merged` / `flicker` / `dwell_stability`
  等探针全绿；三套 JS `node --check` 过。

### 修复（2026-12-05 真机测试第 2/3/4 项）

真机在「首页精选 → 点卡片开弹层 → 进入全屏」路径上测出三个问题，根因与改法见
`HANDOFF-真机测试4问题-2026-12-05.md`。按交接文档要求分步交付，本条含三步。

- **弹层选择器失效（前置缺陷，掩盖了后面两个）**：`content.js` 有 5 处硬编码
  `[data-e2e="modal-video-container"]`，但抖音真实 DOM 是
  `<div id="dy-modal-video-container-waterFall" class="... modal-video-container ...">`，**没有 `data-e2e`**。
  只有 `parseModalWork` 带 `[id*=...]` 兜底，所以弹层识别时灵时不灵。
  新增 `modalBox()` 统一成一个选择器（`data-e2e` / `id*=` / `class*=` 三路），5 处调用点全部改用它。

- **问题 2「对正在播放的视频没反应」**：`lastPreview.fromPage` 一旦是 `feed`/`other` 就再不升级，
  而 popup 的 `inPlayer` 只在 `page.type=work` 或 `fromPage ∈ {player, modal}` 时为真 →
  预览卡整块被隐藏，看起来就是"没反应"。
  新增 `FROM_PAGE_RANK` + `upgradeFromPage()`：只在来源等级**严格上升**时改写并返回 `true`，
  在 `syncAutoPreview` / `syncPlayingPreview` / `refreshModalMeta` 三处同 id 分支调用。
  只在返回 `true` 时广播，避免每 2 秒 tick 都触发一次 popup 重建。
  新增 `isModalOpen()`（`?modal_id=` 或容器实测 ≥200×200）兜住"弹层关了但容器还留在 DOM 里"的误判。

- **问题 3「哪来的加入待下载按钮，只有悬停加入」**：不是缺代码。`#btnQueuePreview` 本来就住在
  `#secPreview` 里，问题 2 把整块藏了，按钮自然一起消失。问题 2 修好即恢复，无需单独改。

- **问题 4「显示/隐藏已下过按钮无效」**：`queueSignature()` 生成的签名里没有 `hideDone`，
  于是切换开关时签名不变 → `renderQueueList()` 在重建前就 `return` → 行的 `done-hidden` 类永远不更新，
  表现为"文字变了但列表纹丝不动，某个已下完的作品一直挂着"。
  给签名加上 `hide:0/1` 前缀即可。

- **验证**：
  - 新增 `scripts/probe/from_page_upgrade_probe.py`（Node + DOM mock，P1-P7：选择器命中真实 id、
    feed→modal 升级、不广播风暴、弹层关闭不升级、modal→player、player 不重复升级、creator 不受影响）。
  - 新增 `scripts/probe/queue_hide_toggle_probe.py`（Playwright + 真实 extension，Q1-Q7：
    初始隐藏、点两次显隐、连切 5 次、非 done 行不受影响、签名覆盖 hideDone、
    数据不变不重建但切开关必须重建、空清单安全）。
    **带负控**：把 `popup.js` 退回未修复版本，Q2/Q4/Q6 必红（隐藏数一直停在 1），
    证明探针确实能抓住这个 bug，不是空转。
  - 既有 8 套探针全绿（`switch_no_regress` / `player_noqueue` / `no_autoqueue` /
    `flicker` / `ui_merged` / `dwell_timing` / `dwell_stability` / `contract_verify`）。
  - 全量 `pytest`：**1785 passed, 6 skipped**。

- **顺带修掉的既有缺陷（与上述功能无关，但会污染全量结果）**：
  - `tests/test_config_cache.py` 的 `_write()` 用「当前 mtime + 2 秒」制造变化。
    Windows 上 `time.time()` 粒度约 15.6ms，两次写入常落在同一刻度，加上两段文本等长（size 也相同），
    缓存 key `(mtime_ns, size)` 完全撞车 → 随机红。实测 200 次撞 103 次、测试连跑 20 次挂 4 次。
    改为按自增序号递增 mtime（每次 +10 秒）并断言新 key 与上次不同；连跑 30 次 0 失败，
    且把 helper 换回老写法仍能复现红（20 次挂 4 次），说明测试没被架空。
  - `scripts/probe/player_noqueue_probe.py` 有两处 JS 字符串拼装错误：
    `submit_download` 的 `async (id) => {` 少收尾 `}`（必报 `Unexpected end of input`）；
    取卡片时正则写成 `/^\\\\d{15,20}$/`（转义过头，永远匹配不上，卡片列表恒空）。
    两处都修好后 R1-R6 全绿。

### 修复（2026-12-05 真机测试：插件下载不可见 + 作者主页乱码）

真机反馈两个新问题，各按独立增量交付。根因都是「插件链路与桌面软件的状态表没接上」。

- **问题 1「插件下载中的作品，软件下载列表不显示，下载完成后倒是有」**：
  插件走 `POST /api/agent/download` → `agent_service` 自己 await 下载链，
  **从来不经过 `download_queue.add_task()`**。于是三个存储互相看不见它：
  - `download_queue.active_tasks` 里没有 → `/api/queue/status` 读不到 →
    软件「下载 → 进行中」整段时间空白；
  - `download_queue.update_progress()` 对未知 task_id 是 no-op → 进度丢失；
  - `_downloads` 也没写，桌面端点的暂停/取消更找不到人接。
  文件落盘后「已完成」才从磁盘扫描里冒出来 —— 正是用户看到的现象。
  - 改法：给 `DownloadQueue` 新增 `register_external_task()` / `finish_external_task()`
    / `set_title()`。agent 的**单作品**与**作者批量**两条链路一开跑就登记、收尾时落终态。
    执行仍由 agent 自己的协程负责，**不进本队列的 `_process_task`**，因此不占并发额度、
    不会被重复执行；登记之后 `update_progress` / `set_filename` / `is_paused` / `is_cancelled`
    全部按 task_id 命中 —— 下载链里的这些回调本来就是按 task_id 查的，下载链一行不用改。
  - 顺带把两件事做实，不再「假成功」：
    - 桌面端点点「取消」后，若下载链正好在解析阶段没抛异常，补一刀检查，
      避免 UI 上已取消的任务最后又翻回「已完成」（`_run_douyin_work`）。
    - 失败行不再给「重试」按钮：外部任务没有本队列的 `download_func`，
      点了只会报「无法重试」。前端据 `task.external` 只留「删除记录」。
      `resume_task` 对外部任务只把状态翻回 `downloading`、不重新入队，
      避免重复执行。

- **问题 2「插件在当前作者主页名称下面有一串乱码还超出卡片显示」**：
  那串东西是渲染出来的**原始 secUid**（`MS4wLjABAAAA…`），既对用户没意义，
  又没有任何换行/溢出规则，直接把卡片撑破。
  - 改法：`#creatorUid` 节点保留（`popup.js` 的状态断言与探针还在用它），
    但加 `hidden` 不参与布局、不显示；同时给 `.item .s` 加
    `overflow-wrap: anywhere` + `word-break: break-word` 做长串断行兜底，
    以后任何长串（URL/ID）都不会再撑破卡片。

- **验证**：
  - 新增 `tests/test_agent_queue_visibility.py`（12 条）：登记后 `get_queue_status()`
    可见、统计计数正确、进度/体积回填、标题回填、终态落库、清理不误删进行中的任务、
    终态后才允许清理、`/api/queue/status` 接口层 JSON 真实带出（含 `external` 标记）。
  - 新增 `tests/test_agent_queue_wiring.py`（7 条）：agent 侧接线 —— 单作品下载中
    队列里能看到、标题是真实标题、进度回调能落库、失败/取消如实收尾、
    桌面端点取消能真正终止、作者批量可见且进度随子任务推进、采集失败不留僵尸行。
  - `scripts/probe/flicker_probe.py` 新增 **F9**：在真实 Edge 里加载真实 extension，
    用超长 secUid 渲染，断言 uid 节点 `display:none`、不占布局、卡片不溢出、昵称正常。
  - **带负控**：把 `agent_service.py` 退回未修复版本 → 7 条接线测试**全红**；
    把 `extension/popup.html` 退回未修复版本 → F9 **必红**（`uidDisplay: block`、
    `uidVisible: true`）。证明测试与探针确实能抓住这两个 bug，不是空转。
  - 既有 8 套探针全绿；全量 `pytest`：**1806 passed, 6 skipped**。

### 优化（2026-12-05 方向 B：queueDownloadAll 串行 O(N²) → 批量）

M4 剩下的另一半（findService 缓存已在第四轮做）。

- 旧实现循环里每项都 `await registerTask`，后者每次 `loadTasks`+`saveTasks`（storage 全量读写），N 项 = 2N 次读写；`submitDownload` 也串行。批量下几百个作品时慢且长时间占住 Service Worker。
- 拆出 `makeTaskRecord` / `pruneTasks` 纯函数；`queueDownloadAll` 改为一次 `loadQueue`+`loadTasks` → 筛待提交项 → **并发上限 3** 提交 → 新任务攒内存 → 一次 `saveTasks` 落盘。storage 读写从 O(N) 降到 O(1)。
- 守住的既有语义：结果按固定下标写入严格保序、单条异常只占自己那格（每项独立终态）；`claimed` 集合含持久化未终态 + 本批占位，避免批内/跨批重复下；direct 项不进任务表；popup 消费的返回结构不变。
- 并发安全：写盘前重新读一次 tasks 再合并，避免用开头快照覆盖 await 期间其它下载的登记。
- 验证：新增 `scripts/probe/queue_batch_probe.py`（9 项静态断言）+ `queue_batch_behavior.js`（Node vm + mock chrome，跑真实代码 9 项：去重/保序/异常隔离/direct/并发上限/一次写盘/进表口径）。全量 pytest 通过；三套 JS `node --check` 过。

### 功能（2026-12-05 M6：入列规则改造 + 播放页/弹层两个按钮）

M5 界面重构后续，直接回应用户四条拍板需求（悬停 2 秒入列 / 播放页不塞列表 / 弹层不自动入列 / 已在列表不动）。

- `background.js` 入列判定收窄：**只有 `hoverdwell`（主页卡片停够 2 秒）自动入列**；`auto/init/modal-meta`（打开单作品页、切全屏、弹层）只更新预览显示，不动清单。`queueAdd` 保留作为显式入口（popup「加入待下载」走它）；`queueAutoAdd` 不再被自动触发，防止「看过的视频塞满列表」。
- 播放页/弹层预览卡新增「加入待下载」按钮（走 `queueAdd`，显式入列，已在列表则覆盖刷封面，不重复加）；「下载这个作品」按钮保留（`submitDownload` 直接下，不进清单）。两个按钮只在播放器场景（work / player / 弹层）显示，主页悬停不出预览卡。
- `content.js` `syncPlayingPreview()` 允许「同 id 但 cover/title 变了」再广播一次（S3 封面补播），全屏页封面晚渲染可补上；`backfillQueueCover`（已进清单的项补封面）保留。
- 清单项「已在列表」状态维持现状，预览卡两个按钮不做「已加入」区分。
- 验证：新增 `scripts/probe/player_noqueue_probe.py`（打开 /video/<id> 清单不增，点「加入待下载」后清单增，点「下载」出任务）+ `ui_merged_probe.py`（列表项逐项下载互不串、徽标四态正确、无主页预览区）。全量 pytest / probe / JS node --check 全绿。

### 功能（2026-12-05 M7：两个老 bug 修复）

- `content.js` `broadcastState("tick")` 加广播去重：同一 preview id + 同一 creator secUid，连续两 tick 内容没变就不广播，避免 popup 收到无意义 tabStateChanged 而重复重建 DOM（作者主页闪烁，② 修复）。
- `content.js` `extractCover()` 优先级改为「播放器 poster → 卡片主图 → douyinpic/byteimg → 行内背景图」，头像特征（~crop / 100x100 / aweme-avatar / avatar / icon）全部过滤，修复「播放页/全屏页把作者头像当封面」（① 修复）。
- 验证：已有 `scripts/probe/flicker_probe.py`（F1-F5，DOM 引用不变 + 状态变了才重建）继续适用。全量 pytest / probe / JS node --check 全绿。

### 优化（2026-12-05 M8：打磨清单与无障碍）

- 清单上限已在 M6 时提至 100（`QUEUE_MAX = 100`），避免常用时塞满淘汰旧项。
- 清单项「已下过」一档**默认隐藏**，新增「显示已下过 / 隐藏已下过」切换按钮，清单长时不再翻不动。
- 彻底移除清单区旧有「全部下载」按钮（M5 已确认不需要，单项各自下载互不串台）。
- 关键按钮补 `aria-label`：下载这个作品 / 加入待下载 / 显示/隐藏已下过 / 下载全部作品 / 清空 / 单项下载 / 单项移除，基础无障碍可读。
- manifest 权限复查：`tabs`/`localhost`/`127.0.0.1` 均有真实调用（service 检测 + tab 状态查询 + 原生下载兜底），保留，无可删减。

### 功能（2026-12-05 方向 A：批量任务暂停/继续）

按 `PLAN-功能性优化方向评估-2026-12-05.md` 拍板结论落地，回到插件主线。

- 后端：agent 任务路由补 `POST /api/agent/tasks/{id}/pause|resume`（原来只有 submit/status/cancel）。`agent_service` 加服务层 + 注册表层 pause/resume，复用 `BatchRunner` 现成的 pause/resume/is_paused，**没另写一套控制逻辑**。
- 语义：仅批量任务（`douyin_creator`）支持暂停 —— 单作品没走 `download_queue`，暂停信号没人接，明确返回 `unsupported`，不假装成功。暂停后当前作品下完即停，resume 从断点继续。
- 一致性：重启后 `paused` 状态一并置 `lost`（否则 UI 显示「已暂停」点继续却没反应）。
- 插件：`background.js` 加 pauseTask/resumeTask + 消息处理，操作后立即同步本地状态（不用等 30s 轮询）；`pollTasks` 把 paused 当活跃态继续轮询。popup 任务条只对批量任务显示「暂停/继续」按钮，终态显示「重试」；清单项状态、statusLabel、进度条样式同步补 paused。
- 验证：新增 `tests/test_agent_service.py` 暂停/恢复 5 例（终态 noop / 单作品 unsupported / pause→paused→resume→继续到 done / 非暂停 noop / 重启 lost），新增 `scripts/probe/pause_resume_probe.py`（11 项静态断言）。全量 pytest 1784 passed / 6 skipped；三套 JS `node --check` 过。

### 优化（2026-12-05 第五轮：async 路径同步 IO）

- `download_song` 里打标签（mutagen 读写 MP3 + 内嵌封面，纯同步 IO）原先直接调用阻塞事件循环 → 改 `await asyncio.to_thread(write_tags, ...)`。
- 有意不改：流式下载块 `f.write(chunk)`（每块必写，to_thread 引入句柄竞态）、batch manifest（在同步 `_finalize` 里，本就不阻塞事件循环）。不为改而改。
- 新增 `tests/test_async_io_nonblock.py`（2 例：源码防回归 + to_thread 非主线程且事件循环仍响应）。

> 至此交接文档第四节 7 项待办全部收口。

### 验证（2026-12-05 第五轮：yt-dlp 整体超时路径）

- 交接文档第四节第 5 项：`downloader.py` 的 yt-dlp 900s 整体超时是「拍的值」，此前无测试。把阈值提取为模块常量 `YTDLP_TOTAL_TIMEOUT_SEC`（日志文案跟着变），便于测试用极小值快速触发。
- 新增 `tests/test_ytdlp_timeout.py`（4 例：超时 kill+wait 无僵尸 / 取消 kill+wait 且 CancelledError 上抛 / 正常完成不 kill / 阈值可配）。
- 配套更新 `scripts/probe/concurrency_fix_probe.py` 的 C3 检查：原先硬匹配 `timeout=900` 字符串，阈值提取为常量后按语义匹配（`timeout=YTDLP_TOTAL_TIMEOUT_SEC` + 常量定义 + 取消分支）。

### 优化（2026-12-05 第五轮：搜索结果合并 O(n²) → 分桶）

- `group_songs` 旧实现对每条结果跟所有已有组比 `same_recording`，limit=100 时约 45 万次比较。注意 `same_recording` 第一条判据就是「标题归一化相等」，不同标题必然不合并 → 先按 `normalize_text(title)` 分桶，只在桶内比较，跨标题的 O(n²) 比较降为 0。
- 语义完全等价（现有 16 例全绿）；保序靠每组代表原始索引排序，链式不合并逻辑保留。
- 新增 `tests/benchmarks/test_search_group_perf.py`（5 例：比较次数 <200 / 保序 / 链式不合并 / 跨标题不合并 / 1000 首耗时）。

### 优化（2026-12-05 第五轮：配置缓存失效）

- `load_config` 原先每次调用都读盘解析（批量场景 proxy/yt-dlp/订阅等高频调用，重复读盘）→ 加进程内缓存，按 `(路径, mtime_ns, size)` 命中，命中时返回深拷贝（防调用方改到缓存污染全局）；文件被外部改动后自动失效。
- `save_config` 写盘成功后清缓存，后续 `load_config` 立即拿到新值。
- 损坏/缺失文件降级行为不变；暴露 `clear_config_cache()` 供测试隔离。
- 新增 `tests/test_config_cache.py`（8 例：单次读盘 / 返回副本 / mtime 变化 / size 变化 / 写后失效 / 多段保留 / 缺失 / 损坏降级）。

### 修复（2026-12-05 第五轮：backend 遗留版后台任务关闭泄漏）

- `backend/app/api/downloads.py`（原 media-fetch NAS 多容器版）两处裸 `asyncio.create_task(run_download(...))` 在应用关闭时不 cancel/await → 协程被强杀、留半截文件/孤儿子进程。照抄主线 `server.py` 的 `_track_task` 范式：加 `_BACKGROUND_TASKS` 登记表 + `shutdown_background_tasks()`，create/retry 两处都改走 `_track_task`。
- `backend/app/main.py` 的 `lifespan` 在 `yield` 后调用 `shutdown_background_tasks()`，关闭时统一 cancel + await。
- 新增 `tests/test_backend_task_cleanup.py`（7 例：登记/自动移除/shutdown 取消等待/空集合/create 登记/retry 登记/源码防回归 + lifespan 接线）。backend 用独立 requirements（主 .venv 无 sqlalchemy），测试用 stub 注入依赖，不碰真实 DB/网络。

### 修复（2026-12-05 第五轮：登录态「假成功」）

- B站：落盘 cookie 名字齐全就判「已登录」，但 cookie 过期/被踢后名字还在 → 假成功。改为必须用 `/x/web-interface/nav` 接口确认 `code==0 && isLogin==true` 才算登录；加 30s TTL 缓存避免前端轮询频繁打接口；接口超时/异常一律保守判未登录；退出登录时清缓存。
- 网易云：`is_logged_in` 只看 `credential_present`（有没有 MUSIC_U），凭据失效时仍报已登录 → 改为必须同时 `authenticated==true`。
- 顺手修网易云登录失败文案乱码「见过主页使」→「见主页说明」。
- 新增 `tests/test_login_state_probe.py`（13 例：B站假成功/真登录/缺 cookie 短路/nav 四种响应/TTL 缓存/网易云四种凭据态/乱码文案）。

### 优化（2026-12-05 第五轮：批量解析并发）

把 `/api/video/batch-parse` 从「for 循环逐个 await」改成 `Semaphore(4) + gather` 并发：
- 500 条批量解析从约 25 分钟降到受并发上限约束的耗时（网络 IO 并行）。
- 用 `gather` 天然保序，返回顺序严格等于输入顺序，前端不用改。
- 抖音走全局共享 browser 的 page，单独加 `Semaphore(1)` 串行，防批量并发串台。
- 单条异常隔离，不影响同批其他条目。
- 新增 `tests/test_batch_parse_concurrency.py`（7 例：顺序 / 并发上限 / 抖音锁 / 部分失败 / 空列表 / 单条 / 500 条）。

验证：全量 pytest 见提交记录；8 个 probe 全绿。

### 优化（2026-12-05 第四轮审查：纯性能 / 边缘功能）

换角度审查，找"能跑但慢/卡"和"平时不碰一碰就坏"的问题。挑低风险高收益的修：

**性能**
- 文件列表 `/api/files` 对每个文件同步 stat 四遍、还堵在事件循环 → 改 `os.scandir` + 一次 stat + `to_thread`，上千文件从 4000+ 次 syscall 降到 1000 次且不卡服务。
- 媒体代理每次拖进度条都同步做 DNS 查询 → 公网 host 判定加小缓存（内网判定不缓存，防 DNS 重绑定绕过）。
- 前端：批量下载进度 toast 只在进度变化时弹（原来每 2s 刷屏挡界面）；队列轮询在页面隐藏时暂停、切回补刷；队列建行去掉逐行全文档图标扫描；文件"全选"循环外统一更新工具栏（原来上千文件点一次全选卡住）；单曲下载轮询加连续失败上限（断网不再永久转圈）。

**边缘功能**
- `sanitize_filename` 不处理 Windows 保留名（CON/NUL/COM1…）、控制字符、结尾点空格 → 歌名含这些时写盘直接失败。补全处理。
- `/api/settings/update` 的 `history_max_records` 非数字直接 500、填 0 会清空下载历史 → 加 try + 范围裁剪（1~100000）。

**本轮有意未做（成本高/需真机）**：批量视频解析串行（几百条约 25 分钟，改并发要处理顺序与浏览器锁）、B站/网易云登录态假成功（需加轻量 API 探测）、搜索结果合并 O(n²) 重写、配置缓存失效机制。已记录在探针/报告里，按需另排。

验证：全量 pytest 1733 passed / 7 skipped（73s）；8 个 probe 全绿；新增 `perf_edge_fix_probe.py`。

### 修复（2026-12-05 第三轮审查：前端注入 / 并发资源 / 部署凭据）

第三轮换角度审查（前端注入、异步并发资源、部署凭据打包），修掉以下真问题：

**前端注入**
- `escHtml()` 旧实现漏转义引号，且有一处把结果放进带引号的 HTML 属性 → 属性注入 XSS。改为完整转义 `& < > " '`，该处属性改用 `escAttr()`。
- 4 处 `err.message` 未转义直接进 `innerHTML`（music.js×3、resource.js×1）→ 统一 `escHtml()`。
- settings.js 目录检查的 `msg`/`errMsg` 未转义进 `innerHTML` → 补转义。

**并发 / 资源泄漏**
- 后台任务 fire-and-forget，shutdown 不 cancel/await → 关服务时协程被强杀、留半截 .part 和孤儿子进程。加 `_track_task` 登记表，shutdown 统一 cancel + gather。
- ffprobe 两处超时不 kill 子进程 → 僵尸进程累积。补 kill+wait。
- yt-dlp 无整体超时、取消不清理 → 死链挂死下载槽、孤儿进程。补 900s 整体超时 + 超时/取消 kill+wait。
- 批量下载多个作品共用 `pages[0]`，`page.evaluate` 交错导致 XHR 串任务、下错作品 → `_download_once` 改独占页 + finally 关闭。
- 登录窗口关闭在取消传导时可能失败、profile 锁不释放 → close 用 `asyncio.shield`。

**部署 / 凭据 / 打包**
- `install_host.bat` 用 echo 拼 native host JSON，Windows 路径单反斜杠未转义 → 浏览器无法解析、插件自动拉起静默失效。改用 `make_manifest.py` 以 `json.dump` 生成合法 JSON。
- native host 死认 8765 + 纯 TCP 探测，与 run.py 的 8765→8800 顺延冲突 → 改读 `service.json` 真实端口 + HTTP 健康探测。
- `install_extension.py` 会把扩展私钥 `key.pem` 复制出开发目录 → 显式跳过 `key.pem`/`key_pub.b64`。
- httpx INFO 访问日志把 msToken/a_bogus/webid 写盘 → 压到 WARNING。
- **安全**：`scripts/probe/save_netease_credential.py` 曾硬编码真实网易云 MUSIC_U 并推到公开仓库（已泄露）。本轮把源码改为从环境变量 `DLK_MUSIC_U` 读取、不留明文。**注意：旧 token 仍在 Git 历史与 GitHub 上，需用户本人去网易云作废旧 token 并（按需）清理历史。**

验证：全量 pytest 1733 passed / 7 skipped（75s）；新增 `xss_fix_probe.py`、`concurrency_fix_probe.py` 全绿；相关 .py py_compile 过、JS node --check 过。

### 修复（2026-12-05 第二轮审查：上一批修复自身引入的 bug）

对上一批 5 笔提交再做一轮逐行审查，发现并修掉 8 个新引入/未闭环的问题：

- **视频代理改坏了（最严重）**：上一批改流式时把 `httpx.AsyncClient` 放在 `async with` 里，`StreamingResponse` 惰性迭代 body 时连接早已被关闭 → 视频播不了。改为手动创建 client、生命周期交给生成器 finally + BackgroundTask 双兜底关闭。
- **Origin 校验把浏览器插件全挡了（最严重）**：新加的 Origin 白名单只认本机域名，插件的 `chrome-extension://` 来源被 403，下载功能全断。放行扩展来源（也放行 `Origin: null`）。
- **cookie 缓存清理无效**：清理函数改的是类变量，实际缓存写的是单例上的实例属性。清理时补删实例属性。
- **熔断半开探测误判成功**：浏览器后端 `return None` 的软失败被当成"探测成功"恢复熔断。改为 `content is None` 按失败处理、重新熔断。
- **服务发现缓存无失效**：服务关掉后 30 秒内仍打旧地址，B 兜底被绕过。加 `fetchServiceApi` 助手，网络失败时清缓存重扫/拉起重试；`clearServiceCache` 不再是死代码。
- **player 让路无恢复**：SPA 离开播放页后预览永久卡在上一个 player 作品。两处守卫改为"仍检测到播放器才让路，否则解锁交还 URL 分支"。
- **SSRF 黑名单可绕过**：字符串前缀匹配挡不住 `2130706433`/`0x7f000001`/IPv6 映射/DNS 指内网，且重定向不复查。改为 DNS 解析后 `ipaddress` 逐 IP 判定，关闭 `follow_redirects`。
- **`_updated_at` 从未写入 + 500 上限误删活跃任务**：4 个任务创建点补时间戳；上限淘汰只在终态任务里进行，不再挤掉进行中的任务。
- 「全部下载」按钮 finally 无条件解锁改为走 `applyServiceGate` 门禁；direct 直下项按 failed 计失败、不再静默误报成功。

验证：全量 pytest 1733 passed / 7 skipped（77s）；5 个 probe 全绿；`server.py`/`douyin.py` py_compile 过；三套 JS `node --check` 过。新增 `scripts/probe/round2_fix_probe.py`（11 项断言）。

### 修复（2026-12-05 E2E 测试端口超时根因根治）

全量 pytest 跑到 `test_e2e_full_flow.py` 时总有 2 条 SongInfo 用例 ReadTimeout（单跑该文件全绿），此前误判为"httpx 连本机回环被安全软件干扰"。本轮真正定位：e2e fixture 用 `stdout=subprocess.PIPE` 启 uvicorn 子进程却全程不读管道——Windows 管道缓冲区（约 4~64KB）被 uvicorn 请求日志填满后，服务端写日志阻塞，客户端随之卡满 15s 超时；单跑时日志少恰好不填满，全量跑时跨测试累计日志把它撑爆。

- 修法：`stdout/stderr` 改为 `DEVNULL`，日志直接丢弃，不再有管道背压。
- 验证：原复现场景（test_boundary + 完整 e2e）从 170s / 2 failed → 40.5s / 69 passed；全量套件 1733 passed / 7 skipped，耗时 211s → 77s。

### 修复（2026-12-05 凌晨 全项目体检：一批真 bug + 健壮性）

四路审查（插件 / 服务端 / 抖音解析 / 工程健康）+ 运行日志取证后集中修复。按模块：

**浏览器插件**
- 进度条一点下载就报错：两个进度容器是空 div，代码往不存在的 `.bar>span` 写数字 → 抛 TypeError。改为首次渲染自动补出进度条骨架。
- 已选作品清单是死胡同（能加不能批量下）：清单区补「全部下载」按钮，接上后台现成的 `queueDownloadAll`（后台实现一直在，UI 忘了画）。
- 服务发现无缓存：找本机服务挨个敲 36 个端口、没开时最坏卡 72 秒。加 30 秒地址缓存，命中直接返回。

**抖音解析后端**
- 浏览器熔断后永不自恢复：连续失败 3 次封死浏览器通道，只能重启。加 10 分钟半开探测，成功自动恢复、失败重新计时；并发请求不会重复试探。
- Cookie 缓存无清理：扫码登录/退出后仍用旧登录态。加 `clear_cookie_cache()`，登录成功与退出时各调一次。
- 第三方解析源串行且每个超时 30 秒，全挂白等约 40 秒：超时降到 8 秒、改为并发跑并按优先级取第一个成功结果。

**服务端 / 安全**
- 失败音乐孤儿任务点「重试」假成功：任务只存 song_id，走视频接口必然再失败。改为明确返回 400「已过期，请重新搜索下载」。
- task_id 秒级时间戳撞车：批量 / agent / 歌单批量三处任务号加随机后缀，同秒连点不再互相覆盖。
- 媒体代理绕过 URL 校验可探内网：`video_url` 覆盖后不再校验，改为覆盖后重新校验并拦内网/元数据地址。
- 媒体代理把整段视频读进内存：实测单个作品 82MB，拖进度条每次 Range 都全量下载 → 改流式透传。
- 本机 Host 校验加 Origin 校验（纵深防 DNS rebinding）；顺手修 IPv6 `[::1]:port` 被误拦。
- `_downloads` 字典无上限增长、队列状态 O(n²) 扫描：加 500 条上限 + 终态 1 小时 TTL，扫描改 dict 查表。
- QQ 音乐单曲链接返回假歌名「歌曲_xxx - 未知」：改为返回 `unsupported` 标记 + 明确文案，前端不再当解析成功、提示改用搜索框。

**工程健康**
- README 删掉已下线的「影视解析独立 Tab」描述；补一句软件本体 0.8.x 与插件 0.4.x 是两套独立版本。
- 安全测试补 2 条行为级用例（TestClient 真发 HTTP，外部 Host/Origin 被拒、本机放行带 nosniff），不再只靠源码字符串断言。
- 清理 15 个一次性 probe 日志，.gitignore 补规则防再入库。
- 新增 4 个免环境 probe：识别信号 / 切作品不回退 / 插件三件套 / 服务端修复，全部全绿。

验证：全量 pytest 1731 passed / 7 skipped；4 个 probe 全绿；三套 JS `node --check` 过；相关 .py `py_compile` 过。

### 修复（2026-12-04 晚 浏览器插件 v0.4.4「只识别到上一条」+ 预览区去冗余按钮）

用户实测两个问题：① 切到新视频后预览停在「上一条」；② 播放页预览只需「下载这个视频」，不要「加入待下载」按钮。

- **只识别到上一条（根因：URL 抢回 + 弹层抓错）**：上一轮 v0.4.3 加的弹层 DOM 兜底从弹层容器取第一个 `data-aweme-id`，那常是推荐卡/相邻视频；同时 `syncAutoPreview` 跟着滞后的 URL，`syncPlayingPreview` 跟着实时 DOM，两者互相抢，切到新作品后被 URL 抢回旧 id。修法：`detectPlayingWork` 只认「可见视频 + 祖先链 video_<id>/data-aweme-id/src aweme_id」这一条权威路径，删掉弹层容器兜底；`syncAutoPreview`/`refreshModalMeta` 在预览来自实时播放器（`fromPage==="player"`）时直接让路，URL 不得覆盖；`findWorkIdIn` 优先认 `video_<id>` class 再退 data 属性。
- **预览区去掉「加入待下载」按钮**：删 `popup.html` 的 `#btnQueueAdd`、`popup.js` 的 `syncPreviewAddBtn()` 与点击事件；预览卡只留「下载这个作品」。主页悬停 2 秒入列的清单机制不变。
- 版本升 v0.4.4；新增 `scripts/probe/switch_no_regress_probe.py`（Node + DOM mock，验证切作品预览不被滞后 URL 抢回），与 `recognition_signals_probe.py` 一起全绿。

### 修复（2026-12-04 晚 浏览器插件 v0.4.3「直接播放的视频识别不了」）

用户在抖音网页直接打开/刷到的视频，插件预览为空。取证确认两处一直未修的识别缺口，本轮补齐：

- **分享短链/移动域名根本不注入**：`manifest.json` 的 `content_scripts.matches` 与 `host_permissions` 只含 `www.douyin.com`，`v.douyin.com` / `m.douyin.com` / `www.iesdouyin.com` 全部注入不到。已四个域名全补齐。
- **首页/推荐流自动播放无预览**：`identifyPage()` 原来只认作者页/作品页，其余一律 `other` → popup 直接空态。已补 `feed`（jingxuan/recommend/follow/search/live/根路径）与 `shortlink` 类型。
- **当前播放作品识别信号太单一**：`detectPlayingWork()` 原来只靠可见大 video 祖先链上的 `video_<id>` 随机 hash class，前端一改版就断。已加多重兜底：弹层容器 DOM `data-aweme-id`/关联链接、祖先链 `data-aweme-id` 属性、video src 的 `aweme_id` 参数；可见 video 门槛从 200×200 放宽到 120×80 以覆盖 feed 小窗。
- **弹层去 URL 唯一依赖**：`parseModalWork()` 原来只读 `?modal_id=`，真实点击不写该参数就失效。已加弹层容器 DOM 兜底。
- 空态文案改为大白话引导（悬停卡片 2 秒入列 / 点开作品或作者主页）；版本升 v0.4.3。
- 新增 `scripts/probe/recognition_signals_probe.py`（Node + DOM mock 免登录），6 项信号断言全过。

> 说明：v0.4.1 起「播放页看过的不自动进待下载清单」是既定的设计，本轮不改——识别=显示预览卡，入列仍走显式「加入待下载」或主页悬停 2 秒。

### 新增（2026-12-04 软件本体下载 UI 补齐 M1–M4）

软件本体（Web UI + server）下载功能体验补齐，四阶段落地：

- **M1 数据地基**：下载终态写回保留 `url`/`platform`/真实进度，
  `/api/queue/status` 合并孤儿任务不再把进度/体积写死 0，也不再瞎猜平台。
  顺带修掉「失败视频任务点重试报 400」（终态覆盖冲掉了 url）。
- **M2 下载管理页增强**：队列从每 2s 整表重建改为按 task_id 增量渲染
  （进度条动画/速度/按钮焦点不再被轮询重置）；新增五档状态筛选、
  失败原因人话显示、一键取消所有进行中任务（`/api/queue/cancel-active`）。
- **M3 统一入口**：默认首页顶部新增单框智能分流——歌曲名走搜索、
  音乐/歌单链接走音乐链路、视频/图文链接走资源链路、多行走批量；
  复用既有解析逻辑，不重写。
- **M4 收尾**：新增控件按 MD3 直角工具端规范统一（8dp 栅格、40px 触控区），
  全量 pytest 与 exe 三套验收通过，重新打包便携版。

### 修复（2026-10-24 汽水音乐歌曲匹配错误批次）

用户反馈「汽水音乐歌曲匹配错误」。联网实测后定位到**三个独立的根因**，
逐个修复。三条都有实测数据支撑，不是猜测。

#### 根因 1：汽水的直链是「分段试听」，字节启发式完全抓不住

汽水分享页的 `_ROUTER_DATA` 里精确标注了试听区间（实测三首，逐字吻合）：

| 曲目 | duration（整曲） | previewStart | previewEnd | 直链实测 |
| --- | --- | --- | --- | --- |
| 因为爱情 / 周杰伦·那英 | 202.052s | 145.344 | 202.039 | 56.7s |
| 晴天 (鋼琴版) / Bryan Chi | 238.098s | 132.672 | 192.673 | 60.0s |
| 晴天（杰伦） / 哇欣 | 75.840s | 0.000 | 75.840 | 75.8s |

直链给的是**区间内那一段**，不是整首。而原有的试听拦截
（`_looks_like_preview`，300 KB 兜底 + 20% 比例判据）**一个都抓不住**：

| 片段 | 字节 | 旧判据 | 新判据 |
| --- | --- | --- | --- |
| 汽水 60s 试听 / 整曲 238s | 972 KB | ❌ 漏过 | ✅ 拦截 |
| 汽水 30s 试听 / 整曲 358s | 487 KB | ❌ 漏过 | ✅ 拦截 |
| 同上转 mp3 后 | 1.5 MB | ❌ 漏过 | ✅ 拦截 |
| 汽水完整歌 / 整曲 76s | 1.2 MB | ✅ 放行 | ✅ 放行 |

→ 60 秒试听转码后变成 1.5 MB 的"完整歌曲"，比真歌（3.3 MB）还像，
用户下到的是试听却显示下载成功。

**修复**：新增 `downloader._looks_like_preview_async()`，用 **ffprobe 解码
真实时长**做判定（实测 60.0s / 56.7s / 75.8s，与 preview 区间逐字吻合）。
三层判据：ffprobe 精确时长 > 比例字节 > 绝对字节兜底。
另外把汽水的 `previewStart/previewEnd` 与整曲 `duration` 从分享页透传到
下载层，作为判定基准（`soda.search_and_get_info()` /
`soda._get_audio_info()`）。

顺带修掉一个既有 bug：`downloader.py` 的 416 分支用了 `duration`
（未定义）而不是 `duration_sec` → 走到该分支必然 NameError。

#### 根因 2：strict 匹配把成功率从 47/48 打到 15/48

工作区里有一批未提交的 strict 改动（标题完全相等 + 无版本标记 +
歌手对得上）。实测它的问题**不是逻辑写错，是数据源本身不支持**：

```
源          loose命中      strict命中      strict损失
gequbao    11/12         9/12         损失 3
kuwo       12/12         2/12         损失 10
kugou      12/12         0/12         损失 12
soda       12/12         4/12         损失 8
合计: loose 47/48  strict 15/48  丢失 32 次命中
```

逐源查清原因：

- **kugou 12/12 全灭**：它的 `FileName` 是**「歌手 - 歌名」**格式
  （`周杰伦 - 晴天`），按「歌名 - 歌手」比对必然不匹配。
- **kuwo 只剩 2/12**：实测**翻 4 页共 80 条，原唱命中恒为 0** ——
  酷我 r.s 接口对这些流行歌曲**根本不返回原唱条目**，只有伴奏/DJ/Live/
  串烧/翻唱。分页无收益（已撤销分页）。
- **soda 只剩 4/12**：汽水搜索**不返回原唱**（实测 80 条 0 原唱），
  抖音系 UGC 平台，翻唱版权在搜索权重里压过原唱。

而 loose 命中的也**不是对的**：kuwo loose 命中「晴天 (KTV版伴奏)」
（伴奏）、kugou loose 命中「周杰伦 - 稻香 (3D环绕版)」（环绕版）。

**修复**：引入 `platforms/matching.py` 作为**共享匹配原语**，用
「分级候选」取代二元 strict/loose：

```
TIER_EXACT  = 0  标题相等 + 无多余版本标记 + 歌手对得上
TIER_TITLE  = 1  标题相等 + 无多余版本标记（歌手不符/未知）
TIER_ARTIST = 2  标题相等 + 歌手对得上
TIER_LOOSE  = 3  标题包含
```

各源按 `TIER_EXACT + TIER_ARTIST` 择优，降级命中写 warning 日志。

配套修掉三个判据缺陷（都是实测踩出来的）：

1. **`normalize_title` 曾把版本括号整个剥掉** —— 「晴天 (KTV版伴奏)」
   被归一化成「晴天」，与真原唱**完全相等**，版本污染就此绕过标题
   判据。现在保留括号内容，版本信息交由 `has_deriv_marker()` 判定。
2. **`\bdj\b` 在中文边界失效** —— Python 的 `\w` 包含中文，
   「dj尼保版」里 dj 与中文之间**没有词边界**，于是
   `has_deriv_marker('默 (DJ尼保版)')` 返回 False，DJ 版混进结果。
   改用 `(?<![a-z])dj(?![a-z])`。
3. **候选歌手为空时被当成"对得上"** —— 现在区分「歌手不符」与
   「歌手未知」，未知只能到 TIER_TITLE。

新增 `tests/test_matching.py`（46 个用例）把这些判据钉死。

#### 根因 3：汽水搜索无原唱 → 改走 track_id 精确路径

汽水歌单接口**直接给 track_id**，歌单里是什么就是什么，不需要
"用歌名+歌手去搜"。这条路径完全绕开匹配，也就绕开了根因。

- 新增 `platforms/soda_platform.py`（BasePlatform 适配），
  汽水加入 `PLATFORMS` 搜索层名单。
- 下载链 Step 5：汽水歌曲带 `track_id` 时直接 `soda._get_audio_info()`
  取直链，不走搜索；否则退回搜索路径。
- kugou 搜索 `pagesize` 10 → 30：实测免费原唱常排在第 6 条之后
  （VIP 原唱排前面，而官方接口对 VIP 返回 `status:2` 拿不到直链）。

#### 新源实测结论（只接实测可用的）

按「先实测再决定」的要求，逐个联网实测候选源：

| 候选源 | 实测结果 | 处理 |
| --- | --- | --- |
| 网易云 `song/media/outer/url` | ❌ 全 404（`final=https://music.163.com/404`） | 不接入 |
| 网易云 `api/song/detail` | ✅ 能查歌，但 `url` 为空 | 不接入 |
| 网易云 `song/enhance/player/url` | ❌ 无 url | 不接入 |
| QQ音乐 **搜索** | ✅ 完全正常，「晴天/周杰伦」就在第 1 条 | 已在搜索层 |
| QQ音乐 **vkey 直链** | ❌ 全部 `10006`/`500003`（需登录或签名） | 不接入 |
| 咪咕 `search_all.do` | ⚠️ `code=000000` 但 `songData` 为空（10 种 channel 全试） | 不接入 |
| `fiveapi.cn` | ❌ DNS 解析失败 | 不接入 |
| 汽水 **track_id 路径** | ✅ 直链 + 整曲时长 + 试听区间 | **已接入** |

结论：**现有四个源 + yt-dlp 已覆盖可用能力**，没有可安全新增的源。
QQ 音乐搜索很好用（比汽水强得多）但直链被风控挡住；等拿到可用 vkey
签名方案后再接入是合理的后续。

#### 附带修复：单源卡死会拖垮整首歌

改完后复测发现「晴天」反而挂了一次，追踪到与匹配改动无关、但同样
必须修的问题：

```
19:33:40 [gequbao] Searching...
19:35:10 [DL] 整首超过 90s 预算，判失败: 晴天 - 周杰伦
```

歌曲宝响应波动极大（实测 2.2s ~ 27.3s），偶尔整站不回包。而
**整首 90s 预算是所有源共享的** —— 一级卡住就把它吃光，后面的源
一个都轮不到，整首歌直接判失败。

- 收紧 gequbao 的单次请求超时（25s → 8s）与换直链超时（新增 6s），
  让这一级"失败得快"而不是"卡死整首"。
- 下载链新增**源级超时封顶**（`_SOURCE_TIMEOUT_THIRD_PARTY=25s`、
  `_SOURCE_TIMEOUT_PLATFORM=12s`）：每一级单独封顶，卡住的级只损失
  自己那一份预算，链路继续往下走。
  注意源级上限必须明显小于整首预算（6 级 × 25s = 150s > 90s），
  否则封顶没有意义。

#### 实测效果

端到端（12 首 × 完整下载链，用 ffprobe 验产物真实时长）：

```
下载成功 10/12   完整 10   试听 0   失败 2
```

改前：汽水试听片段会伪装成完整歌曲落盘；改后成功产物**全部是完整歌**，
0 个试听。2 个失败是源侧确实没有该曲原唱（酷我/酷狗都不提供原唱条目），
日志里能明确看到原因（试听片段被逐一拦截并记录）。

匹配命中（12 首 × 4 源）：**8/48 → 24/48**，且命中的是正确曲目。

回归测试：`tests/test_matching.py`（46 例）+ `tests/test_downloader.py`
新增 5 例；全量非联网用例 **1367 passed / 6 skipped / 0 failed**。
（`tests/test_e2e_full_flow.py` 的 4 个失败是本机回环网络问题，
改动前后一致，与本次无关。）

### 新增（v0.9.0 P0 批次，进行中）
- **引擎全面体检与修复**（2026-10-19，联网实测，非猜测）：
  逐个实测了 2 个搜索源 + 8 个下载源，按结果做增删改。

  | 引擎 | 实测结果 | 处理 |
  | --- | --- | --- |
  | netease 搜索 | ✅ 0.2-0.9s | 保留 |
  | qqmusic 搜索 | ❌ 旧端点 HTTP 500 + HTML | **改新端点** |
  | kuwo 搜索 | ✅ 可用 | **加入搜索层** |
  | kugou 搜索 | ❌ SSL 证书校验失败 | 未加入搜索层 |
  | itzo.cn 下载 | ❌ 域名解析失败（下线） | **移除** |
  | migu 下载 | ❌ 搜索接口返回 HTML | **移除** |
  | gequbao 下载 | ✅ 真 MP3 3.5MB | 保留 |
  | kuwo 下载 | ✅ 真 MP3 3.0MB | 保留 |
  | kugou 下载 | ✅ 真 MP3 3.1MB | 保留 |
  | soda 下载 | ✅ audio/mp4 1.2MB | 保留 |
  | yt-dlp | ✅ YouTube / B站 均通过 | 保留（兜底） |

  具体改动：
  - **QQ 音乐搜索修复**：`c.y.qq.com/soso/fcgi-bin/client_search_cp` 对所有
    查询返回 HTTP 500 + text/html（不是 JSON），导致搜索 100% 抛
    `JSONDecodeError`。改用 `u.y.qq.com/cgi-bin/musicu.fcg` 的
    `DoSearchForQQMusicDesktop` 协议，响应结构不同
    （`req.data.body.song.list[]`），已按新结构重写解析。
    **踩到一个坑**：`num_per_page` 传 5 时接口返回 `req.code=2001` 且
    `song.list` 为空（看着像「没搜到」），传 20 才正常 —— 现在固定请求
    20 条再本地截断。
  - **酷我加入搜索层**：新增 `platforms/kuwo_platform.py`（BasePlatform
    适配）+ `kuwo.search_songs()`。酷我原本只有「一步到直链」的
    `search_and_get_url`，形状对不上搜索层。顺带处理了它返回文本里的
    HTML 实体（`&nbsp;` / `&apos;` / `\u0026` 转义），不清会显示成乱码
    且影响归一化匹配。酷我无公开歌单接口，`get_playlist` 明确抛
    ValueError，`detect_platform` 加了容错避免它影响其他平台。
  - **剔除两个失效下载源**：itzo（DNS 解析失败，每次都白等一次超时）、
    migu（接口返回 HTML）。下载链从 8 级降到 6 级。（历史口径，当时为八级，后降至六级）
  - **下载链重排 + 去重**：原先 8 段 `if not result:` 复制粘贴，
    改成 `_try()` 辅助函数；顺序按实测耗时排
    （gequbao 1.9s → kuwo 1.4s → kugou 1.3s → soda 2.6s → yt-dlp）。
  - **新增 `/api/system/engines`**：并发探一次「搜索能不能搜到 / 下载源
    能不能拿到直链」，把每个源的实际响应摊开。这类失效在界面上只表现为
    「搜不到歌」「下载失败」，看不出是哪个源坏了；有这个端点一分钟就能定位。
- **下载体验第三批：搜索跨平台合并去重**（2026-10-19）：
  新增 `downloadkit/search_group.py`。原先 `search_all` 用
  `(title.lower(), artist.lower())` 精确匹配去重，于是「稻香」与「稻香 」
  （全角空格）、「周杰伦」与「周杰伦/Jay Chou」都算不同条目，同一首歌在
  几个平台各出现一次。
  **合并判据（三条同时满足）**：归一化标题相同（全角转半角、剥掉
  `feat.` / 影视剧后缀 / 音质标记）、版本标记一致（Live / 伴奏 / Remix /
  DJ 版等命中即视为不同录音）、时长差 ≤ 8 秒。
  **红线**：绝不同名不同版本硬合并 —— 稻香 / 稻香 (Live) / 稻香 (伴奏)
  是三首不同的东西，合并会让用户下错歌；时长是兜底判据。分组只与组代表
  比较，避免「A≈B、B≈C 但 A≉C」的链式错误归并。
  `/api/search` 改成返回分组（首条字段保持原样，另有 `sources` /
  `platforms` / `merged_from` / `group_count`），`search_all` 保持
  扁平列表不变（CLI 与老调用方依赖其形状）。前端卡片显示平台来源、
  多源时出现「N 源」按钮可查看这首歌在哪些平台都有。
- **下载体验第二批**（2026-10-19）：
  - **补下失败项**（`/api/playlist/batch/{task_id}/retry-failed`）：
    批任务跑完 368 首、失败 5 首时，原先只能整批重来 ——
    `rename_strategy=skip` 虽然跳过已存在文件，但每首都要重新走一遍
    解析链（8 个源逐个试），实际白跑几分钟。现在批任务用 `_songs`
    留住原曲目快照，补下时只把 `status == "failed"` 的那几首重新入队，
    并清掉它们的旧终态（不清的话 `_finalize_batch` 会以为早完事了）、
    回退 failed 计数、重新申请 lane、批状态回到 downloading。
    老任务（无快照）明确返回 409 而不是静默什么都不做。
    status 端点同步过滤 `_` 开头的内部字段 —— `_songs` 是 SongInfo
    对象列表，漏给前端会让 JSON 序列化直接炸。
    前端批结束后出现「有 N 首失败，可以只补下这几首」+ 按钮，
    点击后失败行状态点重置为「等待」并重启轮询。
  - **整首下载总预算**（`DOWNLOAD_TOTAL_BUDGET_SEC = 90`）：
    8 个源串行、每源超时 8-15s，死歌最坏要 60-100 秒才判失败；
    368 首里若有 20 首死的，就是多等 20-30 分钟。现在 `download_song`
    外面套一层 `asyncio.wait_for`，超时即 `return None` 判失败、
    立刻进下一首，并打日志记下是哪首。
    特别处理了 `asyncio.CancelledError` 与 `CancelException` 的区别 ——
    `wait_for` 超时抛的是前者，若当成用户取消往上抛，整个队列会
    误以为批量下载被取消而提前终止。
- **下载体验第一批**（2026-10-19，按「数据已有但没被用起来」的思路做的三条）：
  - **搜索排序修正**（`searcher.py`）：`PLATFORM_PRIORITY` 原先排在
    `_match_score` 前面，匹配度沦为平台内的次级排序 —— 搜「稻香」时
    QQ 音乐里匹配度 0 的结果会跑到网易云完美匹配前面，仅因为 qqmusic
    编号是 0。改成匹配度优先、平台优先级只作同分时的次级键（**改 2 行**）。
  - **音乐下载进度条**（`downloader.py` + `queue.js`）：`_stream_download`
    原先 `progress=0.0` 写死、`file_size` 从不设置，于是音乐任务的进度条
    永远是 0 宽的空条、ETA 永远是 `--`，只有速度在动；视频走 yt-dlp 有
    真实进度，对比之下特别像 bug。现在按 `Content-Length` 算百分比
    （含续传偏移），封顶 0.999 把 100% 留给完成态；服务器不给长度时前端
    改显示已下载体积 + 呼吸式占位条（`@keyframes pulseBar`），
    不再假装「0%」。实测 8.9MB 文件采样 137 次，0.7% → 99.9%。
  - **歌单每首状态可视化**（`music.js` + `main.css`）：后端
    `_downloads[task]["songs"]` 一直记着每首的 `completed/failed/error`，
    前端 `pollBatchProgress` 却只读总数 —— 368 首跑完只知道「失败 5」，
    不知道是哪 5 首。现在批下载不再关闭歌单预览，每行前置状态点
    （灰待下载 / 黄呼吸下载中 / 绿完成 / 红失败），失败行整行泛红、
    hover 看错误原因，完成时 toast 区分「全部成功」与「成功 N 失败 M」。
- **B站扫码登录**（2026-10-19）：新增 `downloadkit/bilibili_login.py` +
  4 个接口（`/api/bilibili/login/{status,start,cancel}`、`/api/bilibili/logout`），
  与抖音同一套 Playwright 持久化 profile 方案 —— 开有头窗口、用户在窗口里
  扫码、cookie 落进程序自己的 `bilibili_profile`，再导出到
  `~/.downloadkit/cookies/bilibili.json` 并写入 `cookie.bilibili_path`。
  **根因**：原先走「从系统浏览器读 Cookie」，Edge 127+ 的 App-Bound 加密
  让 `browser_cookie3` 直接抛 `This operation requires admin` ——
  用户明明在浏览器里登录成功了，程序却读不到，表现就是「B站登录用不了」。
  设置页「B站登录」随之从「登录并获取 + 浏览器下拉」换成与抖音一致的
  「扫码登录 / 退出登录 / 刷新状态」三件套；`settings.js` 里旧的
  `openCookieLoginFlow` 分支整段删除。
- **平台登录合并到首屏同一块**：抖音与 B站 登录并排成两行
  （`.login-inline` + `.login-row`），不再出现「抖音在首屏、B站 在高级
  折叠里」的割裂。两者都是「扫一次长期有效」的同一类操作，分开摆会让
  用户以为 B站 是次要功能甚至找不到。高级折叠里那份 B站 副本同时删除
  （重复 id 会让浏览器只认第一个）。
- **批任务一键停止**（`bb403a7`）：`POST /api/playlist/batch/{task_id}/cancel`
  一次调用取消整批（此前 368 首要逐首 POST 369 次）；进度条右上角新增
  「停止下载」按钮（uiConfirm 二次确认 + 防重复点击）。已终结批幂等返回。
- **试听片段拦截**（`e8f0804`）：源侧只给 5-6 秒预览的版权曲不再伪装成
  下载成功——体积启发式（时长已知按期望 20% 比例、未知按 300KB 绝对阈值，
  依据 T3 实测数据：试听 ≈83KB、完整歌均值 3.3MB）判中即删产物、本级算
  失败、链继续下一级。配套打通汽水歌单 `duration_ms → SongInfo.duration`
  （该字段此前只在解析中间结果里，建 SongInfo 时被丢掉）。
- **前端轮询止损**（`bb403a7`）：`api()` 失败时把 HTTP 状态码挂到
  `err.status`；批任务轮询对 404/400（任务记录被清理/服务重启后丢失）
  停止无限重试并明确提示。

### 界面（2026-10-19 细节微调批次，只动 `downloadkit/static/`）
- **设置页改成开箱即用**（第一轮）：5 组卡片收成 2 组，其余下沉到
  「高级设置」`<details>` 折叠（默认收起）。控件 id 与后端字段一个没动，
  老配置照常兼容。
- **设置页二次收紧**（同日，按实际使用反馈）：
  - **抖音登录提到首屏**。原先藏在高级折叠里，但抖音不只是订阅要用 ——
    部分需要登录态的作品也靠它才能解析，藏起来等于找不到入口。
  - **Cookie 输入框整段删除**：抖音 / B站 的「Cookie 文件路径」输入框、
    「立即读取」按钮全部移除，只保留 B 站的「登录并获取」（走浏览器
    读取后由后端写入 config）。登录不再需要 F12 导 Cookie。
  - **`settings.js` 不再提交 `cookie` 段**：界面已无对应输入框，照旧
    提交空串会把「登录并获取」写进去的路径抹掉 —— 保存一次设置
    = 登录态全丢。「恢复默认」同理不含 cookie 段。
  - 顶部「开箱即用…」说明段删除，首屏不再有解释性长文案。
- **解答页删繁**：删掉「Cookie 怎么配」「代理设置」两节，新增
  「哪些平台要登录」（必须登录 / 可选登录 / 1080P 要登录）；
  目录同步收成 4 项；FAQ 与报错对照里指向旧位置的说法一并更新
  （含删掉已不存在的「Cookie 文件不存在」报错行）。
- **解析输入框两行高**：资源/影视解析的 textarea `min-height` 21px → 46px
  （placeholder 是两行的「单条回车解析 / 多行批量」引导，原来第二行被裁掉，
  表现为「文字显示不全要滚动」）；HTML 侧 `rows` 同步改 2。
- **截断处一律补 hover 全文**：队列任务标题、歌单预览曲名/歌手、批量结果
  标题、书签树标题、探测行（顺带修掉 `probe-title` 的 title 用未转义的
  URL 拼进属性的问题）、歌单预览名。
- **设计 token 收口**（走查发现 4 个 `var()` 引用从未定义的变量，
  `var()` 取不到值不报错、只静默退化）：
  - 补定义 `--bg-secondary`、`--surface-hover`、`--accent`
    （`--accent` 未定义导致批量下载进度条fill不可见）
  - `--card-bg` 从未定义：collections.js 的两处弹窗背景一直是透明的，
    改走已定义的 `.modal-overlay/.modal-box/.modal-title/.modal-footer`
    （新建，与 Cookie 登录弹窗同款），并把 `display:block` 改 `flex` 才居中
  - `.btn btn-danger` 这个类原来在 CSS 里根本不存在：补定义，
    「停止下载」按钮的内联 Bootstrap 红（#d9534f/#c9302c）随之删掉
  - 收藏页平台徽标的内联 hex（#e74c3c/#3498db/#2ecc71）换成
    `.plat-badge .plat-*` 类，与音乐结果页 `.platform-tag` 同一族色
  - 探测/嗅探的蓝紫强调色收成 `--probe-blue`/`--probe-purple`；
    `.episode-item:hover` 的内联 #e6e6e6 → `--bg-tertiary`
  - `.file-row` 原本被写过两遍（后一遍覆盖前一遍的 background/transition），
    合并成一块
  - `#dir-advanced` 的箭头 `#dir-advanced-arrow` 没有任何 JS 去转它，
    展开后还指着右边：换成 CSS `details[open]` 驱动的 `.adv-sub-summary`
- **NAS 版标注**：新增 `frontend/README.md` 说明 `frontend/` + `backend/` 是
  NAS 多容器版（React+AntD），当前不在跑；本次改动全部只针对 Windows 版，
  并记下那边已知落后的 5 处（设置写 localStorage 等于没保存、下载目录写死
  Windows 路径等），以后重启 NAS 版时照单处理。

### 修复
- **登录探测与订阅轮询的浏览器抢占**（2026-10-20 开机前审核发现）：
  `douyin_start_login` 里新加的「已登录探测」最初放在函数最前面，
  有两个问题：① 探测要在 pages[0] 上导航/发请求，而订阅下载
  （`_download_once`）与登录探测共用 pages[0] ——「下载中/订阅轮询中
  点扫码登录」会先碰一把浏览器再被拒绝，探测白做还可能干扰在跑的
  任务；② probe 是 await，打破了原代码「检查与置状态之间无 await」
  的原子性 —— probe 的 0.1~2s 里订阅轮询可能恰好醒来开跑，登录流程
  随后 `close_browser()` 直接掐断它。修法：probe 移到 busy/poller 两道
  检查之后，并在 probe 之后、置状态之前**复查**三项（复查段无 await，
  原子性论证继续成立）；对称地验证了轮询侧「拿锁 → 置 running」之间
  也是同步的。新增 4 个时序断言钉住这套约束。
- **`/api/search` 的 count 语义回归**（e2e 实测抓到）：搜索合并改造把
  `limit` 直接透传给 `search_grouped`（= 每平台各搜 limit 条），count=1
  时 3 个平台凑出 2 组返回 —— 老调用方约定的是「最多 count 条」。
  改为分组后按 count 截断，`sources` 仍保留全部来源信息。
- **e2e 测试对两类环境干扰免疫**（不影响产品代码）：
  ① httpx 客户端全量 `trust_env=False` —— 系统 NO_PROXY 带 `[::1]`
  时 httpx 环境代理解析抛 `Invalid port: ':1]'`，fixture 死在启动前；
  ② 网络层重试 —— 本机回环偶发被安全软件 hook WinSock 后静默丢包
  （实测同 server 上 PowerShell 原生 6/6 秒通、纯 socket 5/5 通、
  唯 httpx 连续请求几乎全灭且服务端日志显示请求未到达）。4 次退避
  重试穿过它，连续失败则如实报错。修复后 e2e 从「10 分钟卡死 + 38
  失败」变成 41 秒全绿。
- **已登录时点「扫码登录」窗口闪一下就没了**（2026-10-19 实测反馈）：
  用户已是登录态时点扫码，有头窗口刚打开、`check_login_via_api()`
  第一次轮询就返回 `logged=True`，于是窗口立刻被关 —— 用户看到的是
  「闪一下就没，也没让我扫」，极易判断成「登录坏了 / 窗口弹不出来」。
  改为 `douyin_start_login()` 先探一次登录态：已登录直接返回
  `already_logged`（不启动窗口），前端显示「当前已登录」并提示换账号
  要先退出；探测本身失败不阻断登录（可能正是登录态坏了才要重扫）。
- **登录成功后界面还在转「等待扫码…」**：`_run_login` 判定成功到
  `login_running` 转 false 之间还要关窗口、重拉无头实例（约 2-3 秒），
  前端原先只看 `login_running`，这段时间用户已经登上了、界面还在转圈，
  看起来像卡住。轮询里补一层 `logged_in` 判断，一旦后端确认就切「已登录」。
- **扫码倒计时被浏览器冷启动吃掉**（打包版实测）：`deadline` 原先从
  流程启动时刻算，而「关无头实例 + 冷启动 Chromium + 打开抖音首页」
  在打包版要 3~9 秒 —— 窗口刚显示就只剩一半时间，`timeout` 小的场景
  甚至窗口还没看清就超时，看起来完全是「点了没反应」。
  改成两段计时：`scan_deadline` 在 `open_login_page()` 之后才算，
  `timeout` 如实等于留给用户扫码的秒数；前端显示的 `elapsed` 仍是
  「从点击到现在」的真实秒数。
- **取消/暂停信号被兜底链逐级吞掉**（`bad18da`，一键停止验收的日志抓出）：
  每级 `except Exception` 把 CancelException/PauseException 当"本级源失败"
  继续往下烧，已取消的任务还要走完剩余各级（每首多花 20-40s，且批统计
  把用户取消错记成 failed）。各级补 `except (Pause, Cancel): raise`。
  实测效果：一键停止后队列排空 **1.0s**（修复前观察 60s 未排空）。

### 测试
- 1309 → **1330 passed / 6 skipped**（+21：批停止 9 例含竞态/幂等/404/400、
  试听拦截 9 例含整链让位、取消传播 2 例——反向验证过修复回退则红、
  前端接线静态钉死 4 例 + 时长传递 2 例）。
- 1330 → **1337 passed / 6 skipped**（+7 `tests/test_style_tokens.py`：
  CSS 变量未定义扫描、`.btn-danger` 存在性与去内联红、收藏页去内联 hex、
  textarea 两行 min-height、高级折叠默认收起。前 3 项是对着本次修掉的
  真实缺陷写的反向验证）。设置页结构/控件模式两处回归
  （`test_settings_groups.py`、`test_control_modes.py`）按 2 组 + 首屏 5 项
  的新结构重写，锁死「首屏只有 5 项、其余在折叠内、控件一个没丢」。
- 二次收紧后 **1339 passed / 6 skipped**。新增断言：
  Cookie 路径输入框与「立即读取」必须**不存在**、`settings.js` 里
  不得再有 `data.cookie =` 赋值（防「保存就清登录态」回归）、
  解答页内容块与目录严格一一对应且为 4 块。
- **1346 passed / 6 skipped**（+7 `tests/test_douyin_login_flow.py`：
  已登录短路必须发生在启动有头窗口之前、探测失败要能兜底、
  `already_logged` 必须是 ok=True（否则被 server 转成 409）、
  前端要处理该分支、轮询里要在 `login_running` 中再看 `logged_in`、
  扫码倒计时必须在 `open_login_page()` 之后才开始、
  `scan_deadline_mono` 不得漏进前端快照）。
- **1348 passed / 6 skipped**（+1 B站 +1 布局）：`test_bilibili_login_mirrors_douyin_ux`
  锁住 B站登录五件套 id、旧的手动读 Cookie 交互必须不存在、
  前端要处理 `already_logged` 短路；`test_both_logins_share_one_first_screen_block`
  锁住两个登录按钮同在首屏 `.login-inline` 内、两行 `.login-row`、
  高级折叠里不得再有 B站 副本。
- **1358 passed / 6 skipped**（+10 `tests/test_download_ux_p1.py`：
  匹配度必须是 sort key 第一项、`_match_score` 语义不变（完全等 >
  包含 > 歌手 > 无）、`_stream_download` 必须读 Content-Length 且传
  `file_size`、进度封顶 <1.0、前端处理「总大小未知」、歌单行带 `data-idx`、
  批下载不再关预览、轮询回写每首状态、后端六种状态都有中文文案、
  失败行有独立样式）。前三条是照着**真实缺陷**写的反向验证。
- **1387 passed / 6 skipped**（+15 `tests/test_search_group.py`：
  全角/空格归一化、只剥「安全噪声」而不剥 Live、版本标记识别、
  歌手拆分、跨平台同曲合并、**不同版本拒绝合并**、时长差拒绝合并、
  容差范围合理、缺失歌手/时长仍可合并、分组保序、不链式误并、
  `as_dict` 暴露全部来源、API 返回分组、`search_all` 形状不变、
  前端多源提示）。实数验证：8 条多平台数据正确合并为 6 组
  （稻香三源合一、Live/伴奏/不同时长/不同歌手各自独立）。
- **1402 passed / 6 skipped**（2026-10-20 审核轮 +5）：登录探测顺序
  与竞态复查 3 例、轮询侧置位原子性 1 例、`/api/search` count 语义 1 例。
  同轮修复 e2e 的两类环境干扰后，全量耗时从 ~2 分钟降到 77 秒。
- **1398 passed / 6 skipped**（+11 `tests/test_engine_health.py`：
  失效源（itzo/migu）不得回到下载链、保留的四个源都要接线、
  yt-dlp 必须在最后、搜索层名单含酷我、kugou 不得进搜索层、
  `detect_platform` 有容错、QQ 音乐必须打新端点且 `num_per_page >= 20`、
  酷我文本清洗、`search_songs` 存在）。这些钉的是**联网实测后的决策**，
  源随时可能再变，但至少不会有人把失效源加回去或把修好的端点改回废弃的。
  实测数据见该测试模块的 docstring。
- **1372 passed / 6 skipped**（+14 `tests/test_download_ux_p2.py`：
  retry-failed 端点存在、批任务留曲目快照、快照不漏给前端、
  只重跑 failed、清旧终态与回退计数、重新申请 lane 与重置状态、
  老任务 409、前端按钮与显示条件、`lastBatch` 兜底（batchTask 在批结束时
  置 null 而补下按钮恰在那时出现）、`DOWNLOAD_TOTAL_BUDGET_SEC` 存在且合理、
  `wait_for` 包装、**超时不得与用户取消混淆**、超时要打日志带歌名）。
  实数验证：2 秒预算准确截断 200 秒慢链、`CancelException` 原样透出、
  补下只重跑 s1/s3 而保留已完成项。

## [0.8.0] - 2026-10-17

> 本次围绕音乐源下载链做了根因级修复，并让歌单批量下载的 `batch_size`
> 真正生效。全量 **1307 passed / 6 skipped**，`dist\downloadkit.exe` 已
> 重新打包并做打包版端到端实测。提交：T1 `6611461`、T2 `a21803e`、
> T3/T4 `6769770`、no_proxy 加固 `d27fcd6`、0 字节空壳 `1484710`、
> 交接文档收口 `b82e51c`、motion_photo 补漏 `5808517`。

### 新增
- **下载队列按批独立并发额度（lane）**：歌单批量下载的 `batch_size`
  此前只被记进任务信息，真实并发恒为全局 `max_concurrent=3`。现在批任务
  走自己的独立额度（`DownloadTask.lane`），batch_size=5 就是 5 路并发，
  且与全局额度互不挤占。368 首歌单全量实测：全程稳定 5 路、368/368 成功、
  0 失败、28.1 分钟。取额度从派发循环移入 `_process_task`，避免某批占满
  时队首阻塞拖垮其他任务。
- **死源短路（冷却窗口）**：itzo（`music.itzo.cn` DNS 已不解析）与 migu
  （接口返回 SPA 壳）此前每首歌都白烧一次完整超时，368 首要等约 2 小时。
  连接级失败/非 JSON 响应后进入 600s 冷却，窗口内直接跳过，窗口过后自动
  重试一次（域名/接口恢复即自愈）。

### 修复
- **motion_photo.py 3 处漏网 CREATE_NO_WINDOW**（`5808517`）：ffmpeg 转码 /
  ffprobe 取尺寸 / ffmpeg 缩放挂在抖音实况照片合并主路径（默认开启），打包版
  下载实况照片会弹黑框。补标志并新增 `tests/test_no_window_coverage.py`
  全仓静态扫描（实测 15 个调用点，漏即红）防再犯。
- **kuwo 搜索恒 0 条**：`search.kuwo.cn/r.s` 返回的是**单引号伪 JSON**
  （实测 4110 个单引号、0 个双引号），原实现 `json.loads` 必然失败、
  逐行兜底又匹配不到，导致 kuwo 搜索级从未真正命中过。改用
  `ast.literal_eval` 解析（不能用 replace 引号——会破坏内容里的撇号）；
  直链兜底新增官方 `antiserver.kuwo.cn/anti.s`（实测可用，置于链首）。
- **kugou 全链路失效**：真正的病根不是"第三方源全挂"，而是 `_find_hash`
  恒取 `items[0]`，命中的往往是 VIP 曲（`Privilege=10`），官方接口对它们
  返回"需要付费"。改为**优先挑免费曲**，并把两个一直可用、却从没被接进
  兜底链的官方接口（`trackercdn.kugou.com/i/v2`、`m.kugou getSongInfo`）
  补上。实测 5/5 拿到真 MP3（修复前 0/6）。
- **general.max_concurrent 死配置**：设置页与 CLI 都能改（1~10），但
  server 从不读回，队列恒用硬编码 3。现在启动时读取并应用、设置更新时
  热生效。
- **歌单批任务永不终结**：批状态一直停在 `downloading`，前端进度条永远
  转。现在全部曲目到终态后置 `done` 并释放 lane。
- **打包版启动崩溃**：环境里带方括号的 `no_proxy`（如 Windows 约定的
  `[::1]`）会让 httpx 0.28 在解析时抛 `InvalidURL: Invalid port ':1]'`，
  而 `netease.py` 在**模块级**构造 AsyncClient —— 导入包即失败，表现为
  双击 exe 弹「启动失败」。`downloadkit/__init__.py` 在包导入最前面剥掉
  方括号条目（语义等价），兼容任何注入方。
- **取消/失败留下 0 字节假歌**：`_stream_download` 先建文件再流式写入，
  写出首字节前被取消/失败就留下 0 字节 `.mp3`（文件列表里显示成"能看见、
  播不了"的假歌）。`download_song` 失败/取消时清掉空壳，非 0 半截文件
  保留（断点续传依据）。
- **异常不再静默**：kuwo/kugou/migu 降级分支的 `logger.debug/info` 按
  §3.4 约定提为 `logger.warning` 并带 `type(e).__name__`。

### 测试
- 全量 **1309 passed / 6 skipped**（较 v0.7.0 基线 1278 净增 31 例）：
  新增 `tests/test_batch_concurrency.py`（11）、`test_platforms.py` kuwo/kugou
  回归 + 死源短路（若干）、`test_no_proxy_sanitize.py`（4）、
  `test_downloader.py` 空壳清理（4）、`test_no_window_coverage.py`（2）。
  注：`test_douyin_browser*` / `test_douyin_e2e` 3 个文件需要独占 browser
  profile，**打包 exe 在运行时它们会挂起**——exe 关闭时跑全量 1309/6，
  exe 运行中排除后 1281/3（本批发版前实测口径）。
- 打包版端到端实测（毒化 no_proxy 环境启动 + 单曲 + 5 路批量 + 取消）全部通过。

### 文档
- `docs/T3-368首歌单全量实测记录-2026-10-17.md`：全量跑的并发曲线、源命中
  分布、数据质量点（3 首源侧仅 5-6s 试听、2 次 kuwo CDN 410）。

## [0.7.0] - 2026-10-16

### 新增
- **补齐四块测试空白**（v0.6.0 遗留的 4 个测试任务 T1–T4，纯测试无功能改动）：
  - **服务端 `/api/cookies/*` 单测**（`tests/test_server_cookies.py` 16 例）：`open-login` 平台 URL 分支与 `webbrowser.open` 异常兜底、`load-from-browser` 的文件/浏览器/读取失败三路径、`save` 落盘与参数校验；monkeypatch `webbrowser.open`（`webbrowser` 是函数内局部导入，只能在 `webbrowser` 模块上打）和 `pathlib.Path.home`（把保存路径引到临时目录，不污染真实 `~/.downloadkit/`）
  - **平台适配器单元测试**（`tests/test_platforms.py` 45 例）：netease 解析函数 18 例 + 静态方法 6 例、qqmusic `match_url`/`extract_playlist_id` 4 例、migu `_clean_artist` 4 例、gequbao `_find_aid`/`_parse_app_data`/`_extract_download_url` 7 例、itzo 搜索匹配 5 例。**全部直连模块纯函数，不发网络请求**；测试按实际行为修正了三处先验（`_parse_song_item(None)` 返 None 而非抛异常、`_parse_year(0)` 返 0 而非 1970、gequbao 正则要求 `<a href="/music/NNN">` 格式）
  - **search / download / playlist E2E**（`tests/test_e2e_full_flow.py` 扩 4 条链路 16 例）：真起 uvicorn 端口 8792 复用 module 级 fixture，验参数校验（缺字段 422、空值 400）与响应结构（`songs[]` 含 title/artist/platform/song_id、`task_id` 返回、未知任务 404、`song-info` 正确提取网易云与 QQ音乐的 song_id/platform）；离线环境对网络依赖路径做容忍（歌单解析 200 或 400 皆可）
  - **书签导入服务端单测**（`tests/test_server_bookmarks_import.py` 13 例）：直连 `api_bookmarks_import` 路由，覆盖正常树结构与统计、空/纯空白/非书签 HTML/0 条 http 链接四个 400 分支、BOM 前缀剥离、丢 DOCTYPE 的工具导出、`javascript:`/`ftp:` 不计数、空标题 `<a>` 不计数、残缺 HTML 靠 `close()` flush 未闭合标签保留已解析部分
- **版本号同步到 0.7.0**：4 处（`pyproject.toml` / `cli.py` `version_option` / 关于页 / `downloadkit.iss`），由 `tests/test_version_sync.py` 钉死

### 测试
- 全量 **1245 passed / 7 skipped**（1252 collected = 1214 单元/CLI + 38 离线 E2E），较 v0.6.0 的 1216 净增 29 例
- `TESTING.md` 计数改为实测真数，并纠正 1.1 节历史虚高（原写 ~805，实际收集 1252）

## [0.6.0] - 2026-10-16

### 新增
- **CLI 收藏歌单命令 `collections`**（P5-7；此前收藏只能在界面里操作）：`list` 列全部歌单、`show <ID>` 看详情与缓存曲目（`-n` 截断）、`add <链接>` 收藏（`-n` 自定义名称）、`rename <ID> <名>` 改名、`rm <ID...>` 删除（摊开列出目标并确认，`--yes` 跳过）、`refresh <ID...>` 重新解析并替换缓存曲目
  - 走 HTTP：歌单缓存在**服务端**的 `~/.downloadkit/collections.db`，而且 `add` / `refresh` 都会真去解析歌单（网络 + 各平台适配器），CLI 自己再实现一遍就是两套解析逻辑，两边对不上时谁也说不清哪个是真的
  - **退出码沿用「状态查询」组的约定**：「歌单不存在」「歌单解析失败」是业务结果而不是「没做成该做的事」，打完提示退出码仍是 0；只有用法错误（ID 不是整数、参数缺失）才是 2。与 sniff / bookmarks / proxy-test 那组探测器的「没抓到就 1」不混用
  - 实测处理三个点：① 歌单 ID 直接拼进 `/api/collections/{id}`，非数字会回 404 —— 用户以为「歌单不存在」其实是 ID 敲错了，本地拦下并分开说；② `rm` 逐个 DELETE（没有批量端点），先 GET 列表把 ID 换成「ID + 名称 + 链接」再确认，全都不存在时连确认都不问；③ `list` 表格不放 URL（60+ 字符会把名称列挤没，真正要复制的是 ID，完整字段 `--json` 都有），歌单链接本身走 `click.echo` 不走 `console.print`
- **修复：歌单收藏模块两个真 bug**（此前整个仓库没有一处覆盖 `downloadkit/collection.py`，一直没人发现）
  - `refresh_collection` 的 SELECT 少了 `auto_name` 却去读它 → 必然 `IndexError`，**`POST /api/collections/{id}/refresh` 从来就没工作过**，每次刷新都是 500
  - `_run_async` 的 `except RuntimeError` 罩住了整个 try 块，把解析器抛的 RuntimeError 当成「没有事件循环」再跑一次 `asyncio.run`，真报错被盖成 `asyncio.run() cannot be called from a running event loop`（DrissionPage 一类浏览器驱动很爱抛 RuntimeError）。收窄 except 作用域，实测 OLD/NEW 对比：`OLD: asyncio.run() cannot be called from a running event loop` → `NEW: 真正的错误`
  - `tests/test_collection_refresh.py` 11 例：刷新成功、清空旧曲目再插新的、`song_count` 同步、`auto_name` 开/关对名字的处理、解析失败保留旧缓存、`_run_async` 三种异常路径
- **离线实测手法**：替身只挂 `downloadkit.collection.parse_playlist` 一个点，于是真 FastAPI 路由、真 URL 去重、真 SQLite 写入、真曲目缓存、真刷新逻辑全照跑，只有网络解析是假的；改替身读的 JSON 就能让 refresh 真的把曲目数改掉。`tests/test_cli_collections.py` 50 例；离线实测 64/64（建/删/改名/刷新都直接读 `collections.db` 对账，含级联删曲目、刷新前后用不同数据以证明替换是真的），全量 1006 passed
- **CLI 下载历史命令 `history`**（P5-7b；此前历史只能看界面）：**先补服务端 5 个端点**——`GET /api/history?limit=&offset=` 列表、`POST /api/history/search?keyword=` 搜索（query 参数）、`DELETE /api/history/{id}` 删单条、`POST /api/history/clear` 清空、`GET /api/history/count` 计数；CLI 暴露 `list [-n] [-o]`、`search <关键词> [-n]`、`rm <ID...>`、`clear`、`count`；退出码沿用「状态查询」组的 0；两个坑：search 端点是 query 参数不是 JSON body、rm 判断 ID 存在性要 GET list 不能靠 count；`tests/test_cli_history.py` 29 例；离线实测 29/29
- **P5-8 收尾**：`download` / `playlist` 命令补 `-o/--output` 输出目录选项，`downloader.download_song` 同步支持 `output_dir` 参数；全命令 `--help` 中文化（search/download/playlist/douyin 等命令此前混有大量英文 docstring 和提示文案）；新增 `tests/test_cli_music.py` 12 例覆盖 search（选曲/空结果/退出）、download（URL 校验/-o 传递）、playlist（下载/取消/空歌单），底层异步函数用协程替身替换不发起真实网络请求
- **P5-9 书签批量探测 `bookmarks probe`**：`bookmarks probe <文件> [--l2] [--no-l2] [--urls] [-n/--limit] [--json]`，从书签 HTML 提取链接并批量探测可用流（L0 直链 → L1 静态 → L2 浏览器，三层降级），轮询进度后展示命中/未命中表格；退出码沿用探测器组约定（exit 1 连不上）；`tests/test_cli_bookmarks_probe.py` 9 例
- **CLI 设置命令 `settings`**（P5-6；此前改配置只能在界面里点）：`get [键]` 看配置（不给键全量列出、给键只回值，`--json` 原样返回含系统代理探测）、`set <key> <值>` 改配置、`proxy-test [代理地址] [--url 目标]` 测代理或直连通不通（不给地址就是测直连）
  - 「Cookie 路径设置」= `cookie.douyin_path` / `cookie.bilibili_path`，由通用 `set` 覆盖，不单独开命令
  - 走 HTTP：配置文件在**服务进程**的 HOME 下，CLI 自己写会写到另一份配置里；而且有些项保存后是服务进程当场改内存的（`history_max_records` 保存时就 `update_max_records`），直连模块只会弄出「文件改了、内存还是老值」的分裂
  - **`/api/settings/update` 只收 `general`/`proxy`/`cookie`**：传 `subscription` 时 `config` 为空，它照样回 `{"status": "ok"}` 却什么都没写 —— 假成功，本地拦下并指向 `subscribe poller on|off|set`
  - **`set` 按该键默认值的类型解析**（bool 认 on/off/yes/no/1/0）：int 写成字符串下次读的人 `int()` 直接炸；bool 更要命——`bool("false")` 是 True，等于把开关悄悄反了。数值范围抄产品自己的限制（`index.html` 的 min/max），`max_concurrent < 1` 会让下次启动的 `asyncio.Semaphore(0)` 把所有下载卡死
  - 实测修掉四个坑：① **`proxy.mode` 写非三态值会被 `resolve_mode` 静默忽略**（设了等于没设），必须收口当场报错——而它恰恰是命令行最该能设的一个（界面三态落盘字段，`DEFAULT_CONFIG` 里没有）；② **下载目录键先过服务端 `download-dir-info` 再落笔**，顺序反了就把配置指向用不了的路径；③ **回执读服务端返回的实际存值**而不是把自己刚发的再念一遍，对不上就不喊成功；④ 全量列出走 `click.echo`——键值是路径，rich 按 80 列折断了就不是原值（P5-5 流地址同一个坑）
  - 退出码沿用 P5-5 的分组语义：`proxy-test` 是探测器（服务端**永远回 200**，通不通在 body 的 `ok` 里）→ 0 通 / 1 不通；键不存在、类型不对、范围越界是用法错误 → 2（走 stderr）
  - `tests/test_cli_settings.py` 65 例（含「键表里每一项都得能设进去」的全键遍历，漏一项就是死键）；离线实测 67/67（配置**真落盘**：每步 `set` 后用 `tomllib` 读回 `config.toml` 比对，被拒的用例按字节数断言一个字节都没写；`proxy-test` 只打本地起的 HTTP 服务或没人监听的端口，全程 0 外网请求），全量 945 passed
- **CLI 嗅探与书签 `sniff` / `bookmarks`**（P5-5；此前嗅探和书签导入只能在界面里做）：`sniff <url>` 真实浏览器深度嗅探（`-t/--timeout` L2 预算、`--json` 原样返回）、`bookmarks import <文件>` 导入浏览器导出的书签 HTML 并批量解析出全部链接（默认缩进树视图、`--urls` 去重一行一个管道友好、`-n/--limit` 截断、`--json`）
  - 走 HTTP：L2 嗅探用的是服务进程里那个 DrissionPage 浏览器单例（`_lock` 串行、headless/有头按站点在进程内记忆），CLI 自己再起一份就是两个浏览器抢资源，还会丢掉「这个站回退过有头」的进程内记忆
  - **退出码按组定语义**：这一组是探测器——没抓到流、导不进链接都是「没做成该做的事」→ 1（含连不上），脚本据此分支不必解析中文；与 `queue`/`subscribe` 那两组「状态查询查到空也算成功」的 0 不冲突，各自写进 docstring
  - 实测修掉五个坑：① 流地址必须走 `click.echo` 不能走 `console.print`——m3u8 动辄上百字符，rich 按 80 列会从中间切断，复制出来是断地址（P5-2 Task ID 同一个坑，那次是 `no_wrap`，这里整行本身就超宽只能绕开 rich）；② 客户端超时要给足 L2 预算余量，退成默认 30 秒会「服务端还在干活、客户端先报超时」；③ `nav_failed`（死域名）与被 WAF 拦必须分开提示，否则用户对着打不开的地址反复重试；④ 书签解码 UTF-8 **真解不开**才退 cp936，反着来会静默出乱码却照样解析成功，`--json` 侧本地失败也要吐 `{"error": …}` 而不是走 stderr；⑤ 书签标题带方括号不 escape 会被 rich 当标记吃掉
  - **离线实测用替身嗅探器**挂在 `server.sniff_l2` 上，真实路由、真实 `is_http_url` 校验、真实 `timeout` 裁剪、真实序列化全照跑，替身把裁剪后的 timeout 记进文件用来断言 `-t 999` → 60、`-t 5` → 10；书签侧不换任何东西，真写文件真走服务端 `parse_bookmarks_html`（含 cp936 解码链路与三个 400 分支）
  - `tests/test_cli_sniff.py` 55 例；离线实测 56/56（服务未起先测连不上），全量 880 passed
- **CLI 文件管理命令 `files`**（P5-4；此前删文件只能在界面里点）：`ls [分类]` 列下载目录（分类 music / videos / images / animated / others，按修改时间倒序，`--json` 纯 stdout 管道友好）、`rm <路径...>` 删文件（删之前摊开列出目标并确认，`--yes` 跳过确认）、`open <路径>` 用系统默认程序打开（`--dir` 改为打开它所在的目录）
  - 走 HTTP：下载根目录由服务端按配置算出（`get_download_dir()`，可能指向 NAS、也可能带自定义分类子目录），CLI 本地猜路径很容易对不上；路径安全同样交给服务端 `safe_delete_path` 统一拦，CLI 不重复实现一遍安全逻辑
  - 实测修掉三个坑：① `batch-delete` 逐条记账——单条失败整个请求仍回 200（逐条 `errors`），所以删失败必须逐条列出来，否则用户以为全删干净了；② 文件名是用户内容，`坏[1].mp3` 不 escape 会被 rich 当标记吃掉，显示的名字就和真实文件名对不上；③ 容器 / headless 环境下 `open` 弹不开程序，服务端只回「文件在哪」，CLI 照原样转述而不是谎称「已打开」
  - `tests/test_cli_files.py` 60 例；离线实测 49/49（真铺 6 个媒体文件真删 + 收尾按磁盘清单比对），全量 825 passed
- **CLI 订阅命令 `subscribe`**（P5-3；此前订阅只能在界面里操作）：`add <链接|sec_uid>` 加订阅（默认抓主页拿昵称，`--no-profile` 跳过、`--scope`/`--backfill` 定范围）、`list` 列订阅 + 总览、`remove` / `rm` 取消、`scope` 改下载范围（`new` / `backfill N` / `all`）、`check <创作者>` 单查（`--dry-run` 只看不下载）、`check-all` 全查、`poller` 定时器（裸命令看状态，子命令 `on` / `off` / `set`）
  - 与 `queue` 命令组同源走 HTTP：浏览器实例和定时器轮次都活在服务进程里，CLI 不直连模块；连不上服务给「这个命令需要 DownloadKit 正在运行」+ `--server` 指引，而不是裸 traceback
  - **范围短写只做翻译不做校验**：`new`→`only_new`、`backfill`→`backfill_n`、`all`，真正的合法性由服务端 `validate_scope` 定夺；`backfill` 缺 N / 非 backfill 多给 N / 未知值一律本地拦截不发请求。范围改成 `all` 需确认（`--yes` 跳过），创作者已配 `all` 时 `check` 同样要确认
  - 实测修掉四个坑：① `check-all` 不给 `--scope` 时 body 必须传 `scope: None`（传空串服务端 400）；② `poller set` 只给 `--daily-at` 推断 `daily_at`、只给 `--interval` 推断 `interval`、两个都给必须显式 `--mode`；③ 创作者解析三层「昵称精确 → 唯一前缀 → 唯一子串」，多义或无命中一律列候选绝不猜；④ rich 80 列折行会把「现有 5 个作品」从中间切断，实测断言必须折行免疫
  - **离线实测改用替身浏览器**：先试的「禁用 Chromium」方案不成立——`PLAYWRIGHT_BROWSERS_PATH` 指空目录只会让启动时预热失败，代码会回退 `channel="msedge"` 启动系统 Edge（`douyin_browser.py:298`），照样产生真实抖音流量。改为在 `import server` 之前把 `downloadkit.douyin._browser_instance` 换成替身对象，`get_browser()` 见实例非空直接返回、`DouyinBrowser.start()` 根本不会被调用；替身读一个 JSON 配置，于是「建基线」「发现新作品」「掉登录态」这些分支能在同一次起服务里反复触发，而 `check_creator` 全套真实逻辑照常跑。订阅库再用 `USERPROFILE`/`HOME` 重定向隔离
  - `check-all` 撞 `LoginRequired` 会 break：只记 1 条失败，`total` 仍是创作者总数（实测 2 个创作者 = 「创作者 2 · 失败 1」+ 显式 `stopped_at`），不会假装后面几个检查过了
  - `tests/test_cli_subscribe.py` 101 例；离线实测 106/106（替身浏览器、全程 0 下载任务、真实订阅库 mtime 未变），全量 765 passed
- **CLI 队列命令 `queue`**（P5-2；此前队列只能在界面里操作）：`queue list [all|active|done|failed]` 列任务（`--json` 纯 stdout 管道友好）、`pause` / `resume` / `cancel` / `retry` 单任务操作、`retry-failed` 一键重试全部失败（`retried`/`orphaned` 转述）、`rm` 移出列表、`open` 打开产物文件并对齐界面「打开成功才移除」的行为
  - 新增全局 `--server`（环境变量 `DOWNLOADKIT_SERVER`，默认 `http://127.0.0.1:8765`）
  - **队列状态是服务进程的内存态**（`download_queue.active_tasks` + `server._downloads`），CLI 一律走 HTTP 读写正在运行的服务，不直连模块（直连只会看到空队列）
  - 实测修掉三个坑：① rich 在 80 列终端会把 40 字符 Task ID 压没 → ID 列 `no_wrap` 全长可见、失败原因挪到表格下方整行显示；② `pause`/`resume`/`cancel` 服务端是 fire-and-forget（`DownloadQueue` 只记标志位，任务不存在也回 200）→ CLI 先查队列拦下不存在任务，不给假成功；③ 连不上服务给中文指引（`--server`）而不是裸 traceback
  - `tests/test_cli_queue.py` 24 例；离线实测 22/22（真起服务 + 真实入队下载 + headless open-file），全量 660 passed
- **CLI 视频命令 `parse` / `video`**（此前 CLI 只有音乐四命令，视频链路只能走 UI）：
  - `downloadkit parse <url>`：解析不下载，覆盖抖音/B站/YouTube/小红书/通用网页（generic 兜底），显示标题/作者/时长/封面/可用格式。选项：`--json`（机器可读，管道友好）、`-e/--episodes`（展开选集，与 `/api/video/episodes` 同参）、`--referer`（generic 防盗链）、`--name`（命名提示 → suggested_name）
  - `downloadkit video <url>`：解析+下载。选项：`-q best/1080/720/480/360`（YouTube/generic）、`-o` 输出根目录（抖音再建 videos/images/animated 分类子目录，其余平台直接落该目录）、`-e` 展开选集批量下载 + `-n 1,3 / 1-5 / a` 选集、`--referer`、`--name`
  - 平台分发抽到新模块 `downloadkit/video_service.py`（`detect_platform` + `parse_url` + `download_parsed`），输出结构与 `/api/video/parse` 响应契约对齐；`server.py` 的本地 `detect_platform` 改为 import 自该模块（行为 100% 不变）。HTTP 路由层的平台分发保持不动——它耦合任务队列与下载历史，该区域零测试覆盖，重构收益不抵回归风险
  - 顺带修正 `main()` docstring（原文谎称支持 Bilibili/YouTube/Xiaohongshu，实际此前无视频命令）
- **修复（随 CLI 暴露）：INFO 日志污染 CLI stdout**——`downloadkit/logger.py` 在 import 时就给 `downloadkit` logger 挂了 stdout handler（INFO 级），server 服务端这样正合适，但 CLI 的 stdout 是给用户/管道看的：INFO 日志盖过 rich 界面，`--json` 时直接产出非法 JSON。CLI 启动时把该 logger 压到 WARNING（`--json` 模式压到 ERROR），并加 `-v/--verbose` 一键恢复详细日志
  - 实测：离线测试场（本机 3 mp4 + http.server）覆盖直链解析/JSON 输出/选集展开/单集下载/批量下载，加抖音图文真实链接解析+下载，30/30 PASS；新增 `tests/test_cli_video.py` 43 例（平台分发/各平台输出结构/落点透传/选集选择/server-CLI 共用同一 detect_platform）

### 修复
- **`download_content` 的 `output_dir` 被静默忽略，CLI 的 `-o` 形同虚设**：该参数的 docstring 标着「已废弃，现在使用分类子目录」，但参数本身还在、且各分支一律改用 `get_download_subdir()`——调用方传什么都落空，实测连传三次都写到配置目录。改为新增 `_resolve_out_dir(category, output_dir)` 统一解析：`None` → 仍走配置的分类目录（**含 `download_dir_video` 等自定义子目录，历史行为 100% 不变**），指定 → 落 `output_dir/{videos,images,animated}/`。同步把 `server.py` 两处原本传 `get_download_dir()` 的调用改为不传（传了会绕过自定义分类目录），`fetch()` / `download_video()` 默认值改为 `None`，CLI `-o` 默认改 `None` 并修正 help 文案（原写着 `default: ./downloads` 却不生效）。实测：指定目录 5/5 落对位置且零泄漏、`None` 回到配置目录、重复调用不下第二份
- **图文扩展名与实际内容不符（`.jpg` 装的是 WEBP）**：`resolve_note` 返回的 `file_ext` 写死 `jpg`，但抖音图文接口实际返回 WEBP（实测 5/5），于是文件名与魔数不一致——看图软件靠嗅探能开，按扩展名判断的工具会认错。落盘后按魔数校验，不符则**只改名不重编码**（不引入有损压缩、不依赖可选的 Pillow），支持 jpg/png/webp/mp4。配套修 `_existing_target`：候选名（`.jpg`）不存在时按同名 stem 找其它媒体扩展名，否则改过名的文件会在下次被认成「不存在」而重下出第二份；`tests/test_douyin_output_dir.py` 22 例覆盖
- **断点续传跨源拼接（可能产出损坏音频）**：`_stream_download` 原先只要目标文件存在就带 `Range` 续传，但五级回退共用同一个文件名——前一源写了半截、后一源支持 206 就会从半截处接着写，两段不同音频被拼进同一个文件。改为记录「半截文件属于哪个源」，只有**同一个 URL** 才续传；换了源或来源不明（进程重启）一律丢弃重下（宁可多下一次，也不产出拼接坏文件）。同源续传与未知来源重下均有回归脚本验证
- **取消/暂停被当成「这一级失败」**：`_stream_download` 的 `except Exception` 连 `CancelException` / `PauseException` 一起吞掉，用户点取消后引擎会继续试下一级源接着下。改为这两类异常先于通用捕获向上抛
- **itzo 兜底源与 Step 1 完全同源，等于白跑一级**：itzo 固定请求 `type=netease`，返回的就是 `music.163.com/song/media/outer/url`，VIP 歌曲必然和 Step 1 一起吃 HTML。改为按优先级尝试 `("qq", "netease")`——`type=qq` 返回带 vkey 的真实 QQ 直链（独立源），netease 留作偶发网络失败时的二次机会
- **非 MP3 内容被写成 `.mp3`**：itzo 的 QQ 直链是 m4a，原先会原样落盘成 `.mp3`（文件名与内容不符、ID3 也打不进去）。落盘后按魔数校验，非 MP3 则用 ffmpeg 转码为 MP3；转不出来就丢弃并让位给下一级源（ffmpeg 缺失时同理）
- **yt-dlp 兜底「下成功了却报失败」**：命令带 `--max-downloads 1`，yt-dlp 下载完成后以 rc=101（Aborting remaining downloads）退出，老逻辑要求 rc==0 才认，把完整落盘的音频报成 `All yt-dlp sources exhausted`。改为以产物文件是否本次新写出为准（大小 + mtime 指纹，避免误认上次中断的残留），退出码只用于报错信息；同时复用 `generic_video._yt_dlp_cmd()` 定位 yt-dlp（修掉 frozen 下可能 spawn 应用本体的隐患），并把原先写在 `return` 后面永远执行不到的 stderr 日志挪到会执行的位置
- **歌曲宝（gequbao）全链路失效**：站点改版后搜索页去掉 `data-aid`、音乐页不再内嵌 mp3 直链，直链改由内联 `window.appData` 的 `play_id` 换取。已适配 `POST /member/common-play-url`（`id=play_id, purpose=play`），解析人机验证/次数用尽等业务码并优雅跳过；换到的酷我 CDN 直链**带 gequbao Referer 会 403**，链路依赖 `_stream_download` 只对 163 加 Referer 的现有行为（代码内已注明）。另修 GET 偶发 `Server disconnected` 导致的 ReadTimeout——改为有限重试并重开连接，去掉每次下载往工作目录写调试 HTML 的 `_dump_debug`
- **咪咕（migu）源每次下载刷一条 ERROR**：旧搜索接口改版后 301 到 `/v5` SPA 壳，`resp.json()` 必然 `JSONDecodeError`。改为先按 content-type 判断非 JSON 响应，识别为该源已失效并返回 None（INFO 一条），让位给 yt-dlp；请求层异常同样兜住不再上抛

## [0.5.0] - 2026-10-04

### 新增
- **批量资源嗅探下载（P0~P5）**
  - 通用视频解析下载引擎：L0 直链 → L1 yt-dlp 静态解析 → L2 浏览器嗅探三层降级，任意网页视频/图文链接可解析下载
  - 浏览器书签导入：按文件夹勾选 → 批量并发探测（三层降级流水线、实时进度、可停止）
  - 播放页选集展开（静态提取三级回退）→ 勾选探测 → 批量下载，按剧名建子目录落盘
  - 选流勾选：多条流命中时手动选择入队；解析期 Referer 全程透传（防盗链站）
  - 深度嗅探入口：解析失败一键 L2（DrissionPage + Edge 过 WAF），命中结果内嵌展示
- **影视解析独立成主导航 Tab**：书签导入 → 探测 → 批量下载的影视链路从「资源解析」拆出
- **影视解析 Tab 支持手动输入链接**：顶部与资源解析同款多行输入框（单行回车解析一条、多行自动批量），解析结果、失败态兜底按钮与嗅探结果全部落在本 Tab 容器；下方保留书签批量导入，两段以分节线分隔
- 订阅与设置增量（P1~P3）：代理三态与测试连接、队列一键重试全部失败、设置导出/导入、解答页搜索、托盘菜单快捷项、订阅卡片上次检查状态、音乐页/资源页下载按钮状态统一

### 变更
- **社交解析合一**：「单个链接 / 批量下载」两个模式合并为一个多行输入框——单行回车解析一条，多行每行一个链接自动批量（Shift+Enter 恒换行），输入框 1~6 行自适应
- **文案一致性**：进行时态统一（横幅「正在 X…」、按钮「X 中…」、省略号统一全角 …）；资源解析 hint 与控件对齐（原 hint 声称支持多行、控件却是单行）；书签 0 链接空态提示
- **解析请求整体超时**：AbortController 超时（单条 120s、批量按条数放宽、嗅探 120s、选集 150s），超时转可读错误并给深度嗅探/展开选集兜底，不再无限转圈
- **慢接口耗时日志**：解析/嗅探类 4 个接口记录起止耗时（其他接口 >5s 也记），配合阶段日志定位「一直解析」类问题

### 修复
- **打包版解析影视链接「一直解析」超 2 分钟 + 中途弹「已在运行」窗口**：frozen 下 yt-dlp 子进程命令拿 `sys.executable` 当解释器，spawn 出的是 downloadkit.exe 本体 → 撞单实例锁弹模态框、父进程 45s 超时。修复为同目录/PATH 查找独立 yt-dlp，都没有时降级进程内 Python API（输出与 `--dump-json` 对齐，开发环境行为不变）
- **exe 排障日志缺失**：windowed EXE 里应用 logger（server / downloadkit.*）root 上无人接收，[API] 耗时行、[Generic] 阶段行、下载开始/完成行全部丢失——run.py 给 root 挂文件 handler 接进 downloadkit.log
- 死端口 L2 探测误报 WAF（导航失败页提前退出 + 三层错误文案区分）；WAF 类 miss 自动重试 1 次

### 打包
- PyInstaller 收全 DrissionPage（延迟 import 动态子模块）与 yt_dlp（extractor 插件），构建预检清单同步

### 测试
- 全量 pytest 561 passed / 6 skipped（新增 yt-dlp 命令分支与进程内降级分派 7 例）
- 8899 本地源闭环：书签导入 → 探测 10/10 → 选集展开 → 批量下载 ftyp 校验 PASS
- exe 实测：解析 1.7~3.5s 内返回、全程无第二实例无弹窗；双开正确识别并激活已有实例；UI 三 Tab 走查 console 0 错误、0 个 4xx/5xx

## [0.4.1] - 2026-09-27

### 修复
- **创作者订阅「订阅」「预览」一按就报
  `argument of type 'DouyinBrowser' is not iterable`**：`subscription_service`
  调 `resolve_short_url(browser, text)` 时实参顺序写反了，而签名是
  `resolve_short_url(url, retries=3, browser=None)`，于是 url 收到的是浏览器
  对象，函数里 `if "v.douyin.com" not in url` 直接 TypeError。两个按钮都先走
  `_resolve_sec_uid()`，所以一起炸
- 同一处还把**整段分享文案**当 URL 传了进去：httpx 对没 scheme 的输入不报错，
  而是拼出相对路径、send 时才失败 → 白跑满 3 次指数退避（约 6 秒）→ 浏览器
  兜底也失败 → 最后报一句误导性的「短链跳转后没找到创作者 ID」。现在先抽出
  纯短链再传，`resolve_short_url` 入口也加了规整兜底
- `build/test-exe-tray.py` 在中文（GBK）控制台打印 `«»` 抛
  `UnicodeEncodeError`，脚本崩在第 7 步：保留原编码、打不出的字符替换成 `?`，
  4 处 `«»` 换成 ASCII `[]`
- 窗口 1280×800 且默认落在屏幕左上角（pywebview 不传 x/y 的默认行为）：
  改为 1120×700，并按工作区（扣掉任务栏）居中，另加 `min_size=(1000, 640)`
  防止拖太小把布局挤烂

### 优化
- **下载目录归到总文件夹**：默认根目录 `~/Downloads` → `~/Downloads/DownloadKit`，
  `music` / `videos` / `images` / `animated` 四个分类目录收进总文件夹，
  不再直接散落在系统下载目录下
  - 旧配置值（`./downloads/*`、`~/Downloads/*`）启动时**一次**跳到最新默认
  - 旧分类目录里的已有文件一次性搬进总文件夹：同名改名 `(1)` 绝不覆盖，
    单个搬不动的留在原地、源目录非空绝不删除，Docker（`MUSIC_DL_DIR`）跳过
  - 设置页改总目录时，没单独自定义过的分类目录跟着一起改
- `test-exe-tray.py` 的下载红线基线跟随新路径 `Downloads\DownloadKit\videos`

### 测试
- 新增 `tests/test_resolve_sec_uid.py`（12 例）：钉死上面两层根因。
  此前 11 处 `resolve_short_url` 用例全是直接调函数，没有一条走
  `_resolve_sec_uid` 这个唯一调用方，所以这个 bug 一路溜到了线上
- 新增 `tests/test_download_dirs.py`（20 例）：默认值、配置多跳迁移、
  文件搬迁三条安全红线、幂等
- 全量 `pytest`：**249 passed, 6 skipped**

## [0.4.0] - 2026-09-26

### 新增
- 抖音创作者订阅与自动增量下载（A1-A5）：用 `baseline_max_id` 水位线
  只捡基线之后的新作品，首次订阅只建基线、不回补历史；检查串行不并发，
  避免撞抖音限流
- 抖音扫码登录，登录态持久化在独立 profile，跨重启复用（扫码只需一次）
- 抖音浏览器启动链：优先系统 Edge，Playwright 自带 Chromium 兜底，
  两者都不可用时给出含操作指引的报错
- Windows exe 一体化打包（PyInstaller onefile），playwright driver
  随包分发，双击即可用抖音
- 歌单收藏、下载后元数据补全与 ID3 标签写入
- 设置页目录选择与 Cookie 登录流程
- NAS Docker 部署路径与下载目录挂载
- 打包前环境预检 `build/check-build-env.py`，exe 实测
  `build/test-exe-douyin.py`（登录态、订阅读取、真实抓取）
- 开机自启动：写 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run`
  （当前用户，不弹 UAC），设置页开关勾完立即生效，非 exe 模式如实提示
  不可用而不是让用户点了没反应；注册表测试打在临时键上，不碰用户真键
- 关闭窗口时最小化到托盘（pystray）：窗口收进后台、订阅轮询与下载不中断，
  托盘菜单提供「显示主窗口 / 退出」；未开启该开关时关闭仍等于退出，
  原行为不变。exe 实测 `build/test-exe-tray.py`（注册表读写、托盘创建、
  WM_CLOSE 两种关闭路径、红线复核）
- 新手使用说明（图文）`docs/使用说明.md`：覆盖启动、扫码登录、订阅、
  自动检查、下载目录、开机启动与托盘、常见问题，4 张实测截图存
  `docs/images/`；README 顶部给入口（小白不会自己去翻 docs/）
- 静态资源引用一致性测试 `tests/test_static_refs.py`：扫描 9 个 JS 文件
  约 190 处按 ID 取元素的写法，断言目标真的存在于 index.html，
  再配关键锚点 ID 与 1.5 两个开关的两侧齐全性检查

### 优化
- 项目合并：Windows 桌面版与 NAS Docker 版统一到一个仓库
- 打包脚本绑定项目 .venv，避免 PyInstaller 分析到错误环境

### 修复
- PyInstaller `excludes` 误排除 playwright，导致 exe 内抖音功能全部失效
- PyInstaller `excludes` 误排除 PIL/Pillow（按「大而无用的库」一刀切），
  导致 exe 内托盘图标、实况照片、抖音图片处理全部拿不到 Pillow
  （`run.py` / `motion_photo` / `douyin` 三处引用一并受影响）
- 歌单「全部下载」点了毫无反应：`music.js` 里 `downloadPlaylistSongs()`
  引用了根本不存在的 `#playlist-clear-btn`，`null.style` 抛 TypeError，
  而这行排在 `state.songs = songs` / `renderResults()` **之前**，
  整个批量下载分支一次都没执行过。静态读代码看不出来，只有真点一次
  才会暴露——已修复并用 `tests/test_static_refs.py` 钉死防止复发
- 两处过期注释仍写「增量下载（A4 尚未实现）」，而 A4 早已实现：
  `server.py` 订阅分组的依赖链、`subscription_service.py` 抓列表的说明
- 抖音浏览器启动失败时未释放 playwright driver，轮询每失败一次就泄漏
  一个进程
- 安装包版本号写成 1.0.0，与项目版本无关
- 版本号三处互不相同（pyproject 0.3.0 / CHANGELOG 0.3.1 / 安装包
  1.0.0），统一为 0.4.0

### 移除
- 影视搜索全部代码及其引用

## [0.3.1] - 2026-06-01

### 新增
- Web UI拆分重构，从3500行单文件拆分为7个模块文件
- 创建`utils.check_download_status()`公共函数
- 补充测试覆盖，总计60个测试通过
- 补全依赖声明，添加biliup可选依赖
- 创建ARCHITECTURE.md架构文档
- 创建CHANGELOG.md更新日志

### 优化
- 统一日志框架，使用logging模块替代print语句
- 消除重复代码，提取公共函数
- 优化项目结构，提高可维护性

### 修复
- 修复douyin.py中的暂停/取消检查重复代码
- 修复xiaohongshu.py中的暂停/取消检查重复代码
- 修复downloader.py中的暂停/取消检查重复代码

## [0.3.0] - 2026-05-30

### 新增
- 修复文件接口路径安全漏洞
- 修复下载历史记录功能
- 统一下载队列管理
- 限制CORS配置
- 添加边界测试用例
- 更新文档

### 优化
- 优化下载队列并发控制
- 优化文件安全验证
- 优化错误处理

### 修复
- 修复路径遍历攻击漏洞
- 修复下载历史记录丢失问题
- 修复CORS配置过于宽松问题

## [0.2.0] - 2026-05-28

### 新增
- 添加小红书下载支持
- 添加实况照片功能
- 优化下载队列

### 优化
- 优化视频解析逻辑
- 优化下载速度
- 优化用户体验

### 修复
- 修复抖音解析失败问题
- 修复B站下载中断问题
- 修复YouTube下载慢问题

## [0.1.0] - 2026-05-27

### 新增
- 初始版本
- 支持音乐下载（网易云、QQ音乐）
- 支持视频下载（抖音、B站、YouTube）
- Web UI界面
- CLI命令行工具
- 下载队列管理
- 下载历史记录

---

## 版本说明

### 版本号规则
- **主版本号**: 不兼容的API更改
- **次版本号**: 向后兼容的功能性新增
- **修订号**: 向后兼容的问题修正

### 更改类型
- **新增**: 新功能
- **优化**: 性能或体验改进
- **修复**: Bug修复
- **废弃**: 即将移除的功能
- **移除**: 已移除的功能
- **安全**: 安全相关的更改
