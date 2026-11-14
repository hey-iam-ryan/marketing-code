# Video Factory: Node 22 + Python 3 + ffmpeg + HyperFrames + Chrome headless shell.
# Build từ repo root để copy được scripts/scene_script.py:
#   docker build -f services/video-factory/Dockerfile -t marketing/video-factory:0.1.0 .
# Runtime không cần mạng; compose dùng network_mode: none (xem README.md).
# Python runtime (worker + SDK VieNeu) nằm trong venv riêng /opt/video-factory/venv
# do root sở hữu, chỉ đọc lúc runtime (rootfs read-only). Model VieNeu KHÔNG nằm
# trong image: mount read-only vào VIENEU_MODEL_DIR khi chạy.
FROM node:22.20.0-bookworm-slim

ARG HYPERFRAMES_VERSION=0.9.26

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        python3 \
        python3-venv \
        python3-yaml \
        libgomp1 \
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

# Python runtime trong venv riêng. Debian bookworm đánh dấu system Python là
# externally managed nên không cài package vào đó và không dùng
# --break-system-packages; venv tạo sau bước chown ở trên để thuộc root và chỉ
# đọc lúc runtime. SDK pin ở requirements-vieneu.txt (vieneu==3.8.4, ONNX/CPU):
# không extra CUDA, không tải model (build có mạng, runtime thì không).
# Cổng build: SDK đúng bản D3, không kéo torch/CUDA, và mọi thư viện native của
# đường ONNX/CPU nạp được — thiếu lib hệ thống phải làm build fail ngay tại đây.
COPY services/video-factory/requirements-vieneu.txt /tmp/requirements-vieneu.txt
RUN python3 -m venv /opt/video-factory/venv \
    && /opt/video-factory/venv/bin/pip install --no-cache-dir --disable-pip-version-check -r /tmp/requirements-vieneu.txt \
    && rm /tmp/requirements-vieneu.txt \
    && /opt/video-factory/venv/bin/pip check \
    && /opt/video-factory/venv/bin/python -c "import importlib.metadata as meta, importlib.util as util; assert meta.version('vieneu') == '3.8.4', meta.version('vieneu'); assert util.find_spec('torch') is None, 'torch không được có trong image'; import numpy, onnxruntime, soundfile, soxr, tokenizers, yaml, vieneu; print('vieneu', meta.version('vieneu'), 'onnxruntime', onnxruntime.__version__)"

WORKDIR /app
COPY --chown=vf:vf services/video-factory/*.py /app/
COPY --chown=vf:vf services/video-factory/kit /opt/video-factory/kit
COPY --chown=vf:vf scripts/scene_script.py /app/scripts/scene_script.py

ENV PYTHONUNBUFFERED=1 \
    PACKAGES_ROOT=/packages \
    SCENE_SCRIPT_PATH=/app/scripts/scene_script.py \
    VIDEO_FACTORY_KIT=/opt/video-factory/kit \
    VIENEU_MODEL_DIR=/opt/video-factory/models/vieneu \
    HF_HUB_OFFLINE=1 \
    HOME=/home/vf \
    HYPERFRAMES_CACHE_DIR=/opt/video-factory/browser-cache \
    HYPERFRAMES_CONFIG_DIR=/home/vf/.config/hyperframes \
    HYPERFRAMES_NO_TELEMETRY=1 \
    HYPERFRAMES_NO_UPDATE_CHECK=1 \
    PATH=/opt/video-factory/venv/bin:${PATH} \
    VIRTUAL_ENV=/opt/video-factory/venv

USER vf

# Chrome headless shell đi kèm image; lỗi ở bước này phải làm build fail rõ ràng.
RUN hyperframes browser ensure

# TTS: adapter VieNeuTTS nạp SDK 'vieneu' lười từ model mount read-only
# (VIENEU_MODEL_DIR). SDK vieneu==3.8.4 đã cài trong venv /opt/video-factory/venv
# (xem requirements-vieneu.txt); model vẫn nằm ngoài image và mount :ro khi chạy.
# Không mở cổng, không có Docker socket, không có key trong image.
CMD ["/opt/video-factory/venv/bin/python3", "-u", "worker.py", "--packages", "/packages", "--tts", "vieneu"]
