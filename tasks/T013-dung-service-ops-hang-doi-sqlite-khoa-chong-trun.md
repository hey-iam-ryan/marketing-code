---
id: T013
title: "Dựng service Ops: hàng đợi SQLite, khóa chống trùng, /pause"
stream: S3
issue: 21
status: xong
wait: []
---
## Mục tiêu và đầu ra
Service Ops (code) gộp Dispatcher, Publisher và việc định kỳ: hàng đợi SQLite, khóa chống trùng, kiểm tra hash hai lần, thử lại có backoff, lệnh /pause.

## Tiêu chí nghiệm thu
- [x] Test cho khóa chống trùng, hash hai lần, backoff và /pause
- [x] Tắt máy giữa chừng rồi chạy lại không đăng trùng
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).

Tiến độ: lõi hàng đợi, khóa chống trùng, hash hai lần, backoff (5 lần thử lại), /pause và phục hồi sau khi tắt máy nằm ở `services/ops/` (test: `python3 -m unittest discover -s services/ops -p 'test_*.py'`). Chưa có: vòng lặp định kỳ, client nền tảng thật (T014–T016), mã hóa token, khóa liên tiến trình; xem `services/ops/README.md`.
