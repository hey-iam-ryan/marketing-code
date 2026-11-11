---
id: T031
title: "Hợp đồng gói nội dung manifest.json, kho lưu và hash"
stream: S4
issue: 84
status: cho-duyet
wait: []
---
## Mục tiêu và đầu ra
`services/ops/package.py`: đọc/ghi/kiểm tra `manifest.json`, tính `package_hash`, `current_hash_of` cho `ops_queue`; volume `content-data` tại `/packages`; hạn giữ gói đã đăng.

## Tiêu chí nghiệm thu
- [x] Test: hash ổn định; đổi 1 byte → hash khác; thiếu file → lỗi rõ
- [x] Test: manifest `channel: en` hợp lệ không cần sửa code
- [x] Test: file đổi sau duyệt → `publish_due` chặn
- [x] Compose hợp lệ với cấu hình giả; `docs/video-factory-spec.md` mục 3, 10 cập nhật
- [x] Không bí mật trong code

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-01-package-contract.md`.

## Ghi chú
`package.py` và 19 test (`test_package.py`) đã có: hash hai tầng trên nội dung thật, manifest nhận mọi
`channel` chữ thường, `approve_package`/`current_hash_of` nối vào kiểm tra hash lần hai của `ops_queue`,
`prune_published` xóa media của gói đã gửi xong quá `PACKAGE_RETENTION_DAYS` và giữ manifest/report
(`OpsQueue.sent_at_of` chỉ trả mốc khi mọi job đã `sent`). Volume `content-data` mount tại `/packages`
trong `infra/docker-compose.yml`; `PACKAGES_DIR`/`PACKAGE_RETENTION_DAYS` là cấu hình mẫu, không bí mật.
Còn lại: chưa có lịch chạy dọn gói tự động và chưa chạy trên volume thật của server.
