# 🎬 XLVideo — Video Download & File Processing Console

English · [简体中文](README.md)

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

🏠 [GitHub](https://github.com/lxlmix/XLVideo) • 🐳 [Docker Hub](https://hub.docker.com/r/xiaolc/xlvideo) • 📄 [License](LICENSE)

</div>

Download videos, batch process them and organize files from a single page. The web UI has five tabs — Download, Batch Download, Video Clipping, Batch Rename and Settings; the desktop app has a Home page plus Settings. yt-dlp and N_m3u8DL-RE are routed automatically, with M3U8, regular videos and batch jobs sharing one queue. It can also accept links pushed by browser extensions to create tasks automatically.

## 🖼️ Screenshots

<img src="docs/screenshots/home.png" alt="Home · Download tasks" width="100%">

| Batch Download | Video Clipping |
| :---: | :---: |
| ![Batch Download](docs/screenshots/batch-download.png) | ![Video Clipping](docs/screenshots/clip.png) |

| Batch Rename · Head/Tail Replace | Settings |
| :---: | :---: |
| ![Batch Rename](docs/screenshots/rename.png) | ![Settings](docs/screenshots/settings.png) |

> Screenshots show the web UI (shared by Docker and local deployment); the desktop app provides the same features.

## ✨ Features

### Downloading

- **Automatic dual-engine routing**: regular sites use yt-dlp, `.m3u8` links use N_m3u8DL-RE — no manual switching
- **Task queue**: live progress, adjustable concurrency 1–10, pause / cancel / delete, clear completed tasks
- **Batch download**: paste one `name link` pair per line, preview and validate, then submit in one go; up to 200 items per batch, duplicate links are skipped automatically
- **Convert to MP4**: optional auto-transcode after download; FFmpeg can also be installed on demand with one click in settings instead of being bundled in the image
- **Segmented download (skip head/tail)**: enter "skip start / skip end (seconds)" on the Home page and Batch Download page — skipped segments are **not transferred at download time**, rather than cut after downloading
  - The yt-dlp channel offers an "exact cut" option that forces keyframe re-encoding for more precise cuts, at the cost of speed
  - The m3u8 channel cuts by segment index, with error no larger than one segment; **live streams are not supported**
  - Parameters are recorded on the task; hover over the task name to inspect them
- **Webhook push**: browser extensions such as Cat-Catch POST captured links to `/webhook` to create download tasks directly

### Video Clipping

- Batch trim head and tail segments of multiple videos
- Two modes: stream copy (fast, cut points limited by keyframes) / re-encode (precise cut points)
- Optional auto-detection of same-name subtitle files (`.srt` / `.ass` / `.ssa` / `.vtt`); written as soft subtitle tracks, not burned in
- Supports task preview, progress monitoring and cancellation

### Batch Rename

- Browse directories, preview before executing
- 7 modes: find & replace, add prefix, add suffix, sequential rename (`{seq}` placeholder + zero padding), head/tail replace (replace or delete the first/last x characters of the title), case convert, regex replace
- Up to 200 files per run

### Settings & Tool Management

- Save directory, concurrency, transcode toggle, Cookies (config file picker), User-Agent / Referer
- **yt-dlp runtime update**: check / update / rollback. A standalone binary is downloaded to the tools directory, SHA256 verified before replacing, keeping the previous version; checked in the background at most once a day, notification only without auto-install. Updates only affect newly created tasks
- **FFmpeg on-demand install**: detected and downloaded with one click from the status bar at the top of the page, with automatic multi-mirror fallback and SHA256 verification; files are stored in a persistent directory and survive container rebuilds

## 🛠️ Tech Stack

- **Web backend**: Python 3.11+ · Flask 3.1 · Flask-CORS · Waitress (production WSGI)
- **Desktop**: PyQt6 6.6+
- **Download engines**: yt-dlp · N_m3u8DL-RE v0.5.1-beta (bundled in the image, SHA256 verified)
- **File processing**: FFmpeg / ffprobe (installed on demand at runtime)
- **Deployment**: Docker · Docker Compose

## 🚀 Quick Start

Three deployment options:

- [Docker image](#docker-image-recommended) (recommended, one command)
- [Local web deployment](#local-web-deployment) (run from source)
- [Desktop app](#desktop-app) (PyQt6 window)

### Docker Image (Recommended)

The image is published on Docker Hub: `xiaolc/xlvideo:latest`.

#### 1. Prepare directories and config

```bash
mkdir -p config downloads logs tools
cp config.ini.example config/config.ini
```

> Put the host config file at `./config/config.ini` (container path `/app/config/config.ini`). Cookies `.txt` files go in the same directory; the settings page lists them automatically.

#### 2. Create `docker-compose.yml`

The `docker-compose.yml` in the repository uses `build: .` (local build). **To use the published image directly, replace it with the config below**:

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
      # For a custom save directory, mount a host directory into the container and add it to the allowlist below, e.g.:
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

#### 3. Start the service

```bash
docker pull xiaolc/xlvideo:latest   # pull explicitly; compose up pulls automatically too
docker compose up -d
docker compose ps                   # confirm health status
docker compose logs -f xlvideo
```

#### 4. Install FFmpeg (on demand)

The image **does not bundle FFmpeg** (the apt package drags in roughly 480 MB of dependencies). The first time you need clipping or transcoding, open the status bar at the top of the page and click "Download FFmpeg"; files are saved to `./tools` and enabled only after SHA256 verification passes. On networks in mainland China, you can set `XLVIDEO_FFMPEG_MIRROR` to a mirror prefix.

#### 5. Open the Web UI

Open <http://localhost:5000> in your browser. Health check: <http://localhost:5000/health>.

> ⚠️ The web UI has **no authentication and enables CORS by default**. Do not expose it directly to the public internet, and make sure the network is trusted even for LAN use. See [Security Boundary](#security-boundary).

---

### Local Web Deployment

```bash
git clone https://github.com/lxlmix/XLVideo.git
cd XLVideo
pip install -r requirements-web.txt
python web_app.py
```

Open <http://127.0.0.1:5000>. It listens on `127.0.0.1` by default and requires no authentication.

Use `requirements.txt` if you need in-page m3u8 parsing (Playwright). Local runs also need FFmpeg / ffprobe; m3u8 downloads need N_m3u8DL-RE on PATH or its path configured in `config.ini`.

---

### Desktop App

```bash
pip install -r requirements.txt
python desktop_app.py
```

A PyQt6 window with a built-in Webhook server on port `5001` by default, changeable in settings. The desktop app depends on the full `requirements.txt` (including PyQt6 and Playwright).

---

## ⚙️ Configuration

### Config File

For first-time use, copy `config.ini.example` to `config.ini` in the project root; for Docker deployment put it at `config/config.ini` (container path `/app/config/config.ini`). If the file does not exist, the program generates a default configuration automatically.

| Setting | Section | Description | Default |
| --- | --- | --- | --- |
| `save_directory` | `[download]` | Save directory; relative paths resolve from `./downloads` | `./downloads` |
| `max_concurrent_tasks` | `[download]` | Maximum concurrency (1–10) | `3` |
| `convert_to_mp4` | `[download]` | Convert to MP4 after download | `false` |
| `cookies_file` | `[cookies]` | Path to Cookies file; leave empty to choose in settings | empty |
| `ffmpeg_path` | `[ffmpeg]` | FFmpeg path | empty (use PATH) |
| `n_m3u8dl_re_path` | `[n_m3u8dl_re]` | N_m3u8DL-RE path | empty (use PATH) |
| `port` | `[webhook]` | Desktop Webhook port | `5001` |
| `user_agent` / `referer` | `[request]` | Custom request headers for anti-hotlinking sites | empty |
| `auto_check` | `[ytdlp]` | Check for new yt-dlp versions at most once a day; notify only, no auto-install | `true` |
| `last_check` | `[ytdlp]` | Last check time, written by the program | empty |

### Environment Variables

| Variable | Description | Default |
| --- | --- | --- |
| `XLVIDEO_HOST` | Web listen address | Local web `127.0.0.1`; Docker image `0.0.0.0` |
| `XLVIDEO_PORT` | Web port | `5000` |
| `XLVIDEO_CONFIG_DIR` | Config directory; `config.ini` and Cookies `.txt` live here | Project root locally; `/app/config` in Docker |
| `XLVIDEO_ALLOWED_DIRS` | Allowlist of save directories accessible in the container, comma-separated **absolute paths**. Clipping and renaming require the directory to be mounted and allowlisted first | `/app/downloads` |
| `XLVIDEO_TOOLS_DIR` | Install directory for FFmpeg / ffprobe at runtime | `./tools` locally; `/app/tools` in Docker |
| `XLVIDEO_FFMPEG_MIRROR` | Optional FFmpeg download mirror prefix | empty (built-in acceleration mirrors are tried in order, then the official source) |
| `XLVIDEO_YTDLP_MIRROR` | Optional yt-dlp update mirror prefix | empty (built-in mirror + official fallback) |
| `TZ` | Timezone | unset |

> 💡 Setting `XLVIDEO_TOOLS_DIR` does not add it to PATH automatically. The Docker image already includes `/app/tools` in its `ENV PATH`; for local deployment, if the tools are not on PATH, write absolute paths in `config.ini`.

### Ports

| Service | Port | Description |
| --- | --- | --- |
| Web main service | `5000` | Pages, API, Webhook and `/health` |
| Desktop Webhook | `5001` | Only starts while `desktop_app.py` is running, separate port |

### Persistent Directories (Docker)

| Host path | Container path | Description |
| --- | --- | --- |
| `./downloads` | `/app/downloads` | Default download directory |
| `./logs` | `/app/logs` | Runtime log `xlvideo.log` |
| `./config` | `/app/config` | `config.ini` and Cookies files |
| `./tools` | `/app/tools` | FFmpeg / ffprobe installed at runtime; preserved across container rebuilds |

> ⚠️ When upgrading or migrating, remember to move the old project-root `config.ini` into `./config/`. Otherwise the container creates a new default config and old settings are not inherited automatically.

---

## 📖 Usage Guide

### Download Flow

1. Enter a video URL on the Home page (or paste `name link` line by line on the Batch Download page)
2. Optional: enter skip start / end seconds, choose whether to use exact cutting / convert to MP4
3. After submitting, the task enters the queue and the page refreshes progress in real time
4. Pause / cancel / delete tasks, or clear all completed tasks in one click

### Browser Extension Push

Extensions such as Cat-Catch POST captured links to the Webhook address to create tasks automatically:

- Web: <http://localhost:5000/webhook> (main service port)
- Desktop: <http://localhost:5001/webhook> (standalone Webhook service)

`POST /` (root path) is also supported. The request body must follow the Cat-Catch JSON structure; `action` accepts only `catch` or `addKey`:

```bash
curl -X POST http://localhost:5000/webhook \
  -H 'Content-Type: application/json' \
  -d '{"action":"catch","tabId":1,"data":{"url":"https://example.com/video","title":"Video Title","requestHeaders":{"referer":""}}}'
```

With `action=catch`, `data.url` creates the task and `data.title` is used as the task name; `data.requestHeaders.referer` is sent along as an anti-hotlink header. `action=addKey` receives a base64 key, only logs it and creates no task. Sending a bare `{"url": ...}` is rejected (`Unsupported action`).

### Main APIs

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Health check |
| `GET` / `POST` | `/api/tasks` | List tasks / create task |
| `POST` | `/api/tasks/batch` | Batch create (≤200 items) |
| `POST` | `/api/tasks/<id>/pause` | Pause task |
| `POST` | `/api/tasks/<id>/cancel` | Cancel task |
| `GET` / `POST` | `/api/settings` | Read / save settings |
| `GET` | `/api/files/list` | Directory browsing |
| `POST` | `/api/files/batch-rename` | Batch rename |
| `POST` | `/api/clip/preview` | Preview clip parameters |
| `POST` | `/api/clip/tasks` | Submit clip tasks |
| `GET` | `/api/tools/status` | FFmpeg install status |
| `POST` | `/api/tools/install` | Install FFmpeg |
| `GET` | `/api/ytdlp/status` | yt-dlp version status |
| `POST` | `/api/ytdlp/update` | Update yt-dlp |

---

## 🔧 Advanced Configuration

### Security Boundary

- The web UI has **no account system and no authentication**, and CORS is enabled. Listening on `127.0.0.1` by default is intentional
- Set `XLVIDEO_HOST=0.0.0.0` for LAN access, but **do not expose it directly to the public internet**
- For public access, place it behind a reverse proxy with your own authentication and restrict allowed origins
- Clipping and renaming rely on the `XLVIDEO_ALLOWED_DIRS` allowlist; only mount/allow directories you actually need to operate on

### Custom Save Directory

Mount a host directory into the container and add the container path to the allowlist so it appears in the dropdown on the Web settings page:

```yaml
volumes:
  - /your/host/path:/data
environment:
  - XLVIDEO_ALLOWED_DIRS=/app/downloads,/data
```

### Reverse Proxy Example (Nginx)

```nginx
server {
    listen 443 ssl;
    server_name xlvideo.example.com;

    ssl_certificate     /path/to/cert.pem;
    ssl_certificate_key /path/to/key.pem;

    # Video files can be large; otherwise you will get 413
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

Always add authentication at the proxy layer; never expose the unauthenticated pages directly.

### Data Backup

```bash
tar -czf xlvideo-backup.tar.gz config/ downloads/ tools/ logs/
```

`tools/` stores the FFmpeg downloaded at runtime; backing it up saves downloading it again.

---

## ❓ FAQ

### Downloading in the container reports ffmpeg not found?

The image intentionally does not bundle FFmpeg. Click "Download FFmpeg" in the status bar at the top of the page, or check that the `./tools` mount exists and `XLVIDEO_TOOLS_DIR` points to `/app/tools`. N_m3u8DL-RE is a .NET program; the image sets `DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=true` to avoid crashes caused by missing ICU in slim images.

### m3u8 download fails?

The bundled N_m3u8DL-RE is pinned to **v0.5.1-beta**. v0.6.0-beta falsely reports KEY fetch failure on playlists containing `#EXT-X-KEY:METHOD=NONE`, causing AES-128 decryption failure. Do not upgrade to that version casually.

### Segmented download cut points are inaccurate?

- Checking "exact cut" on the yt-dlp channel re-encodes: accurate cut points but slower
- The m3u8 channel cuts at segment boundaries with error no larger than one segment; live streams are not supported

### Custom directory not visible in the Web UI?

Mounting alone is not enough; the container path must be added to `XLVIDEO_ALLOWED_DIRS` and the container restarted. When the save directory is a relative path, the Web side resolves it from `./downloads`.

### Settings lost after restart?

For Docker deployment, put `config.ini` in `./config/` rather than the project root. If the old file is in the root, the container generates a new default config and does not migrate automatically.

### How to update yt-dlp?

In Settings → Downloader (yt-dlp), click check / update. The binary is replaced after SHA256 verification and the previous version is kept for rollback. Updates only affect newly created tasks; running tasks are unaffected.

### How to view logs?

```bash
docker compose logs -f xlvideo
# or
tail -f ./logs/xlvideo.log
```

---

## 🤝 Contributing

Issues and Pull Requests are welcome: <https://github.com/lxlmix/XLVideo/issues>

## 📄 License

This project is licensed under the MIT License. See [LICENSE](LICENSE).
