---
id: T019
title: "Chạy dry-run 1 tuần"
stream: S3
issue: 27
status: ready
wait: [T014, T016, T017]
---
## Mục tiêu và đầu ra
Chạy cả đường đăng ở chế độ thử trong 1 tuần.

## Tiêu chí nghiệm thu
- [ ] Một gói đi trọn từ lệnh đăng đến đã đăng, không trùng
- [ ] Tắt máy giữa chừng không gây đăng trùng
- [x] Có test hoặc hướng dẫn chạy thử
- [ ] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Phạm vi 10/11: YouTube, Telegram Channel và X Web Intent; Facebook (T015) tạm hoãn nên
ngoài phạm vi dry-run. Mỗi gói đi qua `OpsQueue` tới các đích đã duyệt; kiểm tra chống
trùng và khôi phục sau khi tắt máy giữa chừng. Telegram hiện dùng bot Hermes với chat thử;
bot channel riêng `TELEGRAM_CHANNEL_BOT_TOKEN` chưa test.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
