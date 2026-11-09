---
id: T018
title: "Đưa service Ops lên server 24/7 đang chạy Hermes"
stream: S3
issue: 26
status: cho-duyet
wait: [T013]
---
## Mục tiêu và đầu ra
Hermes đã chạy trên server 24/7 do Hậu quản lý từ Phase 1 (Q14, #1). Deploy service Ops lên cùng server, kiểm tra tài nguyên đủ cho Hermes + Ops (Q11).

## Tiêu chí nghiệm thu
- [x] Healthcheck của Hermes và Ops đạt trên server 24/7
- [x] Có kế hoạch rollback
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
Chỉ chuyển sang Oracle/VPS khác nếu server hiện tại không đủ tài nguyên.

Bằng chứng 09/11: deploy run `42564127479` in `✅ Hermes và Ops đang chạy; Ops healthy` và `✅ Bot Telegram phản hồi`; rollback tự động nằm trong `scripts/deploy.sh` (giữ `last_good`, trỏ `current` về bản trước). Chờ Giám đốc xác nhận để chuyển `xong`.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
