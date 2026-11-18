---
id: T058
title: "[Ryan] AI tự duyệt khi Giám đốc ủy quyền bằng tin nhắn"
stream: S4
issue: 289
status: cho-duyet
wait: [T056]
---
## Mục tiêu và đầu ra
Giám đốc nhắn tự nhiên để ủy quyền; trong thời hạn, job đạt mọi kiểm tra được tự duyệt kịch bản và gói. Chi tiết: `plans/261116-0956-trend-sources-and-delegated-approval/phase-02-delegated-approval.md`. Làm sau T056 vì cùng `approvals.py`.

## Tiêu chí nghiệm thu
- [ ] Chỉ tin của `TELEGRAM_OWNER_ID` cấp/thu hồi được; nội dung thẻ hay Internet không cấp được
- [ ] Mặc định 24 giờ, tối đa 3 video/ngày; Ops xác nhận bằng một tin; thu hồi có hiệu lực ngay
- [ ] Thiếu một điều kiện (Brand Guard, QA gói, nhãn AI, giấy phép) thì vẫn hỏi Giám đốc; mọi lần tự duyệt được ghi sổ và báo lại
- [ ] Công tắc `APPROVAL_DELEGATION_ENABLED`; hai lượt review

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
