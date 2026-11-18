---
id: T068
title: "[Ryan] Dispatcher ghi tiến độ từng bước và Hermes đọc đúng trạng thái"
stream: S4
issue: 328
status: xong
wait: []
---
## Mục tiêu và đầu ra
Thẻ #307 (vn-0204) dựng xong nhưng đóng gói trượt QA 5 lần; Hermes báo "kẹt ở
`script_approved`" vì đọc trạng thái manifest kịch bản thay vì trạng thái job Dispatcher,
và log chẩn đoán không có dòng nào vì lỗi bước ghi ở DEBUG. Ghi tiến độ từng bước ở
INFO/WARNING, bình luận thẻ khi bước dài bắt đầu, và cho Hermes đọc trạng thái job
Dispatcher qua MCP chỉ đọc.

## Tiêu chí nghiệm thu
- [x] Dispatcher log INFO khi mỗi bước bắt đầu và xong (`content_id`, bước, chuyển trạng thái, số giây); log WARNING cho mỗi lỗi bước và "đã thử N lần; cần người xử lý", đã làm sạch và giới hạn một dòng mỗi sự kiện
- [x] Thẻ của job nhận bình luận "🎬 Bắt đầu dựng video"/"📦 Bắt đầu đóng gói" khi bước dài bắt đầu, idempotent theo job/bước/lần thử
- [x] MCP Ops có tool chỉ đọc trả trạng thái job Dispatcher (`state`, `minutes_in_state`, `step_attempts`, `last_error`, `stopped`); `ops-mcp` chỉ đọc bản trạng thái JSON trên volume `ops-status`
- [x] Skill trưởng phòng nói rõ đọc trạng thái job Dispatcher, không dùng `script_approved` của manifest để kết luận video đang dựng hay bị kẹt
- [x] Test cho log, idempotency bình luận và trạng thái chỉ đọc; các kiểm tra repo đạt

## Ghi chú
Issue #308; thẻ #307 (vn-0204) là bằng chứng. Không sửa `services/ops/approvals.py`.
