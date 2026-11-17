---
phase: 03
title: "Hermes nhận việc đúng năng lực và báo tiến độ đúng"
status: pending
---

# Phase 03: Hermes nhận việc đúng năng lực và báo tiến độ đúng

Task T066 (Ryan/OpenCode). Không đụng phần topic và giọng trưởng phòng của T055.

## Vấn đề (bằng chứng 16–17/11)

- Thẻ #307 ghi "long-form 4–5 phút" dù hệ thống chỉ có Shorts; không bước nào chặn sớm, lỗi lộ ra sau khi dựng.
- Hermes mở thẻ dev #308 với giả thuyết sai vì không có cách đọc trạng thái job (đã có tool ở #317).
- Bước bị dừng "cần người xử lý" chỉ được bình luận lên Issue; Giám đốc không thấy trong Telegram.

## Việc (TDD)

1. **Năng lực trong một chỗ:** skill `truong-phong` có mục "Hệ thống làm được gì" (Shorts dọc 9:16, tối đa 180 giây,
   ≥ 2 nguồn mỗi tình tiết, kênh đích đang bật). Yêu cầu ngoài năng lực: Hermes nói rõ và đề xuất phương án trong
   năng lực, không tạo thẻ cho tới khi Giám đốc chọn.
2. **Chặn sớm bằng code:** Dispatcher kiểm thẻ khi nhận (định dạng khai trong thẻ khác `short`, hoặc thời lượng
   khai vượt giới hạn) → bình luận 🔴 và không chạy bước viết kịch bản. Không gọi LLM.
3. **Báo kẹt cho Giám đốc:** khi Dispatcher ghi 🔴 "cần người xử lý" hoặc job `rejected`, Ops gửi một tin ngắn vào
   topic phòng ban (dùng người kể chuyện T054 khi bật, ngược lại gửi vào topic duyệt), đúng một lần mỗi sự cố.
4. **Trả lời tiến độ:** skill dặn Hermes dùng `list_dispatcher_jobs` khi được hỏi tiến độ hoặc trước khi kết luận
   "kẹt"; không mở thẻ dev khi chưa có lỗi cụ thể từ tool.
5. **Dọn thẻ cũ:** rà #235 (5 điểm chặn Phase 1, thời `marketing-hq`) và đóng phần đã xong, ghi lý do.

## Kiểm tra

Unittest `services/ops` (thẻ vượt năng lực bị chặn trước bước viết; báo kẹt gửi đúng một lần); `check_repo.py`;
sau deploy: thẻ thử khai `long-form` bị chặn ngay lúc nhận.
