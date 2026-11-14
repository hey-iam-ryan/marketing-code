---
id: T037
title: "Cài VieNeu-TTS vào image video-factory và chạy giọng thật không mạng"
stream: S2
status: inbox
wait: [T008]
---
## Mục tiêu và đầu ra
PR #144 thay stub `VieNeuTTS` bằng adapter SDK `vieneu` (D3: VieNeu-TTS v3 Turbo, Apache 2.0), đọc model từ
`VIENEU_MODEL_DIR` mount chỉ đọc. Việc này làm nốt phần còn thiếu để worker tổng hợp giọng thật trong container
`network_mode: none`, rootfs chỉ đọc: cài SDK bản pin trong image, đưa model lên server, chạy thử và xác minh giấy phép.
Đây là bước giữa POC giọng (T008, chạy ngoài container) và lần chạy thật của T028/T010.

## Tiêu chí nghiệm thu
- [ ] Image cài `vieneu==3.8.4` (pip layer, pin phiên bản), ghi kích thước image trước và sau
- [ ] Có cách tải model + tokenizer lên server ngoài container, vào thư mục mount chỉ đọc cho `VIENEU_MODEL_DIR`
- [ ] `worker.py --tts vieneu` dựng được gói mẫu trong container không mạng; SDK không cần ghi vào cache chỉ đọc
- [ ] Ghi RAM đỉnh và thời gian tổng hợp mỗi câu trên server vào Issue
- [ ] Giấy phép model, tokenizer (`MOSS-Audio-Tokenizer-Nano-ONNX`) và giọng preset đã xác minh, ghi vào Issue
- [ ] Test CI vẫn dùng TTS giả, không tải model; không có bí mật trong code

## Ghi chú
Kiểm tra cách đọc năm và tên nước ngoài ("1879", "Einstein") trước khi chốt quy ước viết kịch bản. Lần chạy thật
của T028 (VieNeu + LLM `motion`, 50–60 giây) cần việc này xong trước.

Nguồn: PR #144 (mục Giới hạn còn lại), `services/video-factory/README.md`.
