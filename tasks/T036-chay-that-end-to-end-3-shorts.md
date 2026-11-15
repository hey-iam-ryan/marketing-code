---
id: T036
title: "Chạy thật end-to-end 3 Shorts từ lệnh Telegram tới đã đăng"
stream: S4
issue: 90
status: inbox
wait: [T032, T033, T034, T035]
---
## Mục tiêu và đầu ra
Deploy dây chuyền, Giám đốc nhắn lệnh, duyệt kịch bản và duyệt gói; 3 Shorts đăng lên YouTube và Telegram Channel, X nhận link; restart server giữa lúc dựng một lần; ghi nhật ký thời gian và 2 nút thắt lớn nhất.

## Tiêu chí nghiệm thu
- [ ] 3 Shorts đi trọn từ lệnh tới đã đăng, không bước nào chạy trên máy cá nhân
- [ ] Mỗi video đăng đúng 1 lần mỗi nền tảng, có nhãn AI; restart không gây trùng/mất bước
- [ ] Hermes trả lời Telegram trong lúc dựng; `verify-hermes.sh` đạt
- [ ] Thời gian Giám đốc bỏ ra mỗi video được đo và ghi lại
- [ ] Lần chạy thật đầu tiên của các phần đã merge: `cards --apply` lên `marketing-code` tạo thẻ có `loai:noi-dung` (T049), Dispatcher và hai nút duyệt nối hàng đợi đăng (T033), MCP tạo và gửi kịch bản nháp (T041)

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-06-end-to-end-run.md`.
