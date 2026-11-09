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
- [ ] Healthcheck của Hermes và Ops đạt trên server 24/7
- [ ] Có kế hoạch rollback
- [ ] Có test hoặc hướng dẫn chạy thử
- [ ] Không có bí mật trong code

## Ghi chú
Chỉ chuyển sang Oracle/VPS khác nếu server hiện tại không đủ tài nguyên.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
