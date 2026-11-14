---
id: T037
title: "Tải model VieNeu v3 Turbo vào volume trên server và mount vào video-factory"
stream: S2
issue: 155
status: xong
wait: [T008]
---
## Mục tiêu và đầu ra
Giám đốc chốt (14/11): model VieNeu-TTS **không đóng vào image** mà tải sẵn vào volume trên server và mount chỉ đọc
vào container `video-factory` (`VIENEU_MODEL_DIR`, `HF_HUB_OFFLINE=1`), theo PR #144. Lý do: image nhỏ, CI và build
không tải ~1 GB model, đổi bản model không cần build lại. Adapter đã có (#144); SDK `vieneu==3.8.4` cài trong image
ở PR #153. Việc này đưa model lên server và chứng minh worker tổng hợp giọng thật trong container không mạng.

## Tiêu chí nghiệm thu
- [x] Model VieNeu v3 Turbo + tokenizer tải vào volume trên server, mount chỉ đọc vào `VIENEU_MODEL_DIR`
  (2,1 GB, mount chỉ đọc; workflow Server check 14/11, comment trên #155)
- [x] Image cài `vieneu==3.8.4` bản pin (PR #153; CI build và kiểm image khi đầu vào đổi, PR #159)
- [x] `--tts vieneu` chạy offline với model mount trong container `network_mode: none`; SDK không cần ghi vào cache chỉ đọc
  (lượt giọng `voice_done`, không file nào bị ghi vào thư mục model)
- [x] Ghi số đo server (RAM đỉnh, thời gian tổng hợp mỗi câu) vào Issue
  (RAM đỉnh 1359 MiB; 7 câu trong 40 s, ~5,7 s/câu gồm nạp model; hệ số thời gian thực 2,07)
- [x] Giấy phép model, tokenizer (`MOSS-Audio-Tokenizer-Nano-ONNX`) và giọng preset đã xác minh, ghi vào Issue
  (model, tokenizer và 23 giọng preset: Apache-2.0, dùng thương mại được; ghi vào #155 sau khi T008 chốt giọng)
- [x] Test CI vẫn dùng TTS giả, không tải model; không có bí mật trong code (build image dừng nếu SDK tải model, PR #153)

## Ghi chú
Kiểm tra cách đọc năm và tên nước ngoài ("1879", "Einstein") trước khi chốt quy ước viết kịch bản. Lần chạy thật
của T028 (VieNeu + LLM `motion`, 50–60 giây) cần việc này xong trước.

Nguồn: PR #144, PR #153, comment của Giám đốc trên PR #132 (14/11).
