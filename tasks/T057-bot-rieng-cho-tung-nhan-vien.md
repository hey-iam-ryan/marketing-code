---
id: T057
title: "[Vuong] Bot riêng cho từng nhân viên (tùy chọn)"
stream: S4
issue: 288
status: cho-duyet
wait: [T054]
---
## Mục tiêu và đầu ra
Mỗi nhân viên có bot riêng (tên, ảnh) chỉ gửi tin, không đọc. Thiếu token thì Publisher nói thay kèm biểu tượng. Chi tiết: `phase-03-persona-bots.md`.

## Tiêu chí nghiệm thu
- [ ] Token theo nhân viên là Secret tùy chọn; `check-deploy-config.sh` và `docs/credentials.md` liệt kê — `DEPARTMENT_BOT_TOKEN_COPYWRITER`, `DEPARTMENT_BOT_TOKEN_BRAND_GUARD`, `DEPARTMENT_BOT_TOKEN_VIDEO_EDITOR` có trong `infra/secrets/ops.env.example`, `.github/workflows/deploy.yml` (`secrets.*`) và `scripts/check-deploy-config.sh` (mức `0`); kiểm bằng `services/ops/test_department_staff_bots.py::StaffBotIsolationTest.test_staff_bot_secrets_are_wired_as_optional` và `scripts/test-write-ops-env.sh`. Còn thiếu các dòng trong `docs/credentials.md`.
- [x] Không bot nhân viên nào gọi `getUpdates`, duyệt hay đăng; test chọn bot và rơi về Publisher — `services/ops/test_department_staff_bots.py`: `StaffBotNarratorTest.test_staff_bots_only_call_send_message_and_thread_under_the_root`, `StaffBotIsolationTest.test_only_the_narrator_module_reads_the_staff_bot_names`, `PersonaSendTest.test_each_staff_role_is_sent_by_its_own_bot_without_the_prefix`, `PersonaSendTest.test_missing_token_falls_back_to_the_publisher_with_the_prefix`, `StaffBotNarratorTest.test_without_staff_tokens_every_message_keeps_the_publisher_prefix`, `PersonaSendTest.test_failing_staff_bot_falls_back_and_logs_only_role_and_error_class`, `StaffBotNarratorTest.test_staff_bot_not_in_group_falls_back_without_extra_retries`; mục "Bot riêng cho từng nhân viên" trong `services/ops/README.md`

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
Bot nhân viên gửi phần sau tiền tố "emoji Vai trò: " (tên và ảnh bot đã cho biết ai nói);
thiếu token hoặc bot lỗi thì bot Ops gửi nguyên tin kèm tiền tố.
