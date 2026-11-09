---
id: T014
title: "Kết nối đăng YouTube qua API"
stream: S3
issue: 22
status: cho-duyet
wait: [T013]
---
## Mục tiêu và đầu ra
Đăng video lên YouTube bằng project Google Cloud của Giám đốc (OAuth ở chế độ In production).

## Tiêu chí nghiệm thu
- [ ] Đăng thử một video riêng tư qua Ops
- [ ] Token lưu ngoài repo
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt. Phụ thuộc kết quả POC #6.

Client YouTube và test đã merge (PR #65); script đăng thử `scripts/ops-publish-trial.py` đã merge (PR #68). Còn bước đăng thử thật: token ngoài repo quyền 600 và hash duyệt của Giám đốc.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
