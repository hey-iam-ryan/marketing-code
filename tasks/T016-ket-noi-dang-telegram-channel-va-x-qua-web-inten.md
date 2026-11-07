---
id: T016
title: "Kết nối đăng Telegram Channel và X qua Web Intent"
stream: S3
issue: 24
status: cho-duyet
wait: [T013]
---
## Mục tiêu và đầu ra
Đăng lên Telegram Channel qua API; X dùng Web Intent (Giám đốc bấm gửi).

## Tiêu chí nghiệm thu
- [ ] Đăng thử lên một channel thử nghiệm
- [ ] Web Intent mở đúng nội dung đã duyệt
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Đã có `services/ops/telegram_channel.py` (Bot API `sendMessage`) và
`services/ops/x_intent.py` (dựng link Web Intent, chặn link theo D12), 35 test mới và
hướng dẫn trong `services/ops/README.md`. Còn lại: đăng thử lên một channel thật và bấm
thử link X bằng tài khoản thật; Telegram không có tra cứu theo khóa nên chống trùng sau
khi tắt máy giữa chừng cần nơi gọi truyền `lookup`.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
