FROM python:3.12.12-slim-bookworm AS blender-base

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates curl xz-utils ffmpeg fonts-noto-core \
    libx11-6 libxxf86vm1 libxfixes3 libxi6 libxrender1 libxkbcommon0 \
    libsm6 libice6 libgl1 libegl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*
RUN mkdir /tmp/blender-parts \
    && seq 0 33 | xargs -P 8 -I '{}' sh -c 'i="$1"; start=$((i * 10485760)); end=$((start + 10485759)); curl -fsSL --retry 3 --max-time 600 --range "$start-$end" "https://download.blender.org/release/Blender4.2/blender-4.2.17-linux-x64.tar.xz" -o "/tmp/blender-parts/$(printf %03d "$i")"' _ '{}' \
    && cat /tmp/blender-parts/* > /tmp/blender.tar.xz && rm -rf /tmp/blender-parts \
    && echo '9d0539bab2582243b83d89a9b0ec5a9262fc794d86e7274518267e66d94d8d82  /tmp/blender.tar.xz' | sha256sum -c - \
    && mkdir /opt/blender && tar -xJf /tmp/blender.tar.xz --strip-components=1 -C /opt/blender \
    && rm /tmp/blender.tar.xz
FROM blender-base AS runtime
COPY services/video-2-5d/requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/python-env && /opt/python-env/bin/pip install --no-cache-dir --index-url https://pypi.org/simple -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt && useradd --create-home --uid 1000 video25d
RUN /opt/python-env/bin/pip install --no-cache-dir --index-url https://pypi.org/simple \
    huggingface-hub==0.36.0 requests==2.32.5 av==14.2.0
ENV PATH="/opt/python-env/bin:/opt/blender:${PATH}" HOME=/tmp HF_HUB_OFFLINE=1
WORKDIR /app
COPY services/video-2-5d/spike_eevee.py /app/
COPY services/video-2-5d/video25d/*.py /app/video25d/
COPY services/video-2-5d/video25d/blender/scene.py /app/video25d/blender/scene.py
USER video25d
CMD ["python", "-m", "video25d.run"]
