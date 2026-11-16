---
id: T056
title: "[Ryan] Hermes gửi lại và ghim tin duyệt"
stream: S4
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Tool MCP `resend_approval` để Hermes nhờ Ops gửi lại tin có nút ở cuối topic; Ops ghim tin duyệt đang chờ. Hermes vẫn không tự duyệt. Đang làm bởi worker OpenCode, nhánh `feat/resend-approval`.

## Tiêu chí nghiệm thu
- [ ] `resend_approval(content_id)` chỉ chạy với yêu cầu đang chờ, giới hạn 1 lần/2 phút; tin cũ đổi thành "🔁 đã được thay"
- [ ] Ghim tin duyệt đang chờ, bỏ ghim khi xong; thiếu quyền ghim chỉ cảnh báo
- [ ] `ops-mcp` không có quyền ghi kho duyệt; hai lượt review (OpenCode và Claude Sonnet)

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
