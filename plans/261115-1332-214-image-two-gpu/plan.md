---
title: "Image Factory: SDXL tối ưu, chạy trên 2 GPU"
description: "Hai worker image-factory (GPU0 chặn 12 GB, GPU1 chặn 9 GB) nhận việc bằng claim nguyên tử; SDXL base 1.0 thêm VAE fp16-fix, chế độ tăng tốc none/lightning/lcm, LoRA phong cách tùy chọn; image-bench sinh ảnh mẫu theo chế độ; host trên server"
status: completed
priority: P2
effort: "~1 ngày code + 1 lần chạy server"
branch: feat/214-image-two-gpu
tags: [image-factory, gpu, t045]
blockedBy: []
blocks: []
created: 2026-11-15
---

# Image Factory: SDXL tối ưu, chạy trên 2 GPU

Tiếp nối `plans/261115-1130-214-ai-cartoon-images/` (Issue #214, T045). Không tạo service mới: mở rộng
`services/image-factory/` đã merge.

## Hợp đồng (Hậu chốt 2026-11-15)

- **Outcome:** SDXL base 1.0 chạy trên **cả hai GPU**: worker GPU0 chặn 12 GB VRAM, worker GPU1 chặn **9 GB**
  (GPU1 đang dùng chung với job khác). Mỗi `image.request` chỉ một worker nhận. Tăng tốc bằng VAE fp16-fix và
  chế độ `IMAGE_SDXL_ACCEL` = `none` (28 bước, CFG 6) | `lightning` (SDXL-Lightning 8 bước, CFG 0) | `lcm`
  (LCM-LoRA 8 bước, CFG 1,5). Có chỗ nạp LoRA phong cách do Hậu train sau này. `image-bench` đo từng chế độ và
  lưu ảnh mẫu trên server để Hậu xem rồi chốt chế độ mặc định (tạm thời: `lightning`).
- **Constraints:** container vẫn không mạng, model mount chỉ đọc, ghim revision; giấy phép cho phép thương mại
  (SDXL và hai LoRA: openrail++; VAE fp16-fix: MIT); không đổi hành vi marker của Video Factory; Ops
  `IMAGE_FACTORY_ENABLED` vẫn tắt.
- **Non-goals:** chia các hình của *một* yêu cầu cho hai GPU (mỗi video chỉ 1–3 hình); train LoRA; FLUX
  (giữ nguyên code, không tải); TensorRT; API trả phí.

## Phase

| # | Phase | Người | Trạng thái |
|---|---|---|---|
| [01](phase-01-multi-worker-claim.md) | Claim nguyên tử để nhiều worker image cùng chạy | Codex cook | completed |
| [02](phase-02-sdxl-optimizations.md) | VAE fp16-fix, chế độ tăng tốc, LoRA phong cách | Codex cook | completed |
| [03](phase-03-compose-bench-docs.md) | Compose 2 GPU, image-bench theo chế độ + ảnh mẫu, tài liệu | Codex cook | completed |
| [04](phase-04-host-on-server.md) | Tải model, chạy image-bench, bật profile | Master (Claude) | completed |

01 → 02 → 03 nối tiếp (một worker cook), rồi worker test Codex, review OpenCode + Claude Sonnet, master review,
PR, merge, deploy; 04 sau khi merge.

## Done means

- Hai worker cùng chạy trên một kho gói: mỗi yêu cầu chỉ được xử lý một lần; worker chết giữa chừng thì yêu cầu
  được làm lại (bởi chính nó khi khởi động lại, hoặc worker kia sau khi marker quá hạn). Có test.
- `images.json` ghi `worker_id`, chế độ tăng tốc, số bước, guidance, VAE, LoRA (tên, revision, giấy phép, scale).
- Cấu hình sai (chế độ lạ, tên LoRA có đường dẫn) bị từ chối khi khởi động với lý do rõ.
- `image-bench` chạy gpu0×{none, lightning, lcm} và gpu1×lightning, báo thời gian, VRAM đỉnh so với giới hạn, và
  đường dẫn ảnh mẫu trên server.
- Trên server: model đã tải, bench đạt (VRAM đỉnh ≤ giới hạn mỗi GPU, ≤ 15 phút/video), hai service chạy.
- Kiểm tra repo, test unit, actionlint/compose config đạt.

## Rủi ro

| Rủi ro | Xử lý |
|---|---|
| Hai worker cùng xử lý một gói | `O_CREAT|O_EXCL` + kiểm lại trạng thái pending sau khi giữ marker |
| GPU1 thiếu VRAM vì job khác | Chặn 9 GB, bật VAE tiling khi chặn < 11 GB; profile riêng `image-gpu1` để tắt riêng |
| Lightning bỏ negative prompt | Bộ lọc prompt + tiền tố phong cách giữ nguyên; Hậu xem ảnh mẫu trước khi chốt |
| API LoRA của diffusers đổi | Lấy file bằng `hf_hub_download(local_files_only=True)` rồi nạp đường dẫn cục bộ |

## Kết quả (2026-11-16)

- PR #257 (2 GPU, claim nguyên tử, chế độ tăng tốc) và #259 (VAE tiling qua `pipe.vae.enable_tiling()` cho diffusers
  0.43) đã merge và deploy.
- `image-bench` (run 43690993347, ảnh mẫu ở `shared/bench/image/check-16/`): gpu0 `none` 19,7 s/hình, `lightning`
  5,6 s, `lcm` 7,7 s, VRAM đỉnh 8,92 GB / 12 GB; gpu1 `lightning` 6,9 s, 7,18 GB / 9 GB. Hậu chốt mặc định `lightning`.
- Server: `COMPOSE_PROFILES=dashboard,video,image,image-gpu1`, `IMAGE_MODEL_HOST_DIR` trỏ `shared/models/image`; hai
  container `image-factory` (GPU0) và `image-factory-gpu1` (GPU1) chạy, `network_mode: none`.
- Hậu cho bật Ops `IMAGE_FACTORY_ENABLED=1` (khác ràng buộc "vẫn tắt" ban đầu của plan này); deploy lại qua Actions,
  đã kiểm biến trong container Ops. Số đo và chế độ ghi trên #214.
- Còn lại thuộc plan `261115-1130-214-ai-cartoon-images` phase 05 (giới hạn 6 hình mỗi yêu cầu, ngân sách thời gian,
  cấu hình được deploy quản lý) và phase 04 (video thật, Giám đốc duyệt).

## Rollback

Revert PR; trên server bỏ `image`/`image-gpu1` khỏi `COMPOSE_PROFILES`. Model trong `shared/models/image` không
ảnh hưởng service khác.
