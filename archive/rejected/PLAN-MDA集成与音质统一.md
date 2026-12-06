> 归档状态：已被决策否决的方向，仅作历史留存（2026-12-06 整理），现行入口见 [DEVELOPMENT-INDEX.md](../../DEVELOPMENT-INDEX.md)。

# 方案：接入 MDA 能力 + 统一 320k + 版本一致

> **⚠️ 已作废（2026-12-03）**：本方案主张「接入 MDA」，与现行主线的 R5「音乐下载去 MDA，自研完整链路」方向相反。
> 现行计划见 [PLAN-抖音插件与音乐主线.md](../PLAN-抖音插件与音乐主线.md)。
> 本文保留仅作历史调研记录 —— 其中「现有源全是 128kbps」「无 VIP 拿不到真 320k」的实测结论仍然有效，可作为 R5 的事实依据；但「接入 MDA」的方案部分不要再执行。

> 2026-10-24 调研产出。所有数据来自联网实测，非推测。

## 结论速览

| 你的需求 | 可行性 | 关键限制 |
| --- | --- | --- |
| 把 MDA 能力加进 DownloadKit | ✅ 高 | 作为子进程调用，无 GPL 传染 |
| 统一 MP3 320k | ⚠️ 有条件 | **现有源全是 128kbps**，真 320k 必须登录网易云/QQ |
| 内置歌词和封面 | ✅ 已有 | DownloadKit 的 tagger 已实现，MDA 也能取，需打通数据流 |
| 版本一致、不下到别的版本 | ✅ 高 | MDA 的五要素判定 + 现有 matching.py 扩展 |

---

## 一、两个项目的定位（调研结论）

### 「音乐下载助手 MDA」= 下载器

- 位置：`C:\Users\AQ\.codex\skills\music-download`（v2.7.0, GPL-3.0）
- 运行环境：`C:\Users\AQ\AppData\Local\MusicDownloadAssistant`
  - Python：`venvs\2.7.0\Scripts\python.exe`（含 pyncm / qqmusic / mutagen / pyav）
  - 入口：`releases\2.7.0\run.py`
  - 状态：`state\`（凭据用 **Windows DPAPI** 存 `credentials.dpapi`）
- 支持平台：网易云、QQ、酷我、酷狗、咪咕

**子进程调用可行性（已实测）**：

| 验证项 | 结果 |
| --- | --- |
| stdout 是否纯 JSON | ✅ 5895 B 纯 JSON，stderr 空 |
| 中文路径 | ✅ `C:\...\剪辑素材\音乐\_probe_中文\测试 曲.lrc` 正常产出 |
| 单次耗时 | ✅ 搜索 4.6s、歌词 3.7s |
| 凭据可共享 | ✅ DPAPI 同用户可读，且支持 `MUSIC_ASSISTANT_STATE_DIR` 环境变量覆盖 |

**MDA 独有的、DownloadKit 没有的能力**：

1. `match` 命令 —— 跨平台版本核对，**五要素判定**（标题/歌手/专辑/版本标记/时长±2s）
2. `quality.py` —— **从解码后的音频**判定实际码率，不信 URL 后缀
3. `verify.py` —— MD5 + 时长 + 完整解码三重校验，`trial_audio`/`wrong_recording` 硬拦截
4. `pyncm` 签名客户端（网易云）、`qqmusic` 库（QQ 签名直链）—— 2026-10-24 我自己测 u.y.qq.com 的 vkey 全部 10006/500003，MDA 用这套签名能通
5. 咪咕匿名官方路线（`migu-native`）

**MDA 的实测局限**：

```
status: credential_present=false, authenticated=false  （当前从未登录）
咪咕匿名：best / standard / mp3_320 全部 → resolver_authorization_required
QQ 匿名搜索：20s 超时
```

### 「Aque Music」= 播放器，不是下载器

- Electron + BASS，`src/` 只有 `App.tsx` + `main.tsx`
- **全项目无任何网络请求**（grep 无 http/axios/fetch）
- 价值在**读取**已嵌入的 ID3 歌词（`metadata.common.lyrics`）与封面
- 对本项目的实际意义：**确认你的消费端期待「ID3 内嵌歌词 + 封面」**，
  而 DownloadKit 的 `tagger.py` 已经实现了 APIC 封面和 USLT 歌词
- README 提到的「在线歌词搜索（网易云/QQ音乐/酷狗）」在代码里**没有实现**

→ **结论：Aque 不提供下载能力，不需要移植。** 保留它作为播放端验证工具。

---

## 二、硬事实：现有源的码率天花板

实测（ffprobe 精确读 `stream.bit_rate`，非字节推算）：

| 源 | 实际码率 | 格式 | 采样率 |
| --- | --- | --- | --- |
| gequbao | **128 kbps** | mp3 | 44100 Hz |
| kugou | **128 kbps** | mp3 | 44100 Hz |

并且酷狗的 `br` 参数**完全无效**：

```
br=hq   → 8173384 B
br=320  → 8173384 B   ← 同一个文件
br=128  → 8173384 B
```

DownloadKit 当前的转码参数 `-q:a 0`（VBR）实测只有 **198 kbps**，
改成 `-b:a 320k` 能到 320 kbps —— 但那是**从 128k 插值出来的**，
不是真 320k。

**这意味着**：
- 「统一 MP3 320k」在 DownloadKit 里只能做到**格式与码率统一**，音频质量受限于源的 128k
- **真 320k 的唯一可行路径是登录后的网易云/QQ**（MDA 的签名客户端）
- 你选的「优先真 320k，不够就降级」正好是正确的策略：能拿真 320k 就用真 320k，
  拿不到就明确降级并告知，**不做插值冒充**

---

## 三、实施方案

### 架构

```
DownloadKit
  ├── platforms/mda.py        【新增】MDA 适配层（子进程调用）
  │     ├── search()          → 调 run.py search
  │     ├── match()           → 调 run.py match（五要素版本核对）
  │     ├── get_song_url()    → 调 run.py download（拿到已落盘文件）
  │     ├── lyrics()          → 调 run.py lyrics
  │     └── cover()           → 调 run.py cover
  ├── platforms/matching.py   【扩展】加入专辑维度 + 时长容差
  ├── downloader.py           【改造】音质优先策略 + 版本硬校验
  └── tagger.py               【沿用】已有封面/歌词写入
```

### 模块 1：`platforms/mda.py`（新增）

```python
class MDAPlatform(BasePlatform):
    name = "mda"
    display_name = "音乐下载助手"

    # 环境探测（全部可被环境变量覆盖）
    _ROOT  = MUSIC_ASSISTANT_ROOT   或 %LOCALAPPDATA%\MusicDownloadAssistant
    _PY    = <root>\venvs\<ver>\Scripts\python.exe
    _RUN   = <root>\releases\<ver>\run.py
```

关键设计：

1. **统一 JSON 解析** —— MDA 的 stdout 是纯 JSON，但防御性地从第一个 `{`/`[` 抠取
2. **超时控制** —— 复用下载链已有的源级预算（`_SOURCE_TIMEOUT_THIRD_PARTY=25s`）
3. **登录态探测** —— 读 `status` 的 `authenticated`，未登录时明确提示需要扫码，
   而不是默默退回匿名导致拿不到 320k
4. **不修改 MDA 任何文件** —— 只调用它的 CLI

### 模块 2：`platforms/matching.py`（扩展）

现在只有「标题/歌手/版本标记」，MDA 用的是五要素。补上：

- **专辑维度** —— 目标有专辑时，候选专辑必须一致（缺失算不符）
- **时长容差** —— ±2s（MDA 的标准）
- **录音身份标记** —— `audio_identity_verified` 概念：元数据一致 ≠ 声音一致，
  界面/日志要如实标注，不能说「已通过音频指纹验证」

新增分级：

```
TIER_EXACT     标题+歌手+专辑+版本+时长  全中
TIER_DURATION  标题+歌手+版本+时长一致，专辑缺失/不同
TIER_ARTIST    标题+歌手+版本一致
TIER_TITLE     仅标题一致
TIER_LOOSE     标题包含
```

### 模块 3：下载链（改造）

**音质优先策略**（你选的「优先真 320k，不够就降级」）：

```
1. 先试 MDA（登录态）→ 能给真 320k/无损就用
2. MDA 不可用/未登录 → 用现有四源（gequbao/kuwo/kugou/soda）
3. 现有源只有 128k → 转 MP3 320k CBR，并在日志/界面标明
   「源实际 128 kbps，已转码至 320 kbps（非原生）」
4. 用 ffprobe 实测产物真实码率，写进结果（不信源声称）
```

**版本一致硬校验**（防止降级下到别的版本）：

```
下载完成 → ffprobe 测真实时长
        → 与目标时长比对（±2s 或 ±3%）
        → 偏差过大 → 判为「下到的是别的版本」，删除并让位下一源
```

这一条与上一批做的「试听片段拦截」是同一套机制，只是判据从
「相对整曲的比例」变成「相对目标歌曲的绝对差值」。

### 模块 4：歌词 + 封面

现状：`tagger.py` 已能写 APIC + USLT，但 `enricher` 只在 `song.song_id` 存在时才拉取。

改造：
- 优先用 MDA 的 `lyrics` / `cover` 命令（它能拿到 LRC 原文+翻译+逐字歌词）
- 拿不到再回退到现有平台接口（netease/qqmusic 的 `get_lyrics`）
- 封面同理：MDA 封面实测 1.9MB JPEG 正常产出

---

## 四、需要你配合的一件事

**登录网易云或 QQ**（扫一次码，DPAPI 加密保存，DownloadKit 与 MDA 共用）。

不登录的后果：
- 网易云直链 → `login_required`
- QQ 匿名搜索 → 20s 超时
- 咪咕匿名 → 无授权
- **真 320k 完全拿不到**，只能拿 128k 源转码

MDA 自己的登录入口：
```
run login     # 选平台 + 方式（网易云 App 扫码 / QQ 微信或 QQ 或 App 扫码）
```

登录后 DownloadKit 侧无需任何改动即可自动获得提升 —— 因为它读的是同一份
`credentials.dpapi`。

---

## 五、实施顺序与验收

| 阶段 | 内容 | 验收标准 |
| --- | --- | --- |
| P1 | `platforms/mda.py` 适配层 | MDA 搜索/歌词/封面经 DownloadKit 调通，JSON 解析稳 |
| P2 | `matching.py` 五要素扩展 | 单元测试覆盖：Live/伴奏/翻唱/重录 全部被排除 |
| P3 | 音质优先 + 版本硬校验 | 真 320k 走 MDA 拿到；128k 源降级时明确标注 |
| P4 | 歌词封面打通 | 下载后的 mp3 用 Aque 打开，歌词和封面都能显示 |
| P5 | 全量回归 | 现有 1371 用例不回归；端到端 12/12 且版本全对 |

**风险点**：
- MDA 未安装/未登录时，DownloadKit 必须**优雅降级**（回到现有四源），不能崩
- MDA 每次调用有 3-5s 启动开销，批量下载时不能每首都调一次 MDA ——
  需按批预取或只在需要时（音质升级/版本核对）调用
