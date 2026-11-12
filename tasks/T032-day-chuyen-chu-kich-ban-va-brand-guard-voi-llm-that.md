---
id: T032
title: "Dây chuyền chữ: brief → kịch bản → Brand Guard với LLM thật"
stream: S2
issue: 86
status: cho-duyet
wait: [T027, T029, T031]
---
## Mục tiêu và đầu ra
Client LLM theo vai trò qua OpenRouter (`writer-vn`, `reviewer` khác hãng, `cheap`); brief → kịch bản YAML → `scene_script.py check` → Brand Guard → ghi vào gói `state: draft`. Hết lượt free thì dừng, không rơi sang trả phí.

## Tiêu chí nghiệm thu
- [x] Test với client LLM giả: tạo `script.yaml` hợp lệ (`services/ops/content/test_run_text.py::test_cli_creates_valid_script_with_fake_client`)
- [x] Test: writer và reviewer cùng hãng → từ chối chạy (`test_llm.py::test_same_vendor_is_refused`)
- [x] Test: dữ liệu chứa prompt injection không bỏ qua Brand Guard (`test_text_pipeline.py::test_prompt_injection_in_research_does_not_skip_brand_guard`)
- [x] Test: hết lượt → job dừng, giữ trạng thái, có thông báo (`test_text_pipeline.py::test_quota_exhausted_leaves_previous_package_untouched`, `test_run_text.py::test_cli_quota_returns_distinct_code_and_keeps_package`)
- [ ] Chạy thật 1 lần trên server, ghi điểm và số request vào Issue; không bí mật trong code/log

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-02-text-pipeline.md`.

Tiến độ: đủ bằng chứng về test (PR #103). Còn lại: chạy thật 1 lần trên server (cần key OpenRouter và hai model `:free` khác hãng), ghi điểm và số request vào Issue #86.
