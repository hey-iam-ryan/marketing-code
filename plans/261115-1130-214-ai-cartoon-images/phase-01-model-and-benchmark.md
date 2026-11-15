---
phase: 1
title: "Tải model và đo thời gian trên GPU"
status: pending
owner: vuongnguyen-se, tranhau2005
---

# Phase 01 — Model và số đo

Điều kiện: Hậu trả lời #214 (GPU, giới hạn VRAM, chỗ lưu, cách tải).

## Việc

1. Tải FLUX.1 [schnell] vào thư mục model trên host (cạnh `shared/models/vieneu`), ghim revision; repo gated nên tài
   khoản HF tải phải chấp nhận điều kiện trước. Ghi revision và dung lượng vào #214.
2. Thêm kiểm tra `image-bench` vào workflow Server check: chạy một container tạm `--network none --gpus device=<n>`,
   model mount chỉ đọc, tạo 3 hình 1080×1920 (sinh 1088×1920 rồi cắt) với 4 bước; báo thời gian nạp model, thời gian
   mỗi hình, VRAM đỉnh (`nvidia-smi`), và không có file nào bị ghi vào thư mục model.
3. Nếu VRAM vượt giới hạn của Hậu: thử `enable_model_cpu_offload()` hoặc bản nén; vẫn vượt thì thử SDXL base 1.0.
4. Quyết định: (thời gian nạp + số cảnh `ai_image` tối đa × thời gian mỗi hình) ≤ 15 phút → đi tiếp; nếu không, dừng
   và báo Giám đốc (không chuyển API trả phí).

## Kiểm tra

Báo cáo của `image-bench` comment lên #214; tiêu chí 2 và 3 của T045 được tick qua PR.

## Rủi ro

- GPU dùng chung: đo lúc GPU đang bận cho số chậm hơn; ghi tải GPU lúc đo.
- Image PyTorch + CUDA lớn (~8–10 GB): kiểm tra đĩa Docker trước khi build.
