---
phase: 4
title: "Host trên server"
status: pending
owner: master
---

# Phase 04 — Host trên server (master làm, sau khi PR merge và deploy xong)

1. Tải model vào `~/marketing-deploy/shared/models/image/hub` theo README (SDXL fp16 7,1 GB, VAE fp16-fix,
   hai LoRA). Không tải FLUX. `chmod -R a+rX`; kiểm không có file `token` trong thư mục model.
2. Đặt `IMAGE_MODEL_HOST_DIR` (và các biến GPU/VRAM nếu khác mặc định) theo đúng cơ chế cấu hình server của repo;
   không ghi đè key.
3. Chạy Actions → Server check → `image-bench` (`issue` = 214). Đạt khi mọi lượt có VRAM đỉnh ≤ giới hạn và
   thời gian ≤ 15 phút/video. Hậu xem ảnh mẫu trong `shared/bench/image/<content_id>/` rồi chốt chế độ mặc định.
4. Thêm `image,image-gpu1` vào `COMPOSE_PROFILES`, deploy lại, kiểm tra hai container chạy, đúng GPU.
   `IMAGE_FACTORY_ENABLED` của Ops vẫn tắt.
5. Ghi kết quả (số đo, chế độ đã chọn) vào Issue #214.
