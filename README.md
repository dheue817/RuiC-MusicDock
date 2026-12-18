<p align="center">
  <img src="assets/banner.svg" alt="RuiC-MusicDock 二创版液态玻璃界面示意" width="100%">
</p>

<h1 align="center">RuiC-MusicDock（二创版）</h1>

<p align="center">
  <b>一个搜索框，九个音源一起找歌；播不了的自动换源，喜欢的收进自己的曲库。</b><br>
  本地优先的多音源音乐搜索、试听、收藏与下载工作台<br>
  九个公开音源 · 默认八个一起搜 · 无损优先 · 封面歌词自动归档
</p>

<p align="center">
  <a href="https://github.com/dheue817/RuiC-MusicDock/stargazers"><img src="https://img.shields.io/github/stars/dheue817/RuiC-MusicDock?style=social" alt="GitHub stars"></a>
  <img src="https://img.shields.io/badge/license-MIT-blue" alt="MIT License">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey" alt="Windows, macOS, Linux">
  <img src="https://img.shields.io/badge/tests-54%20passed-brightgreen" alt="54 tests passed">
</p>

> **关于本仓库**：本项目是基于开源作者 **HRuiCcc** 的 [RuiC-MusicDock](https://github.com/HRuiCcc/RuiC-MusicDock) 进行的二次开发，遵循原项目的 [MIT 协议](LICENSE)，原作者版权声明完整保留。感谢原作者的开源工作；原项目的介绍、截图与赞赏方式请见原仓库。

音乐坞是一个跑在本机的 Web 应用：在浏览器里并发搜索九个公开音源，试听、批量下载，音频、封面和歌词一起落到自己的硬盘，曲库、收藏、播放列表和设置存在本地 SQLite。没有账号体系，没有云端同步，也没有把请求转发到任何自建服务器；macOS、Windows、Linux 都能跑。

## ⚡ 30 秒跑起来

环境要求：Python 3.11+。不需要 ffmpeg，也不需要 Node.js。

```bash
git clone https://github.com/dheue817/RuiC-MusicDock.git
cd RuiC-MusicDock
```

Windows 双击或在终端执行 `scripts\setup.bat`，装好后再执行 `scripts\start.bat`；macOS / Linux 执行 `./scripts/setup.sh` 后再执行 `./scripts/start.sh`。然后打开 <http://127.0.0.1:8765> 就能搜歌。更详细的安装、自启与手动安装方式见下方[快速开始](#快速开始)。

## ✨ 二创版和原版有什么不一样

| 二创新增 | 解决什么问题 |
| --- | --- |
| 🫧 **液态玻璃 UI** | 整个界面半透明玻璃面 + 边缘高光，透明度可调，好看也耐看 |
| ❤️ **收藏与播放列表** | 点爱心收藏、建自己的歌单，关机重启不丢失 |
| 🎧 **酷狗式播放队列** | 右侧队列抽屉 + 顺序/列表循环/单曲循环/随机四种模式 |
| 🔀 **跨音源补流** | 原音源没版权播不了时，自动去其他音源找同一首歌 |
| ⏭️ **自动跳过坏歌** | 取不到流、加载卡死时自动下一首，不会卡在原地 |
| 🎨 **个性化设置** | 主题色、氛围光、倍速、睡眠定时、歌词字号等都能调 |

## 本二创新增功能（2026-12-16）

- **我的收藏与播放列表**：搜索结果、曲库和播放器里点爱心即可收藏/取消收藏；可新建、重命名、删除播放列表并添加/移除歌曲；收藏与播放列表持久化在本地 SQLite，关机重启不丢失，并可按列表顺序播放、播完自动下一首。
- **酷狗式播放队列**：播放器条点队列按钮滑出右侧抽屉，显示「共 N 首 · 来源」，当前行高亮并自动滚动定位，可点任意行跳播、单行移除、清空队列；四种播放模式（顺序播放 / 列表循环 / 单曲循环 / 随机播放）一键切换并记住选择。
- **Apple Music 风 / 液态玻璃 UI**：整个界面改为近乎全透明的玻璃面 + 镜面高光 + 更亮的背景柔光光斑，设置里可调节界面透明度（5%–95%，默认 72%，实时生效并记住）。
- **个性化设置**：主题色（玫红/蓝/紫/绿/橙/青）、背景氛围光强度、列表密度、封面圆角、播放速度（0.5–2.0×，播放器条也有倍速按钮）、音量记忆、睡眠定时（15–60 分钟或播完当前歌曲后停止）、启动时默认打开的视图、歌词字号与颜色跟随主题色，以及一键恢复默认设置。
- **自动跳过无法播放歌曲**：没版权、取流失败、音频报错或加载卡死时，自动提示并按当前播放模式跳到下一首，队列中标灰；整队都无法播放时停下提示，不会死循环。
- **跨音源 fallback 试听**：原音源无版权/无可播放地址时，自动去酷我 → 网易云 → 酷狗 → QQ 找同一首歌取流（歌名、歌手、时长严格匹配，伴奏/翻唱/Remix/Live 不冒充原曲），并带音质降档重试；下载同样接入该 fallback。

## 功能

- **多音源聚合搜索**：网易云、酷我、5sing、Audius、ccMixter、维基共享资源、Jamendo、自由音乐档案（FMA），另外可手动开启互联网档案馆（默认关闭）。
- **逐源流式返回**：哪个音源先返回就先显示，不用等最慢的那个；单源超时 12 秒，不影响其它源。
- **无损优先**：网易云通过公开聚合镜像取 FLAC（无需登录），失败自动回落官方 320K；酷我直连最高 320K；ccMixter、维基支持 FLAC/OGG 原文件。
- **真正的完整文件**：下载前校验文件头，下载后读真实时长与码率，10 秒试听片段不会被当成整首收进曲库。
- **自动归档**：文件名统一为「歌手 - 歌名」，写入标题/艺术家/专辑/封面/歌词，同时落一份 `.lrc` 和一张同名封面图（音源没封面时，按歌手 + 歌名去 iTunes 补一张）。
- **下载队列**：2 并发、实时进度、速度、取消；SSE 推送，刷新页面不丢正在跑的任务视图。
- **本地曲库**：SQLite 记录，支持筛选、Range 播放、Finder 定位、下载封面、删除文件。
- **歌单导入**：网易云、酷我、QQ 音乐公开歌单，解析后批量入队。
- **跨源歌词**：优先用歌曲所在音源，缺失时按标题与时长去网易云匹配；播放时顶部显示单行歌词条，跟着进度逐句更新，按住可以拖到任意位置，位置会记住。
- **分享式链接**：`?q=关键词` 直接打开搜索结果。
- **响应式界面**：桌面与手机都能用；手机端保留音质标记。
- **收藏 / 播放列表 / 播放队列**：见上方「本二创新增功能」。

## 界面

顶部横幅是二创版液态玻璃界面的示意图；下面是二创版真实运行截图（首页，默认透明度 72%）。原版界面截图见[原仓库](https://github.com/HRuiCcc/RuiC-MusicDock)。把项目跑起来打开首页，就能看到完整的液态玻璃效果，设置里还能调节界面透明度（5%–95%，默认 72%）。

![RuiC-MusicDock 二创版真实界面截图](assets/screenshot-home.png)

## 支持音源

| 音源 | 搜索 | 下载 | 无损 | 歌词 | 歌单 | 说明 |
| --- | --- | --- | --- | --- | --- | --- |
| 网易云音乐 | ✅ | ✅ | ✅ FLAC（公开镜像） | ✅ | ✅ | 默认启用；部分版权曲目会搜索到翻唱/替代版本 |
| 酷我音乐 | ✅ | ✅ | 视曲库，最高 320K | ✅ | ✅ | 默认启用；移动端公开接口 |
| 5sing | ✅ | ✅ | 上传者音质 | — | — | 原创/翻唱/伴奏，无需登录 |
| Audius | ✅ | ✅ | — | — | — | 免费独立音乐，公开 API |
| ccMixter | ✅ | ✅ | ✅ FLAC | — | — | CC 授权，注意每首曲目的许可 |
| 维基共享资源 | ✅ | ✅ | ✅ FLAC/OGG | — | — | 公有领域 / CC 音频 |
| Jamendo | ✅ | ✅ | — | — | — | 默认启用；CC 授权独立音乐，免费流约 128–160kbps VBR |
| 自由音乐档案（FMA） | ✅ | ✅ | ✅ 部分 | — | — | 默认启用；CC 授权，多为 320K，少量无损，许可逐首不同 |
| 互联网档案馆 | ✅ | ✅ | ✅ 常有 FLAC | — | — | 默认关闭；公共版权 / 独立厂牌 / 现场录音，需能访问 archive.org |


### 海外音源

这批海外音源是对着 [musicdl](https://github.com/CharlesPikachu/musicdl) 的音源清单核对的，只接入**不需要账号、不碰 DRM、能拿到完整音频文件**的平台：

| 平台 | 接入方式 |
| --- | --- |
| Jamendo | 站内公开接口，带一个按路径现算的签名头即可，不用 client_id；有整首下载流 |
| Free Music Archive | 搜索页与曲目页都内嵌 JSON，`fileUrl` 是直链 |
| Internet Archive | 公开文件，常有 FLAC；条目检索要能访问 archive.org（默认关闭） |
| Audius / ccMixter / 维基共享资源 | 早已接入，公开 API 或直链 |

HTTP 请求统一走 `httpx`，默认读取系统代理：本机能连外网时，互联网档案馆、FMA 这些海外源会自动可用；连不上时只影响它自己，不拖累别的音源。

## 快速开始

环境要求：Windows 10/11、macOS、Linux，Python 3.11+。不需要 ffmpeg，也不需要 Node.js。

### 一键安装

macOS / Linux：

```bash
cd RuiC-MusicDock
./scripts/setup.sh
./scripts/start.sh
```

Windows（双击或在终端执行都行）：

```bat
cd RuiC-MusicDock
scripts\setup.bat
scripts\start.bat
```

打开 <http://127.0.0.1:8765>。

### 手动安装

macOS / Linux：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
musicdock serve
```

Windows（PowerShell）：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
musicdock serve
```

`musicdock serve` 会自动打开浏览器；不想自动打开就加 `--no-open`。

### 登录自启

macOS：

```bash
./scripts/install_launchd.sh
```

会写入 `~/Library/LaunchAgents/com.ruic.musicdock.plist`，以后登录即启动，崩溃自动拉起。取消：

```bash
./scripts/uninstall_launchd.sh
```

Windows（计划任务，登录即启动，失败自动重试）：

```bat
scripts\install_windows.bat
```

取消：

```bat
scripts\uninstall_windows.bat
```

日志在 `%USERPROFILE%\.musicdock\musicdock.log`。

默认只监听 `127.0.0.1`，不要直接暴露到公网。这是一个单用户本地工具，没有鉴权。

## 命令行

```bash
# 终端搜索（默认只搜 8 个默认音源）
musicdock search "晴天 周杰伦"

# 搜索并下载第一条结果
musicdock download "晴天 周杰伦"

# 指定音源、序号、音质
musicdock search "lofi" --sources audius,ccmixter
musicdock download "eyewall" --sources ccmixter --index 1 --quality lossless

# 启动服务
musicdock serve --port 8765
```

`download` 的质量参数：`lossless`（默认，无损优先）、`best`（同前）、`standard`（标准音质）。

## 无损是怎么拿到的

网易云的 FLAC 走公开聚合镜像 `GD 音乐台` 的无登录接口；这条链路拿不到时，自动回落到网易云官方播放地址的 320K，再不行才用官方外链的 128K。三条链路都失败才会报错。

```text
公开镜像 FLAC → 官方播放地址 320K → 官方外链 128K
```

- 镜像对并发敏感，代码里做了串行化、短缓存（6 分钟）和 503 退避。
- 设置页可以一键关闭镜像；关闭后只走官方公开接口，最高 320K。
- 不登录、不携带账号 Cookie、不破解 DRM、不绕过付费墙。没有公开音源的曲目会明确失败。
- 下载完成前用 `mutagen` 读真实时长，并检查码率与文件头；试听片段会被丢弃。

## ⚙️ 工作原理

```mermaid
flowchart LR
    U["浏览器 / CLI"] --> API["FastAPI<br/>搜索 · 下载 · 曲库 · SSE"]
    API --> S["聚合搜索<br/>asyncio 并发 + 单源超时"]
    S --> N["网易云<br/>官方搜索 + 播放地址"]
    S --> K["酷我<br/>r.s 搜索 + mobi 接口"]
    S --> F["5sing / Audius / ccMixter<br/>维基 / Jamendo / FMA"]
    S --> I["互联网档案馆<br/>条目检索 + 文件清单"]
    S --> Q["QQ / 酷狗<br/>搜索可用，直链受限"]
    N --> D{"需要无损?"}
    D -- "是" --> M["公开聚合镜像<br/>FLAC 直链"]
    D -- "否 / 镜像失败" --> O["官方公开接口<br/>320K / 128K"]
    M --> DL["下载管理器<br/>并发 · 进度 · 取消"]
    O --> DL
    K --> DL
    F --> DL
    I --> DL
    Q --> DL
    DL --> V["完整文件校验<br/>时长 / 码率 / 文件头"]
    V --> T["写标签 + 封面 + 歌词<br/>SQLite 曲库"]
    T --> L["本地文件<br/>Web 曲库播放"]
```

### 核心链路

1. **并发搜索**：每个音源一个协程，`asyncio.wait_for` 限制 12 秒，结果用 SSE 逐源推送；前端先渲染快的源，再逐步补齐。
2. **统一模型**：所有音源都归一成 `Track`（音源、ID、标题、歌手、专辑、时长、封面、可用音质），音质只保留 `flac / 320k / 192k / 128k` 四档。
3. **解析直链**：下载时才解析真实地址，客户端只回传 `uid`；各站内部参数（hash、vkey 等）留在服务端缓存里。
4. **完整性校验**：下载到临时文件后检查首字节容器格式、实际时长和码率，再决定是否入库；不完整或试听片段直接丢弃。
5. **归档**：写 ID3/FLAC/MP4/Vorbis 标签，嵌入封面和歌词，生成同名 `.lrc` 与封面图，最后写入 SQLite 并通知前端刷新曲库。

## 项目结构

```text
RuiC-MusicDock/
├── musicdock/
│   ├── api.py            # FastAPI 路由与 SSE
│   ├── search.py         # 聚合搜索、缓存、逐源流式返回
│   ├── download.py       # 下载队列、进度、校验、归档
│   ├── playlist.py       # 网易云 / 酷我 / QQ 歌单解析
│   ├── resolve.py        # 跨音源 fallback 取流（二创新增）
│   ├── cover.py          # 封面取图、补齐与落盘
│   ├── lyrics.py         # 歌词与跨源兜底匹配
│   ├── tagging.py        # 标签、封面、歌词写入
│   ├── library.py        # SQLite 曲库、收藏、播放列表与设置
│   ├── models.py         # Track / AudioTarget
│   ├── quality.py        # 音质归一化
│   └── sources/          # 十一个音源适配器 + 公开镜像
├── web/                  # 无构建步骤的原生前端
├── tests/                # 54 个单元/API 测试
├── scripts/              # 安装、启动、launchd / Windows 计划任务
├── docs/                 # 部署说明
└── assets/
```

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/search?q=&sources=&limit=` | 一次性聚合搜索 |
| GET | `/api/search/stream?...` | SSE 逐源返回 |
| GET | `/api/lyrics/{uid}` | 歌词（含跨源兜底） |
| GET | `/api/preview/{uid}` | 试听代理，透传 Range |
| POST | `/api/downloads` | 入队，body `{items:[{uid}], quality}` |
| GET | `/api/downloads` | 活动任务 + 最近完成 |
| DELETE | `/api/downloads/{job_id}` | 取消任务 |
| GET | `/api/events` | SSE 下载/曲库事件 |
| GET | `/api/library?q=&limit=` | 本地曲库 |
| GET | `/api/library/{id}/stream` | 本地播放，支持 Range |
| GET | `/api/library/{id}/cover` | 下载专辑封面（优先读内嵌，其次远程） |
| GET | `/api/library/{id}/lyrics` | 本地歌词（同名 .lrc → 内嵌标签 → 在线兜底） |
| POST | `/api/library/{id}/reveal` | 在 Finder 中显示 |
| DELETE | `/api/library/{id}?delete_file=true` | 删除记录与文件 |
| POST | `/api/playlist` | 解析歌单，body `{url}` |
| GET/POST | `/api/favorites` | 收藏列表 / 添加收藏 |
| DELETE | `/api/favorites/{uid}` | 取消收藏 |
| GET/POST | `/api/playlists` | 播放列表列表 / 新建 |
| GET/PUT/DELETE | `/api/playlists/{id}` | 播放列表详情 / 重命名 / 删除 |
| POST/DELETE | `/api/playlists/{id}/tracks[/{uid}]` | 添加 / 移除列表歌曲 |
| GET/PUT | `/api/settings` | 设置读写 |
| GET | `/api/health` | 健康检查 |

交互式文档：`http://127.0.0.1:8765/docs`。

## 配置

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MUSICDOCK_HOME` | `~/.musicdock`（Windows：`%USERPROFILE%\.musicdock`） | 数据库、缓存、日志目录 |
| `MUSICDOCK_MUSIC_DIR` | `~/Music/MusicDock` | 默认下载目录（设置页可改） |
| `MUSICDOCK_HOST` | `127.0.0.1` | 监听地址 |
| `MUSICDOCK_PORT` | `8765` | 监听端口 |
| `MUSICDOCK_MIRRORS` | `1` | 设为 `0` 关闭公开无损镜像 |

运行期设置：保存目录、并发数（1–4，重启生效）、默认音质、无损镜像开关。

## 测试

```bash
source .venv/bin/activate
pytest -q
```

当前 54 项测试覆盖音质归一、文件名清洗（含 Windows 保留名）、歌单识别、设置读写、Range 播放、删除文件、下载参数校验、封面格式识别与落盘、歌词文件读取、跨平台文件管理器命令，三个海外音源的解析逻辑（Jamendo 取流顺序、FMA 行内 JSON 与封面、互联网档案馆文件筛选与码率估算），以及二创新增的收藏/播放列表与跨音源 fallback 匹配逻辑。

## 已知边界

- 网易云、QQ 音乐的版权曲目并不总是能搜到原版；没有公开音源的曲目会明确失败，不会伪造成功。
- 网易云无损依赖公开聚合镜像，第三方接口可能临时 503 或失效；已做重试与回落，但无法保证长期稳定。
- QQ 音乐、酷狗仍内置但默认关闭：未登录时大部分曲目没有公开直链，失败率明显偏高，所以没有列进上面的音源表。
- Jamendo 只给约 128–160kbps 的免费 VBR 流，没有无损；FMA、Jamendo 的曲目许可逐首不同（部分禁止商用或改编），下载前请核对该曲目页。
- 互联网档案馆默认关闭：检索要访问 archive.org，国内网络通常需要代理；MP3 码率随条目不同，界面按文件大小与时长估算。
- 歌单解析上限 300 首（网易云）。
- 单用户本地应用，没有登录鉴权；不要暴露到公网。
- 「在文件管理器中显示」按平台走：macOS 用 Finder、Windows 用资源管理器、Linux 用 xdg-open；都没有时提示不支持。
- Windows 默认受 260 字符路径限制：下载目录太深 + 歌名太长时可能写入失败，建议把下载目录放在 `D:\Music\MusicDock` 这类短路径。

## 致谢

- 感谢原作者 [HRuiCcc](https://github.com/HRuiCcc) 开源 [RuiC-MusicDock](https://github.com/HRuiCcc/RuiC-MusicDock)，本仓库为其二次开发版本。

- 感谢 GD 音乐台提供的公开聚合接口，以及网易云、酷我、5sing、Audius、ccMixter、维基共享资源、Jamendo、Free Music Archive、Internet Archive 等平台。
- 界面图标为项目内自绘 SVG，无外部图标依赖。

## 许可

[MIT](LICENSE)，与原项目一致，原作者版权声明见 LICENSE 文件。音乐版权归各权利方所有；本项目只聚合公开可访问的接口，不存储、不分发任何音频内容。

---

<p align="center">
  如果这个二创版对你有帮助，欢迎点一个 ⭐ <b>Star</b> 支持一下，也欢迎提 Issue 反馈问题和想法。<br>
  每一个 Star 都会让更多人看到它，也会让我更有动力继续更新。
</p>
