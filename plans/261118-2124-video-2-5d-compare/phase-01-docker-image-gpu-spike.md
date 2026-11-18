---
phase: 1
title: "Image Docker và spike EEVEE headless trên GPU1"
status: completed
dependsOn: []
---

## Mục tiêu
Image `marketing/video-2-5d:0.1.0` chạy Blender headless trên GPU1 không cần mạng, cùng faster-whisper,
ffmpeg, Pillow, numpy và font có dấu tiếng Việt.

## File được sửa / tạo
- `services/video-2-5d/Dockerfile`, `services/video-2-5d/requirements.txt` (ghim phiên bản)
- `infra/docker-compose.yml`: service `video-2-5d`, `profiles: ["video-2-5d"]`
- `infra/` file env mẫu nếu repo có (chỉ biến không bí mật)
- `services/video-2-5d/spike_eevee.py` (render 1 frame thử)

## Yêu cầu
- Blender bản LTS chính thức (4.5.x hoặc 4.2.x), tải tarball từ download.blender.org lúc build, kiểm tra sha256 ghim trong Dockerfile.
- Python packages trong venv riêng, root sở hữu; user không root khi chạy.
- Font: `fonts-noto-core` hoặc Be Vietnam Pro có giấy phép OFL; không dùng font Windows.
- Compose: `network_mode: none`, `read_only: true`, tmpfs `/tmp`, `security_opt: no-new-privileges`,
  `deploy.resources.reservations.devices` nvidia `device_ids: ["${VIDEO_2_5D_GPU:-1}"]`,
  `NVIDIA_DRIVER_CAPABILITIES=all` (cần `graphics` cho EGL),
  mount `content-data:/packages:ro`, whisper model `${WHISPER_MODEL_HOST_DIR:-/home/haukun/marketing-deploy/shared/models/whisper}:/models/whisper:ro`
  (`create_host_path: false`), output `${VIDEO_2_5D_OUT_HOST_DIR:-/home/haukun/marketing-deploy/shared/compare}:/out`.
  Không `restart`, chạy bằng `docker compose run --rm` (one-shot).
- Tài liệu cách tải model faster-whisper `small` một lần lên host (lệnh chạy ngoài container), không commit model.

## Tiêu chí nghiệm thu
- `docker compose -f infra/docker-compose.yml --profile video-2-5d config -q` đạt (dùng env giả theo CI).
- `docker compose ... build video-2-5d` thành công.
- `docker compose ... run --rm video-2-5d python spike_eevee.py` render 1 frame 720x1280 bằng EEVEE trên GPU1;
  nếu EEVEE không có context, chuyển Cycles CUDA và ghi lý do. Ghi kết quả (engine, thời gian/frame, VRAM) vào
  `plans/261118-2124-video-2-5d-compare/reports/spike.md`.

## Kiểm tra
`python3 scripts/check_repo.py`, `git diff --check`, `docker compose config -q`, `hadolint` nếu CI dùng.

## Rollback
Xoá service khỏi compose và thư mục service; profile tắt nên không ảnh hưởng runtime.
