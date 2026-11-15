---
id: T040
title: "Công cụ dựng gói thử chỉ có chữ cho dry-run Telegram (T019 giai đoạn A)"
stream: S3
issue: 152
status: cho-duyet
---
## Mục tiêu và đầu ra
`/packages` trên server đang rỗng và chưa có `MODEL_*`, nên không dựng được gói qua `content.run_text` + `run_package` để diễn tập chuỗi duyệt → đăng Telegram. Thêm công cụ dựng một gói chỉ có chữ, không LLM, không mạng.

## Tiêu chí nghiệm thu
- [x] `scripts/ops-package-trial.py`: mặc định chỉ in kế hoạch và `package_hash`; ghi thật chỉ với `--yes`; từ chối ghi đè, symlink, `content_id` sai, caption rỗng/quá dài/không UTF-8 (`scripts/test_ops_package_trial.py`, 17 test)
- [x] Gói tạo ra có `current_hash_of` khớp `package_hash` và `telegram_load_text` đọc đúng caption; `ApprovalService.post_request` nhận gói
- [x] Runbook mục 3.1 có cách thay thế và cách chạy trong container
- [x] Chạy thật trên server: tạo gói thử, gửi duyệt, bấm ✅, đúng một tin trên kênh thử (việc của chủ dự án)
  (14/11, T019 giai đoạn A: gói `vn-9001` dựng bằng `scripts/ops-package-trial.py`, `post_request` gửi `#duyệt`,
  Giám đốc bấm ✅, đúng một tin "Bài thử dry-run T019" trên đích thử `telegram-main`; ✅ lần hai không có tin thứ hai,
  tài khoản khác bấm bị từ chối)

## Ghi chú
Công cụ bỏ qua caption/QA của `run_package`, nên không xác minh mục "gói chỉ có chữ đi qua `run_package` không cần `video.mp4`".
