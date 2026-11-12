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

- [x] Body request có `reasoning` mặc định `{"effort":"low","exclude":true}`; tắt được.
- [x] `content` null với `finish_reason: "length"` cho `ModelError` có chữ "max_tokens".
- [x] Ngân sách writer 8000, reviewer 4000.
- [x] Toàn bộ test `services/ops` đạt; test cũ không bị nới.
- [x] `python3 scripts/check_repo.py` và `git diff --check` sạch.

## Kiểm tra

```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
python3 scripts/check_repo.py
git diff --check
```

## Phần 2: nhà cung cấp OpenCode Go (quyết định của chủ dự án, 2026-11-12)

Chạy thật lần 4 (sau phần 1): Ernie bỏ qua `effort: low`, dùng 8000/8000 token cho reasoning.
Chủ dự án chọn dùng gói OpenCode Go (phí cố định, đã trả) để gọi DeepSeek cho dây chuyền chữ.
Đây là ngoại lệ có chủ đích cho quy tắc "chỉ `:free`": chỉ áp dụng khi chọn rõ provider
`opencode-go`; mặc định vẫn là OpenRouter `:free`.

### Thay đổi

1. `services/ops/content/llm.py`
   - Biến `TEXT_LLM_PROVIDER` (`ENV_TEXT_PROVIDER`), giá trị `openrouter` (mặc định) hoặc
     `opencode-go`; giá trị khác -> `ModelConfigError` (mã thoát 2).
   - Bảng provider đơn giản (dict hằng số), mỗi provider có: biến key, URL, có bắt buộc
     `:free` không, có gửi `reasoning` không, danh sách model cho phép (nếu có).
     - `openrouter`: `OPENROUTER_API_KEY`, `DEFAULT_API_URL` hiện tại, bắt buộc `:free`, gửi
       `reasoning`, không có allowlist (giữ nguyên hành vi hiện tại).
     - `opencode-go`: `OPENCODE_API_KEY`,
       `https://opencode.ai/inference/go/openai/v1/chat/completions`, không bắt buộc `:free`,
       **không** gửi `reasoning`, allowlist: `deepseek-v4.1-flash`, `deepseek-v4-pro`,
       `glm-5.3-flash`, `glm-5.3`, `glm-5.2`, `kimi-k3.1-pro`, `kimi-k3`, `kimi-k2.7-code`,
       `qwen3.8-max`, `qwen3.8-flash`, `qwen3.7-plus`. Model ngoài danh sách -> `ModelConfigError`.
     - Key vẫn gửi qua header `Authorization: Bearer`.
   - `ChatClient` nhận cấu hình provider (tham số khởi tạo); kiểm tra `:free` chỉ khi provider
     yêu cầu. Thông báo lỗi chỉ nêu tên biến, không bao giờ chứa key.
   - `model_vendor`: model có `/` giữ quy tắc cũ; model không có `/` (OpenCode Go) lấy chuỗi
     chữ cái đầu (`deepseek-v4.1-flash` -> `deepseek`, `qwen3.8-max` -> `qwen`).
     `ensure_distinct_vendors` vẫn bắt buộc writer và reviewer khác hãng; sửa thông báo lỗi cho
     đúng cả hai dạng.
   - `role_client_from_env` / `build_text_clients` đọc provider từ env, chọn đúng biến key.
2. `services/ops/content/scoring.py`: chỉ sửa nếu cần để không vỡ (nó có `ENV_API_KEY` riêng);
   không bắt buộc hỗ trợ OpenCode Go cho scoring.
3. Test (`test_llm.py`, `test_run_text.py` nếu cần) với fake transport: mặc định vẫn OpenRouter
   như cũ; `opencode-go` dùng đúng URL, đúng biến key, không gửi `reasoning`, nhận model không
   `:free`, từ chối model ngoài allowlist, từ chối provider lạ, vendor `deepseek` vs `glm` khác
   hãng và `deepseek-v4.1-flash` vs `deepseek-v4-pro` cùng hãng.
4. `services/ops/README.md` (phần chạy thật T032): cách dùng OpenCode Go:
   `TEXT_LLM_PROVIDER=opencode-go`, `OPENCODE_API_KEY` đọc từ file ngoài repo quyền 600,
   `MODEL_WRITER_VN=deepseek-v4.1-flash`, `MODEL_REVIEWER=glm-5.3-flash`; nhắc tắt Extra Usage
   để không phát sinh phí ngoài gói.

### Tiêu chí nghiệm thu phần 2

- [x] Không đặt `TEXT_LLM_PROVIDER` thì hành vi và mọi test cũ giữ nguyên.
- [x] `opencode-go` gọi đúng URL, key từ `OPENCODE_API_KEY`, body không có `reasoning`.
- [x] Allowlist, vendor khác hãng và provider lạ được kiểm tra bằng test.
- [x] Toàn bộ test `services/ops` đạt; `check_repo.py`, `git diff --check` sạch.
