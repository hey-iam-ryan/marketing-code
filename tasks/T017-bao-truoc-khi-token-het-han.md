---
id: T017
title: "Báo trước khi token hết hạn"
stream: S3
issue: 25
status: inbox
wait: [T013]
---
## Mục tiêu và đầu ra
Việc định kỳ (code, không dùng LLM) kiểm tra hạn token và báo Giám đốc qua Telegram.

## Tiêu chí nghiệm thu
- [ ] Test với hạn token giả lập
- [ ] Báo trước theo ngưỡng cấu hình
- [ ] Có test hoặc hướng dẫn chạy thử
- [ ] Không có bí mật trong code

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
