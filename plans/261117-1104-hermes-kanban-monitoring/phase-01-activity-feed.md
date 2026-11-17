---
phase: 01
title: "Dữ liệu dòng thời gian từ Ops"
status: pending
---

# Phase 01: Dữ liệu dòng thời gian từ Ops

## Việc (TDD)

1. Mở rộng bản trạng thái JSON của Dispatcher (PR #317, volume `ops-status`) hoặc thêm tệp thứ hai cùng volume:
   mọi job còn chạy hoặc kết thúc trong 7 ngày, kèm sự kiện từ `job_events` (id, lúc, từ bước, sang bước, ghi chú
   đã làm sạch), số giây mỗi bước, lần thử, lỗi cuối, điểm Brand Guard, thời điểm gửi và duyệt từng yêu cầu duyệt,
   link đăng. Tiêu đề lọc và cắt ngắn như người kể chuyện (T054).
2. Ghi nguyên tử (tạm + `os.replace`), giới hạn kích thước (ví dụ 200 job, 50 sự kiện mỗi job).
3. Không đọc DB duyệt từ service khác: số liệu duyệt do Ops (người ghi duy nhất) đưa vào tệp.

## Kiểm tra

Unittest `services/ops`: lịch sử một job đủ vòng đời, giới hạn kích thước, làm sạch lỗi, ghi nguyên tử.
