---
id: T045
title: "Hình minh họa hoạt hình do AI tạo bằng model mở trên server"
stream: S2
issue: 214
status: xong
wait: []
---
## Mục tiêu và đầu ra
Tạo hình minh họa kiểu hoạt hình cho từng cảnh bằng model mở chạy trên server (ví dụ FLUX.1 schnell,
Stable Diffusion), không tốn tiền, để bổ sung cho ảnh thật có giấy phép và nhân vật vẽ sẵn (T044).

## Tiêu chí nghiệm thu
- [x] Hậu kiểm tra phần cứng server: GPU (model, VRAM), driver/CUDA, RAM, dung lượng đĩa; ghi kết quả vào Issue (không ghi bí mật)
  (15/11, workflow Server check `hardware` (#226): 2× RTX 3090 24 GB, driver 580, Docker có runtime `nvidia`,
  409 GB RAM, 145 GB đĩa trống; báo cáo trên #214. Hậu cho dùng GPU0, giới hạn 12 GB VRAM; GPU1 dành cho việc khác)
- [x] Đo thời gian tạo 1 ảnh 1080x1920 trên server; nếu cả video vượt giới hạn dựng 15 phút thì dừng và báo Giám đốc
  (15/11, Server check `image-bench` trên GPU0: SDXL `lightning` 5,2 s/hình, `lcm` 9,4 s, `none` 14,2 s; nạp model
  13–26 s; VRAM đỉnh 8,9 GB / 12 GB. Video 3 cảnh `ai_image` dưới 1 phút, xa giới hạn 15 phút; báo cáo trên #214)
- [x] Chọn model có giấy phép cho dùng thương mại; ghi giấy phép
  (SDXL base 1.0: CreativeML Open RAIL++-M; VAE `madebyollin/sdxl-vae-fp16-fix`: MIT; SDXL-Lightning và LCM-LoRA:
  openrail++; đều ghim revision, ghi trong `generators.py` và `images.json`. Loại FLUX.1 dev (phi thương mại) và
  SD 3.5 (giới hạn doanh thu); plan `261115-1130-214-ai-cartoon-images`)
- [x] Service tạo hình chạy trong container riêng, không mạng lúc tạo, model mount từ server (như VieNeu)
  (`services/image-factory`, service compose `image-factory` profile `image`: `network_mode: none`, `read_only`,
  GPU0, VRAM chặn trong tiến trình, model mount chỉ đọc ở `/models` từ `shared/models/image`; #236, #245, #257, #261)
- [x] Chỉ phong cách hoạt hình/minh họa rõ ràng; prompt chặn hình người trông như thật về người có thật
  (worker ghép tiền tố hoạt hình phẳng + negative prompt chặn ảnh chụp/mặt người như thật/chữ; prompt có từ chỉ ảnh
  thật bị từ chối cả yêu cầu (`prompt_rejected`); test trong `services/image-factory/tests`. Tên người thật trong
  kịch bản do Brand Guard chấm (tiêu chí an toàn người thật))
- [x] Gói đăng YouTube đánh dấu nội dung tổng hợp khi chính sách yêu cầu; `report.json` ghi hình nào do AI tạo
  (`report.json` có `ai_images` (cảnh, file, seed, model, giấy phép) và `synthetic_images: true` (#240); runner đặt
  `containsSyntheticMedia` khi `ai_disclosure` có giọng hoặc hình tổng hợp (T053, `services/ops/runner.py`);
  cảnh `ai_image` bắt buộc `synthetic_images: true` (`BG-AI-FLAG`))
- [x] Giám đốc duyệt hình như mọi tài nguyên khác qua bước duyệt gói
  (16/11 đã bật: Hậu chốt `lightning`, `COMPOSE_PROFILES` có `image,image-gpu1`, Ops `IMAGE_FACTORY_ENABLED=1`.
  Bản đầu `vn-0202` (#281) bị trả về vì cốt truyện và cách xếp hình; sau #309 (bộ lọc prompt) và video dài hơn,
  17/11 Giám đốc duyệt gói `vn-0210` Napoleon (#347) có hình AI trên Telegram, gói được xếp hàng đăng)

## Ghi chú
Quyết định của Giám đốc ngày 2026-11-14. Nếu server không có GPU phù hợp, giữ T044 và ảnh thật,
báo lại để Giám đốc quyết định (không tự chuyển sang API trả phí).

Plan: [plans/261115-1130-214-ai-cartoon-images/](../plans/261115-1130-214-ai-cartoon-images/plan.md),
[plans/261115-1332-214-image-two-gpu/](../plans/261115-1332-214-image-two-gpu/plan.md) (2 GPU, xong).
