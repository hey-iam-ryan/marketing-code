---
phase: 02
title: "Gom về một topic"
status: in-progress
---

# Phase 02: Gom về một topic

## Việc

1. Một topic "Phòng Marketing" cho mọi thứ: tin của Hermes, kịch bản nháp (`ops-mcp`), yêu cầu duyệt có nút, báo
   cáo sáng, lời nhân viên. Phần lớn chỉ là cấu hình: `APPROVAL_TELEGRAM_THREAD_ID`, `REPORT_TELEGRAM_THREAD_ID` và
   topic của `ops-mcp` cùng trỏ một topic; code kiểm không có giả định "topic duyệt riêng".
2. Yêu cầu duyệt gửi **trả lời vào chuỗi của video đó** và được ghim (dùng phần ghim của PR gửi lại/ghim tin duyệt).
3. Hermes (skill `truong-phong`, `SOUL.md`): giới thiệu các nhân viên, nói chuyện như trưởng phòng với cấp dưới
   ("em giao Copywriter…"), tóm tắt tiến độ khi Giám đốc hỏi bằng tool trạng thái sẵn có; vẫn không tự duyệt.
4. Hướng dẫn chuyển: Giám đốc tạo hoặc chọn topic, bot vào đúng topic; giữ được cấu hình hai topic cho ai cần.

## Kiểm tra

Unittest; Server check `dispatcher` và `approvals` sau deploy; một video thử đi trọn trong một topic.
