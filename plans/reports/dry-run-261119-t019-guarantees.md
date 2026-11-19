# T019 — Bằng chứng test cho cam kết dry-run (Issue #27)

- Ngày: 2026-11-19. Nhánh `test/dry-run-no-double-publish`, baseline `c420d90`.
- Thay đổi: thêm `services/ops/test_dry_run_guarantees.py`; không sửa mã production
  (`dispatcher.py`, `approvals.py`, `package.py` giữ nguyên) và không đổi hành vi.
- Chạy cục bộ (Python 3.13.14, không mạng, SQLite tạm):
  - `python3.13 -m unittest test_dry_run_guarantees` → 17 đạt.
  - `python3.13 -m unittest test_dry_run_guarantees test_ops_queue test_runner_telegram test_runner_youtube test_reports`
    → 252 đạt.
  - `python3.13 -m unittest test_approvals` → 269 đạt.
  - `python3.13 -m unittest test_runner` → 36/41 đạt; 5 test `BuildDispatcherTest` lỗi vì
    Python 3.13 của máy này thiếu PyYAML (`content.brief/content.http`), không liên quan
    thay đổi; CI cài `services/ops/requirements.txt`. Chưa chạy được 5 test đó ở đây.
  - `python3 scripts/check_repo.py` → OK: 3 skill, YAML hợp lệ, không thấy bí mật.
  - `git diff --check` → sạch.

## 1. Một gói đi trọn từ lệnh đăng đến đã đăng, không trùng

Đã có trước:

- `test_ops_queue.ApproveTest.test_approve_twice_does_not_create_duplicate`
- `test_ops_queue.ApproveTest.test_approve_after_sent_keeps_one_row_and_does_not_republish`
- `test_ops_queue.PublishDueTest.test_publishes_once_even_if_publish_due_runs_twice`
- `test_approvals.ApprovalFlowTest.test_owner_approves_and_enqueues_each_target_with_press_time_hash`
- `test_approvals.ApprovalFlowTest.test_two_approvers_first_click_wins_and_queues_each_target_once`
- `test_runner_telegram.PublishTest.test_approved_package_is_posted_exactly_once`
- `test_runner_youtube.PublishTest.test_approved_package_is_uploaded_with_privacy_and_ai_label`

Thêm trong PR này:

- `test_dry_run_guarantees.ApprovalToPublishedTest.test_package_goes_from_post_request_to_one_published_message`
  — đường thật `post_request` → Giám đốc bấm ✅ → `OpsQueue` → Publisher với transport giả;
  bấm ✅ lần hai không tạo job/tin thứ hai.
- `OnePackageOnePublishTest.test_approved_package_is_published_once_and_then_stays_sent`
- `OnePackageOnePublishTest.test_same_package_and_target_approved_twice_yields_one_publish`
- `OnePackageOnePublishTest.test_approval_after_publish_never_republishes`
- `OnePackageOnePublishTest.test_second_approval_while_sending_does_not_queue_another_publish`
- `OnePackageOnePublishTest.test_dedupe_is_per_content_and_account` — khóa chống trùng là
  cặp (nội dung, tài khoản), không chặn nhầm hai đích đã duyệt.
- `OnePackageOnePublishTest.test_restart_with_a_queued_job_publishes_once`

## 2. Tắt máy giữa chừng không đăng trùng

Đã có trước:

- `test_ops_queue.CrashRecoveryTest.test_restart_with_existing_remote_id_does_not_publish_again`
- `test_ops_queue.CrashRecoveryTest.test_restart_without_remote_id_retries_exactly_once`
- `test_runner_telegram.PublishTest.test_restart_while_sending_without_lookup_fails_closed`
- `test_runner_telegram.PublishTest.test_restart_while_sending_with_lookup_does_not_post_twice`
- `test_runner_youtube.RecoverInflightTest.test_sending_job_becomes_sent_without_a_second_upload`

Thêm trong PR này:

- `RestartAfterCrashTest.test_existing_remote_is_reconciled_to_sent_without_republishing`
- `RestartAfterCrashTest.test_platform_confirming_no_post_retries_exactly_once`
- `RestartAfterCrashTest.test_transient_lookup_keeps_sending_until_reconciled` — mất mạng
  lúc tra cứu thì giữ `sending`, không đăng; tra được lại mới đăng đúng một lần.
- `RestartAfterCrashTest.test_unverifiable_lookup_fails_closed_without_republishing`
- `RestartAfterCrashTest.test_crash_before_the_claim_leaves_the_job_for_the_next_run` (chỉ kiểm job chưa claim vẫn còn cho lượt sau; không giả lập tắt máy thật)

Hợp đồng có chủ đích, không đổi: Telegram Bot API không tra cứu được theo khóa, nên runner
gắn `_unverifiable_lookup` (`services/ops/runner.py:524`) và `recover_inflight`
(`services/ops/ops_queue.py:519`) biến job `sending` thành `failed`, **không** xếp lại.
Tiêu chí 2 đạt theo nghĩa "không đăng trùng"; job cần người vận hành kiểm tra kênh. YouTube
có `find_by_key` thật nên reconcile thành `sent` mà không tải video lần hai. Test mô phỏng
chết trước khi nền tảng nhận bài, sau khi nhận bài, và lúc tra cứu tạm thời không được.

## 3. Báo cáo sáng đúng giờ theo cấu hình mỗi ngày

Đã có trước:

- `test_reports.ScheduleTest.test_morning_slot_is_same_day_after_the_configured_time`
- `test_reports.RunnerTest.test_morning_fires_exactly_once_at_the_configured_time`
- `test_reports.RunnerTest.test_first_run_after_the_slot_sends_the_current_day_report_late`
- `test_reports.RunnerTest.test_first_run_does_not_send_previous_day_report`
- `test_reports.RunnerTest.test_no_resend_after_restart`
- `test_runner.BuildReportsTest.test_reports_send_once_through_the_fake_transport`

Thêm trong PR này:

- `MorningReportScheduleTest.test_morning_fires_once_per_local_day_in_the_configured_timezone`
  — cấu hình `Asia/Tokyo`, mốc 07:30; trước giờ, đúng giờ, sau giờ, và ngày kế tiếp.
- `MorningReportScheduleTest.test_schedule_uses_configured_timezone_not_the_host_clock`
  — 07:30 JST là 22:30 UTC hôm trước; kiểm theo múi giờ cấu hình (nếu máy chạy test cũng ở JST thì test này không phân biệt được).
- `MorningReportScheduleTest.test_one_report_per_day_for_a_seven_day_dry_run_across_restarts`
  — 7 ngày, mở lại state DB mỗi ngày, đúng một báo cáo/ngày.
- `MorningReportScheduleTest.test_report_timezone_is_read_from_environment`
  — `REPORT_TIMEZONE` vào `ReportSchedule`.

Hợp đồng có chủ đích: gửi trước rồi mới ghi mốc, nên tiến trình chết đúng giữa hai bước có
thể gửi lặp một lần khi khởi động lại (`services/ops/reports.py:1344`). Không đổi hành vi;
tuần chạy thật cần theo dõi trường hợp hiếm này.

## 4. Không có bí mật trong code

Đã có trước:

- `scripts/check_repo.py::check_secrets`, chạy trong CI (`.github/workflows/ci.yml:57`).
- gitleaks trên lịch sử git (`.github/workflows/ci.yml:133-162`).
- Test không lộ token: `test_runner_telegram.BuildTelegramChannelTest.test_token_never_appears_in_logs`,
  `test_runner_youtube.YoutubeTokensTest.test_token_never_appears_in_str_repr_or_logs`,
  `test_telegram_channel.SecretHygieneTest.test_repr_does_not_contain_token`,
  `test_approvals.ApprovalFlowTest.test_edit_failure_keeps_the_decision_and_logs_no_secrets`.

Thêm trong PR này:

- `NoSecretsInOpsCodeTest.test_ops_production_modules_have_no_secret_like_literals` — quét
  các mô-đun production trong `services/ops/` (trừ `test_*.py`) theo bộ mẫu gần giống
  `check_repo.py` (chỉ file cấp đầu, không gồm thư mục con); đây là chốt cục bộ, còn kiểm tra toàn repo vẫn là check_repo + gitleaks.

## Vẫn cần tuần dry-run thật

1. **(1) Một gói, một lần đăng:** trên server với bản deploy mới, `post_request` → Giám đốc
   bấm ✅ → đúng một tin trên kênh thử, job `sent` có `remote_id`; bấm ✅ lần hai không có
   tin thứ hai. Ghi DB/log. Kết quả Telegram 14/11 cho `vn-9001` chưa đi qua
   `content.run_package`/Dispatcher.
2. **(2) Tắt máy:** `docker compose restart ops` hai lần khi job `queued` → đúng một tin;
   và một job `sending` giả → sau restart `failed`, kênh không có tin (Telegram), hoặc
   `sent` không upload lại (YouTube). Lưu log/DB, không sửa DB tay.
3. **(3) Báo cáo sáng:** đặt `REPORT_MORNING_TIME`/`REPORT_TIMEZONE` thật trên server, đủ
   7 ngày, mỗi ngày đúng một báo cáo trong topic `#báo-cáo`; restart ít nhất một ngày;
   không gửi bù báo cáo ngày cũ.
4. **(4) Bí mật:** chạy `scripts/check_repo.py` + gitleaks trên `main` sau merge; xác nhận
   `shared/secrets/ops.env` quyền 600, thư mục 700; Issue #27/ảnh/log không có token hay ID chat.

PR này không tick thêm tiêu chí nào trong `tasks/T019-*.md` (tiêu chí đã tick từ trước giữ nguyên); việc tick còn lại thuộc tuần chạy thật.
