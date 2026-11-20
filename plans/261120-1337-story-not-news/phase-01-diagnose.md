---
phase: 01
title: "Đo hiện trạng: chuyện hay bản tin"
status: pending
---

# Phase 01: đo hiện trạng

## Mục tiêu
Có bằng chứng cụ thể kịch bản hiện tại hỏng ở đâu, để phase 03–04 sửa đúng chỗ.

## Việc
- Lấy `script.yaml` của 10 gói gần nhất trên server (đọc qua Server check, không chép nội dung Internet vào repo;
  chỉ ghi điểm và trích ≤1 câu mỗi kịch bản).
- Rubric 0–2 cho mỗi mục: (1) câu 0–3s là chi tiết lạ cụ thể; (2) có nhân vật; (3) có mục tiêu/cái giá;
  (4) có cú lật trước giây 15; (5) vòng mở được trả lời cuối video; (6) giọng kể (không "theo báo…", không
  liệt kê); (7) độ dài 60–90 giây, tối đa 120 giây khi chuyện cần; (8) câu kết riêng của chuyện.
- Rubric viết thành code chấm được bằng LLM rẻ (`MODEL_CHEAP`/`STORY_MODEL`) + test với kịch bản mẫu (TDD).

## Kiểm
`plans/reports/story-audit-261120.md` có bảng 10 kịch bản × 8 mục; rubric có test.
