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

# User phi root. HOME tách khỏi /opt/video-factory để compose có thể mount tmpfs
# writable cho HOME khi rootfs read-only; Chrome/HyperFrames cache nằm ở
# /opt/video-factory/browser-cache (bake trong image, chỉ đọc lúc runtime).
RUN groupadd --gid 10010 content \
    && useradd --system --uid 10001 --groups content --create-home --home-dir /home/vf --shell /usr/sbin/nologin vf \
    && mkdir -p /app /packages /opt/video-factory/kit /opt/video-factory/fonts \
        /opt/video-factory/browser-cache /opt/video-factory/models/vieneu \
    && chown -R vf:vf /app /opt/video-factory /home/vf \
    && chown vf:content /packages \
    && chmod 2775 /packages

WORKDIR /app
COPY --chown=vf:vf services/video-factory/*.py /app/
COPY --chown=vf:vf services/video-factory/kit /opt/video-factory/kit
COPY --chown=vf:vf scripts/scene_script.py /app/scripts/scene_script.py

ENV PYTHONUNBUFFERED=1 \
    PACKAGES_ROOT=/packages \
    SCENE_SCRIPT_PATH=/app/scripts/scene_script.py \
    VIDEO_FACTORY_KIT=/opt/video-factory/kit \
    VIENEU_MODEL_DIR=/opt/video-factory/models/vieneu \
    HF_HOME=/opt/video-factory/models/vieneu \
    HF_HUB_CACHE=/opt/video-factory/models/vieneu/hub \
    HF_HUB_OFFLINE=1 \
    HOME=/home/vf \
    HYPERFRAMES_CACHE_DIR=/opt/video-factory/browser-cache \
    HYPERFRAMES_CONFIG_DIR=/home/vf/.config/hyperframes \
    HYPERFRAMES_NO_TELEMETRY=1 \
    HYPERFRAMES_NO_UPDATE_CHECK=1

USER vf

# Chrome headless shell đi kèm image; lỗi ở bước này phải làm build fail rõ ràng.
RUN hyperframes browser ensure

# TTS: adapter VieNeuTTS nạp SDK 'vieneu' lười từ model mount read-only
# (VIENEU_MODEL_DIR). Image này CHƯA cài SDK; pin vieneu==3.8.4 trong image là
# follow-up đã ghi ở services/video-factory/README.md. Không mở cổng, không có
# Docker socket, không có key trong image.
CMD ["python3", "-u", "worker.py", "--packages", "/packages", "--tts", "vieneu"]
