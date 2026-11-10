---
id: T016
title: "Kết nối đăng Telegram Channel và X qua Web Intent"
stream: S3
issue: 24
status: xong
wait: [T013]
---
## Mục tiêu và đầu ra
Đăng lên Telegram Channel qua API; X dùng Web Intent (Giám đốc bấm gửi).

## Tiêu chí nghiệm thu
- [ ] Đăng thử lên một channel thử nghiệm
- [x] Web Intent mở đúng nội dung đã duyệt
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Đã có `services/ops/telegram_channel.py` (Bot API `sendMessage`) và
`services/ops/x_intent.py` (dựng link Web Intent, chặn link theo D12), 35 test mới và
hướng dẫn trong `services/ops/README.md`. Còn lại: đăng thử lên một channel thật và bấm
thử link X bằng tài khoản thật; Telegram không có tra cứu theo khóa nên chống trùng sau
khi tắt máy giữa chừng cần nơi gọi truyền `lookup`.

10/11: Giám đốc chấp nhận đóng theo phương án B — đã gửi thử qua Ops tới DM `9164111711`
(`message_id=4`, `state=sent`) bằng bot Hermes, và Web Intent đã mở đúng nội dung đã duyệt
trên X. Channel thật + bot channel riêng `TELEGRAM_CHANNEL_BOT_TOKEN` chưa test; giữ ô
channel mở để theo dõi khi deploy.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
