# Video Factory: Node 22 + Python 3 + ffmpeg + HyperFrames + Chrome headless shell.
# Build từ repo root để copy được scripts/scene_script.py:
#   docker build -f services/video-factory/Dockerfile -t marketing/video-factory:0.1.0 .
# Runtime không cần mạng; compose dùng network_mode: none (xem README.md).
# Python runtime (worker + SDK VieNeu) nằm trong venv riêng /opt/video-factory/venv
# do root sở hữu, chỉ đọc lúc runtime (rootfs read-only). Model VieNeu KHÔNG nằm
# trong image: mount read-only vào VIENEU_MODEL_DIR khi chạy.
FROM node:22.20.0-bookworm-slim

ARG HYPERFRAMES_VERSION=0.9.26
# Nguồn nhân vật/Lottie: ghim đúng commit; sha256 từng file nằm trong layer tải bên
# dưới và phải khớp kit/media-manifest.json (test kiểm tra hai nơi không lệch).
ARG HUMAAANS_COMMIT=818f184343b884123e08e531ffd62c5b2f9ffef4
ARG OPENMOJI_COMMIT=3e01de523ddefe9c5e46a7765b15efef04bf9002
ARG LOTTIE_WEB_COMMIT=846dbf2a5c40df245db4307490cecae02b9dcca4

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
COPY --chown=vf:vf services/video-factory/lottie/boot.js /opt/video-factory/lottie/boot.js
COPY --chown=vf:vf scripts/scene_script.py /app/scripts/scene_script.py

# Nhân vật minh họa (Humaaans CC BY 4.0), biểu cảm (OpenMoji CC BY-SA 4.0) và Lottie
# player (lottie-web MIT) tải **lúc build**, ghim URL + sha256 từng file và kèm file
# giấy phép; không commit SVG/nhị phân vào repo. curl chỉ có trong layer này rồi purge,
# nên runtime vẫn không có mạng và không có curl. Player cuối = lottie_light.min.js +
# boot.js nối sau, nằm đúng một file kit/vendor/lottie.min.js mà static_check cho phép.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends curl; \
    mkdir -p /opt/video-factory/kit/illustrations/humaaans \
             /opt/video-factory/kit/illustrations/openmoji \
             /opt/video-factory/kit/illustrations/licenses \
             /opt/video-factory/kit/vendor; \
    cd /opt/video-factory/kit; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/humaaans/standing-3.svg \
        "https://raw.githubusercontent.com/Calinou/humaaans/${HUMAAANS_COMMIT}/Flat%20Assets/Humaaans/standing-3.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/humaaans/standing-9.svg \
        "https://raw.githubusercontent.com/Calinou/humaaans/${HUMAAANS_COMMIT}/Flat%20Assets/Humaaans/standing-9.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/humaaans/standing-15.svg \
        "https://raw.githubusercontent.com/Calinou/humaaans/${HUMAAANS_COMMIT}/Flat%20Assets/Humaaans/standing-15.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/humaaans/standing-22.svg \
        "https://raw.githubusercontent.com/Calinou/humaaans/${HUMAAANS_COMMIT}/Flat%20Assets/Humaaans/standing-22.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/humaaans/sitting-2.svg \
        "https://raw.githubusercontent.com/Calinou/humaaans/${HUMAAANS_COMMIT}/Flat%20Assets/Humaaans/sitting-2.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/humaaans/sitting-4.svg \
        "https://raw.githubusercontent.com/Calinou/humaaans/${HUMAAANS_COMMIT}/Flat%20Assets/Humaaans/sitting-4.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/openmoji/1F60A.svg \
        "https://raw.githubusercontent.com/hfg-gmuend/openmoji/${OPENMOJI_COMMIT}/black/svg/1F60A.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/openmoji/1F914.svg \
        "https://raw.githubusercontent.com/hfg-gmuend/openmoji/${OPENMOJI_COMMIT}/black/svg/1F914.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/openmoji/1F62E.svg \
        "https://raw.githubusercontent.com/hfg-gmuend/openmoji/${OPENMOJI_COMMIT}/black/svg/1F62E.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/openmoji/1F622.svg \
        "https://raw.githubusercontent.com/hfg-gmuend/openmoji/${OPENMOJI_COMMIT}/black/svg/1F622.svg"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/licenses/humaaans-LICENSE.md \
        "https://raw.githubusercontent.com/Calinou/humaaans/${HUMAAANS_COMMIT}/LICENSE.md"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/licenses/openmoji-LICENSE.txt \
        "https://raw.githubusercontent.com/hfg-gmuend/openmoji/${OPENMOJI_COMMIT}/LICENSE.txt"; \
    curl -fsSL --retry 3 --retry-delay 2 -o illustrations/licenses/lottie-web-LICENSE.md \
        "https://raw.githubusercontent.com/airbnb/lottie-web/${LOTTIE_WEB_COMMIT}/LICENSE.md"; \
    curl -fsSL --retry 3 --retry-delay 2 -o vendor/lottie.min.js \
        "https://raw.githubusercontent.com/airbnb/lottie-web/${LOTTIE_WEB_COMMIT}/build/player/lottie_light.min.js"; \
    printf '%s  %s\n' \
        '127d06ec85abaf2310c22a81da2424b34ac77f7c05fe84ddebd1cabe90972591' 'illustrations/humaaans/standing-3.svg' \
        '059b030cc1c1dc8fc2afe8abae2bcec9a622105e84c57c70844291efadbb7c71' 'illustrations/humaaans/standing-9.svg' \
        'ed435a08e832ac9e3a5c8b139d6387cc1f718c71d2ec217b1878dc22f361f561' 'illustrations/humaaans/standing-15.svg' \
        '3786fb4d0b1deb578712ebe2132e3105c864e21a25490895d929a9f37494296d' 'illustrations/humaaans/standing-22.svg' \
        'f61a57800d77a6eeff08ef441c5b83afa39dc81d598b2bd49745ede431cc77f4' 'illustrations/humaaans/sitting-2.svg' \
        '86523401691e74073c6517abfdf9e9db20f377e65932fb06e660b3fe3aec927f' 'illustrations/humaaans/sitting-4.svg' \
        '412afc464b75651e882812f1bfb7c3874a0c2c80416b796d4ae3702f7b65fca4' 'illustrations/openmoji/1F60A.svg' \
        'e3433b58e42fc02cae58f3b8ccc32264b04f17c47290d982de137718c636eb48' 'illustrations/openmoji/1F914.svg' \
        'a77a6024829699f03a4ab40bdb48c0fde0702f861494f7aacbdf74726db33f21' 'illustrations/openmoji/1F62E.svg' \
        'a3e9aa5be3d7673fe979380ecb538c895ef0aec8f59a0d34d0ffc2b26de62059' 'illustrations/openmoji/1F622.svg' \
        'bb5e0179a1e9bdb55634a4303784cf73c297a1dcee27b92cd546bf398075531c' 'illustrations/licenses/humaaans-LICENSE.md' \
        '5e436ff8ffbb77d8607220e9bce20c8915d860010feeb6c1ebef5a85688e9b39' 'illustrations/licenses/openmoji-LICENSE.txt' \
        '9d8d4d8b4bb99572ee8b51025a30b8493d949798cac465c6c15b1b29420bcb06' 'illustrations/licenses/lottie-web-LICENSE.md' \
        '23cd2c01be3d4da8bb664645d03afaff40879c62dc5f8dfe075ab3aa35c108f3' 'vendor/lottie.min.js' \
        | sha256sum -c -; \
    printf '\n' >> vendor/lottie.min.js; \
    cat /opt/video-factory/lottie/boot.js >> vendor/lottie.min.js; \
    chown -R vf:vf /opt/video-factory/kit /opt/video-factory/lottie; \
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
