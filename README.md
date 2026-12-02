# XLVideo — 视频下载与文件处理控制台

<div align="center">

![Python](https://img.shields.io/badge/Python-3.11+-blue.svg)
![Flask](https://img.shields.io/badge/Flask-3.1.3-green.svg)
![PyQt6](https://img.shields.io/badge/PyQt6-6.6.0-orange.svg)
![Docker](https://img.shields.io/badge/Docker-Supported-blue.svg)
![License](https://img.shields.io/badge/License-MIT-yellow.svg)

**一个页面完成视频下载、剪辑、重命名和文件整理**

---

## 主要功能

Web 端顶部五个标签页，桌面端提供「主页 + 设置」。

| 页面 | 功能 |
|------|------|
| **主页** | 单条视频下载、实时进度队列、暂停 / 取消 / 删除任务；yt-dlp 与 N_m3u8DL-RE 自动分流，支持并发下载和转 MP4；可按需安装 FFmpeg |
| **批量下载** | 每行按「名称 链接」粘贴，预览校验后一次提交；单次最多 200 条，自动跳过重复链接 |
| **视频剪辑** | 批量裁剪视频首尾，支持流复制 / 重新编码两种模式，可自动查找同名字幕写入软字幕轨道 |
| **批量重命名** | 目录浏览 + 7 种模式（查找替换、前后缀、序号、删除字符、大小写、正则），先预览再执行 |
| **设置** | 保存目录、并发数（1–10）、转码开关、Cookies、User-Agent / Referer；检查并更新 yt-dlp |

浏览器插件（如猫抓）可把捕获的链接推送到 XLVideo 自动建任务。

设置页的「下载器（yt-dlp）」支持检查、更新和回滚：独立二进制下载到工具目录，经 SHA256 校验后替换，保留上一版；每天最多后台检查一次，只提示不自动安装。更新只影响之后新建的任务。

### 分段下载（跳过首尾）

主页与批量下载页可填「跳过开头 / 跳过结尾（秒）」，被跳过的片段在下载时就不传输，不是下完再剪。yt-dlp 通道可勾选「精确切点」强制关键帧重编码，切点更准但更慢；m3u8 通道按分片边界切割，误差不超过一个分片，且不支持直播流。参数记在任务上，鼠标悬停任务名称可查看。

---

## 快速开始

### 本地 Web

```bash
git clone https://github.com/lxlmix/XLVideo.git
cd XLVideo
pip install -r requirements-web.txt
python web_app.py
```

打开 http://127.0.0.1:5000 。需要页面内解析 m3u8（Playwright）时改用 `requirements.txt`。运行前准备 Python 3.11+，以及 ffmpeg / ffprobe；m3u8 下载还需要 N_m3u8DL-RE。

### 桌面应用

```bash
pip install -r requirements.txt
python desktop_app.py
```

PyQt6 窗口，内置 Webhook 服务（默认 5001 端口，可在设置页修改）。

### Docker

```bash
mkdir -p config downloads logs tools
cp config.ini.example config/config.ini
docker compose up -d
```

打开 http://localhost:5000 。compose 从源码构建，已挂载下载、日志、配置、工具目录，并用 Waitress 启动。镜像不内置 FFmpeg，首次使用时在页面顶部状态条点「下载 FFmpeg」，文件保存在 `./tools`。

---

## 配置

首次使用复制 `config.ini.example` 为项目根目录的 `config.ini`；Docker 放到 `config/config.ini`（镜像内为 `/app/config/config.ini`）。主要配置：

| 配置 | 段 | 说明 | 默认 |
|------|-----|------|------|
| `save_directory` | `[download]` | 保存目录 | `./downloads` |
| `max_concurrent_tasks` | `[download]` | 最大并发数 | `3` |
| `convert_to_mp4` | `[download]` | 下载后转 MP4 | `false` |
| `cookies_file` | `[cookies]` | Cookies 文件 | 空 |
| `ffmpeg_path` | `[ffmpeg]` | FFmpeg 路径 | 空（用 PATH） |
| `n_m3u8dl_re_path` | `[n_m3u8dl_re]` | N_m3u8DL-RE 路径 | 空（用 PATH） |
| `port` | `[webhook]` | 桌面端 Webhook 端口 | `5001` |
| `user_agent` / `referer` | `[request]` | 自定义请求头 | 空 |
| `auto_check` | `[ytdlp]` | 每天检查 yt-dlp 新版本 | `true` |

常用环境变量：`XLVIDEO_HOST`（监听地址）、`XLVIDEO_PORT`（Web 端口，默认 5000）、`XLVIDEO_CONFIG_DIR`（配置目录）、`XLVIDEO_ALLOWED_DIRS`（目录白名单，用剪辑和重命名时必须设置）、`XLVIDEO_TOOLS_DIR`（工具目录）、`XLVIDEO_YTDLP_MIRROR`（yt-dlp 更新镜像，可选）。

---

## 注意

- Web 版默认只监听 `127.0.0.1` 且无鉴权，改 `XLVIDEO_HOST=0.0.0.0` 前确认网络可信。
- Web 端插件推送地址为主服务端口，如 `http://localhost:5000/webhook`；桌面端是独立的 `http://localhost:5001/webhook`。
- N_m3u8DL-RE 固定 v0.5.1-beta，v0.6.0-beta 会导致 AES-128 视频解密失败。

---

## 项目结构

```
XLVideo/
├── xlvideo/            # 核心模块：下载引擎、任务管理、剪辑、工具检测、yt-dlp 更新、配置、日志
├── templates/index.html # Web 前端页面
├── web_app.py          # Flask Web 服务与 API
├── desktop_app.py      # PyQt6 桌面应用
├── Dockerfile / docker-compose.yml
├── config.ini.example  # 配置模板
└── requirements*.txt   # 桌面端 / Web 端依赖
```

MIT License — 详见 [LICENSE](LICENSE)。
