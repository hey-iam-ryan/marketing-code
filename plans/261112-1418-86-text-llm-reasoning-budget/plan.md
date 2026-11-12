---
title: "Dây chuyền chữ dùng được model reasoning :free (giới hạn reasoning, ngân sách token, lỗi rõ)"
description: "Sửa lỗi content=null khi model reasoning dùng hết max_tokens, để chạy thật T032 (#86)"
status: in-progress
priority: P1
effort: "~2 giờ"
branch: fix/86-text-llm-reasoning-budget
tags: [ops, content, llm]
blockedBy: []
blocks: []
created: 2026-11-12
---

# Dây chuyền chữ với model reasoning :free

## Bối cảnh (đã chứng minh khi chạy thật, 2026-11-12)

- Writer `baidu/ernie-5.5-flash-preview:free` trả HTTP 200, `finish_reason: "length"`,
  `message.content: null`, `usage.completion_tokens: 4000`, `reasoning_tokens: 4001`.
  Model dùng hết `max_tokens` cho reasoning, không còn token cho câu trả lời.
- `services/ops/content/llm.py` `ChatClient.reply` gửi body không có tham số `reasoning`,
  rồi ném `ModelError("nội dung model không phải chuỗi")`, thông báo không nêu nguyên nhân.
- Ngân sách hiện có: `SCRIPT_OUTPUT_MAX_TOKENS = 4000`, `REVIEW_OUTPUT_MAX_TOKENS = 1200`
  (`services/ops/content/text_pipeline.py:43-44`). Reviewer `nvidia/nemotron-3.5-super-vl:free`
  cũng là model reasoning nên 1200 token gần như chắc chắn bị cạn.

## Kết quả mong muốn

Dây chuyền chữ (`python -m content.run_text`) nhận được nội dung từ model reasoning `:free`.
Khi model vẫn cạn token, lỗi báo rõ nguyên nhân thay vì "không phải chuỗi".

## Thay đổi

1. `services/ops/content/llm.py`
   - `ChatClient` gửi thêm `"reasoning": {"effort": "low", "exclude": true}` trong body
     (tham số OpenRouter; model không hỗ trợ reasoning bỏ qua). Cho phép tắt hoặc đổi mức
     bằng tham số khởi tạo `reasoning_effort` (mặc định `"low"`, `None` để không gửi);
     chỉ chấp nhận `"low" | "medium" | "high" | None`.
   - Khi `content` không phải chuỗi (hoặc rỗng sau `strip`) và `finish_reason == "length"`,
     ném `ModelError` nêu rõ: model dùng hết max_tokens (kèm số `reasoning_tokens` nếu có trong
     `usage`), gợi ý tăng ngân sách hoặc đổi model. Không đưa nội dung reasoning vào thông báo.
   - Giữ nguyên: đếm request, xử lý quota 402/429, không lộ key.
2. `services/ops/content/text_pipeline.py`: tăng `SCRIPT_OUTPUT_MAX_TOKENS` lên 8000 và
   `REVIEW_OUTPUT_MAX_TOKENS` lên 4000 để còn chỗ cho reasoning mức thấp.
3. `services/ops/content/test_llm.py` (và test text pipeline nếu có kiểm tra hằng số):
   test với fake transport cho (a) body có `reasoning` mặc định, (b) `reasoning_effort=None`
   không gửi trường này, (c) giá trị sai bị từ chối, (d) `content: null` + `finish_reason:
   "length"` cho thông báo mới, (e) `content: null` không kèm `length` vẫn ra lỗi cũ.
4. `services/ops/README.md`: một dòng trong phần chạy thật T032 về việc gửi reasoning mức thấp
   và thông báo lỗi cạn token. Cập nhật model ví dụ nếu còn ghi model không còn trong danh sách
   free (chỉ tên, không key).

## Ngoài phạm vi

- Không đổi `motion.py`, `captions.py`, `scoring.py` ngoài việc tự hưởng tham số mặc định
  của `ChatClient`.
- Không chạy thật OpenRouter; master sẽ chạy thật một lần sau review.
- Không đổi trạng thái `tasks/T032-*.md`.

## Tiêu chí nghiệm thu

- [ ] Body request có `reasoning` mặc định `{"effort":"low","exclude":true}`; tắt được.
- [ ] `content` null với `finish_reason: "length"` cho `ModelError` có chữ "max_tokens".
- [ ] Ngân sách writer 8000, reviewer 4000.
- [ ] Toàn bộ test `services/ops` đạt; test cũ không bị nới.
- [ ] `python3 scripts/check_repo.py` và `git diff --check` sạch.

## Kiểm tra

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
python3 scripts/check_repo.py
git diff --check
```
