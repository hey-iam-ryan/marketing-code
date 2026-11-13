---
id: T038
title: "Nối Telegram Channel vào runner Ops để đăng gói đã duyệt"
stream: S3
status: cho-duyet
wait: [T033]
---
## Mục tiêu và đầu ra
`services/ops/runner.py` hiện gọi `run_loop((), ...)` với binding rỗng và log "chưa cấu hình nền tảng", nên job đã duyệt nằm trong `OpsQueue` mà không có gì gọi `publish_due`. Gắn nền tảng đầu tiên là Telegram Channel (chỉ đăng chữ ở v1) để một gói đã duyệt đi trọn tới đã đăng, làm đường xương sống cho T019 và T036.

## Tiêu chí nghiệm thu
- [x] Test: đủ cấu hình (`TELEGRAM_CHANNEL_BOT_TOKEN`, chat id kênh) thì `runner.main` gắn đúng một binding Telegram Channel; thiếu một trong hai thì không gắn và log đúng một dòng, Ops vẫn chạy (`services/ops/test_runner_telegram.py`: `test_main_passes_exactly_one_telegram_binding`, `test_missing_token_or_chat_id_logs_one_line_and_keeps_ops_running`, `test_main_keeps_running_without_chat_id`, `test_main_keeps_running_without_token`)
- [x] Test (transport giả): job đã duyệt được `publish_due` đăng đúng một lần; hash gói lệch giữa lúc duyệt và lúc đăng thì `failed` và không gọi mạng (`test_approved_package_is_posted_exactly_once`, `test_hash_mismatch_fails_the_job_without_calling_the_network`)
- [x] `load_text` đọc `captions/telegram.txt` do `content.run_package` ghi trong `/packages/<id>/`; `current_hash_of` trả `package_hash` tính từ file thật (`package.py`) (`test_reads_the_caption_written_by_run_package`, `test_current_hash_of_matches_the_package_hash_from_real_files`, `test_missing_caption_raises`, `test_empty_caption_raises`, `test_non_utf8_caption_raises`, `test_symlinked_caption_is_rejected`, `test_unsafe_content_ids_are_rejected`)
- [x] Test: khởi động lại khi job đang `sending` không đăng trùng — production không truyền `lookup` nên **fail closed**: job `sending` thành `failed`, transport không được gọi; Giám đốc kiểm tra kênh và đăng tay nếu cần (`test_restart_while_sending_without_lookup_fails_closed`); có `lookup` thật thì job về `sent`, không đăng lại (`test_restart_while_sending_with_lookup_does_not_post_twice`)
- [x] Không có bí mật trong code/log; token chỉ ghi tên biến; có hướng dẫn chạy thử trên kênh thử (`test_token_never_appears_in_logs`; mục "Đăng gói đã duyệt lên Telegram Channel" trong `services/ops/README.md`)

## Ghi chú
AI không có quyền đăng: chỉ Publisher (code) đăng, và chỉ sau khi Giám đốc duyệt.

Phụ thuộc T021 (#124) và T033 (#125) vì cả ba cùng sửa `runner.py` (`main`, `run_loop`); làm sau khi hai PR đó merge để tránh xung đột.

`run_loop` gắn mỗi hàng đợi với đúng một nền tảng và `publish_due` chưa lọc theo tài khoản, nên hàng đợi gắn Telegram chỉ được chứa tài khoản Telegram trong giai đoạn này. YouTube (T014) và X Web Intent (T016) gắn sau, không thuộc task này. Facebook (T015) vẫn tạm hoãn.

Bằng chứng: `services/ops/runner.py` trên `origin/main`, `origin/feat/29-telegram-approve-button` và `origin/feat/87-dispatcher-approvals` đều gọi `run_loop((), ...)`; `services/ops/telegram_channel.py` ("Chỉ đăng chữ ở v1").

Nguồn: `docs/design-phong-marketing-ai.md` mục 9 (Phase 3).
