---
id: T020
title: "Hermes lập kế hoạch tuần và phát hiện trend"
stream: S4
issue: 28
status: xong
wait: [T019]
---
## Mục tiêu và đầu ra
Hermes tự lập kế hoạch tuần, phát hiện trend và giao việc trên Kanban.

## Tiêu chí nghiệm thu
- [x] Kế hoạch tuần tạo thẻ đúng label — `services/ops/planner/test_cards.py::LabelInvariantTest.test_card_has_exactly_one_of_each_label`, `test_two_status_labels_are_rejected`, `test_missing_staff_label_is_rejected`, `test_unknown_staff_code_is_rejected`, `test_two_channel_labels_are_rejected`, `test_invalid_status_is_rejected`, `test_builder_refuses_ready_status`, `test_every_staff_code_exists_in_assignment_table`; `services/ops/planner/test_cli.py::DryRunTest.test_dry_run_with_candidate_fixture_prints_cards_without_network` (in `Labels: tt:inbox, nv:copywriter-vn, kenh:vn`); mục "Label và trạng thái thẻ" trong `services/ops/README.md`
- [x] Dữ liệu trend được xử lý như dữ liệu, không như chỉ dẫn — `services/ops/planner/test_trends.py::TrendDetectionTest.test_vietnamese_instruction_is_quarantined_without_text`, `test_at_claude_and_fake_data_tag_are_quarantined`, `test_publisher_and_source_url_are_scanned_too`, `test_fullwidth_and_zero_width_instructions_are_quarantined`, `test_percent_encoded_instruction_is_quarantined`, `test_markdown_bare_userinfo_backslash_and_percent_urls_are_quarantined`; `services/ops/planner/test_cards.py::CardBodyTest.test_trend_text_appears_only_inside_data_block`, `test_structural_guard_rejects_duplicated_rendered_line`, `test_data_block_is_fenced_and_neutralises_backticks`, `test_injection_candidate_never_reaches_a_card`; mục "An toàn dữ liệu trend" trong `services/ops/README.md`
- [x] Có test hoặc hướng dẫn chạy thử — `services/ops/planner/test_*.py` (chạy `python3 -m unittest discover -s services/ops/planner -t services/ops -p 'test_*.py'`); mục "CLI (chạy tay)" và "Chạy test" trong `services/ops/README.md` (`python3 -m planner --candidates candidates.json`)
- [x] Không có bí mật trong code — `services/ops/planner/test_settings.py::PlannerSettingsTest.test_token_is_read_by_name_and_never_stored`, `services/ops/planner/test_cli.py::ApplyGuardTest.test_apply_without_token_refuses_without_printing_secret`; mục "Cấu hình" trong `services/ops/README.md` (token chỉ đọc theo tên, không vào log/`repr`)

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 4).

## Ghi chú chuẩn bị (2026-11-12)

Code prep cho T020 đã có trong `services/ops/planner/`: phát hiện trend (cách ly prompt
injection, khử trùng), kế hoạch tuần N slot theo Channel Bible, thẻ Kanban đúng label và
CLI dry-run mặc định. PR #116 đã merge code lên `main`; bốn tiêu chí nghiệm thu đạt bằng
test/tài liệu. `--apply` tạo Issue thật vẫn là bước vận hành chờ **T019 dry-run** trước khi
chạy, không phải tiêu chí còn thiếu của task này.
