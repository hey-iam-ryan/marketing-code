---
id: T017
title: "Báo trước khi token hết hạn"
stream: S3
issue: 25
status: xong
wait: [T013]
---
## Mục tiêu và đầu ra
Việc định kỳ (code, không dùng LLM) kiểm tra hạn token và báo Giám đốc qua Telegram.

## Tiêu chí nghiệm thu
- [x] Test với hạn token giả lập
- [x] Báo trước theo ngưỡng cấu hình
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).

Tiến độ: logic cảnh báo, ngưỡng cấu hình, chống báo lặp và trạng thái JSON nguyên tử nằm ở `services/ops/token_expiry.py` (test: `python3 -m unittest discover -s services/ops -p 'test_*.py'`). Gửi Telegram và lịch chạy do nơi gọi truyền vào; nối dây khi đưa Ops lên server (T018).
