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
        libgomp1 \
        ffmpeg \
        fonts-dejavu-core \
        fontconfig \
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

# Font thương hiệu Be Vietnam Pro (Channel Bible mục 8, giấy phép SIL OFL 1.1):
# tải từ Google Fonts ở đúng commit, xác minh sha256 từng file rồi mới cài vào
# /opt/video-factory/fonts. Runtime không có mạng và rootfs chỉ đọc nên font phải
# nằm sẵn trong image; checksum lệch hay thiếu file làm build fail. Không commit
# font vào repo. Kit chỉ dùng weight 400/700 nên chỉ tải Regular + Bold; thêm
# weight phải thêm file, sha256 và @font-face tương ứng.
# Fontconfig chỉ để `fc-list`/Chrome thấy family "Be Vietnam Pro"; kit/styles.css
# vẫn trỏ trực tiếp file trong fonts/ (worker copy sang thư mục dựng). Cache font
# bake lúc build để `fc-list` chạy được trên rootfs chỉ đọc.
# `curl` chỉ cài trong đúng layer này để tải font rồi purge ngay, nên runtime không
# có curl; checksum vẫn kiểm trước khi purge nên lệch là build fail.
ARG BE_VIETNAM_PRO_COMMIT=c13390277dfb1fcc7415d84ef7ef9cfc1e52f8c1
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl; \
    base="https://raw.githubusercontent.com/google/fonts/${BE_VIETNAM_PRO_COMMIT}/ofl/bevietnampro"; \
    cd /opt/video-factory/fonts; \
    curl -fsSL --retry 3 --retry-delay 2 -o BeVietnamPro-Regular.ttf "${base}/BeVietnamPro-Regular.ttf"; \
    curl -fsSL --retry 3 --retry-delay 2 -o BeVietnamPro-Bold.ttf "${base}/BeVietnamPro-Bold.ttf"; \
    curl -fsSL --retry 3 --retry-delay 2 -o OFL.txt "${base}/OFL.txt"; \
    printf '%s  %s\n' \
        'cd1ef6e9d7db28ad5cdb88a65ccbe693870e60d340b791f349d248342b4fe4c3' 'BeVietnamPro-Regular.ttf' \
        '7f738fe5c43c8872807b20e2d30d42163618de8a4daf7f48a939adac32c16847' 'BeVietnamPro-Bold.ttf' \
        '6b7f8f73609a25ea78c891e34cf37b06f8a676b7ea986e941e43b009110f2a85' 'OFL.txt' \
        | sha256sum -c -; \
    printf '%s\n' \
        '<?xml version="1.0"?>' \
        '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">' \
        '<fontconfig>' \
        '  <dir>/opt/video-factory/fonts</dir>' \
        '</fontconfig>' \
        > /etc/fonts/conf.d/99-video-factory-fonts.conf; \
    fc-cache -f /opt/video-factory/fonts >/dev/null; \
    chown -R vf:vf /opt/video-factory/fonts; \
    apt-get purge -y --auto-remove curl; \
    rm -rf /var/lib/apt/lists/*

# Python runtime trong venv riêng. Debian bookworm đánh dấu system Python là
# externally managed nên không cài package vào đó và không dùng
# --break-system-packages; venv tạo sau bước chown ở trên để thuộc root và chỉ
# đọc lúc runtime. SDK pin ở requirements-vieneu.txt (vieneu==3.8.4, ONNX/CPU),
# dependency bắc cầu ghim ở constraints-vieneu.txt: không extra CUDA, không tải
# model (build có mạng, runtime thì không).
# System Python (/usr/bin/python3) chỉ cần để tạo venv; runtime luôn chạy bằng
# /opt/video-factory/venv/bin/python3 (PATH và CMD), nơi PyYAML đến từ
# requirements. Vì vậy ngoài python3/python3-venv không cài thêm gói apt
# python3-* nào (ví dụ python3-yaml).
# Cổng build: SDK đúng bản D3, không kéo torch/CUDA, và **chuỗi runtime ONNX/CPU
# thật** (vieneu.v3turbo, phonemizer + sea_g2p, engine onnxruntime, speaker/fbank)
# import được — wheel native hỏng hay thiếu lib hệ thống phải làm build fail ngay
# tại đây, không đợi tới lần chạy video đầu tiên. `kaldi_native_fbank` được import
# riêng vì SDK chỉ import nó trong hàm (lúc clone/preset giọng), không phải lúc
# import module.
# HF_HUB_OFFLINE=1 + HF_HOME tạm: import SDK không được tải model/cache. Sau khi
# import, HF_HOME phải còn rỗng rồi mới xoá, nên một bản SDK tương lai tải weight
# trong lúc build sẽ làm build fail thay vì nướng model vào image.
COPY services/video-factory/requirements-vieneu.txt services/video-factory/constraints-vieneu.txt /tmp/
RUN export HF_HUB_OFFLINE=1 HF_HOME=/tmp/hf-build \
    && python3 -m venv /opt/video-factory/venv \
    && /opt/video-factory/venv/bin/pip install --no-cache-dir --disable-pip-version-check \
        -r /tmp/requirements-vieneu.txt -c /tmp/constraints-vieneu.txt \
    && rm /tmp/requirements-vieneu.txt /tmp/constraints-vieneu.txt \
    && /opt/video-factory/venv/bin/pip check \
    && /opt/video-factory/venv/bin/python -c "import importlib, importlib.metadata as meta, importlib.util as util, sys; assert meta.version('vieneu') == '3.8.4', meta.version('vieneu'); assert util.find_spec('torch') is None, 'torch không được có trong image'; [importlib.import_module(m) for m in ('numpy', 'onnxruntime', 'soundfile', 'soxr', 'tokenizers', 'yaml', 'vieneu.v3turbo', 'vieneu._v3_turbo_engine.onnx_runtime_lite', 'vieneu._v3_turbo_engine.onnx_denoiser', 'vieneu._v3_turbo_engine.speaker.onnx_extractor', 'vieneu._v3_turbo_engine.speaker.fbank', 'kaldi_native_fbank', 'vieneu_utils.phonemize_text', 'sea_g2p')]; assert 'torch' not in sys.modules, 'SDK kéo torch vào image'; import onnxruntime; print('vieneu', meta.version('vieneu'), 'onnxruntime', onnxruntime.__version__, 'gate ok')" \
    && if [ -n "$(ls -A /tmp/hf-build 2>/dev/null)" ]; then echo 'SDK ghi cache Hugging Face khi import; build dừng để model không lọt vào image' >&2; exit 1; fi \
    && rm -rf /tmp/hf-build

WORKDIR /app
COPY --chown=vf:vf services/video-factory/*.py /app/
COPY --chown=vf:vf services/video-factory/kit /opt/video-factory/kit
COPY --chown=vf:vf scripts/scene_script.py /app/scripts/scene_script.py

ARG OPEN_PEEPS_ASSET_REVISION=5e5355ed4600809f5a8dad51
ARG OPEN_PEEPS_SHA256=b0043fdd7c6d83d0b01399b5557a16cf34efb6f9ebc85ddc2f153e6e28c6bee3

# Open Peeps sample artwork (CC0) is fetched only while building the image. Open Peeps
# has no semantic release tag, so its immutable CDN upload revision and content checksum
# pin the exact SVG. The project-owned Lottie runner embeds its checked-in animation as
# a deterministic CSS keyframe; no animation player is downloaded at runtime.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl; \
    mkdir -p /opt/video-factory/kit/characters; \
    curl -fsSL --retry 3 --retry-delay 2 \
        -e 'https://www.openpeeps.com/' -A 'Mozilla/5.0' \
        -o /opt/video-factory/kit/characters/peep-37.svg \
        "https://cdn.prod.website-files.com/5e51c674258ffe10d286d30a/${OPEN_PEEPS_ASSET_REVISION}_peep-37.svg"; \
    printf '%s  %s\n' \
        "${OPEN_PEEPS_SHA256}" 'characters/peep-37.svg' \
        'a2010f343487d3f7618affe54f789f5487602331c0a8d03f49e9a7c547cf0499' 'licenses/OPEN_PEEPS-CC0-1.0.txt' \
        | (cd /opt/video-factory/kit && sha256sum -c -); \
    node /opt/video-factory/kit/build-lottie-runner.js; \
    rm /opt/video-factory/kit/build-lottie-runner.js; \
    node --check /opt/video-factory/kit/lottie-runner.js; \
    node -e 'JSON.parse(require("fs").readFileSync("/opt/video-factory/kit/animations/mood-sparkle.json", "utf8"))'; \
    chown -R vf:vf /opt/video-factory/kit; \
    apt-get purge -y --auto-remove curl; \
    rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PACKAGES_ROOT=/packages \
    SCENE_SCRIPT_PATH=/app/scripts/scene_script.py \
    VIDEO_FACTORY_KIT=/opt/video-factory/kit \
    VIDEO_FACTORY_FONTS=/opt/video-factory/fonts \
    VIENEU_MODEL_DIR=/opt/video-factory/models/vieneu \
    HF_HOME=/opt/video-factory/models/vieneu \
    HF_HUB_CACHE=/opt/video-factory/models/vieneu/hub \
    HF_HUB_OFFLINE=1 \
    HOME=/home/vf \
    HYPERFRAMES_CACHE_DIR=/opt/video-factory/browser-cache \
    HYPERFRAMES_CONFIG_DIR=/home/vf/.config/hyperframes \
    HYPERFRAMES_RENDER_LOCK=off \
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
