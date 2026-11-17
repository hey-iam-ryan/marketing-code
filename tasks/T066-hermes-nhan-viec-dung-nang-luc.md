---
id: T066
title: "[Ryan] Hermes nhận việc đúng năng lực và báo kẹt cho Giám đốc"
stream: S4
issue: 321
status: cho-duyet
wait: []
---
## Mục tiêu và đầu ra
Phase 03 của `plans/261117-1016-hermes-flow-first/`: Hermes không tạo thẻ vượt năng lực, Dispatcher chặn sớm thẻ
sai định dạng, bước kẹt được báo cho Giám đốc trong Telegram, Hermes trả lời tiến độ từ trạng thái job.

## Tiêu chí nghiệm thu
- [x] Skill `truong-phong` có mục năng lực hệ thống; yêu cầu ngoài năng lực được hỏi lại trước khi tạo thẻ
- [x] Dispatcher chặn thẻ khai định dạng/thời lượng vượt giới hạn ngay lúc nhận, bình luận 🔴, không gọi LLM
- [x] Bước "cần người xử lý" và job `rejected` được báo đúng một lần vào topic Telegram
- [x] Hermes dùng `list_dispatcher_jobs` khi được hỏi tiến độ; thẻ #235 được rà và đóng phần đã xong

## Ghi chú
PR #317 (tool `list_dispatcher_jobs`) đã merge; thẻ #235 đã rà và đóng ngày 17/11/2026.
