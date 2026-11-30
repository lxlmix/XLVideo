FROM python:3.11-slim

WORKDIR /app

RUN sed -i 's/deb.debian.org/mirrors.aliyun.com/g' /etc/apt/sources.list.d/debian.sources && \
    sed -i 's/security.debian.org/mirrors.aliyun.com/g' /etc/apt/sources.list.d/debian.sources || \
    echo "deb http://mirrors.aliyun.com/debian/ bookworm main contrib non-free" > /etc/apt/sources.list && \
    echo "deb http://mirrors.aliyun.com/debian-security/ bookworm-security main" >> /etc/apt/sources.list

# 仅安装运行时依赖：curl 供 docker-compose healthcheck 使用。
# ffmpeg / ffprobe 不再构建进镜像（apt 版会拖入约 480 MB 的 mesa/LLVM/语音合成依赖链），
# 改为首次使用时由 Web 界面按需下载到持久化卷 /app/tools（见 XLVIDEO_TOOLS_DIR）。
# 已移除 Playwright/Chromium 及其专用系统库（libnss3/libatk/libgbm1/libasound2 等），
# 容器内的页面抓取退化为 requests 静态 HTML 提取；桌面端能力不受影响。
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# 下载并安装 N_m3u8DL-RE
# 固定 v0.5.1-beta：v0.6.0-beta 在含 "#EXT-X-KEY:METHOD=NONE" 的播放列表上
# 会误报 "Failed to get KEY, ignore.: Object reference not set..."（NullReferenceException），
# 导致 AES-128 密钥无法获取、下载失败。v0.5.1 实测可正常解析、解密与 MP4 混流。
# 版本更新时请同步修改下方 URL，并建议校验 SHA256 后使用。
RUN curl -fL --retry 3 --retry-connrefused \
    -o /tmp/N_m3u8DL-RE.tar.gz \
    https://gh-proxy.com/https://github.com/nilaoda/N_m3u8DL-RE/releases/download/v0.5.1-beta/N_m3u8DL-RE_v0.5.1-beta_linux-x64_20251029.tar.gz \
    && echo '2acce91b64af3ee676a32d1002e1382840d81f430e1b7f8d5b151ce1eb6fb590  /tmp/N_m3u8DL-RE.tar.gz' | sha256sum -c - \
    && tar -xzf /tmp/N_m3u8DL-RE.tar.gz -C /tmp \
    && mv /tmp/N_m3u8DL-RE /usr/local/bin/ \
    && chmod +x /usr/local/bin/N_m3u8DL-RE \
    && rm -f /tmp/N_m3u8DL-RE.tar.gz

# Web 端依赖单独声明，不含 PyQt6 / playwright
COPY requirements-web.txt .

RUN pip install --no-cache-dir -r requirements-web.txt \
    -i https://mirrors.aliyun.com/pypi/simple

COPY . .

RUN mkdir -p downloads logs config tools

EXPOSE 5000

# 设置环境变量
ENV PYTHONUNBUFFERED=1
ENV FLASK_APP=web_app.py
# N_m3u8DL-RE 是 .NET 程序，slim 镜像未安装 ICU 库时会在启动时崩溃：
# "Process terminated. Couldn't find a valid ICU package installed on the system."
# 启用 invariant 全球化模式即可在无 ICU 的环境下运行（下载器不依赖区域格式化）。
ENV DOTNET_SYSTEM_GLOBALIZATION_INVARIANT=true

# 默认只监听本机；对外提供服务时通过 XLVIDEO_HOST=0.0.0.0 覆盖
ENV XLVIDEO_HOST=0.0.0.0
ENV XLVIDEO_PORT=5000
# 配置文件与 cookies txt 统一放在 /app/config（compose 挂载 ./config:/app/config）
ENV XLVIDEO_CONFIG_DIR=/app/config
# ffmpeg / ffprobe 运行时下载到该目录（compose 挂载 ./tools:/app/tools）
# Web 界面提供检测与一键下载；国内网络可通过 XLVIDEO_FFMPEG_MIRROR 指定镜像前缀。
ENV XLVIDEO_TOOLS_DIR=/app/tools
# 让运行时下载的 ffmpeg/ffprobe 对 N_m3u8DL-RE、yt-dlp 等子进程直接可见。
# 仅设置 XLVIDEO_TOOLS_DIR 不会自动进入 PATH，N_m3u8DL-RE 会报 ffmpeg not found。
ENV PATH=/app/tools:${PATH}

# 使用 Waitress 生产 WSGI 服务器启动，消除 Flask 开发服务器警告。
# --call 调用 create_app() 工厂；监听地址/端口沿用环境变量。
CMD ["sh", "-c", "waitress-serve --listen=${XLVIDEO_HOST}:${XLVIDEO_PORT} --call web_app:create_app"]
