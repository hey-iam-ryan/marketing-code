---
id: T015
title: "Kết nối đăng Facebook Page"
stream: S3
issue: 23
status: bi-chan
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

Tạm hoãn 10/11 theo quyết định của Giám đốc: chưa có `FB_PAGE_ID`/`FB_PAGE_TOKEN`. Code, test và script trial đã sẵn; bật lại khi có token. T019 không chờ task này: Facebook nằm ngoài phạm vi dry-run hiện tại. Nếu đưa Facebook lại vào dry-run, thêm T015 vào `wait` của T019.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
