---
title: "Gắn X Web Intent vào Ops theo khung giờ (T077)"
status: in-progress
risk: high
issue: 379
branch: feat/x-intent-publisher
---

# Gắn X Web Intent vào Ops theo khung giờ

## Contract

**Outcome.** Sau khi Giám đốc duyệt một gói có đích X, đến đúng khung giờ, Ops gửi vào chat duyệt
một tin chứa link `https://x.com/intent/post?text=...` soạn sẵn từ `captions/x.txt` của gói, kèm
tên tệp media cần tự đính kèm. Giám đốc mở link, đính media, bấm đăng. Không tốn phí API.

**Constraints.**
- Chỉ Publisher (code Ops) gửi link, và chỉ sau khi duyệt bằng nút hoặc ủy quyền hợp lệ. Không đổi
  điều kiện duyệt, Brand Guard hay hash ghim.
- Không gọi X API, không token X, không thư viện ngoài (chỉ thư viện chuẩn Python).
- Bài X không có link (D12): giữ chặn URL như hiện tại.
- Không in token Telegram ra log; log chỉ ghi tên biến.
- Thiếu cấu hình thì tắt binding X bằng một dòng log, phần còn lại của Ops chạy như cũ.

**Non-goals.**
- Publisher X qua API (`POST /2/tweets`): chỉ làm khi Giám đốc duyệt chi phí, ngoài PR này.
- Bot trả lời AI. Thread nhiều phần. Đính media tự động. Kênh EN riêng (dùng chung cơ chế, đổi
  bằng cấu hình tài khoản đích).

**Acceptance criteria.**
1. Đếm ký tự theo trọng số X (twitter-text v3): chuẩn hóa NFC; code point trong các khoảng
   0–4351, 8192–8205, 8208–8223, 8242–8247 nặng 1, còn lại nặng 2; giới hạn 280. Một chuỗi emoji
   (gồm ZWJ U+200D, bộ chọn biến thể U+FE0E/U+FE0F, dấu tông da U+1F3FB–U+1F3FF, keycap U+20E3)
   tính là 2. Ví dụ: chữ tiếng Việt có dấu dựng sẵn như "ệ" (U+1EC7) nặng 2, nên 141 ký tự "ệ"
   bị từ chối, 140 thì đạt. `build_intent_url` dùng bộ đếm mới; thông báo lỗi nêu số đã cân.
   Bộ đếm là kiểm tra sớm: cờ quốc gia và chuỗi ZWJ không hợp lệ có thể bị tính khác X;
   bộ đếm trong ô soạn X là kết quả cuối cùng.
2. Có Platform X (`find_by_key`, `publish`) đọc `captions/x.txt` trong `PACKAGES_ROOT` với cùng
   mức chặn symlink/thoát kho như caption Telegram (dùng lại helper, không chép code), dựng link,
   gửi `sendMessage` vào chat duyệt (`APPROVAL_TELEGRAM_CHAT_ID`, `APPROVAL_TELEGRAM_THREAD_ID`
   nếu có) bằng bot của Ops, trả `message_id` làm `remote_id`. `find_by_key` fail closed như
   Telegram (`_unverifiable_lookup`), nên chết giữa lúc gửi không gửi lặp.
3. Tin nhắn có: link, nội dung xem trước, danh sách tệp media của gói (chỉ tên tương đối, không
   đường dẫn trên đĩa), `MEDIA_NOTE`, và câu nhắc "bài không đặt link". Link không qua
   `parse_mode` HTML/Markdown để tránh lỗi escape (gửi chữ thuần hoặc nút URL). Nếu tin
   vượt 4096 đơn vị UTF-16 của Telegram, job `failed`, không gửi một phần; lỗi ghi mã gói
   và độ dài, không ghi nội dung.
4. Runner dựng binding X khi có tài khoản đích `X_INTENT_TARGET` (mặc định `x`) trong
   `APPROVAL_TARGET_QUEUES`; thiếu thì log một dòng rồi bỏ qua. Binding vào `run_loop` cùng
   Telegram/YouTube; log khởi động liệt kê X.
5. Khung giờ: khi bật `PUBLISH_SLOTS_VN`, job X của một lượt duyệt được xếp `run_at` bằng đúng
   khung đã chọn cho lượt đó (cùng khung với YouTube nếu gói có cả hai), nên link đến đúng giờ.
   Không bật lịch thì gửi ngay như hành vi hiện tại của Telegram. Hết khung trong tầm nhìn thì giữ
   chờ như YouTube, không gửi ngay thay thế. Job X đang chờ khung được tính là đã chiếm khung.
   Trước giờ, Giám đốc bấm 🛑 Hủy hẹn giờ thì job X đang `queued` bị hủy, không gửi link;
   kết quả được ghi nhận như hủy job YouTube chưa tải lên. Lưu trữ thẻ sau duyệt không
   tự hủy job, giống hành vi hiện tại của YouTube/Telegram.
6. Tin duyệt ghi giờ đến của link X khi có lịch (ví dụ "X: link đăng lúc 19:30 thứ Năm (giờ VN)").
7. README của Ops (mục Telegram Channel và X Web Intent) và `docs/dry-run-t019.md` dòng X được
   cập nhật: X đã gắn vào runner, biến môi trường cần đặt.
8. Test mới cho 1–6 đạt; toàn bộ test Ops đạt; `check_repo`, `git diff --check` đạt.

## Bằng chứng đã đọc (tier Verify, đọc source trực tiếp; graph MCP chưa truy vấn trong phiên này)
- `services/ops/x_intent.py`: `build_intent_url`, `build_intent`, `MEDIA_NOTE`, chặn URL, đếm
  `len()` theo code point. Chưa có nơi nào ngoài test import.
- `services/ops/runner.py`: `telegram_load_text` (~dòng 440–500, chặn symlink), `_Telegram`,
  `_unverifiable_lookup`, `build_telegram_channel` (536), `build_youtube_channel` (1173),
  `main` (1661, `bindings` từ telegram/youtube).
- `services/ops/ops_queue.py`: `Platform` (49), `approve(run_at, publish_at)` (250),
  `can_publish_scheduled` (236, cần `cancel_scheduled`), `_publish_at_for_delivery` (587).
- `services/ops/approvals.py`: `_supports_schedule` (5920), `_next_publish_slot` (5925, chỉ tính
  `publish_at`), `_schedule_note` (5955), `_choose_publish_slot` (5973), `_approve_with_schedule`
  (6305), các lời gọi `queue.approve` (6590–6599), `_TEXT_TARGET_PREFIXES` có `x` (381),
  caption `captions/*.txt` (7669).
- `services/ops/publish_slots.py`: `next_slot`, `describe`, `MIN_GAP_SECONDS`.

## Phase
Một phase, cook rồi test (mức Rủi ro vì chạm luồng duyệt/đăng).

**File được sửa:** `services/ops/x_intent.py`, `services/ops/runner.py`,
`services/ops/approvals.py`, `services/ops/ops_queue.py` (chỉ khi cần cho khung giờ),
`services/ops/test_x_intent.py`, test mới/hiện có trong `services/ops/test_*.py`,
`services/ops/README.md`, `docs/dry-run-t019.md`, `infra/` chỉ file cấu hình mẫu nếu có liệt kê
biến Ops (không bí mật).

**Kiểm tra:**
```sh
python3 -m unittest discover -s services/ops -p 'test_*.py'
python3 scripts/check_repo.py
git diff --check
```

## Rủi ro và rollback
- Gửi link lặp hoặc gửi trước khi duyệt: chặn bằng hàng đợi chung, khóa chống trùng và
  `find_by_key` fail closed; test bắt buộc.
- Sai giờ: test kiểm `run_at` của job X bằng khung đã chọn (UTC epoch).
- Rollback: bỏ tài khoản `x` khỏi `APPROVAL_TARGET_QUEUES` để tắt binding; hoặc revert PR.

## Nhân viên AI thay đổi trên server
Publisher có thêm kênh X dạng đăng hỗ trợ: đúng giờ gửi link soạn sẵn cho Giám đốc bấm đăng.
