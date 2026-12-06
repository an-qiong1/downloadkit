> 归档状态：已完成的交接文档；其中工程红线/坑已提炼进根目录 DEVELOPMENT-INDEX.md（2026-12-06 整理），现行入口见 [DEVELOPMENT-INDEX.md](../../DEVELOPMENT-INDEX.md)。

# DownloadKit × MDA 集成 — 交接文档

> 2026-10-24 调研与实施记录。所有结论来自联网实测,非推测。

---

## 一、项目背景

**DownloadKit** (`C:\我的仓库\工作空间\项目\downloadkit`)：Python/FastAPI 音乐下载工具。
**MDA（音乐下载助手）** v2.7.0 (`C:\Users\AQ\.codex\skills\music-download`)：GPL-3.0,运行时 `C:\Users\AQ\AppData\Local\MusicDownloadAssistant`。
**Aque Music**：纯本地 Electron+BASS 播放器,**无下载能力**,不相关。

**用户需求（按重要性排序）**：
1. **版本一致**（最重要）—— 不要下到别的版本（Live/伴奏/翻唱）
2. **MP3 320k** —— 优先真 320k,不够就降级
3. **内置歌词和封面**
4. 把 MDA 的能力加进来

---

## 二、核心实测结论

### 2.1 现有源全部是 128kbps

ffprobe 精确测 `stream.bit_rate`（非字节推算）,7 个样本码率集合只有 `[128]`：

| 源 | 实际码率 | 直链托管域名 |
|---|---|---|
| gequbao | 128 kbps mp3 | `kw-er.kuwo.cn`（酷我 CDN） |
| kugou | 128 kbps mp3 | `fsandroid.tx.kugou.com`（酷狗 CDN） |
| soda | 128 kbps aac | `v5-se-ex-mc-luna.douyinvod.com`（抖音 CDN） |
| kuwo | 经常 MISS | — |

酷狗 `br` 参数完全无效（`hq`/`320`/`128` 返回同一文件）。

**128k 正是平台免费用户的试听音质档**。第三方聚合站拿不到 320k,因为它们自己也没有。

### 2.2 MDA 走官方直链（匿名）

| 平台 | 匿名结果 |
|---|---|
| 网易云 | `unavailable`（连 128k 都没有） |
| QQ | `unavailable`（20s 超时） |
| 咪咕 | `resolver_authorization_required` |

### 2.3 MDA 走官方直链（登录后）

扫码成功（code=803）,账号「安琼Al」userId 427280442。

**但**：MDA 的 `_music_u()` 只读响应体 `cookie` 字段,而网易云现在在 code=803 时响应体只有 `code`/`message`,cookie 实际在 `session.cookies` 里。MDA 报「登录成功但没有返回 MUSIC_U」。

我手动把 MUSIC_U 写入了 DPAPI 存储,但 MDA 的 `auth_status` 仍报 `authenticated: false`（它的认证检测逻辑也有问题）。

**登录后实测（pyncm 直连）**：
- `track()` 能拿到完整元数据（album_id/track_no 齐全）
- `stream()` 仍然 `unavailable`/`trial` —— **免费账号拿不到完整音频**
- 只有「起风了」返回 `trial`（试听片段）

### 2.4 关键结论

**没有 VIP 账号,320k 在任何平台都拿不到。** 登录只是让免费 128k 变成官方渠道直连。

**「版本一致」和「320k」在无 VIP 状态下互斥**：
- 要版本准确 → 走官方直链（需登录）→ 128k
- 要 320k → 只能插值 → 音质是假的
- 要版本准 + 真 320k → 需要 VIP

---

## 三、MDA 登录 bug 详情

**文件**：`music_assistant/auth.py` 第 71 行

```python
token = _music_u(data.get("cookie", ""))  # ← 只读响应体
```

**实际响应**（code=803 时）：
```json
{"code": 803, "message": "授权登陆成功"}
```
没有 `cookie` 字段。

**凭据实际位置**：`session.cookies` 里的 `MUSIC_U` cookie（domain=.music.163.com）。

**修复方案**（未实施,GPL-3.0 代码不能直接移植）：
```python
# 正确做法：从 session.cookies 取
token = session.cookies.get("MUSIC_U", "")
if not token:
    token = _music_u(data.get("cookie", ""))  # 回退
```

**手动写入凭据脚本**：`scripts/save_netease_credential.py`（已验证写入成功）。

---

## 四、时长判据不可靠

为「版本一致」需求实测下载时长 vs 官方时长：

| 源 | 歌 | 实测 | 官方 | 差 |
|---|---|---|---|---|
| gequbao | 默/那英 | 325.8s | 269s | +56.8s |
| kugou | 海阔天空/Beyond | 228.1s | 320s | -91.9s |
| kugou | 稻香/周杰伦 | 198.8s | 223s | -24.2s |

差异高达 ±92 秒。**不同版本（现场/剪辑/伴奏）时长本就不同,时长不能单独判版本。**

MDA 的五要素判定（标题+歌手+专辑+版本标记+时长±2s）是对的,但它的 ±2s 是针对**同一录音的跨平台副本**,不是不同录音版本。

---

## 五、已完成的工作

### 5.1 新建 `downloadkit/platforms/mda.py`

MDA 适配层,子进程调用。关键设计：
- `MDARuntime.detect()` 定位 MDA 运行时（root/python/run）
- `call_mda(args, timeout)` 统一 JSON 解析 + 超时控制
- `MDAPlatform(BasePlatform)` 实现 search/get_song_url/get_playlist/get_lyrics
- 支持环境变量覆盖：`MUSIC_ASSISTANT_ROOT`/`PYTHON`/`RUN`/`STATE_DIR`
- MDA 未安装时优雅降级

**注意**：`get_song_url` 当前返回的是 MDA download 后的**本地文件路径**（MDA 会做完整解码校验+md5+音质判定）,不是 URL。需要和 DownloadKit 的下载链对接。

### 5.2 扩展 `downloadkit/platforms/matching.py`

新增：
- `version_markers(title, album) -> set[str]` —— 提取版本标记集合（live/remix/remaster/instrumental/cover/edit/extended/rerecorded/speed/demo/mono/karaoke/acoustic）
- `album_ok(target_album, cand_album) -> bool | None` —— 专辑一致性判定（None=无法判定）
- 13 种版本标记的正则

**关键改进**：从布尔「有没有标记」改成集合比对——「晴天」(无标记) vs「晴天 (DJ版)」(有标记) → 不同版本；「晴天 (Live)」vs「晴天 (DJ版)」→ 都有标记但不同 → 仍然不同版本。

### 5.3 调研脚本

| 文件 | 用途 |
|---|---|
| `scripts/probe_mda_subprocess.py` | MDA 子进程可行性验证 |
| `scripts/probe_mda_anonymous.py` | MDA 匿名能力实测 |
| `scripts/probe_why_no_login.py` | 第三方源 vs 官方源域名对比 |
| `scripts/probe_quality_tier.py` | 各源真实码率实测 |
| `scripts/probe_netease_cookie.py` | 网易云 cookie 解析问题 |
| `scripts/probe_netease_cookie2.py` | 凭据位置定位 |
| `scripts/probe_netease_cookie3.py` | MUSIC_U 精确定位 |
| `scripts/probe_netease_authed.py` | 登录后官方直链实测 |
| `scripts/save_netease_credential.py` | 手动写入 MUSIC_U 到 DPAPI |

### 5.4 文档

| 文件 | 内容 |
|---|---|
| `docs/PLAN-MDA集成与音质统一.md` | 完整方案（需根据实测更新） |
| `HANDOFF.md`（本文件） | 交接文档 |

---

## 六、待完成的工作

### 6.1 重新登录网易云 ✅（2026-10-24 完成）

新增组合脚本 `scripts/login_and_save_netease.py`：生成二维码 → 轮询扫码 → 从
`session.cookies` 提取 MUSIC_U（正确位置，绕开 MDA auth bug）→ 写回 DPAPI →
回读校验。实测一次成功：`code=803 登录成功`，`authenticated: True`，
MUSIC_U 长度 674，`verified_readback: true`。

**注意**：MDA 的 `auth_status` 检测逻辑可能也有问题（`credential_present: true`
但 `authenticated: false`）。需要看 MDA 的认证检测代码,或者直接用 `stream()` 测试。

### 6.2 验证登录后官方直链码率 ✅（2026-10-24 完成 —— 决定性结论）

登录后（`authenticated: True`）用 `probe_netease_authed.py` 实测网易云 4 首歌
（晴天/青花瓷/稻香/起风了）的 `stream()`（best / mp3）：
- **全部返回 `unavailable` / `trial`** —— 免费账号通过网易云**官方**接口
  **连完整音频都拿不到**（起风了是 `trial` 试听，其余 `unavailable`）
- MDA `download 186016 --quality best` 复现同样 `unavailable`
- **元数据不受影响**：`album_id` / `track_no` / `album` / 时长完整可用
  （这决定「版本一致性」走 MDA 的 `song()` 元数据即可，无需音频流）

**结论 → 方案锁定**：无 VIP 前提下登录后**依然拿不到官方完整音频**，更别提
真正 320k。因此：
- **音频主干 = 现有四源**（gequbao/kugou/soda/kuwo，128k，多源回退）
- **MDA 只做版本核对 + 歌词 + 封面**（元数据/歌词/封面接口不依赖音频流，
  登录后均实测可用，见 6.3）
- `match` 命令用手动资料（`--title/--artist/--album-name/--duration-ms`，
  注意不是 `--album/--duration`）能跨平台返回 `metadata_match` /
  `different_recording`，正是 DownloadKit 需要的版本核对能力。

### 6.3 验证 MDA 歌词/封面/match 能力 ✅

| 能力 | 命令 | 实测结果 |
|---|---|---|
| 歌词 | `run lyrics 186016 --provider netease --output <dir>` | ✅ 写出完整 LRC（时间轴+作词作曲 credits） |
| 封面 | `run cover 186016 --provider netease --kind song --output <文件.jpg>` | ✅ 写出 1.9MB jpg（**output 是文件路径**，不是目录） |
| 版本核对 | `run match --provider netease --title 晴天 --artist 周杰伦 --album-name 叶惠美 --duration-ms 269000` | ✅ 跨平台返回候选，晴天=metadata_match，DJ版=different_recording |

注意 cover 的 `--output` 必须是文件路径（模块对它做 `output.parent.mkdir` +
`output.write_bytes`）；传目录会 PermissionError。

### 6.3 实现版本一致性硬校验

基于 `matching.py` 的扩展,在下载链里加入：
- 下载完成后 ffprobe 测真实时长
- 与目标时长比对（不能单独用时长,要配合专辑+版本标记）
- 偏差过大 → 判为「下到的是别的版本」,删除并让位下一源

### 6.4 统一 MP3 320k + 真实码率标注

- 转码参数改成 `-b:a 320k`（CBR）
- ffprobe 实测产物真实码率
- 写进标签/界面,标明「源 128k,已转码 320k」

### 6.5 歌词+封面可靠写入

- 优先走 MDA 的 `lyrics`/`cover` 命令
- 拿不到再回退到现有平台接口
- DownloadKit 的 `tagger.py` 已实现 APIC 封面+USLT 歌词

### 6.6 全量回归

- 现有 1371 用例不回归
- 端到端 12/12 且版本全对

---

## 七、MDA 子进程调用细节

### 7.1 环境探测

```python
_DEFAULT_ROOT = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") \
    / "MusicDownloadAssistant"

# 环境变量覆盖
MUSIC_ASSISTANT_ROOT      # 安装根目录
MUSIC_ASSISTANT_PYTHON    # venv Python 路径
MUSIC_ASSISTANT_RUN       # run.py 路径
MUSIC_ASSISTANT_STATE_DIR # 状态目录（凭据/缓存）
```

### 7.2 调用方式

```python
proc = subprocess.run(
    [str(rt.python), str(rt.run), *args],
    capture_output=True, timeout=timeout, env=env, cwd=str(rt.run.parent))
```

**关键**：`env["PYTHONPATH"] = str(rt.run.parent)` —— MDA 的子进程（咪咕 resolver 等）需要能 `import music_assistant`。

### 7.3 JSON 解析

MDA 正常情况下 stdout 是纯 JSON,但防御性地从第一个 `{` 或 `[` 开始尝试解析。

### 7.4 超时控制

- 搜索/歌词：`_MDA_READ_TIMEOUT = 40s`
- 下载：`_MDA_CALL_TIMEOUT = 60s`

### 7.5 登录态探测

读 `status` 命令的 JSON 输出：
```json
{
  "credentials": [
    {"provider": "netease", "credential_present": true, "authenticated": true, ...}
  ]
}
```

但 MDA 的 `authenticated` 检测可能有 bug,需要直接用 `stream()` 测试。

---

## 八、MDA 命令参考

```bash
# 登录
run login netease --method qr --timeout 180
run login qq --method wx --timeout 180

# 搜索
run search "晴天 周杰伦" --kind song --provider all

# 匹配（版本核对）
run match <id> --provider netease --title "晴天" --artist "周杰伦" --album "叶惠美" --duration 269

# 下载
run download <id> --provider netease --kind song --quality best --yes

# 歌词
run lyrics <id> --provider netease --output ./歌词

# 封面
run cover <id> --provider netease --kind song --output ./封面

# 状态
run status
```

### 8.1 音质选项

`best` / `lossless` / `hires` / `mp3` / `standard` / `flac` / `exhigh` / `mp3_320` / `mp3_128`

### 8.2 降级选项

`--fallback off` / `--fallback approved --fallback-source migu-native`

---

## 九、MDA 凭据存储

**位置**：`%LOCALAPPDATA%\MusicDownloadAssistant\state\credentials.dpapi`

**加密方式**：Windows DPAPI（同用户可读）

**存储内容**：
```python
{
    "MUSIC_U": "00E25D0D...",  # 网易云 cookie
    # QQ 凭据结构待确认
}
```

**DownloadKit 读取方式**：
```python
from music_assistant.credentials import load_bundle
bundle = load_bundle()
music_u = bundle.get("MUSIC_U", "")
```

**注意**：需要把 MDA 的 `music_assistant` 包加入 `sys.path`。

---

## 十、风险点

1. **MDA 未安装/未登录** —— DownloadKit 必须优雅降级,不能崩
2. **MDA 每次调用 3-5s 启动开销** —— 批量下载不能每首都调一次 MDA
3. **MDA 是 GPL-3.0** —— 只能子进程调用,不能直接移植代码
4. **网易云 cookie 过期** —— 需要定期重新扫码（MDA 应该有自动续期逻辑）
5. **MDA 的认证检测 bug** —— `auth_status` 可能不准确,需要实测 `stream()`
6. **时长判据不可靠** —— 不同版本时长差异大,不能单独用时长判版本

---

## 十一、实施完成情况（2026-10-24）

**方案已锁定并落地：四源音频主干 + MDA 版本核对/歌词/封面。**

1. ~~重新登录网易云~~ ✅ 凭据已生效（authenticated: True）
2. ~~验证登录后官方直链码率~~ ✅ 无 VIP 登录后也拿不到官方完整音频
3. **版本一致性硬校验** ✅
   - `matching.verify_recording()`：标题+歌手+版本标记集合+专辑+时长综合判定，
     返回 `metadata_match` / `needs_confirmation` / `different_recording`
   - `enricher._search_and_match()` 接入：只自动接受 metadata_match；
     needs_confirmation/different_recording 降级处理并记日志
4. **统一 MP3 320k + 真实码率标注** ✅
   - `_transcode_to_mp3` 由 VBR `-q:a 0` 改为 CBR `-b:a 320k`（源够质才 320k）
   - 新增 `probe_audio_bitrate()`：ffprobe 实测真实码率记日志，不谎报
5. **歌词+封面** ✅
   - **修复 MDA `get_lyrics` bug**：原来读一个不存在的 `lyric` 字段，
     返回永远为空；现改为读取实际写出的 .lrc 文件，并把网易云 JSON-LRC
     （每行 `{"t":ms,"c":[...]}`）转成标准 LRC + 翻译（`--all-variants`）
   - `enricher._get_lyrics_prefer_mda()`：netease/qq 源优先 MDA、回退原生
   - 封面走原生 `get_song_detail().cover` 内嵌 APIC

**回归**：全量 `1501 passed, 7 skipped`（基线 1484，新增 17 用例，零回归）

新增测试文件：`tests/test_enricher.py`（版本校验接线 + MDA 优先回退）、
`tests/test_mda_lrc.py`（JSON-LRC 转换 + 时间戳格式）。

---


### 11.1 内置「网易云扫码登录」✅（2026-10-24 追加）

**为什么之前只能命令行登录**：DLK 原本只有抖音/B站的扫码登录，网易云没有入口，
只能靠 `scripts/login_and_save_netease.py` 命令行跑。

**现在已内置**（设置首屏「平台登录」区新增「网易云」一行）：
- `scripts/mda_login.py` —— 网易云扫码脚本，**用 MDA 的 venv python 跑**
  （pyncm/qrcode 只有 MDA venv 有，DLK venv 故意不装）。生成二维码 → 轮询 →
  从 `session.cookies` 取 MUSIC_U（绕开 MDA auth.py 只读响应体的 bug）→
  写回 MDA 的 DPAPI bundle。
- `downloadkit/netease_login.py` —— DLK 后端状态机：起/停子进程、解析
  stdout JSON 行驱动状态（waiting/success/failed/timeout/cancelled）。
  **GPL 边界**：DLK 不 port 任何 DPAPI/扫码实现，全部子进程调用 MDA。
- `downloadkit/static/js/netease-login.js` + `index.html` 平台登录区新增网易云行。
- `server.py` 新增接口：
  - `GET  /api/netease/login/status`（走 MDA `account` 命令判登录态）
  - `POST /api/netease/login/start`（启动扫码）
  - `POST /api/netease/login/cancel`
  - `POST /api/netease/logout`（走 `mda_login.py --clear`）
  - `GET  /api/netease/login/qr-image`（返回二维码 PNG 给前端 `<img>`）
- 打包：`downloadkit.spec` 已把 `scripts/mda_login.py` 作为数据文件打进 exe，
  `_find_login_script()` 运行时从 `sys._MEIPASS` 找（兼容源码/冻结/便携 exe 旁）。

**已验证**（HTTP 实测）：status → start→waiting 生成二维码 PNG → qr-image 返回 200 →
cancel → logout 清除凭据 → 恢复后 logged_in 复真。单元测试 9 条全绿。

**已知限制**：网易云登录需要目标机器**已装 MDA**（MDA venv python 提供 pyncm）。
未装时登录按钮返回「MDA 未安装」，网易云保持匿名可用 —— 符合优雅降级约束。

---

## 十二、关键文件清单

### DownloadKit
```
downloadkit/
├── platforms/
│   ├── mda.py          # 新建：MDA 适配层
│   ├── matching.py     # 扩展：版本标记集合+专辑判定
│   ├── base.py         # BasePlatform 基类
│   ├── __init__.py     # PLATFORMS 列表（需加入 MDAPlatform）
│   ├── gequbao.py
│   ├── kugou.py
│   ├── kuwo.py
│   └── soda.py
├── downloader.py       # 下载引擎（需改造音质优先策略）
├── tagger.py           # ID3 标签写入（已有 APIC+USLT）
├── tests/
│   ├── test_matching.py
│   ├── test_downloader.py
│   └── test_engine_health.py
── scripts/            # 调研脚本（见 5.3）
```

### MDA
```
C:\Users\AQ\.codex\skills\music-download\
├── music_assistant/
│   ├── auth.py         # 登录逻辑（有 bug）
│   ├── credentials.py  # DPAPI 凭据存储
│   ├── config.py       # 路径配置
│   ├── matching.py     # 五要素版本核对
│   ├── quality.py      # 解码后音质判定
│   ├── verify.py       # MD5+时长+解码三重校验
│   ├── cli.py          # 命令行入口
│   └── providers/
│       ├── netease.py  # pyncm 签名客户端
│       ├── qq.py       # qqmusic 库
│       └── migu.py     # 匿名官方路线
── run.py              # CLI 入口
```

### MDA 运行时
```
C:\Users\AQ\AppData\Local\MusicDownloadAssistant\
├── venvs/2.7.0/Scripts/python.exe  # venv Python
── releases/2.7.0/run.py           # 入口
└── state/
    ├── credentials.dpapi           # 凭据（DPAPI 加密）
    └── accounts/
        ├── netease.json            # 账号状态
        └── qq.json
```

---

## 十三、新对话提示词

```
继续 DownloadKit × MDA 集成项目。

**背景**：DownloadKit 是 Python/FastAPI 音乐下载工具,要接入 MDA（音乐下载助手 v2.7.0）的能力,实现：
1. 版本一致（最重要）—— 不下到别的版本（Live/伴奏/翻唱）
2. MP3 320k —— 优先真 320k,不够就降级
3. 内置歌词和封面

**已完成**：
- 调研证实现有源（gequbao/kugou/soda/kuwo）全部是 128kbps,直链托管在第三方 CDN
- MDA 走官方直链（网易云/QQ/咪咕）,匿名拿不到,登录后才能用
- 发现 MDA 的登录 bug：`auth.py` 第 71 行 `_music_u(data.get("cookie", ""))` 只读响应体,但网易云 code=803 时响应体没 cookie,凭据在 `session.cookies` 里
- 已新建 `platforms/mda.py` 适配层（子进程调用）
- 已扩展 `platforms/matching.py` 加入版本标记集合+专辑判定

**待完成**：
1. 重新登录网易云（上次扫码的 MUSIC_U 可能已失效）
   - 生成二维码 → 用户扫码 → 用 `scripts/probe_netease_cookie3.py` 提取 MUSIC_U → 用 `scripts/save_netease_credential.py` 写入 DPAPI
2. 验证登录后官方直链码率（用 `scripts/probe_netease_authed.py`）
   - 这是决定方案走向的关键：如果登录后能拿 320k → MDA 为主干；如果还是 128k → 现有四源为主干,MDA 只做版本核对
3. 实现版本一致性硬校验（专辑+版本标记+时长综合判定）
4. 统一 MP3 320k + ffprobe 真实码率标注
5. 歌词+封面可靠写入（优先 MDA,回退现有平台）
6. 全量回归（1371 用例不回归）

**关键约束**：
- MDA 是 GPL-3.0,只能子进程调用,不能直接移植代码
- 用户没有 VIP 账号
- MDA 未安装/未登录时必须优雅降级

**关键文件**：
- `C:\我的仓库\工作空间\项目\downloadkit\downloadkit\platforms\mda.py`
- `C:\我的仓库\工作空间\项目\downloadkit\downloadkit\platforms\matching.py`
- `C:\我的仓库\工作空间\项目\downloadkit\HANDOFF.md`（完整交接文档）
- `C:\Users\AQ\.codex\skills\music-download\music_assistant\auth.py`（MDA 登录逻辑,有 bug）

**下一步**：重新登录网易云,验证登录后官方直链码率。
```

---

**交接文档结束。** 祝后续顺利！
