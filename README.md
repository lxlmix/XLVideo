# XLVideo — 智能视频下载 & 批量文件管理

<div align="center">

![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)
![Flask](https://img.shields.io/badge/Flask-3.1.3-green.svg)
![PyQt6](https://img.shields.io/badge/PyQt6-6.6.0-orange.svg)
![Docker](https://img.shields.io/badge/Docker-Supported-blue.svg)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)

**视频下载 + 批量重命名，Web & 桌面双端一体化工具**

https://github.com/lxlmix/XLVideo

</div>

---

## 项目简介

XLVideo 是一款集**视频下载**和**批量文件管理**于一体的 Python 工具，提供 **Web 界面**和**桌面应用**两种使用方式。除了强大的多引擎视频下载能力外，还内置了功能完备的批量重命名模块，一站解决视频获取与文件整理需求。

---

## 功能特性

### 视频下载（主页）

| 功能 | 说明 |
|------|------|
| 双引擎 | yt-dlp + N_m3u8DL-RE，自动识别视频类型选择最优引擎 |
| 并发下载 | 可配置 1-10 个任务同时下载 |
| 自动转码 | 下载后自动通过 FFmpeg 转为 MP4 |
| 任务管理 | 实时进度、暂停、取消、删除、一键清空已完成 |
| 分页与排序 | 每页 10 条，按添加顺序倒序；进行中/失败置顶，已完成置底，超过 10 条显示上一页 / 下一页 |
| 浏览器推送 | 内置 Webhook 服务器，支持猫抓等插件自动推送视频链接 |
| 请求头自定义 | 可选自定义 User-Agent 和 Referer，应对防盗链 |
| Cookies | 支持配置 cookies 文件 |

### 批量下载（第二个标签页）

一次粘贴多条「名称 + 链接」批量创建下载任务，提交后停留在本页实时查看每条进度：

| 功能 | 说明 |
|------|------|
| 批量粘贴 | 每行一条 `名称 链接`，名称可含空格（按最后一个空白拆分） |
| 格式校验 | 名称必填、链接必须以 `http(s)://` 开头，不符合的行标红且不会提交 |
| 自动去重 | 同一批次内重复链接自动跳过并计数（跨批次不去重） |
| 实时进度 | 复用主页的轮询（每 3 秒一次），逐条显示进度与状态，不额外增加请求 |
| 规模限制 | 单次最多 200 条，超出请分批提交；超出并发数的任务排队显示「等待中」 |

### 批量重命名（第三个标签页）

支持 **7 种重命名模式**，带预览和即时执行：

| 模式 | 说明 | 示例 |
|------|------|------|
| 查找替换 | 替换文件名中指定文本 | `photo_copy` → `photo` |
| 添加前缀 | 文件名前添加固定文本 | `IMG_0001.jpg` → `旅行_IMG_0001.jpg` |
| 添加后缀 | 扩展名前添加文本 | `report` → `report_v2.pdf` |
| 序号重命名 | 格式 + 序号统一编号 | `文件_001.txt`, `文件_002.txt` |
| 删除字符 | 删除文件名中的指定字符 | `【广告】电影.mp4` → `电影.mp4` |
| 大小写转换 | 全小写 / 全大写 / 首字母大写 | `Hello World.txt` → `hello world.txt` |
| 正则替换 | 完整正则 + 捕获组引用 | `2024年01月15日` → `2024-01-15` |

额外特性：
- 面包屑导航，支持 Docker 映射目录多级浏览
- 复选框多选，批量操作灵活
- 单文件重命名弹窗，文件名与扩展名分离编辑
- 预览确认机制，执行前可看到所有变更

### 设置页

- 保存目录白名单选择（由 `XLVIDEO_ALLOWED_DIRS` 环境变量控制）
- 并发任务数、自动转码开关
- 自定义 User-Agent 和 Referer（可选）
- Cookies 文件路径配置

---

## 快速开始

### 前置要求

- Python 3.11+
- FFmpeg（用于视频转码）
- N_m3u8DL-RE（用于 m3u8 下载）

### 安装

```bash
git clone https://github.com/lxlmix/XLVideo.git
cd XLVideo
pip install -r requirements.txt
```

### 启动

**Web 版本：**

```bash
python web_app.py
```

访问 http://localhost:5000

**桌面版本：**

```bash
python desktop_app.py
```

---

## Docker 部署

```bash
# 1. 创建配置目录并放入配置文件
mkdir -p config
cp config.ini.example config/config.ini

# 2. 编辑 config/config.ini 配置保存目录等
#    如需 cookies，把 txt 文件也放进 config/ 目录，Web 设置页可点「浏览」选择
# 3. 启动服务
docker compose up -d

# 4. 首次使用：浏览器打开 http://localhost:5000 ，主页顶部会显示 FFmpeg 状态条。
#    若提示「未检测到」，点「下载 FFmpeg」即会把 ffmpeg/ffprobe 下载到 ./tools/
#    （持久化卷，重建镜像不会丢失）。下载进度实时显示，完成后状态条变绿。
```

> **迁移提示**：旧版本使用根目录的 `config.ini`。升级后请手动将其移动到 `config/config.ini`，
> 否则容器内会在 `/app/config/` 生成一份默认配置，原有设置不会自动继承。
>
> **FFmpeg 运行时下载**：为控制镜像体积（约从 527 MB 降至 176 MB），镜像不再内置 ffmpeg/ffprobe。
> 首次使用时在 Web 主页点「下载 FFmpeg」，二进制由 FFmpeg-Builds 官方 GPL 静态构建下载，
> 经过固定 SHA256 校验后写入持久化卷 `./tools:/app/tools`。下载按钮仅在 Docker 端（检测到
> `XLVIDEO_TOOLS_DIR`）显示；桌面端仍需自行安装 FFmpeg 并加入 PATH，或在 `config.ini` 的
> `[ffmpeg] ffmpeg_path` 中指定路径。
>
> **下载源策略**：主页状态条的「镜像地址」输入框可留空或填写自定义前缀（提供三个加速地址
> 作为快捷选项）。**留空**时按顺序尝试 `https://gh-proxy.com` → `https://ghproxy.net` →
> `https://ghp.ci` → 环境变量镜像 → GitHub 官方，任一失败（网络错误、HTTP 错误或 SHA256
> 校验不符）自动切换下一个。**填写后仅使用该镜像**作为唯一来源，失败即报错不自动换源，
> 便于自行控制；输入框支持粘贴任意镜像前缀（如 `https://your-mirror.example`）。
> 所有来源共用同一 SHA256 校验值，内容不符即丢弃文件。状态条显示当前正在尝试的源域名，
> 日志（`logs/xlvideo.log`）按「阶段 + 耗时 + 已收字节」记录，便于定位卡点。
>
> **取消下载**：下载过程中状态条会显示「取消下载」按钮，点击后中断流式读取并清理临时文件，
> 状态变为「已取消」，可重新选择镜像后再次下载。取消是协作式中断：若正卡在连接建立阶段，
> 最长需等待 HTTP 连接超时（10 秒）后生效。
>
> 网络完全不通时，可手动把 `ffmpeg` 与 `ffprobe`（linux-x64 静态构建）放入 `./tools/` 目录后点「重新检测」。
>
> **m3u8 下载依赖 FFmpeg**：N_m3u8DL-RE 启动时会强制检查 ffmpeg，未安装时任务会直接失败并提示先下载，
> 不会启动下载进程。后端已将 `XLVIDEO_TOOLS_DIR` 注入子进程 PATH，并通过 `--ffmpeg-binary-path`
> 显式传入 ffmpeg 路径，因此只要主页状态条显示「已就绪」，m3u8、yt-dlp 与剪辑功能都可直接使用。
>
> **N_m3u8DL-RE 版本固定为 v0.5.1-beta**：v0.6.0-beta 在含 `#EXT-X-KEY:METHOD=NONE` 的播放列表上
> 存在回归缺陷，会误报 `Failed to get KEY`（NullReferenceException），导致 AES-128 视频无法解密。
> v0.5.1 实测可正常解析、解密与 MP4 混流，请勿自行升级到 0.6.0。
>
> **Web 服务**：容器内使用 Waitress（生产 WSGI 服务器）启动，避免 Flask 开发服务器的警告。
> 桌面端仍使用 Flask 内置服务器，单机自用无影响。

### docker-compose.yml 参考

```yaml
services:
  xlvideo:
    image: registry.cn-hangzhou.aliyuncs.com/xlvideo/xlvideo:latest
    container_name: xlvideo
    ports:
      - "5000:5000"
    volumes:
      - ./downloads:/app/downloads
      - ./logs:/app/logs
      - ./config:/app/config
      - ./tools:/app/tools
    restart: unless-stopped
    environment:
      - TZ=Asia/Shanghai
      - XLVIDEO_CONFIG_DIR=/app/config
      - XLVIDEO_ALLOWED_DIRS=/app/downloads,/data
      - XLVIDEO_TOOLS_DIR=/app/tools
      # - XLVIDEO_FFMPEG_MIRROR=https://gh-proxy.com  # 可选：GitHub 下载镜像前缀
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:5000/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s
```

> **批量重命名的保存目录**由环境变量 `XLVIDEO_ALLOWED_DIRS` 控制（逗号分隔），只有白名单内的目录才可在页面中选择和操作。

---

## 配置说明

### config.ini

配置文件包含本机路径，**不纳入版本控制**。首次使用请复制模板：

```bash
# 桌面端：项目根目录
cp config.ini.example config.ini

# Docker：配置目录（compose 挂载 ./config:/app/config）
mkdir -p config
cp config.ini.example config/config.ini
```

**路径规则**：

- **Docker**：通过环境变量 `XLVIDEO_CONFIG_DIR=/app/config` 指定，读取 `/app/config/config.ini`；cookies txt 同样放在该目录，可在设置页点「浏览」选择。
- **桌面端**：未设置该环境变量时读取项目根目录的 `config.ini`，与旧版一致。
- **保存目录**：`save_directory` 为相对路径（如 `video`）时，以默认保存目录为基准解析——Docker 得到 `/app/downloads/video`，桌面端得到 `<项目根>/downloads/video`；绝对路径原样使用。可在设置页输入子文件夹后点「应用子目录」。

### 配置项

| 配置项 | 段 | 说明 | 默认值 |
|--------|-----|------|--------|
| `save_directory` | `[download]` | 视频保存目录 | `./downloads` |
| `max_concurrent_tasks` | `[download]` | 最大并发任务数 | `3` |
| `convert_to_mp4` | `[download]` | 自动转码为 MP4 | `false` |
| `cookies_file` | `[download]` | Cookies 文件路径 | 空 |
| `ffmpeg_path` | `[tools]` | FFmpeg 可执行文件路径 | 空（使用系统 PATH） |
| `n_m3u8dl_re_path` | `[tools]` | N_m3u8DL-RE 路径 | 空（使用系统 PATH） |
| `webhook_port` | `[webhook]` | Webhook 服务器端口 | `5001` |
| `user_agent` | `[request]` | 自定义 User-Agent | 空（使用默认） |
| `referer` | `[request]` | 自定义 Referer | 空 |

### Web 安全说明

Web 版默认只监听 `127.0.0.1`。如需局域网/公网访问，设置环境变量 `XLVIDEO_HOST=0.0.0.0`，但**当前版本无鉴权**，请勿暴露到不受信任的网络。

批量重命名的可操作目录受 `XLVIDEO_ALLOWED_DIRS` 白名单限制，防止路径穿越风险。

---

## 使用方式

### 视频下载

1. 在「主页」输入视频链接（和可选的自定义名称）
2. 点击「添加任务」，实时查看下载进度
3. 在「设置」页面配置保存目录、并发数、请求头等

### 批量下载

1. 切换到「批量下载」标签页
2. 在文本框中按 `名称 链接` 每行一条粘贴，例如 `第一集 https://example.com/1`
3. 点击「检查 / 预览」确认解析结果（标红的行需先修正）
4. 点击「开始批量下载」，页面下方表格实时显示每条任务的进度与状态

> 名称中可包含空格，程序按「最后一个空白」拆分名称与链接；以 `#` 开头的行视为注释。

### 批量重命名

1. 切换到「批量重命名」标签页
2. 通过面包屑导航浏览目录
3. 勾选文件多选，或点击「重命名」编辑单个文件
4. 选择批量模式 → 填写参数 → 预览 → 执行

### 浏览器插件推送

配置猫抓等插件的推送地址为 `http://localhost:5001/webhook`，捕获的视频链接会自动推送到 XLVideo。

---

## 项目结构

```
XLVideo/
├── xlvideo/                # 核心模块
│   ├── config.py           # 配置管理（单例 + 文件锁）
│   ├── engine.py           # 下载引擎（yt-dlp / N_m3u8DL-RE）
│   ├── task_manager.py     # 任务管理器（并发调度 + 文件名净化）
│   ├── logger.py           # 日志管理（单例）
│   └── m3u8_tool.py        # m3u8 链接解析
├── templates/
│   └── index.html          # Web 前端（主页 + 批量下载 + 批量重命名 + 视频剪辑 + 设置）
├── web_app.py              # Flask Web 服务
├── desktop_app.py          # PyQt6 桌面应用
├── docker-compose.yml      # Docker 部署编排
├── Dockerfile              # Docker 镜像构建
├── config.ini.example      # 配置文件模板
├── requirements.txt        # Python 依赖（桌面端，含 PyQt6/playwright）
├── requirements-web.txt    # Web 镜像依赖（不含 PyQt6/playwright，含 waitress）
└── LICENSE                 # MIT 许可证
```

---

## 许可证

MIT License — 详见 [LICENSE](LICENSE)

## 致谢

- [yt-dlp](https://github.com/yt-dlp/yt-dlp) — 强大的视频下载工具
- [N_m3u8DL-RE](https://github.com/nilaoda/N_m3u8DL-RE) — m3u8 下载器
- [Flask](https://flask.palletsprojects.com/) — 轻量级 Web 框架
- [PyQt6](https://www.riverbankcomputing.com/external-links/pyqt6) — Python Qt 绑定
- [FFmpeg](https://ffmpeg.org/) — 音视频处理工具

---

<div align="center">
**如果这个项目对你有帮助，请给个 ⭐ Star 支持一下！**
</div>
