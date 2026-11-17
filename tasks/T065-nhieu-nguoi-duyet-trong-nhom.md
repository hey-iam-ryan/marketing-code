---
id: T065
title: "[Ryan] Cho mọi người trong danh sách duyệt bấm nút duyệt"
stream: S4
issue: 325
status: cho-duyet
wait: []
---
## Mục tiêu và đầu ra
Hiện chỉ `TELEGRAM_OWNER_ID` bấm được ✅/❌ trong `#duyệt`. Cho phép một danh sách người duyệt
(`APPROVAL_APPROVER_IDS`, ID số, cách nhau dấu phẩy) bấm nút cho **cả duyệt kịch bản và duyệt gói**.
Chỉ cần **một người bất kỳ** trong danh sách bấm; người bấm trước có hiệu lực. Quyết định của
Giám đốc ngày 17/11/2026.

## Tiêu chí nghiệm thu
- [x] `APPROVAL_APPROVER_IDS` (tùy chọn, trong `settings.env`) được đọc và kiểm tra: chỉ ID số dương, không `*`; thiếu thì giữ hành vi cũ (chỉ `TELEGRAM_OWNER_ID`); `TELEGRAM_OWNER_ID` luôn được duyệt
- [x] Nút ✅/❌ của kịch bản và gói nhận người trong danh sách; người ngoài danh sách vẫn bị từ chối, kiểm tra chat/topic/tin nhắn/hash giữ nguyên
- [x] Hai người bấm gần như cùng lúc: chỉ quyết định đầu tiên có hiệu lực, không xếp hàng hai lần
- [x] Dòng trạng thái sau quyết định ghi tên người bấm thay cho "(Giám đốc)"; `decided_by` lưu ID người bấm
- [x] Compose truyền biến vào Ops; `settings.env.example`, README Ops, `docs/credentials.md`, skill `truong-phong`, `infra/hermes/SOUL.md` cập nhật

## Ghi chú
Thay đổi luồng duyệt/đăng: cần hai lượt review (OpenCode + Claude Sonnet) trước khi merge.
