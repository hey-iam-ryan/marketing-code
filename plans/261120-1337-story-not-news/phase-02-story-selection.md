---
phase: 02
title: "Chọn chuyện có chất kể"
status: pending
---

# Phase 02: chọn chuyện có chất kể

## Mục tiêu
`find_trending_stories` trả **chuyện**, không trả **tin**: mỗi ứng viên có nhân vật, mục tiêu, trở ngại, cú lật
hoặc chi tiết phi lý, và hợp một trụ cột kênh.

## Việc (TDD)
- Thêm điểm "chất kể" (0–5) khi chấm ứng viên trong `content/scoring.py`: có nhân vật cụ thể, có hành động,
  có cú lật/phi lý, hợp trụ cột (lừa đảo, mạng xã hội, đổi đời, lịch sử kỳ lạ). Tin chính sách, vĩ mô, họp
  thượng đỉnh mặc định điểm thấp.
- Mặc định `focus="mixed"`; `hot` chỉ khi Giám đốc hỏi thời sự. Tin thời sự lớn được gắn gợi ý "cửa vào":
  một chuyện lạ có thật cùng kiểu đã xảy ra trước đó (cần nguồn riêng).
- Trả kèm `hook_detail` (chi tiết lạ nhất, có nguồn) cho mỗi chuyện.
- Không đụng `content/sources.py` (T081) và luật 2 nguồn.

## Kiểm
Test với ứng viên giả: tin hội nghị điểm thấp hơn vụ lừa ngớ ngẩn; `hook_detail` luôn trỏ tới tình tiết có nguồn.
Server check `trends` sau deploy: ≥3/5 chuyện có nhân vật cụ thể.
