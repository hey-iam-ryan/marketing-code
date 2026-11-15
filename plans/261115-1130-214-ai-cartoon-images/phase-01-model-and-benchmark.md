---
phase: 1
title: "Tải model và đo thời gian trên GPU"
status: pending
owner: vuongnguyen-se, tranhau2005
---

# Phase 01 — Model và số đo

Điều kiện: Hậu đã đồng ý dùng GPU với **giới hạn 12 GB VRAM** (15/11). Còn chốt khi tải: ai tải model và GPU nào.

FLUX.1 [schnell] BF16 (12B) không vừa 12 GB nếu nạp cả lên GPU: phải dùng `enable_model_cpu_offload()` hoặc bản
nén (fp8/NF4), đo VRAM đỉnh thật. Không vừa 12 GB hoặc quá chậm thì chuyển SDXL base 1.0 (~3B, vừa 12 GB).

## Việc

1. Tải FLUX.1 [schnell] vào thư mục model trên host (cạnh `shared/models/vieneu`), ghim revision; repo gated nên tài
   khoản HF tải phải chấp nhận điều kiện trước. Ghi revision và dung lượng vào #214.
2. Thêm kiểm tra `image-bench` vào workflow Server check: chạy một container tạm `--network none --gpus device=<n>`,
   model mount chỉ đọc, tạo 3 hình 1080×1920 (sinh 1088×1920 rồi cắt) với 4 bước; báo thời gian nạp model, thời gian
   mỗi hình, VRAM đỉnh (`nvidia-smi`), và không có file nào bị ghi vào thư mục model.
3. Nếu VRAM vượt 12 GB: thử `enable_model_cpu_offload()` hoặc bản nén; vẫn vượt thì thử SDXL base 1.0.
4. Quyết định: (thời gian nạp + số cảnh `ai_image` tối đa × thời gian mỗi hình) ≤ 15 phút → đi tiếp; nếu không, dừng
   và báo Giám đốc (không chuyển API trả phí).

## Kiểm tra

Báo cáo của `image-bench` comment lên #214; tiêu chí 2 và 3 của T045 được tick qua PR.

## Rủi ro

- GPU dùng chung: đo lúc GPU đang bận cho số chậm hơn; ghi tải GPU lúc đo.
- Image PyTorch + CUDA lớn (~8–10 GB): kiểm tra đĩa Docker trước khi build.
