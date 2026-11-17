---
phase: 04
title: "Báo cáo nút thắt hằng tuần"
status: pending
---

# Phase 04: Báo cáo nút thắt hằng tuần

## Việc (TDD)

1. Trong Ops (`reports.py`), từ `job_events` và yêu cầu duyệt 7 ngày: trung vị và p90 thời gian mỗi bước, bước có
   nhiều lần thử nhất, 3 lỗi hay gặp nhất (đã làm sạch), thời gian chờ Giám đốc duyệt, số video qua mỗi bước.
2. Thêm mục "Nút thắt" vào báo cáo tuần trên Telegram và ghi cùng số liệu vào tệp trạng thái để mirror cập nhật
   thẻ ghim "Nút thắt tuần" trên board.
3. Không gọi LLM; số liệu chỉ từ dữ liệu của Ops.

## Kiểm tra

Unittest với dữ liệu sự kiện giả có nút thắt rõ; báo cáo tuần thử trên server.
