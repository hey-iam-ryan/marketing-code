---
id: T033
title: "Dispatcher và hai nút duyệt (kịch bản, gói) nối vào hàng đợi đăng"
stream: S4
issue: 87
status: xong
wait: [T031, T021]
---
## Mục tiêu và đầu ra
`services/ops/dispatcher.py` đọc thẻ Ready trên `marketing-hq`, chạy máy trạng thái job
(`new → text_done → script_review → rendering → rendered → packaged → package_review →
queued`); duyệt kịch bản và duyệt gói qua cơ chế nút của T021; chỉ duyệt gói mới gọi
`ops_queue.approve` (Dispatcher không có đường gọi trực tiếp). Nối vào `runner.py` như
một tick tuỳ chọn, mặc định tắt.

## Tiêu chí nghiệm thu
- [x] Test: khởi động lại ở mọi trạng thái không lặp bước đã xong
 (`services/ops/test_dispatcher.py::StateMachineTest::test_restart_in_every_state_does_not_repeat_finished_steps`,
 `test_dispatcher.py::ApprovalsIntegrationTest::test_restart_in_every_state_posts_no_duplicate_requests`
 với `ApprovalService` thật: không gửi trùng tin duyệt)
- [x] Test: không có đường tới `queued` mà không qua 2 lần ✅ của người có quyền
 (`test_dispatcher.py::ApprovalsIntegrationTest::test_two_owner_approvals_only_path_to_queued`,
 `test_dispatcher.py::ApprovalsIntegrationTest::test_recreated_state_db_does_not_advance_on_another_lifecycles_approval`,
 `test_dispatcher.py::ApprovalsIntegrationTest::test_request_with_a_different_pinned_hash_does_not_advance`,
 `test_approvals.py::ScriptApprovalTest::test_stranger_script_press_does_not_approve`)
- [x] Test: yêu cầu duyệt kịch bản ghim digest; chỉ tái dùng yêu cầu `pending` cùng hash
 (`test_dispatcher.py::ApprovalsIntegrationTest::test_script_request_pins_the_digest_and_reuses_only_a_pending_match`)
- [x] Test: ❌ → không dựng/không đăng, lý do ghi lên thẻ
 (`test_dispatcher.py::StateMachineTest::test_reject_script_skips_render_and_comments_reason`,
 `test_dispatcher.py::StateMachineTest::test_reject_package_skips_publish_and_comments_reason`)
- [x] Test: file gói đổi sau ✅ → hash lần 2 chặn đăng
 (`test_dispatcher.py::ApprovalsIntegrationTest::test_package_change_after_approval_blocks_publish`)
- [x] Test: gói đổi/hết hiệu lực khi đang chờ duyệt → nút cũ hết hiệu lực, 0 job, yêu cầu mới
 (`test_dispatcher.py::ApprovalsIntegrationTest::test_package_change_while_pending_expires_and_reposts`,
 `test_dispatcher.py::ApprovalsIntegrationTest::test_expired_package_request_posts_a_new_one`,
 `test_dispatcher.py::ApprovalsIntegrationTest::test_package_change_between_packaging_and_posting_is_recovered`,
 `test_dispatcher.py::ApprovalsIntegrationTest::test_approved_mismatched_package_request_does_not_queue_the_job`)
- [x] Test: kịch bản đổi sau ✅ → không dựng, gửi yêu cầu duyệt mới
 (`test_dispatcher.py::StateMachineTest::test_script_change_after_approval_posts_a_new_request`,
 `test_dispatcher.py::ApprovalsIntegrationTest::test_script_change_after_approval_posts_a_new_request`)
- [x] Test: bước lỗi giữ trạng thái và thử lại lượt sau
 (`test_dispatcher.py::StateMachineTest::test_step_error_keeps_state_and_retries_next_tick`,
 `test_dispatcher.py::StateMachineTest::test_render_failure_keeps_rendering_and_retries_next_tick`,
 `test_dispatcher.py::StateMachineTest::test_package_error_keeps_rendered_and_retries_next_tick`)
- [x] Test: job lỗi không chặn job sau; backoff mũ, dừng sau N lần, chạy tiếp khi thẻ Ready lại
 (`test_dispatcher.py::StateMachineTest::test_failed_render_start_does_not_block_another_jobs_text_step`,
 `test_failed_text_step_backs_off_between_retries`,
 `test_failures_stop_at_the_attempt_limit`,
 `test_relabelling_the_card_ready_resumes_a_stopped_job`,
 `test_successful_step_resets_the_attempt_counter`,
 `test_backoff_survives_a_restart`;
 `StoreTest::test_opening_an_old_database_adds_the_retry_fields`;
 `SettingsTest::test_max_step_attempts_defaults_and_rejects_invalid_values`)
- [x] Test: lỗi ghi lên thẻ được làm sạch, thẻ đóng bị từ chối, lỗi cũ không che trạng thái cuối
 (`test_dispatcher.py::StateMachineTest::test_card_error_hides_paths_urls_and_tokens`,
 `test_closed_card_rejects_the_job_without_more_steps`,
 `test_closed_card_before_package_review_creates_no_publish_job`,
 `GitHubCardAdapterTest::test_get_card_marks_a_closed_issue`,
 `test_queued_job_does_not_keep_a_stale_error_on_the_card`,
 `test_rejected_job_shows_its_reason_instead_of_a_stale_error`,
 `test_a_valid_package_request_clears_a_stale_error`,
 `test_card_problem_is_retried_after_a_failed_card_update`)
- [x] Test: phục hồi duyệt kịch bản khi yêu cầu mất/hết hiệu lực; kiểm digest trước khi
 chốt manifest và sau khi dựng xong
 (`test_dispatcher.py::ApprovalsIntegrationTest::test_recreated_approvals_db_posts_one_new_script_request`,
 `test_expired_script_request_posts_a_new_one`;
 `StateMachineTest::test_script_digest_change_expires_the_old_request`,
 `test_script_digest_mismatch_resets_before_approving_the_manifest`,
 `test_render_done_with_a_changed_script_resets_to_text_done`)
- [x] Test: quyết định chỉ đổi yêu cầu `pending`; ✅ đua với `expire` không tạo job đăng
 (`test_approvals.py::ExpireTest::test_decide_after_expire_keeps_the_expired_state`,
 `test_decide_unknown_short_id_returns_none`;
 `ApprovalFlowTest::test_expire_racing_with_approve_creates_no_publish_job`)
- [x] Test: hash gói được ghim lại trước khi gửi/duyệt; không tính lại hash mỗi nhịp
 (`test_dispatcher.py::ApprovalsIntegrationTest::test_package_change_between_packaging_and_posting_is_recovered`,
 `test_approved_package_with_a_changed_hash_is_not_queued`,
 `test_unchanged_package_is_not_rehashed_every_tick`)
- [x] Test: đóng êm, dọn yêu cầu duyệt mồ côi, đa tiến trình mở DB cũ, không lặp bình luận
 (`test_dispatcher.py::StateMachineTest::test_close_waits_for_the_running_step_then_closes_the_store`,
 `test_close_leaves_the_store_open_when_the_step_is_still_running`,
 `test_stop_flag_prevents_later_jobs_from_running`,
 `test_stop_set_during_a_failed_step_leaves_later_jobs_untouched`,
 `test_restart_does_not_duplicate_card_comments`;
 `ApprovalsIntegrationTest::test_concurrent_service_and_dispatcher_ticks_keep_the_decision`;
 `test_approvals.py::ScriptApprovalTest::test_startup_deletes_old_unposted_requests_only`;
 `ApprovalStoreMigrationTest::test_two_processes_open_an_old_schema_database`)
- [x] Test: yêu cầu dựng ghim digest và bỏ kết quả cũ khi kịch bản đổi; render lỗi
 backoff/dừng sau N; kiểm digest trước đóng gói/gửi duyệt/queued; expire khi reject;
 fingerprint trước hash; fallback digest; dọn counter render cũ
 (`test_dispatcher.py::RenderStepTest::test_start_writes_a_new_request_when_the_script_digest_changes`,
 `test_reset_discards_the_request_and_old_result`;
 `StateMachineTest::test_script_reset_discards_the_old_render_result`,
 `test_new_script_digest_starts_a_new_render_request`,
 `test_render_failures_stop_after_the_attempt_limit`,
 `test_failed_render_start_backs_off_between_attempts`,
 `test_rendered_job_with_a_changed_script_is_not_packaged`,
 `test_packaged_job_with_a_changed_script_is_not_posted`,
 `test_package_approval_with_a_changed_script_is_not_queued`,
 `test_package_step_takes_the_fingerprint_before_running`,
 `test_post_package_takes_the_fingerprint_before_reading_the_hash`,
 `test_script_approval_checks_the_package_digest_without_a_callback`,
 `test_render_done_checks_the_package_digest_without_a_callback`,
 `test_package_step_checks_the_package_digest_without_a_callback`,
 `test_pending_render_clears_a_stale_failure_error`,
 `test_pending_render_clears_a_legacy_counter`;
 `ApprovalsIntegrationTest::test_old_package_button_cannot_queue_after_the_card_closes`)
- [x] Token GitHub mới (nếu có) chỉ ghi tên key; không bí mật trong code/log
 (dùng lại `PLANNER_GITHUB_TOKEN`; chỉ tên trong `infra/secrets/ops.env.example` và
 `docs/credentials.md`)
- [x] ~~Chạy thật trên server: chưa — chờ T019 dry-run và bổ sung `content/`/`scripts/` vào~~ → chuyển sang T036 theo quyết định của Giám đốc ngày 2026-11-15
 image Ops (ghi ở phần Giới hạn của `services/ops/README.md`)

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt. Dispatcher
không gọi `OpsQueue.approve` hay publisher; chỉ yêu cầu duyệt gói của T021 mới tạo job.

Bước lỗi được thử lại theo backoff mũ và dừng sau `DISPATCHER_MAX_STEP_ATTEMPTS` lần
(mặc định 5), ghi 🔴 kèm "cần người xử lý"; đánh dấu thẻ `tt:ready` lại để chạy tiếp bước
đang dừng. Bình luận lỗi trên thẻ được làm sạch (không URL/đường dẫn/token). Yêu cầu duyệt
kịch bản mất hoặc hết hiệu lực được thay bằng yêu cầu mới ghim digest hiện tại; digest
`script.yaml` được kiểm trước khi chốt manifest và sau khi dựng xong.

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-04-dispatcher-approvals.md`.
