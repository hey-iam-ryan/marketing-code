---
id: T015
title: "Kết nối đăng Facebook Page"
stream: S3
issue: 23
status: cho-duyet
wait: [T013]
---
## Mục tiêu và đầu ra
Đăng lên Facebook Page bằng Meta App ở chế độ Development.

## Tiêu chí nghiệm thu
- [ ] Đăng thử một bài lên Page thử nghiệm qua Ops
- [ ] Token lưu ngoài repo
- [x] Có test hoặc hướng dẫn chạy thử
- [x] Không có bí mật trong code

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Client Facebook Page và test đã merge (PR #66); script đăng thử `scripts/ops-publish-trial.py` đã merge (PR #68). Còn bước đăng thử thật: token ngoài repo quyền 600 và hash duyệt của Giám đốc.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
