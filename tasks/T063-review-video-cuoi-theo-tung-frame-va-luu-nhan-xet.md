---
id: T063
title: "Review video cuối theo từng frame bằng deepseek-v4.1-flash, lưu nhận xét vào SQLite"
stream: S2
issue: 311
status: inbox
wait: [T052]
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
- [ ] POC xác nhận `deepseek-v4.1-flash` qua OpenCode Go nhận ảnh đầu vào (vision). Nếu không nhận
      được thì dừng, ghi kết quả vào Issue và chờ Giám đốc chọn model khác (không tự đổi model)
- [ ] Cắt frame xác định bằng ffmpeg theo mốc cảnh trong `report.json` (mặc định 3 frame/cảnh: đầu,
      giữa, cuối; có trần số frame mỗi video). Frame chỉ nằm trong thư mục tạm của job, không commit
- [ ] Model trả JSON theo schema cố định cho mỗi frame: `scene_id`, `frame_ts`, `score` (1–5),
      `issues` (nhãn trong danh sách cố định, vd chữ tràn/đè, chữ khó đọc, hình méo/lỗi AI, lệch
      brand, cảnh trống, mặt giống người thật) và `suggestion` ngắn. JSON hỏng được hỏi lại 1 lần,
      vẫn hỏng thì ghi frame là `unreviewed`
- [ ] Bảng SQLite (cùng DB của Ops hoặc file riêng, có migration) `video_frame_reviews` và tóm tắt
      theo video `video_reviews`: content_id, account, model, prompt_version, scene_id, frame_ts,
      score, issues, suggestion, thời gian. Không lưu ảnh hay dữ liệu Internet thô trong DB
- [ ] Hàm đọc lại cho agent sau: lấy N lỗi lặp nhiều nhất theo account/loại cảnh trong K ngày gần nhất,
      đưa vào prompt của writer/motion/image dưới dạng ghi chú ngắn có trần độ dài. Thay đổi Channel
      Bible/Playbook vẫn đi qua đề xuất và duyệt như T023
- [ ] Tin duyệt gói trên Telegram kèm tóm tắt review (điểm trung bình, cảnh điểm thấp); lỗi nặng chỉ
      gắn cờ, không chặn gói khi chưa có quyết định của Giám đốc
- [ ] Ngân sách thời gian và số lần gọi mỗi video; lỗi mạng/hết quota thì bỏ qua review và ghi
      `review_skipped`, luồng dựng/duyệt vẫn chạy. Có công tắc env (mặc định tắt) đi qua deploy
- [ ] Test với LLM giả: cắt frame, parse/validate JSON, ghi/đọc DB, tóm tắt cho prompt, bỏ qua khi lỗi.
      Unittest `services/ops`, `services/video-factory`, `scripts` đều đạt
- [ ] Chạy thật trên server cho một video, Giám đốc xem nhận xét thấy hữu ích

## Ghi chú
Chờ T052 vì T052 thêm provider `opencode-go` cho Ops. Không sửa `services/ops/approvals.py` khi
T056/T058 còn mở; phối hợp nếu cần chèn tóm tắt vào tin duyệt. Đây là thay đổi chạm luồng duyệt
nên cần reviewer thứ hai theo `AGENTS.md`.
