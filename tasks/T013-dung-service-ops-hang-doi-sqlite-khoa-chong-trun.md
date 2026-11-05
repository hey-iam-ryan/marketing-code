---
id: T013
title: "Dựng service Ops: hàng đợi SQLite, khóa chống trùng, /pause"
stream: S3
issue: 21
status: inbox
wait: []
---
## Mục tiêu và đầu ra
Service Ops (code) gộp Dispatcher, Publisher và việc định kỳ: hàng đợi SQLite, khóa chống trùng, kiểm tra hash hai lần, thử lại có backoff, lệnh /pause.

## Tiêu chí nghiệm thu
- [ ] Test cho khóa chống trùng, hash hai lần, backoff và /pause
- [ ] Tắt máy giữa chừng rồi chạy lại không đăng trùng
- [ ] Có test hoặc hướng dẫn chạy thử
- [ ] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
