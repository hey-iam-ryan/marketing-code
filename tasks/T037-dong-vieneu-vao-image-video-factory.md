---
id: T037
title: "Đóng VieNeu-TTS vào image video-factory, chạy không mạng"
stream: S2
status: inbox
wait: [T008]
---
## Mục tiêu và đầu ra
Thay stub `VieNeuTTS` trong `services/video-factory/tts.py` bằng adapter thật, dùng đúng engine và giọng Giám đốc chốt ở
T008 (D3: VieNeu-TTS v3 Turbo, Apache 2.0). Model và tokenizer tải lúc build image, pin phiên bản, để worker tổng hợp
giọng trong container `network_mode: none`, rootfs chỉ đọc. Đây là bước còn thiếu giữa POC giọng (T008, chạy ngoài
container) và lần chạy thật của T028/T010.

## Tiêu chí nghiệm thu
- [ ] Dockerfile cài `vieneu` theo bản pin và tải sẵn model + tokenizer khi build; runtime không gọi mạng
- [ ] `worker.py --tts vieneu` dựng được gói mẫu trong container không mạng; WAV thật qua kiểm tra lệch ≤ 0,2 giây
- [ ] Ghi kích thước image, RAM đỉnh và thời gian tổng hợp mỗi câu trên server vào Issue
- [ ] Giấy phép model, tokenizer (`MOSS-Audio-Tokenizer-Nano-ONNX`) và giọng preset đã xác minh, ghi vào Issue
- [ ] Test CI vẫn dùng TTS giả, không tải model; không có bí mật trong code

## Ghi chú
POC T008 (#127) chạy VieNeu trên host trong venv có mạng; container `video-factory` không có mạng nên model phải nằm
sẵn trong image. Kiểm tra cách đọc năm và tên nước ngoài ("1879", "Einstein") trước khi chốt quy ước viết kịch bản.
Lần chạy thật của T028 (VieNeu + LLM `motion`, 50–60 giây) cần việc này xong trước.

Nguồn: `services/video-factory/README.md` (mục Giới hạn còn lại), `plans/261110-2204-end-to-end-content-video-pipeline/phase-03-video-factory-server.md`.
