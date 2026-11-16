---
phase: 4
title: "Host trên server"
status: completed
owner: master
---

# Phase 04 — Host trên server (master làm, sau khi PR merge và deploy xong)

1. Tải model vào `~/marketing-deploy/shared/models/image/hub` theo README (SDXL fp16 7,1 GB, VAE fp16-fix,
   hai LoRA). Không tải FLUX. `chmod -R a+rX`; kiểm không có file `token` trong thư mục model.
2. Đặt `IMAGE_MODEL_HOST_DIR` (và các biến GPU/VRAM nếu khác mặc định) theo đúng cơ chế cấu hình server của repo;
   không ghi đè key.
3. Chạy Actions → Server check → `image-bench` (`issue` = 214). Đạt khi mọi lượt có VRAM đỉnh ≤ giới hạn và
   thời gian ≤ 15 phút/video. Hậu xem ảnh mẫu trong `shared/bench/image/<content_id>/` rồi chốt chế độ mặc định.
4. Thêm `image` vào `COMPOSE_PROFILES` (**chỉ GPU0**, quyết định 15/11: GPU1 dành cho việc khác), deploy lại, kiểm
   tra container `image-factory` chạy đúng GPU0. Không bật `image-gpu1`.
   `IMAGE_FACTORY_ENABLED` của Ops vẫn tắt.
5. Ghi kết quả (số đo, chế độ đã chọn) vào Issue #214.

## Kết quả (2026-11-16)

Xong cả 5 bước. Bước 4 đổi theo quyết định của Hậu: Ops `IMAGE_FACTORY_ENABLED=1` đã bật (không giữ tắt). Bench lần
đầu lỗi GPU1 (`enable_vae_tiling` không còn trong diffusers 0.43), sửa ở #259 rồi chạy lại đạt. Số đo: xem mục
"Kết quả" của `plan.md` và #214.
