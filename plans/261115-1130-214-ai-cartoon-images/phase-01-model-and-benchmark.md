---
phase: 1
title: "Tải model và đo thời gian trên GPU"
status: completed
owner: vuongnguyen-se, tranhau2005
---

# Phase 01 — Model và số đo

Điều kiện: Hậu đã đồng ý dùng GPU với **giới hạn 12 GB VRAM** (15/11). Còn chốt khi tải: ai tải model và GPU nào.

Kích thước thật (API Hugging Face, 15/11): FLUX.1 [schnell] rev `741f7c3`, bản diffusers 33,7 GB, riêng transformer
23,8 GB BF16 nên **không vừa 12 GB kể cả `enable_model_cpu_offload()`** (offload theo thành phần vẫn nạp cả
transformer lên GPU). Phải nén transformer (NF4/fp8) hoặc offload tuần tự (rất chậm); đo VRAM đỉnh thật. SDXL base 1.0
rev `4621659`, bản fp16 7,1 GB, vừa 12 GB. Không đạt 12 GB hoặc quá chậm thì chọn SDXL.

Tải (Hậu, tài khoản HF của anh, token chỉ đọc giữ riêng): vào `~/marketing-deploy/shared/models/image`, dùng
`hf download ... --revision <rev> --cache-dir <thư mục>/hub` (token ở `~/.cache`, không nằm trong thư mục model);
FLUX bỏ `flux1-schnell.safetensors` và `ae.safetensors`, SDXL chỉ lấy `*.json`, `*.txt`, `*/*.fp16.safetensors`.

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
