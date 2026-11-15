---
id: T045
title: "Hình minh họa hoạt hình do AI tạo bằng model mở trên server"
stream: S2
issue: 214
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Tạo hình minh họa kiểu hoạt hình cho từng cảnh bằng model mở chạy trên server (ví dụ FLUX.1 schnell,
Stable Diffusion), không tốn tiền, để bổ sung cho ảnh thật có giấy phép và nhân vật vẽ sẵn (T044).

## Tiêu chí nghiệm thu
- [ ] Hậu kiểm tra phần cứng server: GPU (model, VRAM), driver/CUDA, RAM, dung lượng đĩa; ghi kết quả vào Issue (không ghi bí mật)
- [ ] Đo thời gian tạo 1 ảnh 1080x1920 trên server; nếu cả video vượt giới hạn dựng 15 phút thì dừng và báo Giám đốc
- [ ] Chọn model có giấy phép cho dùng thương mại; ghi giấy phép
- [ ] Service tạo hình chạy trong container riêng, không mạng lúc tạo, model mount từ server (như VieNeu)
- [ ] Chỉ phong cách hoạt hình/minh họa rõ ràng; prompt chặn hình người trông như thật về người có thật
- [ ] Gói đăng YouTube đánh dấu nội dung tổng hợp khi chính sách yêu cầu; `report.json` ghi hình nào do AI tạo
- [ ] Giám đốc duyệt hình như mọi tài nguyên khác qua bước duyệt gói

## Ghi chú
Quyết định của Giám đốc ngày 2026-11-14. Nếu server không có GPU phù hợp, giữ T044 và ảnh thật,
báo lại để Giám đốc quyết định (không tự chuyển sang API trả phí).

Plan: [plans/261115-1130-214-ai-cartoon-images/](../plans/261115-1130-214-ai-cartoon-images/plan.md).
