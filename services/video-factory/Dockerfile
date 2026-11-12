# Video Factory: Node 22 + Python 3 + ffmpeg + HyperFrames + Chrome headless shell.
# Build từ repo root để copy được scripts/scene_script.py:
#   docker build -f services/video-factory/Dockerfile -t marketing/video-factory:0.1.0 .
# Runtime không cần mạng; compose dùng network_mode: none (xem README.md).
FROM node:22.20.0-bookworm-slim

ARG HYPERFRAMES_VERSION=0.9.26

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 \
        python3-yaml \
        ffmpeg \
        fonts-dejavu-core \
        ca-certificates \
        libnss3 \
        libnspr4 \
        libatk1.0-0 \
        libatk-bridge2.0-0 \
        libcups2 \
        libdrm2 \
        libxkbcommon0 \
        libxcomposite1 \
        libxdamage1 \
        libxfixes3 \
        libxrandr2 \
        libgbm1 \
        libx11-6 \
        libxcb1 \
        libglib2.0-0 \
        libpango-1.0-0 \
        libcairo2 \
        libasound2 \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g "hyperframes@${HYPERFRAMES_VERSION}"

# User phi root; Chrome cache nằm trong home của user này nên runtime không tải gì.
RUN useradd --system --uid 10001 --create-home --home-dir /opt/video-factory --shell /usr/sbin/nologin vf \
    && mkdir -p /app /packages /opt/video-factory/kit /opt/video-factory/fonts \
    && chown -R vf:vf /app /packages /opt/video-factory

WORKDIR /app
COPY --chown=vf:vf services/video-factory/*.py /app/
COPY --chown=vf:vf services/video-factory/kit /opt/video-factory/kit
COPY --chown=vf:vf scripts/scene_script.py /app/scripts/scene_script.py

ENV PYTHONUNBUFFERED=1 \
    PACKAGES_ROOT=/packages \
    SCENE_SCRIPT_PATH=/app/scripts/scene_script.py \
    VIDEO_FACTORY_KIT=/opt/video-factory/kit \
    HOME=/opt/video-factory \
    HYPERFRAMES_NO_TELEMETRY=1

USER vf

# Chrome headless shell đi kèm image; lỗi ở bước này phải làm build fail rõ ràng.
RUN hyperframes browser ensure

# TTS thật (VieNeu) chưa tích hợp: worker dừng với lỗi rõ cho tới T008.
# Không mở cổng, không có Docker socket, không có key trong image.
CMD ["python3", "-u", "worker.py", "--packages", "/packages", "--tts", "vieneu"]
