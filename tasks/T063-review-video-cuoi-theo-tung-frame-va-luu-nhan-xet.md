---
id: T063
title: "Review video cuối theo từng frame bằng deepseek-v4.1-flash, lưu nhận xét vào SQLite"
stream: S2
issue: 311
status: dang-lam
wait: []
---
## Mục tiêu và đầu ra
Sau khi Video Factory dựng xong và QA bằng code (`services/ops/content/package_qa.py`) đạt, thêm một
bước **review hình ảnh** trước khi gói được gửi Giám đốc duyệt. Code cắt video thành các frame (mỗi cảnh
vài frame đại diện), gửi từng ảnh cho model OpenCode Go `deepseek-v4.1-flash` để nhận xét. Nhận xét
được lưu vào SQLite để các agent sau (prompt writer, motion, image) đọc lại và cải thiện dần.

Phân vai: việc cắt frame, gọi model, ghi DB là **code** (không thêm vòng LLM cho phần xác định được);
LLM chỉ làm phần chấm ảnh. Bước review chỉ tư vấn: không tự sửa video, không tự đăng, không thay
bước duyệt của Giám đốc.

## Tiêu chí nghiệm thu
- [x] POC xác nhận `deepseek-v4.1-flash` qua OpenCode Go nhận ảnh đầu vào (vision). Nếu không nhận
      được thì dừng, ghi kết quả vào Issue và chờ Giám đốc chọn model khác (không tự đổi model).
      Đã xác nhận 16/11/2026: `opencode run -m opencode-go/deepseek-v4.1-flash -f test.png` với
      PNG tổng hợp trả đúng "Blue background; a red rectangle in the middle."
- [x] Cắt frame xác định bằng ffmpeg theo mốc cảnh trong `report.json` (mặc định 3 frame/cảnh: đầu,
      giữa, cuối; có trần số frame mỗi video). Frame chỉ nằm trong thư mục tạm của job, không commit.
      Slice 1 chia frame **theo lượt** (mọi cảnh nhận frame giữa trước, rồi đầu/cuối), cảnh nhiều hơn trần
      thì rải đều và luôn có cảnh cuối
- [x] Model trả JSON theo schema cố định cho mỗi frame: `scene_id`, `frame_ts`, `score` (1–5),
      `issues` (nhãn trong danh sách cố định, vd chữ tràn/đè, chữ khó đọc, hình méo/lỗi AI, lệch
      brand, cảnh trống, mặt giống người thật) và `suggestion` ngắn. JSON hỏng được hỏi lại 1 lần,
      vẫn hỏng thì ghi frame là `unreviewed` (kèm lý do `format`)
- [x] Bảng SQLite (cùng DB của Ops hoặc file riêng, có migration) `video_frame_reviews` và tóm tắt
      theo video `video_reviews`: content_id, account, model, prompt_version, scene_id, frame_ts,
      score, issues, suggestion, thời gian. Không lưu ảnh hay dữ liệu Internet thô trong DB
- [x] Hàm đọc lại cho agent sau: lấy N lỗi lặp nhiều nhất theo account/loại cảnh trong K ngày gần nhất,
      đưa vào prompt của writer/motion/image dưới dạng ghi chú ngắn có trần độ dài. Thay đổi Channel
      Bible/Playbook vẫn đi qua đề xuất và duyệt như T023. Slice 2 (17/11/2026): `prompt_notes_for`
      gated bằng `FRAME_REVIEW_NOTES_ENABLED` (mặc định tắt), đọc DB read-only, 30 ngày/5 nhãn/tối đa
      400 ký tự, không bao giờ ném; writer (kèm prompt ảnh AI) và motion nhận khối
      `<loi-hinh-lap-lai>` là dữ liệu, prompt giữ nguyên khi không có ghi chú. Test:
      `test_v1_file_is_upgraded_in_place_with_backfilled_channels`,
      `test_channel_is_written_from_content_id_unless_given`,
      `test_channel_lookup_keeps_account_lookup_working`, `test_switch_off_returns_empty_without_reading`,
      `test_missing_database_returns_empty_and_creates_no_file`, `test_corrupt_database_returns_empty`,
      `test_locked_database_returns_empty`, `test_v1_database_returns_empty_instead_of_failing`,
      `test_top_labels_are_capped`, `test_notes_are_length_capped`,
      `test_raw_suggestion_cannot_close_the_data_block`,
      `test_writer_prompt_wraps_frame_notes_as_data`, `test_frame_notes_cannot_close_their_block`,
      `test_pipeline_passes_content_id_to_the_frame_notes_reader`,
      `test_plan_prompt_wraps_frame_notes_as_data`,
      `test_run_motion_passes_the_package_content_id_to_the_notes_reader`,
      `test_channel_is_stored_from_content_id`
- [x] Tóm tắt review được gửi cho Giám đốc trên Telegram trước khi duyệt gói; lỗi nặng chỉ gắn cờ,
      không chặn gói khi chưa có quyết định của Giám đốc. Slice 3 (17/11/2026) giao tóm tắt qua
      **topic phòng ban**: Người kể chuyện kể bước `packaged` ngay trước yêu cầu duyệt (chỉ hàng
      review trong cửa sổ của chính lần đóng gói đó), nên Giám đốc đọc tóm tắt trước khi duyệt. Tin
      duyệt (caption) trong `approvals.py` **giữ nguyên** cho tới khi PR #298 vào main — theo dõi để
      gộp câu tóm tắt vào caption ở việc sau (xem Ghi chú)
- [x] Ngân sách thời gian và số lần gọi mỗi video; lỗi mạng/hết quota thì bỏ qua review và ghi
      `review_skipped`, luồng dựng/duyệt vẫn chạy. Có công tắc env (mặc định tắt) đi qua deploy.
      Ngân sách là hạn cứng: thời gian còn lại được truyền làm timeout cho cả `ffmpeg` lẫn lời gọi model
- [x] Test với LLM giả: cắt frame, parse/validate JSON, ghi/đọc DB, tóm tắt cho prompt, bỏ qua khi lỗi.
      Unittest `services/ops`, `services/video-factory`, `scripts` đều đạt. Slice 1 chạy sạch bộ `services/ops`;
      hai bộ còn lại không bị slice này chạm tới
- [ ] Chạy thật trên server cho một video, Giám đốc xem nhận xét thấy hữu ích

## Ghi chú
Đã bỏ chờ T052 (16/11/2026): provider `opencode-go` đã vào `main` qua PR #264, nên điều kiện
của T063 đã đủ; T052 chỉ còn bài kiểm dựng trên server và không chặn slice này.
Không sửa `services/ops/approvals.py` khi T056/T058 còn mở; phối hợp nếu cần chèn tóm tắt review
vào tin duyệt (slice sau). Đây là thay đổi chạm luồng duyệt nên cần reviewer thứ hai theo `AGENTS.md`.

Slice 1 xong 17/11/2026 (PR #311): POC vision, cắt frame theo lượt có trần, JSON schema + hỏi lại
một lần, hai bảng SQLite (schema v1, có `skip_reason`/`reason`), ngân sách thời gian là hạn cứng,
bỏ qua review khi lỗi mà không chặn gói, công tắc `FRAME_REVIEW_ENABLED` mặc định tắt đã đi qua
`deploy.yml`/`ops.env.example`, và test với LLM giả. Review chạy **sau** khi gói `packaged` và
không ghi vào `manifest.json` (giữ `package_hash`).
Slice 2 xong 17/11/2026 (nhánh `feat/311-frame-review-notes`): schema v2 thêm `channel`
(backfill từ `content_id`), `prompt_notes_for` đọc DB read-only sau công tắc
`FRAME_REVIEW_NOTES_ENABLED`, khối `<loi-hinh-lap-lai>` trong prompt writer (cả lượt sửa và
prompt ảnh AI viết cùng kịch bản) và motion. Công tắc mới đi qua
`deploy.yml`/`ops.env.example`/`check-deploy-config.sh`, mặc định tắt.
Slice 3 xong 17/11/2026 (nhánh `feat/311-frame-review-narrator`): `latest_review_summary`
trả tóm tắt read-only của lượt review mới nhất **trong cửa sổ thời gian của sự kiện
`packaged`** (trạng thái, điểm một chữ số thập phân, số frame, tối đa 3 cảnh điểm ≤ 2
theo thứ tự cảnh, tối đa 2 nhãn lỗi, lý do bỏ qua; schema v3 thêm index
`(content_id, created_at)`) và Người kể chuyện thêm **một** câu vào tin `packaged` (nhãn
lỗi qua ánh xạ tiếng Việt cố định, không có câu gợi ý, câu giữ nguyên từng byte khi thiếu
review). Không thêm biến môi trường và không sửa `approvals.py`/`runner.py`; tin duyệt
giữ nguyên khi PR #298 còn mở. **Việc sau**: khi PR #298 vào main, gộp câu tóm tắt vào
caption duyệt gói trong `approvals.py` (dùng `latest_review_summary` với cùng cửa sổ
`FRAME_REVIEW_MATCH_WINDOW_SECONDS`) rồi sửa lại tiêu chí này cho khớp.
Còn lại (chưa tick): chạy thật trên server cho một video.
