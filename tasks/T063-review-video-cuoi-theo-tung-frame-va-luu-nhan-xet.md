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
- [ ] Hàm đọc lại cho agent sau: lấy N lỗi lặp nhiều nhất theo account/loại cảnh trong K ngày gần nhất,
      đưa vào prompt của writer/motion/image dưới dạng ghi chú ngắn có trần độ dài. Thay đổi Channel
      Bible/Playbook vẫn đi qua đề xuất và duyệt như T023
- [ ] Tin duyệt gói trên Telegram kèm tóm tắt review (điểm trung bình, cảnh điểm thấp); lỗi nặng chỉ
      gắn cờ, không chặn gói khi chưa có quyết định của Giám đốc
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
Còn lại (chưa tick): hàm đọc lại `recent_issue_stats`/`render_issue_notes` mới có phần đọc và làm
sạch, **chưa ghép ghi chú vào prompt** writer/motion/image (slice 2); tóm tắt review trong tin
duyệt Telegram (slice sau, chờ T056/T058); chạy thật trên server cho một video.
