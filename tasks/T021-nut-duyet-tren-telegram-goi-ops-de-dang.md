---
id: T021
title: "Nút ✅ Duyệt trên Telegram gọi Ops để đăng"
stream: S4
issue: 29
status: cho-duyet
wait: [T019]
---
## Mục tiêu và đầu ra
Nút Duyệt trên Telegram kích hoạt Ops đăng. Chỉ tài khoản Giám đốc bấm được.

## Tiêu chí nghiệm thu
- [x] Người lạ bấm bị từ chối — `test_approvals.ApprovalFlowTest.test_stranger_press_is_refused_without_jobs_or_enqueue` (trả lời callback từ chối, 0 job, log chỉ ID số) và `test_owner_press_from_other_chat_is_refused`
- [x] Không có đường đăng nào bỏ qua bước duyệt — ✅ chỉ gọi `OpsQueue.approve`; `test_post_request_does_not_enqueue_and_uses_the_duyet_topic`, `test_reject_records_decision_and_creates_no_job`, `test_package_change_between_request_and_press_is_refused`, `test_unchanged_package_queues_the_hash_from_the_request`, `test_second_press_after_change_keeps_the_queued_hash`, `test_package_change_after_approval_blocks_publish_via_hash_mismatch`
- [x] Có test hoặc hướng dẫn chạy thử — `services/ops/test_approvals.py` (transport giả, SQLite tạm) và mục "Nút ✅ Duyệt trên Telegram" trong `services/ops/README.md`
- [x] Không có bí mật trong code — token chỉ do nơi gọi truyền vào, không log; `test_stranger_press_is_refused_without_jobs_or_enqueue` kiểm tra log không chứa token

Ghi chú thêm (test):
- Bấm hai lần chỉ đăng một lần — `test_second_owner_press_keeps_one_job_per_target`
- Khởi động lại không xử lý lại update cũ — `test_restart_does_not_reprocess_an_old_update`
- Chỉ nhận callback từ đúng topic `#duyệt` và đúng tin nhắn đã gửi — `test_callback_from_wrong_thread_is_refused`, `test_short_id_pressed_on_a_different_message_is_refused`
- Danh sách đích được chốt lúc gửi và hiện trong tin nhắn; đổi `targets` sau đó bị từ chối — `test_post_request_shows_pinned_targets_in_the_message`, `test_changed_targets_after_post_are_refused_like_a_hash_change`
- Xếp hàng lỗi giữa lượt nhiều tài khoản thì hủy job vừa tạo; ❌ sau đó không còn job nào đăng — `test_second_account_failure_cancels_the_first_job`, `test_reject_after_partial_approve_failure_cancels_the_jobs`; `OpsQueue.cancel` không đổi job `sent` — `test_ops_queue.CancelTest.test_cancel_never_changes_a_sent_job`
- Mỗi đích vào đúng hàng đợi nền tảng; thiếu ánh xạ thì cả lượt bị từ chối — `test_each_target_lands_only_in_its_own_queue`, `test_unmapped_target_refuses_the_whole_approval`
- Gói thiếu hash/manifest thì từ chối gửi yêu cầu, không lưu gì — `test_post_request_refuses_package_whose_hash_cannot_be_computed`, `test_post_request_refuses_unreadable_manifest`
- Mỗi lượt `getUpdates` đọc tối đa 10 update, offset chỉ tăng qua update đã xử lý — `test_tick_limits_updates_and_offset_advances_only_past_processed`
- DB cũ được thêm cột hash/targets khi mở — `ApprovalStoreMigrationTest.test_old_database_gets_package_hash_and_targets_columns`

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.
Quyết định của Giám đốc: chỉ `TELEGRAM_OWNER_ID` (Ops đọc từ `secrets/ops.env`) duyệt được;
`TELEGRAM_ALLOWED_USERS` của Hermes không có quyền. Nút gửi vào topic `#duyệt` của group,
bot `mkt-ops` (`TELEGRAM_CHANNEL_BOT_TOKEN`) nhận callback bằng `getUpdates`.
Hash gói được chốt lúc gửi yêu cầu, so lại lúc bấm ✅ và kiểm tra lần cuối trong
`publish_due` trước khi gửi; gói đổi giữa chừng thì không xếp hàng và phải gửi yêu cầu mới.
Danh sách `targets` cũng được chốt lúc gửi và hiện trong tin nhắn; đổi đích sau đó bị từ
chối như đổi hash. Mỗi tài khoản đích có hàng đợi riêng theo nền tảng
(`APPROVAL_TARGET_QUEUES`); thiếu ánh xạ thì cả lượt bị từ chối. Nếu xếp hàng lỗi giữa
lượt, job vừa tạo được hủy; ❌ chỉ hủy job chưa gửi do chính yêu cầu đó xếp hàng (bảng
`approval_jobs`), không đụng job của yêu cầu khác cho cùng nội dung.
Merge sau khi T019 dry-run xong.

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 4).
