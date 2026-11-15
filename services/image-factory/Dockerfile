# Image Factory (T045): tạo hình minh họa hoạt hình trên GPU, không mạng lúc chạy.
# Build từ repo root để chép protocol.py của Video Factory:
#   docker build -f services/image-factory/Dockerfile -t marketing/image-factory:0.1.0 .
# Model KHÔNG nằm trong image: cache Hugging Face tải sẵn trên server, mount chỉ đọc vào /models
# (xem services/image-factory/README.md). CUDA runtime đi kèm wheel torch; driver lấy từ host qua
# runtime nvidia của Docker.
FROM python:3.12.12-slim-bookworm

ARG TORCH_VERSION=2.14.1
ARG TORCH_INDEX=https://download.pytorch.org/whl/cu130

# Cùng nhóm content (gid 10010) với Ops và Video Factory để dùng chung kho gói.
RUN groupadd --gid 10010 content \
    && useradd --system --uid 10002 --groups content --create-home --home-dir /home/imgf \
        --shell /usr/sbin/nologin imgf \
    && mkdir -p /app /packages /models

COPY services/image-factory/requirements-image.txt /tmp/requirements-image.txt
# HF_HUB_OFFLINE + HF_HOME tạm: import thư viện không được tải gì; thư mục tạm phải còn rỗng.
RUN export HF_HUB_OFFLINE=1 HF_HOME=/tmp/hf-build \
    && pip install --no-cache-dir --index-url "${TORCH_INDEX}" "torch==${TORCH_VERSION}" \
    && pip install --no-cache-dir -r /tmp/requirements-image.txt \
    && rm /tmp/requirements-image.txt \
    && python -c "import importlib.metadata as m, torch, diffusers, transformers, PIL, peft; assert torch.__version__.startswith('${TORCH_VERSION}'), torch.__version__; assert torch.version.cuda.startswith('13.0'), torch.version.cuda; from diffusers import StableDiffusionXLPipeline, FluxPipeline, AutoencoderKL, EulerDiscreteScheduler, LCMScheduler; from diffusers.quantizers import PipelineQuantizationConfig; print('torch', torch.__version__, 'cuda', torch.version.cuda, 'diffusers', diffusers.__version__, 'gate ok')" \
    && if [ -n "$(ls -A /tmp/hf-build 2>/dev/null)" ]; then echo 'thư viện ghi cache Hugging Face lúc import; build dừng để model không lọt vào image' >&2; exit 1; fi \
    && rm -rf /tmp/hf-build

COPY services/image-factory/worker.py services/image-factory/generators.py /app/
COPY services/video-factory/protocol.py /app/protocol.py

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HF_HOME=/models \
    HF_HUB_CACHE=/models/hub \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    IMAGE_FACTORY_VRAM_GB=12 \
    IMAGE_GENERATOR=sdxl

WORKDIR /app
USER imgf
CMD ["python", "-u", "worker.py", "--packages", "/packages"]
