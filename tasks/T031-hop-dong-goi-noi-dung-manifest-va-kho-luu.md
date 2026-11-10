---
id: T031
title: "Hợp đồng gói nội dung manifest.json, kho lưu và hash"
stream: S4
issue: 84
status: inbox
wait: []
---
## Mục tiêu và đầu ra
`services/ops/package.py`: đọc/ghi/kiểm tra `manifest.json`, tính `package_hash`, `current_hash_of` cho `ops_queue`; volume `content-data` tại `/packages`; hạn giữ gói đã đăng.

## Tiêu chí nghiệm thu
- [ ] Test: hash ổn định; đổi 1 byte → hash khác; thiếu file → lỗi rõ
- [ ] Test: manifest `channel: en` hợp lệ không cần sửa code
- [ ] Test: file đổi sau duyệt → `publish_due` chặn
- [ ] Compose hợp lệ với cấu hình giả; `docs/video-factory-spec.md` mục 3, 10 cập nhật
- [ ] Không bí mật trong code

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-01-package-contract.md`.
