# 🎬 XLVideo — 视频下载与文件处理控制台

简体中文 · [English](README_EN.md)

<div align="center">

[![Docker Pulls](https://img.shields.io/docker/pulls/xiaolc/xlvideo?style=flat-square&logo=docker)](https://hub.docker.com/r/xiaolc/xlvideo)
[![Docker Image Size](https://img.shields.io/docker/image-size/xiaolc/xlvideo/latest?style=flat-square&logo=docker&color=066da5)](https://hub.docker.com/r/xiaolc/xlvideo)
[![GitHub Stars](https://img.shields.io/github/stars/lxlmix/XLVideo?style=flat-square&logo=github)](https://github.com/lxlmix/XLVideo/stargazers)
[![GitHub Forks](https://img.shields.io/github/forks/lxlmix/XLVideo?style=flat-square&logo=github)](https://github.com/lxlmix/XLVideo/network/members)
[![GitHub Issues](https://img.shields.io/github/issues/lxlmix/XLVideo?style=flat-square&logo=github)](https://github.com/lxlmix/XLVideo/issues)
[![GitHub Last Commit](https://img.shields.io/github/last-commit/lxlmix/XLVideo?style=flat-square&logo=github)](https://github.com/lxlmix/XLVideo/commits)
[![License](https://img.shields.io/github/license/lxlmix/XLVideo?style=flat-square&color=blue)](LICENSE)

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org)
[![Flask](https://img.shields.io/badge/Flask-3.1-1F2937?style=flat-square&logo=flask)](https://flask.palletsprojects.com)
[![PyQt6](https://img.shields.io/badge/PyQt6-6.6%2B-41CD52?style=flat-square)](https://www.riverbankcomputing.com/software/pyqt/)
[![yt-dlp](https://img.shields.io/badge/yt--dlp-latest-FF6600?style=flat-square)](https://github.com/yt-dlp/yt-dlp)
[![N_m3u8DL-RE](https://img.shields.io/badge/N_m3u8DL--RE-v0.5.1--beta-blue?style=flat-square)](https://github.com/nilaoda/N_m3u8DL-RE)
[![Docker](https://img.shields.io/badge/Docker-xiaolc%2Fxlvideo-2496ED?style=flat-square&logo=docker)](https://hub.docker.com/r/xiaolc/xlvideo)

🏠 [GitHub](https://github.com/lxlmix/XLVideo) • 🐳 [Docker Hub](https://hub.docker.com/r/xiaolc/xlvideo) • 📄 [许可证](LICENSE)

</div>

一个页面完成视频下载、批量处理与文件整理。Web 端提供下载、批量下载、视频剪辑、批量重命名、设置五个标签页；桌面端提供「主页 + 设置」。yt-dlp 与 N_m3u8DL-RE 自动分流，M3U8、普通视频、批量任务走同一套队列，也可接收浏览器插件推送的链接自动建任务。

## 🖼️ 界面预览

<img src="docs/screenshots/home.png" alt="主页 · 下载任务" width="100%">

| 批量下载 | 视频剪辑 |
| :---: | :---: |
| ![批量下载](docs/screenshots/batch-download.png) | ![视频剪辑](docs/screenshots/clip.png) |

| 批量重命名 · 首尾替换 | 设置 |
| :---: | :---: |
| ![批量重命名](docs/screenshots/rename.png) | ![设置](docs/screenshots/settings.png) |

> 以上为 Web 端界面（Docker 与本地部署共用同一套页面），桌面端提供同样的功能。

## ✨ 功能特性

### 下载能力

- **双引擎自动分流**：普通站点走 yt-dlp，`.m3u8` 链接走 N_m3u8DL-RE，不用手动切换
- **任务队列**：实时进度、并发数 1–10 可调、暂停 / 取消 / 删除、清理已完成任务
- **批量下载**：每行按「名称 链接」粘贴，预览校验后一次提交；单次最多 200 条，自动跳过重复链接
- **转 MP4**：可配置下载后自动转码；也可按需在设置页一键安装 FFmpeg，不装进镜像
- **分段下载（跳过首尾）**：主页和批量下载页都能填「跳过开头 / 跳过结尾（秒）」，被跳过的片段**下载时就不传输**，不是下完再剪
  - yt-dlp 通道可勾选「精确切点」，强制关键帧重编码，切点更准但更慢
  - m3u8 通道按分片索引切割，误差不超过一个分片；**不支持直播流**
  - 参数记录在任务上，鼠标悬停任务名可查看
- **Webhook 推送**：猫抓等浏览器插件把捕获的链接 POST 到 `/webhook`，直接生成下载任务

### 视频剪辑

- 批量裁剪多个视频的首尾片段
- 两种模式：流复制（快、切点受关键帧限制）/ 重新编码（切点精确）
- 可选自动查找同名字幕文件（`.srt` / `.ass` / `.ssa` / `.vtt`），开启后写入软字幕轨道，不压制硬字幕
- 支持任务预览、进度查看和取消

### 批量重命名

- 目录浏览，先预览再执行
- 7 种模式：查找替换、添加前缀、添加后缀、序号重命名（`{seq}` 占位符 + 补零）、首尾替换（替换/删除标题开头或结尾的 x 个字符）、大小写转换、正则替换
- 单次最多处理 200 个文件

### 设置与工具管理

- 保存目录、并发数、转码开关、Cookies（配置文件选择器）、User-Agent / Referer
- **yt-dlp 运行时更新**：检查 / 更新 / 回滚。独立二进制下载到工具目录，SHA256 校验后替换，保留上一版；每天最多后台检查一次，只提示不自动安装。更新只影响之后新建的任务
- **FFmpeg 按需安装**：页面顶部状态条检测与一键下载，多镜像源自动回退，同样校验 SHA256；文件落在持久化目录，重建容器不丢

## 🛠️ 技术栈

- **Web 后端**：Python 3.11+ · Flask 3.1 · Flask-CORS · Waitress（生产 WSGI）
- **桌面端**：PyQt6 6.6+
- **下载引擎**：yt-dlp · N_m3u8DL-RE v0.5.1-beta（镜像内置，SHA256 校验）
- **文件处理**：FFmpeg / ffprobe（运行时按需安装）
- **部署**：Docker · Docker Compose

## 🚀 快速开始

提供三种部署方式：

- [Docker 镜像部署](#docker-镜像部署推荐)（推荐，一行命令拉起）
- [本地 Web 部署](#本地-web-部署)（源码运行）
- [桌面应用](#桌面应用)（PyQt6 窗口）

### Docker 镜像部署（推荐）

镜像已发布到 Docker Hub：`xiaolc/xlvideo:latest`。

#### 1. 准备目录与配置

```bash
mkdir -p config downloads logs tools
cp config.ini.example config/config.ini
```

> 宿主机配置文件放在 `./config/config.ini`，容器内对应 `/app/config/config.ini`。Cookies 的 `.txt` 文件也放同一个目录，设置页会自动列出。

#### 2. 创建 `docker-compose.yml`

仓库内的 `docker-compose.yml` 使用的是 `build: .`（本地构建）。**想直接用已发布镜像，请用下面这份配置替换它**：

```yaml
services:
  xlvideo:
    image: xiaolc/xlvideo:latest
    container_name: xlvideo
    ports:
      - "5000:5000"
    volumes:
      - ./downloads:/app/downloads
      - ./logs:/app/logs
      - ./config:/app/config
      - ./tools:/app/tools
      # 如需自定义保存目录，把宿主机目录挂进容器并加入下方白名单，例如：
      # - /your/host/path:/data
    restart: unless-stopped
    environment:
      - TZ=Asia/Shanghai
      - XLVIDEO_HOST=0.0.0.0
      - XLVIDEO_ALLOWED_DIRS=/app/downloads,/data
      - XLVIDEO_TOOLS_DIR=/app/tools
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:5000/health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s
```

#### 3. 启动服务

```bash
docker pull xiaolc/xlvideo:latest   # 显式拉取镜像；compose up 也会自动拉
docker compose up -d
docker compose ps                   # 确认健康状态
docker compose logs -f xlvideo
```

#### 4. 安装 FFmpeg（按需）

镜像**不内置 FFmpeg**（apt 版会拖入约 480 MB 依赖链）。首次需要剪辑或转码时，打开页面顶部状态条点「下载 FFmpeg」，文件保存到 `./tools`，SHA256 校验通过后才启用。国内网络可通过 `XLVIDEO_FFMPEG_MIRROR` 指定镜像前缀。

#### 5. 访问 Web

浏览器打开 <http://localhost:5000>。健康检查地址：<http://localhost:5000/health>。

> ⚠️ Web 端**没有登录鉴权且默认开启 CORS**。别直接暴露到公网，局域网使用也要确认网络可信。见 [安全边界](#安全边界)。

---

### 本地 Web 部署

```bash
git clone https://github.com/lxlmix/XLVideo.git
cd XLVideo
pip install -r requirements-web.txt
python web_app.py
```

打开 <http://127.0.0.1:5000>。默认只监听 `127.0.0.1`，无需鉴权。

需要页面内解析 m3u8（Playwright）时改用 `requirements.txt`。本地运行还需要 FFmpeg / ffprobe；m3u8 下载需要 N_m3u8DL-RE 在 PATH 中，或在 `config.ini` 里指定路径。

---

### 桌面应用

```bash
pip install -r requirements.txt
python desktop_app.py
```

PyQt6 窗口，内置 Webhook 服务，默认监听 `5001` 端口，可在设置页修改。桌面端依赖完整版 `requirements.txt`（含 PyQt6 与 Playwright）。

---

## ⚙️ 配置说明

### 配置文件

首次使用复制 `config.ini.example` 为项目根目录的 `config.ini`；Docker 部署放到 `config/config.ini`（容器内 `/app/config/config.ini`）。文件不存在时程序会自动生成一份默认配置。

| 配置项 | 段 | 说明 | 默认值 |
| --- | --- | --- | --- |
| `save_directory` | `[download]` | 保存目录，相对路径以 `./downloads` 为基准 | `./downloads` |
| `max_concurrent_tasks` | `[download]` | 最大并发数（1–10） | `3` |
| `convert_to_mp4` | `[download]` | 下载后转 MP4 | `false` |
| `cookies_file` | `[cookies]` | Cookies 文件路径，留空则由设置页选择 | 空 |
| `ffmpeg_path` | `[ffmpeg]` | FFmpeg 路径 | 空（走 PATH） |
| `n_m3u8dl_re_path` | `[n_m3u8dl_re]` | N_m3u8DL-RE 路径 | 空（走 PATH） |
| `port` | `[webhook]` | 桌面端 Webhook 端口 | `5001` |
| `user_agent` / `referer` | `[request]` | 自定义请求头，防盗链站点用 | 空 |
| `auto_check` | `[ytdlp]` | 每天最多检查一次 yt-dlp 新版本，只提示不自动安装 | `true` |
| `last_check` | `[ytdlp]` | 上次检查时间，程序自动写入 | 空 |

### 环境变量

| 变量名 | 说明 | 默认值 |
| --- | --- | --- |
| `XLVIDEO_HOST` | Web 监听地址 | Web 本地运行 `127.0.0.1`；Docker 镜像 `0.0.0.0` |
| `XLVIDEO_PORT` | Web 端口 | `5000` |
| `XLVIDEO_CONFIG_DIR` | 配置目录，`config.ini` 与 Cookies `.txt` 同处此目录 | 本地为项目根目录；Docker 为 `/app/config` |
| `XLVIDEO_ALLOWED_DIRS` | 容器内可访问的保存目录白名单，逗号分隔的**绝对路径**。剪辑和重命名必须先挂载并加入白名单 | `/app/downloads` |
| `XLVIDEO_TOOLS_DIR` | FFmpeg / ffprobe 运行时安装目录 | 本地 `./tools`；Docker `/app/tools` |
| `XLVIDEO_FFMPEG_MIRROR` | FFmpeg 下载镜像前缀，可选 | 空（依次尝试内置加速源，最后回退官方） |
| `XLVIDEO_YTDLP_MIRROR` | yt-dlp 更新镜像前缀，可选 | 空（内置加速源 + 官方回退） |
| `TZ` | 时区 | 未设置 |

> 💡 设置 `XLVIDEO_TOOLS_DIR` 不会自动把它加进 PATH。Docker 镜像已在 `ENV PATH` 里包含 `/app/tools`；本地部署若工具不在 PATH，请在 `config.ini` 里写绝对路径。

### 端口

| 服务 | 端口 | 说明 |
| --- | --- | --- |
| Web 主服务 | `5000` | 页面、API、Webhook 与 `/health` |
| 桌面端 Webhook | `5001` | 只在 `desktop_app.py` 运行时启动，独立端口 |

### 数据持久化目录（Docker）

| 宿主机路径 | 容器路径 | 说明 |
| --- | --- | --- |
| `./downloads` | `/app/downloads` | 默认下载目录 |
| `./logs` | `/app/logs` | 运行日志 `xlvideo.log` |
| `./config` | `/app/config` | `config.ini` 与 Cookies 文件 |
| `./tools` | `/app/tools` | 运行时安装的 FFmpeg / ffprobe；重建容器不丢 |

> ⚠️ 升级/迁移时记得把旧的项目根目录 `config.ini` 移进 `./config/`。否则容器会生成一份新默认配置，旧设置不会自动继承。

---

## 📖 使用指南

### 下载流程

1. 主页填视频链接（或批量下载页按「名称 链接」逐行粘贴）
2. 可选：填跳过开头 / 结尾秒数，选择是否精确切点 / 转 MP4
3. 提交后任务进入队列，页面实时刷新进度
4. 暂停 / 取消 / 删除任务，或一键清理已完成任务

### 浏览器插件推送

猫抓等插件把捕获的链接 POST 到 Webhook 地址，自动生成任务：

- Web 版：<http://localhost:5000/webhook>（主服务端口）
- 桌面版：<http://localhost:5001/webhook>（独立 Webhook 服务）

也支持 `POST /` 根路径。请求体必须是猫抓插件的 JSON 结构，`action` 只接受 `catch` 或 `addKey`：

```bash
curl -X POST http://localhost:5000/webhook \
  -H 'Content-Type: application/json' \
  -d '{"action":"catch","tabId":1,"data":{"url":"https://example.com/video","title":"视频标题","requestHeaders":{"referer":""}}}'
```

`action=catch` 时取 `data.url` 建任务，`data.title` 作为任务名；`data.requestHeaders.referer` 会作为防盗链请求头带上。`action=addKey` 用于接收 base64 密钥，只记录不建任务。直接发 `{"url": ...}` 会被拒绝（`Unsupported action`）。

### 主要 API

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| `GET` | `/health` | 健康检查 |
| `GET` / `POST` | `/api/tasks` | 任务列表 / 新建任务 |
| `POST` | `/api/tasks/batch` | 批量新建（≤200 条） |
| `POST` | `/api/tasks/<id>/pause` | 暂停任务 |
| `POST` | `/api/tasks/<id>/cancel` | 取消任务 |
| `GET` / `POST` | `/api/settings` | 读取 / 保存设置 |
| `GET` | `/api/files/list` | 目录浏览 |
| `POST` | `/api/files/batch-rename` | 批量重命名 |
| `POST` | `/api/clip/preview` | 剪辑参数预览 |
| `POST` | `/api/clip/tasks` | 提交剪辑任务 |
| `GET` | `/api/tools/status` | FFmpeg 安装状态 |
| `POST` | `/api/tools/install` | 安装 FFmpeg |
| `GET` | `/api/ytdlp/status` | yt-dlp 版本状态 |
| `POST` | `/api/ytdlp/update` | 更新 yt-dlp |

---

## 🔧 进阶配置

### 安全边界

- Web 端**无账号体系、无鉴权**，且启用了 CORS。默认只监听 `127.0.0.1` 是有意为之
- 需要局域网访问时设 `XLVIDEO_HOST=0.0.0.0`，但**不要直接暴露到公网**
- 若要公网访问，请放在反向代理后面自行加认证，并限制可访问来源
- 剪辑与重命名依赖 `XLVIDEO_ALLOWED_DIRS` 白名单，只挂载/放行确实需要操作的目录

### 自定义保存目录

把宿主机目录挂进容器，并把容器路径加入白名单，Web 设置页的下拉框就能选到它：

```yaml
volumes:
  - /your/host/path:/data
environment:
  - XLVIDEO_ALLOWED_DIRS=/app/downloads,/data
```

### 反向代理示例（Nginx）

```nginx
server {
    listen 443 ssl;
    server_name xlvideo.example.com;

    ssl_certificate     /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    # 视频文件可能很大，不放开会 413
    client_max_body_size 2048m;

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host              $host;
        proxy_set_header X-Real-IP         $remote_addr;
        proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
}
```

务必在代理层加认证，别把无鉴权的页面直接放出去。

### 数据备份

```bash
tar -czf xlvideo-backup.tar.gz config/ downloads/ tools/ logs/
```

`tools/` 里是运行时下载的 FFmpeg，一起备份可省去重新下载。

---

## ❓ 常见问题

### 容器里下载视频提示 ffmpeg not found？

镜像故意不内置 FFmpeg。打开页面顶部状态条点「下载 FFmpeg」，或检查 `./tools` 挂载是否存在、`XLVIDEO_TOOLS_DIR` 是否指向 `/app/tools`。N_m3u8DL-RE 是 .NET 程序，镜像已启用 `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=true` 规避 slim 镜像缺 ICU 的崩溃。

### m3u8 下载失败？

镜像内置的 N_m3u8DL-RE 固定为 **v0.5.1-beta**。v0.6.0-beta 在含 `#EXT-X-KEY:METHOD=NONE` 的播放列表上会误报取 KEY 失败，导致 AES-128 解密失败。不要随意升级到该版本。

### 分段下载的切点不准？

- yt-dlp 通道勾选「精确切点」会重编码，切点准但慢
- m3u8 通道按分片边界切，误差不超过一个分片，直播流不支持

### Web 端看不到自定义目录？

只挂载目录不够，必须把容器内路径写进 `XLVIDEO_ALLOWED_DIRS` 并重启容器。用相对路径填保存目录时，Web 端会按 `./downloads` 为基准解析。

### 改了设置但重启后丢失？

Docker 部署要把 `config.ini` 放在 `./config/` 而不是项目根目录。旧文件位于根目录时，容器会生成新的默认配置，不会自动迁移。

### 如何更新 yt-dlp？

设置页「下载器（yt-dlp）」里点检查 / 更新。经 SHA256 校验后替换二进制，保留上一版可回滚。更新只影响之后新建的任务，已在跑的任务不受影响。

### 如何查看日志？

```bash
docker compose logs -f xlvideo
# 或
tail -f ./logs/xlvideo.log
```

---

## 🤝 贡献

欢迎提 Issue 和 Pull Request： <https://github.com/lxlmix/XLVideo/issues>

## 📄 许可证

本项目采用 MIT 许可证，详见 [LICENSE](LICENSE)。
