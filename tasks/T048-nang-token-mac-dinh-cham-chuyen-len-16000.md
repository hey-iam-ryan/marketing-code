---
id: T048
title: "Nâng trần token mặc định khi chấm chuyện lên 16000"
stream: S2
issue: 219
status: xong
wait: [T030]
---
## Mục tiêu và đầu ra
Lượt chạy thật T030 với `deepseek-v4.1-flash` (OpenCode Go) dừng vì model dùng hết
`max_tokens` 8000 cho phần suy luận trước khi trả JSON. Nâng `DEFAULT_MAX_TOKENS` của
`services/ops/content/scoring.py` từ 8000 lên 16000 để `python3 -m content stories` chạy được
mà không phải đặt `STORY_LLM_MAX_TOKENS` mỗi lần. Khoảng hợp lệ 1000–32000 giữ nguyên.

## Tiêu chí nghiệm thu
- [x] Không đặt `STORY_LLM_MAX_TOKENS` thì mỗi request chấm gửi `max_tokens` 16000
- [x] Đặt biến môi trường vẫn ghi đè được trong khoảng 1000–32000
- [x] README của Ops và runbook nguồn chuyện ghi mặc định mới
- [x] Chạy đủ unittest `services/ops`

## Ghi chú
Lượt chạy thật trên Issue #85 đã dùng 16000 qua biến môi trường: 3 request, 5/5 chuyện khác nhau.
