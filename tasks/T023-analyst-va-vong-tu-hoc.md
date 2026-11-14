---
id: T023
title: "Analyst và vòng tự học"
stream: S4
issue: 31
status: cho-duyet
wait: [T022]
---
## Mục tiêu và đầu ra
Analyst đọc số liệu và đưa bài học vào vòng tự học (mục 8 của thiết kế).

## Tiêu chí nghiệm thu
- [x] Đề xuất thay đổi đi qua duyệt của Giám đốc — `services/ops/analyst/proposals.py` và `weekly.py` chỉ ghi tệp đề xuất, không sửa Channel Bible/Playbook; `test_weekly.py::ProposalPersistenceTest.test_files_are_written_and_json_is_valid`, `test_cli.py::CliTest.test_weekly_writes_proposal_files_without_llm`, `test_proposals.py::FormattingTest.test_ok_text_mentions_one_change_and_approval`; mục "Đề xuất và chống học sai" trong `services/ops/README.md`
- [ ] Có ví dụ một vòng học hoàn chỉnh — chưa có vòng thật: mục "Analyst và vòng tự học" trong `services/ops/README.md` mới có ví dụ minh hoạ (số liệu giả, không phải số thật). Còn thiếu một lượt `collect`/`weekly` với token YouTube thật và một đề xuất được Giám đốc duyệt/áp dụng qua PR.
- [x] Có test hoặc hướng dẫn chạy thử — `services/ops/analyst/test_*.py` (chạy `python3 -m unittest discover -s services/ops -p 'test_*.py'`); mục "CLI (chạy tay)" và "Chạy test" trong `services/ops/README.md` (`python3 -m analyst collect|weekly [--dry-run]`)
- [x] Không có bí mật trong code — `services/ops/analyst/test_metrics.py::VideoMetricsTest.test_repr_and_str_never_contain_token`, `test_network_exception_does_not_leak_token`, `OAuthRefreshTest.test_refreshes_once_and_never_exposes_secrets`, `services/ops/analyst/test_settings.py::SettingsTest.test_settings_repr_does_not_contain_token`; mục "Cấu hình (biến môi trường)" trong `services/ops/README.md` chỉ ghi tên biến

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 4).

Tiến độ: đủ bằng chứng về code và test (PR #114). Còn lại: chạy một vòng học thật với token
YouTube để có ví dụ hoàn chỉnh (tiêu chí 2).
