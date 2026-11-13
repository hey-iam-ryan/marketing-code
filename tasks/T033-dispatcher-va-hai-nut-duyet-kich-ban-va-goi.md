---
id: T033
title: "Dispatcher và hai nút duyệt (kịch bản, gói) nối vào hàng đợi đăng"
stream: S4
issue: 87
status: cho-duyet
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
- [x] Token GitHub mới (nếu có) chỉ ghi tên key; không bí mật trong code/log
 (dùng lại `PLANNER_GITHUB_TOKEN`; chỉ tên trong `infra/secrets/ops.env.example` và
 `docs/credentials.md`)
- [ ] Chạy thật trên server: chưa — chờ T019 dry-run và bổ sung `content/`/`scripts/` vào
 image Ops (ghi ở phần Giới hạn của `services/ops/README.md`)

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt. Dispatcher
không gọi `OpsQueue.approve` hay publisher; chỉ yêu cầu duyệt gói của T021 mới tạo job.

Nguồn: `plans/261110-2204-end-to-end-content-video-pipeline/phase-04-dispatcher-approvals.md`.
