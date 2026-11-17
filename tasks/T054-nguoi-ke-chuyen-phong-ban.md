---
id: T054
title: "[Ryan] Người kể chuyện phòng ban: sự kiện Dispatcher thành lời nhân viên"
stream: S4
issue: 285
status: cho-duyet
wait: []
---
## Mục tiêu và đầu ra
Module mới trong `services/ops/` đọc `job_events` và gửi một tin ngắn mỗi bước vào topic phòng ban, dưới tên nhân viên phụ trách (Copywriter, Brand Guard, Dựng video, Đóng gói, Publisher). Mẫu câu cố định, không gọi LLM. Chi tiết: `plans/261116-1101-living-marketing-department/phase-01-narrator.md`.

## Tiêu chí nghiệm thu
- [x] Mỗi sự kiện gửi đúng một tin, nối thành chuỗi trả lời theo `content_id`; gửi lỗi không chặn Dispatcher
- [x] Mẫu câu có số liệu thật (cảnh, giây, điểm Brand Guard, link đăng); tiêu đề chuyện đã lọc và cắt ngắn
- [x] Bật/tắt bằng `DEPARTMENT_CHAT_ENABLED`, mặc định tắt; test với transport Telegram giả cho trọn vòng đời job
- [x] Chỉ sửa file mới và điểm gọi trong `runner.py`; không đụng `approvals.py` (đang có T056/T058)

## Ghi chú
Chia việc theo `plans/261116-1101-living-marketing-department/team-split.md`.
Code, test và tài liệu đã xong (T054 chuyển từ Hậu sang Ryan/OpenCode ngày 2026-11-17);
trạng thái `cho-duyet` vì lần chạy thật trong topic phòng ban chỉ diễn ra sau khi Giám đốc
bật `DEPARTMENT_CHAT_ENABLED` và điền chat/thread id.
