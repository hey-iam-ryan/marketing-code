---
phase: 3
title: "Compose 2 GPU, image-bench theo chế độ, tài liệu"
status: completed
---

# Phase 03 — Compose 2 GPU, image-bench, tài liệu

## File được sửa

- `infra/docker-compose.yml`
- `infra/settings.env.example`
- `scripts/server-image-bench-check.sh`, `.github/workflows/server-check.yml` (chỉ chú thích/tham số liên quan)
- `services/image-factory/README.md`
- Test hiện có chạm compose/server-check nếu cần cập nhật (vd `scripts/test-server-render-check.sh`,
  `scripts/test_dashboard_compose.py`)

## Yêu cầu

1. Compose: tách cấu hình chung của `image-factory` thành anchor `x-image-factory`, hai service:

   | Service | Profile | GPU | VRAM | `IMAGE_WORKER_ID` |
   |---|---|---|---|---|
   | `image-factory` | `image` | `${IMAGE_FACTORY_GPU:-0}` | `${IMAGE_FACTORY_VRAM_GB:-12}` | `gpu0` |
   | `image-factory-gpu1` | `image-gpu1` | `${IMAGE_FACTORY_GPU1:-1}` | `${IMAGE_FACTORY_GPU1_VRAM_GB:-9}` | `gpu1` |

   Cả hai dùng cùng một image (đặt `image:` chung, build một lần), cùng các biến `IMAGE_SDXL_ACCEL`
   (mặc định `lightning`), `IMAGE_STYLE_LORA`, `IMAGE_STYLE_LORA_SCALE`, `IMAGE_SDXL_COMPILE`,
   `IMAGE_CLAIM_STALE_SECONDS`. Giữ `network_mode: none`, `read_only`, mount model chỉ đọc, `no-new-privileges`.
   `docker compose --profile image --profile image-gpu1 config` phải hợp lệ với cấu hình giả.
2. `settings.env.example`: thêm các biến trên, chú thích cách bật GPU1 (`COMPOSE_PROFILES=...,image,image-gpu1`)
   và tắt riêng GPU1 khi GPU đó bận.
3. `server-image-bench-check.sh`:
   - Bỏ FLUX khỏi danh sách mặc định. Chạy lần lượt: `image-factory` × `none`, `lightning`, `lcm`, rồi
     `image-factory-gpu1` × `lightning` (dùng `--profile image --profile image-gpu1`, `-e IMAGE_SDXL_ACCEL=...`).
   - Bảng báo cáo thêm cột service/GPU và chế độ; VRAM đỉnh so với giới hạn của đúng service đó.
   - Sau mỗi lượt, chép `assets/ai-*.png` của gói thử ra host:
     `$DEPLOY_DIR/shared/bench/image/<content_id>/<service>-<mode>-<scene>.png` (qua `docker compose exec -T ops
     tar ... | tar -x`), báo đường dẫn trong report. Không đẩy ảnh lên GitHub.
   - Giữ nguyên: không đọc `settings.env`, không in biến môi trường, dọn gói thử.
4. README image-factory: lệnh tải thêm VAE fp16-fix và hai LoRA (ghim revision, chỉ file cần), thư mục
   `$M/loras/` cho LoRA phong cách, bảng chế độ tăng tốc, cách chạy 2 GPU và claim, cập nhật "Trạng thái".

## Tiêu chí nghiệm thu

- `bash -n` và `shellcheck -S warning` đạt cho script đã sửa; test script liên quan đạt.
- `docker compose config` với cấu hình giả (theo `.github/workflows/ci.yml`) đạt cho cả hai profile; actionlint đạt.
- `python3 scripts/check_repo.py`, `git diff --check` đạt.

## Kiểm tra

```sh
bash -n scripts/server-image-bench-check.sh && shellcheck -S warning scripts/server-image-bench-check.sh
python3 scripts/check_repo.py && git diff --check
# compose/actionlint: theo các bước trong .github/workflows/ci.yml, dùng cấu hình giả
```
